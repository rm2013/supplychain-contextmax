"""Request security: authentication, rate limiting, and body-size limits.

Local demo use stays frictionless (loopback clients are allowed without a
token). Any non-local client must present ``CONSOLE_API_TOKEN``; there is no
silent "open to the network" default.
"""

from __future__ import annotations

import ipaddress
import os
import secrets
import threading
import time
from collections import deque
from typing import Any
from urllib.parse import urlsplit

from fastapi import Request
from fastapi.responses import JSONResponse

LOOPBACK_HOSTS = {"127.0.0.1", "::1", "localhost", "testclient"}
SAFE_METHODS = {"GET", "HEAD", "OPTIONS", "TRACE"}
FORWARDING_HEADERS = ("x-forwarded-for", "x-real-ip", "forwarded")
EXPENSIVE_PATH_PREFIXES = (
    "/api/jobs/single-pass",
    "/api/runs/generate",
    "/api/runs/investigate",
)
EXPENSIVE_PATH_SUFFIXES = ("/followup",)


def _client_host(request: Request) -> str:
    client = request.client
    return (client.host if client and client.host else "") or ""


def _is_loopback(host: str) -> bool:
    if host in LOOPBACK_HOSTS:
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _forwarded_request(request: Request) -> bool:
    """True when a proxy-style forwarding header is present.

    The forwarded value itself is not trusted; its presence only means the
    connection cannot be treated as a direct local client.
    """
    return any(request.headers.get(header) for header in FORWARDING_HEADERS)


def _is_local_request(request: Request) -> bool:
    return _is_loopback(_client_host(request)) and not _forwarded_request(request)


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or not str(raw).strip():
        return default
    try:
        return int(float(raw))
    except (TypeError, ValueError):
        return default


def api_token() -> str:
    return (os.environ.get("CONSOLE_API_TOKEN") or "").strip()


def allow_insecure_remote() -> bool:
    raw = (os.environ.get("CONSOLE_ALLOW_INSECURE_REMOTE") or "").strip().lower()
    return raw in {"1", "true", "yes", "on"}


def _supplied_token(request: Request) -> tuple[str, str]:
    header = (request.headers.get("x-api-token") or "").strip()
    if header:
        return header, "header"
    authorization = request.headers.get("authorization") or ""
    if authorization.lower().startswith("bearer "):
        return authorization[7:].strip(), "bearer"
    cookie = request.cookies.get("console_token") or ""
    if cookie:
        return cookie.strip(), "cookie"
    # SSE/EventSource cannot set headers; a query token is the fallback.
    return (request.query_params.get("token") or "").strip(), "query"


def _same_origin_request(request: Request) -> bool:
    """Checks Origin (or Referer) against the request host for CSRF defense."""
    source = request.headers.get("origin") or request.headers.get("referer")
    if not source:
        return False
    try:
        origin_host = (urlsplit(source).hostname or "").lower()
    except ValueError:
        return False
    request_host = (request.url.hostname or "").lower()
    return bool(origin_host) and origin_host == request_host


def check_auth(request: Request) -> JSONResponse | None:
    """Returns a 401 response when the request is not authorized, else None."""
    path = request.url.path
    if not path.startswith("/api") or path == "/api/health":
        return None

    token = api_token()
    if token:
        supplied, source = _supplied_token(request)
        if supplied and secrets.compare_digest(supplied, token):
            if (
                source == "cookie"
                and request.method.upper() not in SAFE_METHODS
                and not _same_origin_request(request)
            ):
                return JSONResponse(
                    status_code=403,
                    content={
                        "detail": (
                            "Forbidden: cookie-authenticated state changes require a "
                            "same-origin Origin header."
                        )
                    },
                )
            return None
        return JSONResponse(
            status_code=401,
            content={"detail": "Unauthorized: a valid API token is required."},
            headers={"WWW-Authenticate": "Bearer"},
        )

    if _is_local_request(request) or allow_insecure_remote():
        return None
    return JSONResponse(
        status_code=401,
        content={
            "detail": (
                "Unauthorized: non-local access requires CONSOLE_API_TOKEN to be set "
                "(or explicitly CONSOLE_ALLOW_INSECURE_REMOTE=1)."
            )
        },
        headers={"WWW-Authenticate": "Bearer"},
    )


def max_body_bytes() -> int:
    return max(0, _env_int("CONSOLE_MAX_BODY_BYTES", 1_048_576))


def check_body_size(request: Request) -> JSONResponse | None:
    """Rejects oversized bodies based on Content-Length (chunked bodies are field-capped)."""
    if request.method in {"GET", "HEAD", "OPTIONS"}:
        return None
    limit = max_body_bytes()
    if limit <= 0:
        return None
    raw = request.headers.get("content-length")
    if not raw:
        return None
    try:
        length = int(raw)
    except ValueError:
        return JSONResponse(status_code=400, content={"detail": "Invalid Content-Length header."})
    if length > limit:
        return JSONResponse(
            status_code=413,
            content={"detail": f"Request body exceeds the {limit} byte limit."},
        )
    return None


class RateLimiter:
    """Thread-safe sliding-window limiter keyed by client and bucket name."""

    def __init__(self) -> None:
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def allow(self, key: str, limit: int, window_seconds: float = 60.0) -> tuple[bool, float]:
        if limit <= 0:
            return True, 0.0
        now = time.monotonic()
        with self._lock:
            hits = self._hits.setdefault(key, deque())
            while hits and now - hits[0] > window_seconds:
                hits.popleft()
            if len(hits) >= limit:
                return False, max(0.0, window_seconds - (now - hits[0]))
            hits.append(now)
            if len(self._hits) > 1024:
                stale_keys = [
                    key
                    for key, values in self._hits.items()
                    if not values or now - values[-1] > window_seconds
                ]
                for stale_key in stale_keys[:512]:
                    self._hits.pop(stale_key, None)
            return True, 0.0

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


_LIMITER = RateLimiter()


def _is_expensive(request: Request) -> bool:
    path = request.url.path
    if request.method == "POST" and any(path.startswith(p) for p in EXPENSIVE_PATH_PREFIXES):
        return True
    return request.method == "POST" and any(path.endswith(s) for s in EXPENSIVE_PATH_SUFFIXES)


def check_rate_limit(request: Request) -> JSONResponse | None:
    """Rate limits non-loopback API clients; loopback demo use is exempt."""
    if not request.url.path.startswith("/api"):
        return None
    host = _client_host(request)
    if _is_local_request(request):
        return None

    expensive = _is_expensive(request)
    limit = _env_int(
        "CONSOLE_EXPENSIVE_RATE_LIMIT_PER_MINUTE" if expensive else "CONSOLE_RATE_LIMIT_PER_MINUTE",
        20 if expensive else 120,
    )
    if limit <= 0:
        return None

    allowed, retry_after = _LIMITER.allow(
        f"{host}:{'expensive' if expensive else 'general'}", limit
    )
    if allowed:
        return None
    return JSONResponse(
        status_code=429,
        content={"detail": "Rate limit exceeded. Retry later."},
        headers={"Retry-After": str(max(1, int(retry_after)))},
    )


def security_snapshot() -> dict[str, Any]:
    return {
        "token_configured": bool(api_token()),
        "allow_insecure_remote": allow_insecure_remote(),
        "max_body_bytes": max_body_bytes(),
        "rate_limit_per_minute": _env_int("CONSOLE_RATE_LIMIT_PER_MINUTE", 120),
        "expensive_rate_limit_per_minute": _env_int("CONSOLE_EXPENSIVE_RATE_LIMIT_PER_MINUTE", 20),
    }
