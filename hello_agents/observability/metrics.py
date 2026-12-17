"""Lightweight thread-safe Prometheus exposition metrics for Noa."""

from __future__ import annotations

from collections import defaultdict
import json
import os
from pathlib import Path
import re
import threading
import time
from typing import Any, Dict, Mapping, Optional, Tuple

_UUID_SEGMENT_RE = re.compile(
    r"/[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}(?=/|$)"
)
_BASE58_SEGMENT_RE = re.compile(r"/[1-9A-HJ-NP-Za-km-z]{32,64}(?=/|$)")
_INT_SEGMENT_RE = re.compile(r"/\d+(?=/|$)")
_DURATION_BUCKETS: Tuple[float, ...] = (0.01, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 15.0, 60.0)
_MAX_HTTP_PATHS = 256
_MAX_RATE_LIMIT_BUCKETS = 128
_MAX_LLM_MODELS = 64
_MULTIPROC_PID_RE = re.compile(r"^pid-(\d+)\.json$")
_MULTIPROC_FLUSH_INTERVAL_SECONDS = 1.0


def _pid_is_dead(pid: int) -> bool:
    if pid <= 0:
        return True
    if pid == os.getpid():
        return False
    try:
        os.kill(pid, 0)
        return False
    except ProcessLookupError:
        return True
    except PermissionError:
        return False
    except OSError:
        return False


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

    def __init__(self, *, multiproc_dir: str | Path | None = None) -> None:
        self._lock = threading.Lock()
        self._explicit_multiproc_dir: Optional[Path] = (
            Path(multiproc_dir) if multiproc_dir is not None else None
        )
        self._dirty: bool = False
        self._last_flush_at: float = 0.0
        self._http_requests: Dict[Tuple[str, str, str], int] = defaultdict(int)
        self._http_duration_buckets: Dict[Tuple[str, str, float], int] = defaultdict(int)
        self._http_duration_sum: Dict[Tuple[str, str], float] = defaultdict(float)
        self._http_duration_count: Dict[Tuple[str, str], int] = defaultdict(int)
        self._known_paths: set[str] = set()
        self._rate_limit_rejected: Dict[str, int] = defaultdict(int)
        self._chat_ttft_sum: Dict[str, float] = defaultdict(float)
        self._chat_ttft_count: Dict[str, int] = defaultdict(int)
        self._llm_calls: Dict[Tuple[str, str, str, str], int] = defaultdict(int)
        self._llm_tokens: Dict[Tuple[str, str, str], int] = defaultdict(int)
        self._llm_duration_sum: Dict[Tuple[str, str], float] = defaultdict(float)
        self._llm_duration_count: Dict[Tuple[str, str], int] = defaultdict(int)
        self._known_llm_models: set[str] = set()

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
            self._dirty = True
        self._maybe_flush_snapshot()

    def inc_rate_limit_rejection(self, bucket: str) -> None:
        key = str(bucket or "unknown")[:64]
        with self._lock:
            if key not in self._rate_limit_rejected and len(self._rate_limit_rejected) >= _MAX_RATE_LIMIT_BUCKETS:
                key = "__other__"
            self._rate_limit_rejected[key] += 1
            self._dirty = True
        self._maybe_flush_snapshot()

    def observe_chat_ttft(self, stream_mode: str, seconds: float) -> None:
        mode = str(stream_mode or "unknown")[:32]
        val = max(0.0, float(seconds))
        with self._lock:
            self._chat_ttft_sum[mode] += val
            self._chat_ttft_count[mode] += 1
            self._dirty = True
        self._maybe_flush_snapshot()

    def observe_llm_call(
        self,
        *,
        provider: str,
        model: str,
        status: str,
        finish_reason: str = "unknown",
        duration_seconds: float = 0.0,
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        reasoning_tokens: int = 0,
    ) -> None:
        prov = str(provider or "unknown")[:32]
        mod = str(model or "unknown")[:64]
        st = str(status or "unknown")[:32]
        fr = str(finish_reason or "unknown")[:32]
        duration = max(0.0, float(duration_seconds))
        with self._lock:
            if mod not in self._known_llm_models:
                if len(self._known_llm_models) >= _MAX_LLM_MODELS:
                    mod = "__other__"
                else:
                    self._known_llm_models.add(mod)
            self._llm_calls[(prov, mod, st, fr)] += 1
            self._llm_duration_sum[(prov, mod)] += duration
            self._llm_duration_count[(prov, mod)] += 1
            for kind, count in (
                ("prompt", prompt_tokens),
                ("completion", completion_tokens),
                ("reasoning", reasoning_tokens),
            ):
                if isinstance(count, int) and not isinstance(count, bool) and count > 0:
                    self._llm_tokens[(prov, mod, kind)] += count
            self._dirty = True
        self._maybe_flush_snapshot()

    def _resolve_multiproc_dir(self) -> Optional[Path]:
        if self._explicit_multiproc_dir is not None:
            return self._explicit_multiproc_dir
        raw = (os.getenv("PROMETHEUS_MULTIPROC_DIR") or "").strip()
        return Path(raw) if raw else None

    def _export_snapshot_locked(self) -> Dict[str, Any]:
        return {
            "pid": os.getpid(),
            "http_requests": [[m, p, s, c] for (m, p, s), c in self._http_requests.items()],
            "http_duration_buckets": [
                [m, p, b, c] for (m, p, b), c in self._http_duration_buckets.items()
            ],
            "http_duration_sum": [[m, p, v] for (m, p), v in self._http_duration_sum.items()],
            "http_duration_count": [
                [m, p, c] for (m, p), c in self._http_duration_count.items()
            ],
            "rate_limit_rejected": [
                [bucket, c] for bucket, c in self._rate_limit_rejected.items()
            ],
            "chat_ttft_sum": [[mode, v] for mode, v in self._chat_ttft_sum.items()],
            "chat_ttft_count": [[mode, c] for mode, c in self._chat_ttft_count.items()],
            "llm_calls": [
                [prov, mod, st, fr, c]
                for (prov, mod, st, fr), c in self._llm_calls.items()
            ],
            "llm_tokens": [
                [prov, mod, kind, c] for (prov, mod, kind), c in self._llm_tokens.items()
            ],
            "llm_duration_sum": [
                [prov, mod, v] for (prov, mod), v in self._llm_duration_sum.items()
            ],
            "llm_duration_count": [
                [prov, mod, c] for (prov, mod), c in self._llm_duration_count.items()
            ],
        }

    def _maybe_flush_snapshot(self) -> None:
        if self._resolve_multiproc_dir() is None:
            return
        self._flush_snapshot(force=False)

    def _flush_snapshot(self, *, force: bool = False) -> None:
        mp_dir = self._resolve_multiproc_dir()
        if mp_dir is None:
            return
        with self._lock:
            now = time.monotonic()
            if not force and (
                not self._dirty or (now - self._last_flush_at) < _MULTIPROC_FLUSH_INTERVAL_SECONDS
            ):
                return
            payload = json.dumps(self._export_snapshot_locked(), separators=(",", ":"))
            self._dirty = False
            self._last_flush_at = now
        pid = os.getpid()
        tid = threading.get_ident()
        target = mp_dir / f"pid-{pid}.json"
        tmp = mp_dir / f"pid-{pid}-{tid}.json.tmp"
        try:
            mp_dir.mkdir(parents=True, exist_ok=True)
            tmp.write_text(payload, encoding="utf-8")
            os.replace(tmp, target)
        except OSError:
            try:
                tmp.unlink()
            except OSError:
                pass

    def cleanup_process_file(self) -> None:
        mp_dir = self._resolve_multiproc_dir()
        if mp_dir is None:
            return
        target = mp_dir / f"pid-{os.getpid()}.json"
        try:
            target.unlink()
        except OSError:
            pass

    def _collect_for_render(
        self,
    ) -> Tuple[
        Dict[Tuple[str, str, str], int],
        Dict[Tuple[str, str, float], int],
        Dict[Tuple[str, str], float],
        Dict[Tuple[str, str], int],
        Dict[str, int],
        Dict[str, float],
        Dict[str, int],
        Dict[Tuple[str, str, str, str], int],
        Dict[Tuple[str, str, str], int],
        Dict[Tuple[str, str], float],
        Dict[Tuple[str, str], int],
        list[int],
    ]:
        mp_dir = self._resolve_multiproc_dir()
        if mp_dir is None:
            with self._lock:
                return (
                    dict(self._http_requests),
                    dict(self._http_duration_buckets),
                    dict(self._http_duration_sum),
                    dict(self._http_duration_count),
                    dict(self._rate_limit_rejected),
                    dict(self._chat_ttft_sum),
                    dict(self._chat_ttft_count),
                    dict(self._llm_calls),
                    dict(self._llm_tokens),
                    dict(self._llm_duration_sum),
                    dict(self._llm_duration_count),
                    [os.getpid()],
                )

        self._flush_snapshot(force=True)
        http_requests: Dict[Tuple[str, str, str], int] = defaultdict(int)
        http_duration_buckets: Dict[Tuple[str, str, float], int] = defaultdict(int)
        http_duration_sum: Dict[Tuple[str, str], float] = defaultdict(float)
        http_duration_count: Dict[Tuple[str, str], int] = defaultdict(int)
        rate_limit_rejected: Dict[str, int] = defaultdict(int)
        chat_ttft_sum: Dict[str, float] = defaultdict(float)
        chat_ttft_count: Dict[str, int] = defaultdict(int)
        llm_calls: Dict[Tuple[str, str, str, str], int] = defaultdict(int)
        llm_tokens: Dict[Tuple[str, str, str], int] = defaultdict(int)
        llm_duration_sum: Dict[Tuple[str, str], float] = defaultdict(float)
        llm_duration_count: Dict[Tuple[str, str], int] = defaultdict(int)
        live_pids: set[int] = set()

        try:
            paths = sorted(mp_dir.glob("pid-*.json"))
        except OSError:
            paths = []

        for path in paths:
            match = _MULTIPROC_PID_RE.match(path.name)
            if not match:
                continue
            file_pid = int(match.group(1))
            if _pid_is_dead(file_pid):
                try:
                    path.unlink()
                except OSError:
                    pass
                continue
            try:
                raw_text = path.read_text(encoding="utf-8")
                data = json.loads(raw_text)
            except (OSError, ValueError):
                continue
            if not isinstance(data, dict):
                continue
            try:
                f_http = [
                    (str(m), str(p), str(s), int(c))
                    for m, p, s, c in (data.get("http_requests") or ())
                ]
                f_buckets = [
                    (str(m), str(p), float(b), int(c))
                    for m, p, b, c in (data.get("http_duration_buckets") or ())
                ]
                f_hsum = [
                    (str(m), str(p), float(v))
                    for m, p, v in (data.get("http_duration_sum") or ())
                ]
                f_hcnt = [
                    (str(m), str(p), int(c))
                    for m, p, c in (data.get("http_duration_count") or ())
                ]
                f_rl = [
                    (str(bucket), int(c))
                    for bucket, c in (data.get("rate_limit_rejected") or ())
                ]
                f_ttft_sum = [
                    (str(mode), float(v))
                    for mode, v in (data.get("chat_ttft_sum") or ())
                ]
                f_ttft_cnt = [
                    (str(mode), int(c))
                    for mode, c in (data.get("chat_ttft_count") or ())
                ]
                f_llm_calls = [
                    (str(prov), str(mod), str(st), str(fr), int(c))
                    for prov, mod, st, fr, c in (data.get("llm_calls") or ())
                ]
                f_llm_tokens = [
                    (str(prov), str(mod), str(kind), int(c))
                    for prov, mod, kind, c in (data.get("llm_tokens") or ())
                ]
                f_llm_dsum = [
                    (str(prov), str(mod), float(v))
                    for prov, mod, v in (data.get("llm_duration_sum") or ())
                ]
                f_llm_dcnt = [
                    (str(prov), str(mod), int(c))
                    for prov, mod, c in (data.get("llm_duration_count") or ())
                ]
            except (ValueError, TypeError):
                continue

            live_pids.add(file_pid)
            for m, p, s, c_val in f_http:
                http_requests[(m, p, s)] += c_val
            for m, p, b, c_val in f_buckets:
                http_duration_buckets[(m, p, b)] += c_val
            for m, p, v_val in f_hsum:
                http_duration_sum[(m, p)] += v_val
            for m, p, c_val in f_hcnt:
                http_duration_count[(m, p)] += c_val
            for bucket, c_val in f_rl:
                rate_limit_rejected[bucket] += c_val
            for mode, v_val in f_ttft_sum:
                chat_ttft_sum[mode] += v_val
            for mode, c_val in f_ttft_cnt:
                chat_ttft_count[mode] += c_val
            for prov, mod, st, fr, c_val in f_llm_calls:
                llm_calls[(prov, mod, st, fr)] += c_val
            for prov, mod, kind, c_val in f_llm_tokens:
                llm_tokens[(prov, mod, kind)] += c_val
            for prov, mod, v_val in f_llm_dsum:
                llm_duration_sum[(prov, mod)] += v_val
            for prov, mod, c_val in f_llm_dcnt:
                llm_duration_count[(prov, mod)] += c_val

        if not live_pids:
            live_pids.add(os.getpid())
        return (
            http_requests,
            http_duration_buckets,
            http_duration_sum,
            http_duration_count,
            rate_limit_rejected,
            chat_ttft_sum,
            chat_ttft_count,
            llm_calls,
            llm_tokens,
            llm_duration_sum,
            llm_duration_count,
            sorted(live_pids),
        )

    def render_prometheus(
        self,
        *,
        db_pool_stats: Mapping[str, int] | None = None,
    ) -> str:
        lines: list[str] = []
        (
            http_requests,
            http_duration_buckets,
            http_duration_sum,
            http_duration_count,
            rate_limit_rejected,
            chat_ttft_sum,
            chat_ttft_count,
            llm_calls,
            llm_tokens,
            llm_duration_sum,
            llm_duration_count,
            live_pids,
        ) = self._collect_for_render()

        lines.append("# HELP noa_http_requests_total Total HTTP requests handled.")
        lines.append("# TYPE noa_http_requests_total counter")
        for (method, path, status), count in sorted(http_requests.items()):
            lines.append(
                f'noa_http_requests_total{{method="{_escape_label(method)}",'
                f'path="{_escape_label(path)}",status="{_escape_label(status)}"}} {count}'
            )

        lines.append("# HELP noa_http_request_duration_seconds HTTP request latency histogram.")
        lines.append("# TYPE noa_http_request_duration_seconds histogram")
        for (method, path), total_count in sorted(http_duration_count.items()):
            m_esc = _escape_label(method)
            p_esc = _escape_label(path)
            for bound in _DURATION_BUCKETS:
                b_count = http_duration_buckets.get((method, path, bound), 0)
                lines.append(
                    f'noa_http_request_duration_seconds_bucket{{method="{m_esc}",path="{p_esc}",le="{bound}"}} {b_count}'
                )
            lines.append(
                f'noa_http_request_duration_seconds_bucket{{method="{m_esc}",path="{p_esc}",le="+Inf"}} {total_count}'
            )
            lines.append(
                f'noa_http_request_duration_seconds_sum{{method="{m_esc}",path="{p_esc}"}} '
                f"{http_duration_sum.get((method, path), 0.0):.6f}"
            )
            lines.append(
                f'noa_http_request_duration_seconds_count{{method="{m_esc}",path="{p_esc}"}} {total_count}'
            )

        lines.append("# HELP noa_rate_limit_rejected_total Rate-limited requests by bucket.")
        lines.append("# TYPE noa_rate_limit_rejected_total counter")
        for bucket, count in sorted(rate_limit_rejected.items()):
            lines.append(
                f'noa_rate_limit_rejected_total{{bucket="{_escape_label(bucket)}"}} {count}'
            )

        lines.append("# HELP noa_chat_ttft_seconds_sum Cumulative chat time-to-first-token in seconds.")
        lines.append("# TYPE noa_chat_ttft_seconds_sum counter")
        for mode, total_sum in sorted(chat_ttft_sum.items()):
            lines.append(
                f'noa_chat_ttft_seconds_sum{{stream_mode="{_escape_label(mode)}"}} {total_sum:.6f}'
            )

        lines.append("# HELP noa_chat_ttft_seconds_count Total chat turns with recorded time-to-first-token.")
        lines.append("# TYPE noa_chat_ttft_seconds_count counter")
        for mode, total_count in sorted(chat_ttft_count.items()):
            lines.append(
                f'noa_chat_ttft_seconds_count{{stream_mode="{_escape_label(mode)}"}} {total_count}'
            )

        lines.append("# HELP noa_llm_calls_total Total upstream LLM calls by provider, model, status, and finish_reason.")
        lines.append("# TYPE noa_llm_calls_total counter")
        for (prov, mod, st, fr), count in sorted(llm_calls.items()):
            lines.append(
                f'noa_llm_calls_total{{provider="{_escape_label(prov)}",'
                f'model="{_escape_label(mod)}",status="{_escape_label(st)}",'
                f'finish_reason="{_escape_label(fr)}"}} {count}'
            )

        lines.append("# HELP noa_llm_tokens_total Total LLM tokens processed by provider, model, and kind.")
        lines.append("# TYPE noa_llm_tokens_total counter")
        for (prov, mod, kind), count in sorted(llm_tokens.items()):
            lines.append(
                f'noa_llm_tokens_total{{provider="{_escape_label(prov)}",'
                f'model="{_escape_label(mod)}",kind="{_escape_label(kind)}"}} {count}'
            )

        lines.append("# HELP noa_llm_call_duration_seconds_sum Cumulative upstream LLM call latency in seconds.")
        lines.append("# TYPE noa_llm_call_duration_seconds_sum counter")
        for (prov, mod), total_sum in sorted(llm_duration_sum.items()):
            lines.append(
                f'noa_llm_call_duration_seconds_sum{{provider="{_escape_label(prov)}",'
                f'model="{_escape_label(mod)}"}} {total_sum:.6f}'
            )

        lines.append("# HELP noa_llm_call_duration_seconds_count Total timed upstream LLM calls.")
        lines.append("# TYPE noa_llm_call_duration_seconds_count counter")
        for (prov, mod), total_count in sorted(llm_duration_count.items()):
            lines.append(
                f'noa_llm_call_duration_seconds_count{{provider="{_escape_label(prov)}",'
                f'model="{_escape_label(mod)}"}} {total_count}'
            )

        if db_pool_stats:
            lines.append("# HELP noa_db_pool_connections Database connection pool metrics.")
            lines.append("# TYPE noa_db_pool_connections gauge")
            for state_key, val in sorted(db_pool_stats.items()):
                lines.append(
                    f'noa_db_pool_connections{{state="{_escape_label(str(state_key))}"}} {int(val)}'
                )

        lines.append("# HELP noa_worker_info Per-worker process identity gauge.")
        lines.append("# TYPE noa_worker_info gauge")
        for pid in live_pids:
            lines.append(f'noa_worker_info{{pid="{pid}"}} 1')

        return "\n".join(lines) + "\n"


METRICS = MetricsRegistry()
