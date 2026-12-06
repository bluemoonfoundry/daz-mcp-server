"""Per-session tool call statistics and the last tool error.

``SessionStatsMiddleware`` wraps every tool call, so ``daz_get_performance_stats``
and ``daz_explain_last_error`` report what actually happened in this MCP server
process instead of placeholder data. State lives in memory and resets when the
server restarts.
"""
from __future__ import annotations

import contextvars
import re
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any

from fastmcp.server.middleware import Middleware

_MAX_ARG_CHARS = 500
_MAX_MESSAGE_CHARS = 4000
# Most recent calls listed in the timeline; older calls still count in totals.
_TIMELINE_CALLS = 100
# Calls kept for the busy-time union; far more than a session makes.
_MAX_INTERVALS = 20000

_lock = threading.Lock()
_stats: dict[str, dict[str, float]] = {}
_last_error: dict[str, Any] | None = None  # pylint: disable=invalid-name
# (tool, start, end, error, response_bytes, daz_timing) per call, perf_counter
# seconds, in completion order. response_bytes is None when the size wasn't
# measured; daz_timing is None when no DazScriptServer result carried timings.
_calls: list[tuple[str, float, float, bool, int | None, dict[str, int] | None]] = []
_TIMING_KEYS = ("queue_wait_ms", "exec_ms")
# The running tool call's summed DazScriptServer timings, set by the middleware.
# asyncio.to_thread copies the context, so run_dazpy's worker threads add to the
# same dict.
_current_timing: contextvars.ContextVar[dict[str, int] | None] = contextvars.ContextVar(
    "daz_timing", default=None)
_started_at: str | None = None  # pylint: disable=invalid-name


# (pattern, hint) pairs matched against the last error's message, in order.
ERROR_HINTS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"validation error|missing required argument|unexpected keyword argument", re.I),
     "The arguments didn't match the tool's schema. Check the parameter names "
     "and types in the tool description."),
    (re.compile(r"cannot connect|connection refused|connecterror", re.I),
     "DAZ Studio isn't reachable. Start it, check the DazScriptServer pane says "
     "the server is running, and check DAZ_HOST/DAZ_PORT."),
    (re.compile(r"authentication failed|401|unauthori[sz]ed", re.I),
     "The API token doesn't match. Set DAZ_API_TOKEN, or check the token file "
     "named in the error against the one in the DazScriptServer pane."),
    (re.compile(r"timed out|timeout", re.I),
     "The call took longer than DAZ_TIMEOUT. A script may still be running in DAZ "
     "Studio and blocking it: wait rather than calling other tools. Long renders "
     "and simulations should run as async jobs (daz_run_script_job, "
     "daz_render(wait=False)) and be polled."),
    (re.compile(r"busy|rate limit|too many|429|503", re.I),
     "The server is busy or rate-limited. Wait a few seconds and retry, or raise "
     "the limits in the DazScriptServer pane."),
    (re.compile(r"ambiguous", re.I),
     "Several nodes share that label. Pass one of the listed elementIDs or a "
     "'Parent/Label' path instead."),
    (re.compile(r"node not found|no node|not found in scene", re.I),
     "No node has that label. List nodes with daz_scene_info or daz_find_nodes; "
     "labels are case-sensitive, and an elementID or 'Parent/Label' also works."),
    (re.compile(r"property not found|no property|morph not found", re.I),
     "The node has no such property. Use daz_inspect_properties or "
     "daz_search_morphs to find the exact name."),
    (re.compile(r"syntaxerror|referenceerror|typeerror|can't find variable|"
                r"is not a function|parse error", re.I),
     "The DazScript failed. Check the reported line, run daz_validate_script, and "
     "see daz_script_help for the globals and gotchas."),
    (re.compile(r"404|not found.*route|unknown route|plugin.*too old|incompatible", re.I),
     "The plugin may be older than this MCP server expects. daz_status shows the "
     "plugin version; update DazScriptServer."),
]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _summarize_args(arguments: dict[str, Any] | None) -> dict[str, str]:
    out: dict[str, str] = {}
    for key, value in (arguments or {}).items():
        text = repr(value)
        out[key] = text if len(text) <= _MAX_ARG_CHARS else text[:_MAX_ARG_CHARS] + "..."
    return out


def note_daz_timing(result: Any) -> None:
    """Add a DazScriptServer result's ``queue_wait_ms``/``exec_ms`` to the running call.

    *result* is a dazpy ``ExecutionResult``/``RenderResult`` or a result dict.
    Fields an older server leaves out (None) are skipped; outside a tool call
    this does nothing.
    """
    acc = _current_timing.get()
    if acc is None:
        return
    for key in _TIMING_KEYS:
        value = result.get(key) if isinstance(result, dict) else getattr(result, key, None)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            with _lock:
                acc[key] = acc.get(key, 0) + int(value)


def record_call(tool: str, duration_ms: float, error: BaseException | None,
                arguments: dict[str, Any] | None = None,
                start: float | None = None,
                response_bytes: int | None = None,
                daz_timing: dict[str, int] | None = None) -> None:
    """Record one finished tool call (and, on failure, the last error).

    *start* is the call's ``time.perf_counter()`` start; with it the call also
    joins the session timeline that splits wall time into tool time and time
    spent between calls. *response_bytes* is the serialized size of the result
    the client received. *daz_timing* holds the call's summed ``queue_wait_ms``
    and ``exec_ms`` from DazScriptServer, when any result reported them.
    """
    daz_timing = {k: daz_timing.get(k, 0) for k in _TIMING_KEYS} if daz_timing else None
    global _last_error, _started_at  # pylint: disable=global-statement
    with _lock:
        if start is not None:
            if not _calls:
                _started_at = (datetime.now(timezone.utc)
                               - timedelta(milliseconds=duration_ms)).isoformat(
                                   timespec="seconds")
            if len(_calls) < _MAX_INTERVALS:
                _calls.append((tool, start, start + duration_ms / 1000.0,
                               error is not None, response_bytes, daz_timing))
        entry = _stats.setdefault(
            tool, {"calls": 0, "errors": 0, "total_ms": 0.0, "max_ms": 0.0,
                   "sized": 0, "total_bytes": 0, "max_bytes": 0, "timed": 0,
                   "total_queue_wait_ms": 0, "max_queue_wait_ms": 0,
                   "total_exec_ms": 0, "max_exec_ms": 0}
        )
        if daz_timing is not None:
            entry["timed"] += 1
            for key in _TIMING_KEYS:
                entry["total_" + key] += daz_timing[key]
                entry["max_" + key] = max(entry["max_" + key], daz_timing[key])
        entry["calls"] += 1
        entry["total_ms"] += duration_ms
        entry["max_ms"] = max(entry["max_ms"], duration_ms)
        if response_bytes is not None:
            entry["sized"] += 1
            entry["total_bytes"] += response_bytes
            entry["max_bytes"] = max(entry["max_bytes"], response_bytes)
        if error is not None:
            entry["errors"] += 1
            message = str(error) or type(error).__name__
            _last_error = {
                "tool": tool,
                "error_type": type(error).__name__,
                "message": message[:_MAX_MESSAGE_CHARS],
                "arguments": _summarize_args(arguments),
                "at": _now(),
            }


GAP_NOTE = (
    "gap_before_ms is the time from the previous tool response to this request: "
    "a rough proxy for client/model deliberation. It also includes client "
    "overhead and any human time, and parallel calls in one turn show 0."
)
QUEUE_WAIT_NOTE = (
    "queue_wait_ms and exec_ms come from DazScriptServer, summed over the DAZ "
    "requests a call made and averaged over the calls that reported them: "
    "queue_wait_ms is time waiting for DAZ Studio's main thread, exec_ms the "
    "script's own run time. A large queue_wait_ms with a small exec_ms means "
    "contention (another script, a render, a modal dialog), not a slow script. "
    "Absent for tools that made no timed request or on older servers."
)


def performance_stats() -> dict[str, Any]:
    """Per-tool call counts, errors, durations, response sizes and gaps."""
    with _lock:
        gaps = _gaps_by_tool()
        tools = {}
        for name, s in sorted(_stats.items()):
            entry: dict[str, Any] = {
                "calls": int(s["calls"]),
                "errors": int(s["errors"]),
                "total_ms": round(s["total_ms"], 1),
                "avg_ms": round(s["total_ms"] / s["calls"], 1) if s["calls"] else 0.0,
                "max_ms": round(s["max_ms"], 1),
            }
            if s.get("sized"):
                entry["response_bytes"] = {
                    "total": int(s["total_bytes"]),
                    "avg": round(s["total_bytes"] / s["sized"]),
                    "max": int(s["max_bytes"]),
                }
            if s.get("timed"):
                for key in _TIMING_KEYS:
                    entry[key] = {
                        "total": int(s["total_" + key]),
                        "avg": round(s["total_" + key] / s["timed"], 1),
                        "max": int(s["max_" + key]),
                    }
            if gaps.get(name):
                g = gaps[name]
                entry["gap_before_ms"] = {
                    "avg": round(sum(g) / len(g), 1),
                    "max": round(max(g), 1),
                }
            tools[name] = entry
        session = _session_summary()
    return {
        "tools": tools,
        "total_calls": sum(t["calls"] for t in tools.values()),
        "total_errors": sum(t["errors"] for t in tools.values()),
        "session": session,
        "notes": {"gap_before_ms": GAP_NOTE, "queue_wait_ms": QUEUE_WAIT_NOTE},
    }


def _call_gaps() -> list[tuple[tuple, float | None]]:
    """Each call (by start) with ms since the latest earlier response ended.

    None for the first call; 0 when the call started while another was still
    running (parallel calls in one turn). Caller holds _lock.
    """
    out: list[tuple[tuple, float | None]] = []
    prev_end = None
    for call in sorted(_calls, key=lambda c: c[1]):
        start, end = call[1], call[2]
        out.append((call, None if prev_end is None
                    else max(0.0, start - prev_end) * 1000.0))
        prev_end = end if prev_end is None else max(prev_end, end)
    return out


def _gaps_by_tool() -> dict[str, list[float]]:
    gaps: dict[str, list[float]] = {}
    for call, gap in _call_gaps():
        if gap is not None:
            gaps.setdefault(call[0], []).append(gap)
    return gaps


def _busy_seconds(intervals: list[tuple[float, float]]) -> float:
    """Length of the union of *intervals*, so overlapping calls count once."""
    busy = 0.0
    cur_start = cur_end = None
    for start, end in sorted(intervals):
        if cur_end is None or start > cur_end:
            if cur_end is not None:
                busy += cur_end - cur_start
            cur_start, cur_end = start, end
        else:
            cur_end = max(cur_end, end)
    if cur_end is not None:
        busy += cur_end - cur_start
    return busy


def _session_summary() -> dict[str, Any] | None:
    """Wall time split into tool time and between-call time; caller holds _lock."""
    if not _calls:
        return None
    first = min(c[1] for c in _calls)
    last = max(c[2] for c in _calls)
    span = last - first
    busy = _busy_seconds([(c[1], c[2]) for c in _calls])
    timeline = []
    for (tool, start, end, failed, size, timing), gap in _call_gaps():
        item: dict[str, Any] = {
            "tool": tool,
            "at_s": round(start - first, 2),
            "ms": round((end - start) * 1000.0, 1),
            "gap_before_s": round(gap / 1000.0, 2) if gap is not None else 0.0,
        }
        if size is not None:
            item["response_bytes"] = size
        if timing is not None:
            item.update(timing)
        if failed:
            item["error"] = True
        timeline.append(item)
    return {
        "started_at": _started_at,
        "span_s": round(span, 2),
        "tool_busy_s": round(busy, 2),
        "between_calls_s": round(span - busy, 2),
        "tool_share_pct": round(100.0 * busy / span, 1) if span > 0 else 100.0,
        "timeline": timeline[-_TIMELINE_CALLS:],
    }


def last_error() -> dict[str, Any] | None:
    """A copy of the most recent tool error, or None."""
    with _lock:
        return dict(_last_error) if _last_error else None


def hints_for(message: str) -> list[str]:
    """Hints whose pattern matches ``message``."""
    return [hint for pattern, hint in ERROR_HINTS if pattern.search(message)]


def reset() -> None:
    """Clear all recorded state (tests)."""
    global _last_error, _started_at  # pylint: disable=global-statement
    with _lock:
        _stats.clear()
        _calls.clear()
        _last_error = None
        _started_at = None


# Tools that read this state are not counted, so asking for stats or the last
# error doesn't change them.
_SELF_TOOLS = {"daz_get_performance_stats", "daz_explain_last_error"}


class SessionStatsMiddleware(Middleware):
    """Time every tool call and remember the last one that failed."""

    async def on_call_tool(self, context, call_next):
        name = getattr(context.message, "name", "?")
        if name in _SELF_TOOLS:
            return await call_next(context)
        arguments = getattr(context.message, "arguments", None)
        timing: dict[str, int] = {}
        token = _current_timing.set(timing)
        start = time.perf_counter()
        try:
            result = await call_next(context)
        except Exception as exc:
            record_call(name, (time.perf_counter() - start) * 1000.0, exc, arguments,
                        start=start, response_bytes=len(str(exc).encode("utf-8")),
                        daz_timing=timing)
            raise
        finally:
            _current_timing.reset(token)
        error = None
        if getattr(result, "is_error", False):
            error = RuntimeError(_result_text(result))
        record_call(name, (time.perf_counter() - start) * 1000.0, error, arguments,
                    start=start, response_bytes=_response_bytes(result),
                    daz_timing=timing)
        return result


def _response_bytes(result: Any) -> int | None:
    """UTF-8 size of the result as serialized JSON (content + structured content)."""
    try:
        return len(result.model_dump_json(exclude_none=True).encode("utf-8"))
    except Exception:  # pylint: disable=broad-exception-caught
        return None


def _result_text(result: Any) -> str:
    parts = []
    for block in getattr(result, "content", None) or []:
        text = getattr(block, "text", None)
        if text:
            parts.append(text)
    return "\n".join(parts) or "tool reported an error"
