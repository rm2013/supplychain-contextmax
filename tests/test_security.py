from __future__ import annotations

from starlette.requests import Request

from src import security
from src.metrics import MetricsRegistry


def _request(
    path: str = "/api/jobs",
    method: str = "GET",
    headers: dict[str, str] | None = None,
    query: str = "",
    client: tuple[str, int] = ("127.0.0.1", 12345),
) -> Request:
    raw_headers = [
        (key.lower().encode("latin-1"), value.encode("latin-1"))
        for key, value in (headers or {}).items()
    ]
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "query_string": query.encode(),
        "root_path": "",
        "headers": raw_headers,
        "client": client,
        "server": ("testserver", 80),
    }
    return Request(scope)


def test_remote_clients_require_token_by_default(monkeypatch):
    monkeypatch.delenv("CONSOLE_API_TOKEN", raising=False)
    monkeypatch.delenv("CONSOLE_ALLOW_INSECURE_REMOTE", raising=False)

    assert security.check_auth(_request(client=("203.0.113.9", 999))) is not None
    assert security.check_auth(_request(client=("127.0.0.1", 999))) is None
    assert security.check_auth(_request(path="/api/health", client=("203.0.113.9", 999))) is None


def test_token_accepted_via_header_bearer_cookie_and_query(monkeypatch):
    monkeypatch.setenv("CONSOLE_API_TOKEN", "secret-token")
    remote = ("203.0.113.9", 999)

    assert security.check_auth(_request(client=remote)) is not None
    assert (
        security.check_auth(_request(headers={"X-API-Token": "secret-token"}, client=remote))
        is None
    )
    assert (
        security.check_auth(
            _request(headers={"Authorization": "Bearer secret-token"}, client=remote)
        )
        is None
    )
    assert (
        security.check_auth(
            _request(headers={"Cookie": "console_token=secret-token"}, client=remote)
        )
        is None
    )
    assert security.check_auth(_request(query="token=secret-token", client=remote)) is None
    assert (
        security.check_auth(_request(headers={"X-API-Token": "wrong"}, client=remote)) is not None
    )


def test_body_size_limit(monkeypatch):
    monkeypatch.setenv("CONSOLE_MAX_BODY_BYTES", "10")
    ok = _request(method="POST", headers={"Content-Length": "10"})
    too_big = _request(method="POST", headers={"Content-Length": "11"})
    ignored = _request(method="GET", headers={"Content-Length": "999"})

    assert security.check_body_size(ok) is None
    assert security.check_body_size(too_big) is not None
    assert security.check_body_size(ignored) is None


def test_rate_limiter_sliding_window():
    limiter = security.RateLimiter()
    assert limiter.allow("k", 2)[0] is True
    assert limiter.allow("k", 2)[0] is True
    allowed, retry_after = limiter.allow("k", 2)
    assert allowed is False
    assert retry_after > 0
    limiter.reset()
    assert limiter.allow("k", 2)[0] is True


def test_rate_limit_applies_only_to_remote_clients(monkeypatch):
    monkeypatch.setenv("CONSOLE_RATE_LIMIT_PER_MINUTE", "1")
    security._LIMITER.reset()

    local = _request(client=("127.0.0.1", 1))
    assert security.check_rate_limit(local) is None
    assert security.check_rate_limit(local) is None

    remote = _request(client=("203.0.113.9", 1))
    assert security.check_rate_limit(remote) is None
    assert security.check_rate_limit(remote) is not None
    security._LIMITER.reset()


def test_metrics_registry_is_bounded_and_reports_totals():
    registry = MetricsRegistry()
    registry.record("GET", "/api/health", 200, 12.0)
    registry.record("GET", "/api/health", 200, 8.0)
    registry.record("POST", "/api/jobs", 500, 30.0)

    snapshot = registry.snapshot()
    assert snapshot["requests_total"] == 3
    assert snapshot["errors_total"] == 1
    assert snapshot["avg_latency_ms"] == 16.67
    assert snapshot["requests_by_route"]


def test_forwarded_loopback_requests_are_not_trusted(monkeypatch):
    monkeypatch.delenv("CONSOLE_API_TOKEN", raising=False)
    proxied = _request(
        headers={"X-Forwarded-For": "203.0.113.9"},
        client=("127.0.0.1", 999),
    )
    direct = _request(client=("127.0.0.1", 999))
    assert security.check_auth(proxied) is not None
    assert security.check_auth(direct) is None


def test_cookie_auth_requires_same_origin_for_unsafe_methods(monkeypatch):
    monkeypatch.setenv("CONSOLE_API_TOKEN", "secret-token")
    cookie = {"Cookie": "console_token=secret-token"}

    cross_site = _request(method="POST", headers=cookie)
    assert security.check_auth(cross_site).status_code == 403

    same_origin = _request(method="POST", headers={**cookie, "Origin": "http://testserver"})
    assert security.check_auth(same_origin) is None

    header_auth = _request(method="POST", headers={"X-API-Token": "secret-token"})
    assert security.check_auth(header_auth) is None

    assert security.check_auth(_request(method="GET", headers=cookie)) is None


def test_rate_limiter_prunes_stale_keys(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(security.time, "monotonic", lambda: clock[0])
    limiter = security.RateLimiter()
    for index in range(1100):
        limiter.allow(f"client-{index}", 1)
    assert len(limiter._hits) > 1024

    clock[0] = 61.0
    limiter.allow("fresh-client", 1)
    assert len(limiter._hits) <= 1024
