"""In-process request metrics with bounded label cardinality.

A small dependency-free registry is enough for a single-process demo console;
it exposes totals, per-route counts, and latency so operators can see load
without shipping a full Prometheus stack.
"""

from __future__ import annotations

import resource
import threading
import time
from collections import Counter

_MAX_LABEL_SERIES = 200


class MetricsRegistry:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._started_at = time.time()
        self._requests_total = 0
        self._errors_total = 0
        self._latency_ms_sum = 0.0
        self._series: Counter[tuple[str, str, int]] = Counter()

    def record(self, method: str, route: str, status: int, duration_ms: float) -> None:
        method = (method or "GET").upper()[:10]
        route = (route or "unmatched")[:120]
        status = int(status)
        with self._lock:
            self._requests_total += 1
            self._latency_ms_sum += max(0.0, float(duration_ms))
            if status >= 500:
                self._errors_total += 1
            key = (method, route, status)
            if key not in self._series and len(self._series) >= _MAX_LABEL_SERIES:
                key = (method, "other", status)
            self._series[key] += 1

    def snapshot(self) -> dict:
        with self._lock:
            requests_total = self._requests_total
            errors_total = self._errors_total
            latency_sum = self._latency_ms_sum
            series = [
                {"method": method, "route": route, "status": status, "count": count}
                for (method, route, status), count in sorted(self._series.items())
            ]
            uptime = round(time.time() - self._started_at, 1)
        try:
            max_rss_mb = round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1)
        except (AttributeError, OSError):
            max_rss_mb = None
        return {
            "uptime_seconds": uptime,
            "requests_total": requests_total,
            "errors_total": errors_total,
            "avg_latency_ms": round(latency_sum / requests_total, 2) if requests_total else 0.0,
            "max_rss_mb": max_rss_mb,
            "requests_by_route": series,
        }


METRICS = MetricsRegistry()
