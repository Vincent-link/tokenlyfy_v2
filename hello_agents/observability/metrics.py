"""Lightweight thread-safe Prometheus exposition metrics for Noa."""

from __future__ import annotations

from collections import defaultdict
import re
import threading
from typing import Dict, Mapping, Tuple

_UUID_SEGMENT_RE = re.compile(
    r"/[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}(?=/|$)"
)
_BASE58_SEGMENT_RE = re.compile(r"/[1-9A-HJ-NP-Za-km-z]{32,64}(?=/|$)")
_INT_SEGMENT_RE = re.compile(r"/\d+(?=/|$)")
_DURATION_BUCKETS: Tuple[float, ...] = (0.01, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 15.0, 60.0)
_MAX_HTTP_PATHS = 256
_MAX_RATE_LIMIT_BUCKETS = 128


def normalize_metric_path(path: str) -> str:
    """Collapse dynamic IDs/addresses so Prometheus label cardinality stays bounded."""
    cleaned = str(path or "/").split("?", 1)[0]
    cleaned = _UUID_SEGMENT_RE.sub("/:id", cleaned)
    cleaned = _BASE58_SEGMENT_RE.sub("/:address", cleaned)
    cleaned = _INT_SEGMENT_RE.sub("/:id", cleaned)
    return cleaned[:120]


def _escape_label(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


class MetricsRegistry:
    """In-process Prometheus v0.0.4 text exposition registry."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._http_requests: Dict[Tuple[str, str, str], int] = defaultdict(int)
        self._http_duration_buckets: Dict[Tuple[str, str, float], int] = defaultdict(int)
        self._http_duration_sum: Dict[Tuple[str, str], float] = defaultdict(float)
        self._http_duration_count: Dict[Tuple[str, str], int] = defaultdict(int)
        self._known_paths: set[str] = set()
        self._rate_limit_rejected: Dict[str, int] = defaultdict(int)
        self._chat_ttft_sum: Dict[str, float] = defaultdict(float)
        self._chat_ttft_count: Dict[str, int] = defaultdict(int)

    def observe_http_request(
        self,
        *,
        method: str,
        path: str,
        status_code: int,
        duration_seconds: float,
    ) -> None:
        norm_method = str(method or "GET").upper()
        norm_path = normalize_metric_path(path)
        status_label = str(int(status_code))
        duration = max(0.0, float(duration_seconds))
        with self._lock:
            if norm_path not in self._known_paths:
                if len(self._known_paths) >= _MAX_HTTP_PATHS:
                    norm_path = "__other__"
                else:
                    self._known_paths.add(norm_path)
            self._http_requests[(norm_method, norm_path, status_label)] += 1
            self._http_duration_sum[(norm_method, norm_path)] += duration
            self._http_duration_count[(norm_method, norm_path)] += 1
            for bound in _DURATION_BUCKETS:
                if duration <= bound:
                    self._http_duration_buckets[(norm_method, norm_path, bound)] += 1

    def inc_rate_limit_rejection(self, bucket: str) -> None:
        key = str(bucket or "unknown")[:64]
        with self._lock:
            if key not in self._rate_limit_rejected and len(self._rate_limit_rejected) >= _MAX_RATE_LIMIT_BUCKETS:
                key = "__other__"
            self._rate_limit_rejected[key] += 1

    def observe_chat_ttft(self, stream_mode: str, seconds: float) -> None:
        mode = str(stream_mode or "unknown")[:32]
        val = max(0.0, float(seconds))
        with self._lock:
            self._chat_ttft_sum[mode] += val
            self._chat_ttft_count[mode] += 1

    def render_prometheus(
        self,
        *,
        db_pool_stats: Mapping[str, int] | None = None,
    ) -> str:
        lines: list[str] = []
        with self._lock:
            lines.append("# HELP noa_http_requests_total Total HTTP requests handled.")
            lines.append("# TYPE noa_http_requests_total counter")
            for (method, path, status), count in sorted(self._http_requests.items()):
                lines.append(
                    f'noa_http_requests_total{{method="{_escape_label(method)}",'
                    f'path="{_escape_label(path)}",status="{_escape_label(status)}"}} {count}'
                )

            lines.append("# HELP noa_http_request_duration_seconds HTTP request latency histogram.")
            lines.append("# TYPE noa_http_request_duration_seconds histogram")
            for (method, path), total_count in sorted(self._http_duration_count.items()):
                m_esc = _escape_label(method)
                p_esc = _escape_label(path)
                for bound in _DURATION_BUCKETS:
                    b_count = self._http_duration_buckets.get((method, path, bound), 0)
                    lines.append(
                        f'noa_http_request_duration_seconds_bucket{{method="{m_esc}",path="{p_esc}",le="{bound}"}} {b_count}'
                    )
                lines.append(
                    f'noa_http_request_duration_seconds_bucket{{method="{m_esc}",path="{p_esc}",le="+Inf"}} {total_count}'
                )
                lines.append(
                    f'noa_http_request_duration_seconds_sum{{method="{m_esc}",path="{p_esc}"}} '
                    f"{self._http_duration_sum.get((method, path), 0.0):.6f}"
                )
                lines.append(
                    f'noa_http_request_duration_seconds_count{{method="{m_esc}",path="{p_esc}"}} {total_count}'
                )

            lines.append("# HELP noa_rate_limit_rejected_total Rate-limited requests by bucket.")
            lines.append("# TYPE noa_rate_limit_rejected_total counter")
            for bucket, count in sorted(self._rate_limit_rejected.items()):
                lines.append(
                    f'noa_rate_limit_rejected_total{{bucket="{_escape_label(bucket)}"}} {count}'
                )

            lines.append("# HELP noa_chat_ttft_seconds_sum Cumulative chat time-to-first-token in seconds.")
            lines.append("# TYPE noa_chat_ttft_seconds_sum counter")
            for mode, total_sum in sorted(self._chat_ttft_sum.items()):
                lines.append(
                    f'noa_chat_ttft_seconds_sum{{stream_mode="{_escape_label(mode)}"}} {total_sum:.6f}'
                )

            lines.append("# HELP noa_chat_ttft_seconds_count Total chat turns with recorded time-to-first-token.")
            lines.append("# TYPE noa_chat_ttft_seconds_count counter")
            for mode, total_count in sorted(self._chat_ttft_count.items()):
                lines.append(
                    f'noa_chat_ttft_seconds_count{{stream_mode="{_escape_label(mode)}"}} {total_count}'
                )

        if db_pool_stats:
            lines.append("# HELP noa_db_pool_connections Database connection pool metrics.")
            lines.append("# TYPE noa_db_pool_connections gauge")
            for state_key, val in sorted(db_pool_stats.items()):
                lines.append(
                    f'noa_db_pool_connections{{state="{_escape_label(str(state_key))}"}} {int(val)}'
                )

        return "\n".join(lines) + "\n"


METRICS = MetricsRegistry()
