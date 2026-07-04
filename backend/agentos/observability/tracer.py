"""Execution Tracer: records every agent activity for observability.

Phase 3 (v1.0): Implements distributed-tracing-style spans for the
multi-agent pipeline. Each task execution generates a trace with
nested spans for plan → execute → review.

Trace structure:
    Trace (user command)
    ├── Span: perceive
    ├── Span: plan (PlannerAgent)
    ├── Span: execute_step (ExecutorAgent)
    │   ├── Span: pre_hooks
    │   ├── Span: worker_execute
    │   ├── Span: post_hooks
    │   └── Span: review (ReviewerAgent)
    ├── Span: execute_step ...
    └── Span: consolidate

Data is stored in SQLite (execution_traces table) and pushed to
frontend via WebSocket for real-time observability.
"""

from __future__ import annotations

import json
import logging
import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, TYPE_CHECKING

if TYPE_CHECKING:
    from agentos.memory.store import MemoryStore

logger = logging.getLogger(__name__)


class SpanStatus(str, Enum):
    ACTIVE = "active"
    COMPLETED = "completed"
    ERROR = "error"
    CANCELLED = "cancelled"


@dataclass
class TraceEvent:
    """A single event within a trace (lightweight, timestamped)."""

    event_id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    trace_id: str = ""
    span_id: str = ""
    timestamp: float = field(default_factory=time.time)
    agent: str = ""  # planner / executor / reviewer / coordinator
    event_type: str = ""  # "plan_start" / "plan_end" / "step_start" / "step_end" / "review" / ...
    message: str = ""
    data: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "event_id": self.event_id,
            "trace_id": self.trace_id,
            "span_id": self.span_id,
            "timestamp": self.timestamp,
            "agent": self.agent,
            "event_type": self.event_type,
            "message": self.message,
            "data": self.data,
        }


@dataclass
class TraceSpan:
    """A span covering a unit of work within a trace."""

    span_id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    trace_id: str = ""
    parent_id: str = ""  # parent span ID (empty = root)
    name: str = ""  # span name (e.g., "plan", "execute:app:launch")
    agent: str = ""
    start_time: float = 0.0
    end_time: float = 0.0
    status: SpanStatus = SpanStatus.ACTIVE
    attributes: dict[str, Any] = field(default_factory=dict)
    events: list[TraceEvent] = field(default_factory=list)
    error: str = ""

    @property
    def duration_ms(self) -> int:
        if self.end_time and self.start_time:
            return int((self.end_time - self.start_time) * 1000)
        return 0

    def add_event(self, event_type: str, message: str = "",
                  data: dict | None = None) -> TraceEvent:
        evt = TraceEvent(
            trace_id=self.trace_id,
            span_id=self.span_id,
            agent=self.agent,
            event_type=event_type,
            message=message,
            data=data or {},
        )
        self.events.append(evt)
        return evt

    def end(self, status: SpanStatus = SpanStatus.COMPLETED, error: str = "") -> None:
        self.end_time = time.time()
        self.status = status
        if error:
            self.error = error

    def to_dict(self) -> dict:
        return {
            "span_id": self.span_id,
            "trace_id": self.trace_id,
            "parent_id": self.parent_id,
            "name": self.name,
            "agent": self.agent,
            "start_time": self.start_time,
            "end_time": self.end_time,
            "duration_ms": self.duration_ms,
            "status": self.status.value,
            "attributes": self.attributes,
            "error": self.error,
            "events": [e.to_dict() for e in self.events],
        }


class ExecutionTracer:
    """Records execution traces for observability.

    Usage:
        tracer = ExecutionTracer(store)
        trace_id = tracer.start_trace("打开记事本输入你好")
        span = tracer.start_span("plan", agent="planner")
        tracer.add_event(span, "llm_call", "calling DeepSeek for planning")
        tracer.end_span(span)
        tracer.end_trace(trace_id)
    """

    def __init__(self, store: "MemoryStore | None" = None) -> None:
        self._store = store
        self._active_traces: dict[str, list[TraceSpan]] = {}
        self._root_spans: dict[str, TraceSpan] = {}
        self._span_stack: dict[str, list[TraceSpan]] = {}  # trace_id → stack
        self._ws_callback = None  # set by server bridge for real-time push

        # Stats
        self._total_traces = 0
        self._total_spans = 0
        self._total_events = 0

    def set_ws_callback(self, callback) -> None:
        """Set a callback to push trace events to WebSocket clients."""
        self._ws_callback = callback

    # ── Trace lifecycle ───────────────────────────────────────

    def start_trace(self, command: str) -> str:
        """Start a new trace for a user command."""
        trace_id = uuid.uuid4().hex[:12]
        root = TraceSpan(
            span_id=trace_id,
            trace_id=trace_id,
            name=command[:100],
            agent="coordinator",
            start_time=time.time(),
        )
        self._active_traces[trace_id] = [root]
        self._root_spans[trace_id] = root
        self._span_stack[trace_id] = [root]
        self._total_traces += 1

        self._persist_span(root)
        self._notify("trace_start", {"trace_id": trace_id, "command": command[:100]})
        return trace_id

    def end_trace(self, trace_id: str, status: SpanStatus = SpanStatus.COMPLETED,
                  error: str = "") -> None:
        """End a trace."""
        root = self._root_spans.get(trace_id)
        if root:
            root.end(status, error)
            self._persist_span(root)

        self._notify("trace_end", {
            "trace_id": trace_id,
            "status": status.value,
            "duration_ms": root.duration_ms if root else 0,
        })

        # Keep in memory for a while for queries, then clean up
        # (data is persisted in SQLite)

    # ── Span management ────────────────────────────────────────

    def start_span(self, name: str, trace_id: str = "",
                   agent: str = "", attributes: dict | None = None) -> TraceSpan:
        """Start a new span. If trace_id is empty, creates a new trace."""
        if not trace_id:
            trace_id = self.start_trace(name)

        stack = self._span_stack.get(trace_id, [])
        parent_id = stack[-1].span_id if stack else ""

        span = TraceSpan(
            trace_id=trace_id,
            parent_id=parent_id,
            name=name,
            agent=agent,
            start_time=time.time(),
            attributes=attributes or {},
        )

        self._active_traces.setdefault(trace_id, []).append(span)
        stack.append(span)
        self._span_stack[trace_id] = stack
        self._total_spans += 1

        self._persist_span(span)
        self._notify("span_start", span.to_dict())
        return span

    def end_span(self, span: TraceSpan, status: SpanStatus = SpanStatus.COMPLETED,
                 error: str = "") -> None:
        """End a span."""
        span.end(status, error)
        self._persist_span(span)

        # Pop from stack
        stack = self._span_stack.get(span.trace_id, [])
        if stack and stack[-1].span_id == span.span_id:
            stack.pop()

        self._notify("span_end", span.to_dict())

    def add_event(self, span: TraceSpan, event_type: str,
                  message: str = "", data: dict | None = None) -> TraceEvent:
        """Add an event to a span."""
        evt = span.add_event(event_type, message, data)
        self._total_events += 1
        self._persist_event(evt)
        self._notify("trace_event", evt.to_dict())
        return evt

    # ── Querying ──────────────────────────────────────────────

    def get_trace(self, trace_id: str) -> dict | None:
        """Get a complete trace with all spans and events."""
        spans = self._active_traces.get(trace_id, [])
        if not spans and self._store:
            # Try loading from SQLite
            spans = self._load_trace_from_store(trace_id)

        if not spans:
            return None

        return {
            "trace_id": trace_id,
            "command": spans[0].name if spans else "",
            "start_time": spans[0].start_time if spans else 0,
            "duration_ms": sum(s.duration_ms for s in spans),
            "spans": [s.to_dict() for s in spans],
            "span_count": len(spans),
        }

    def get_recent_traces(self, limit: int = 20) -> list[dict]:
        """Get recent traces (summary view)."""
        results = []
        for trace_id, spans in sorted(self._active_traces.items(),
                                       key=lambda x: x[1][0].start_time if x[1] else 0,
                                       reverse=True):
            root = spans[0] if spans else None
            if root:
                results.append({
                    "trace_id": trace_id,
                    "command": root.name,
                    "start_time": root.start_time,
                    "duration_ms": root.duration_ms or sum(s.duration_ms for s in spans),
                    "status": root.status.value,
                    "span_count": len(spans),
                })
            if len(results) >= limit:
                break

        # Also check SQLite for older traces
        if self._store and len(results) < limit:
            older = self._load_recent_from_store(limit - len(results))
            results.extend(older)

        return results

    def get_stats(self) -> dict:
        """Get tracer statistics."""
        return {
            "total_traces": self._total_traces,
            "total_spans": self._total_spans,
            "total_events": self._total_events,
            "active_traces": len(self._active_traces),
        }

    # ── SQLite persistence ─────────────────────────────────────

    def _persist_span(self, span: TraceSpan) -> None:
        """Persist a span to SQLite."""
        if not self._store:
            return
        try:
            conn = self._store._get_conn()
            conn.execute("""
                INSERT OR REPLACE INTO execution_traces
                (span_id, trace_id, parent_id, name, agent, start_time, end_time,
                 duration_ms, status, attributes, error)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                span.span_id, span.trace_id, span.parent_id,
                span.name, span.agent,
                span.start_time, span.end_time, span.duration_ms,
                span.status.value,
                json.dumps(span.attributes, default=str),
                span.error,
            ))
            conn.commit()
        except Exception as e:
            logger.debug("Failed to persist span: %s", e)

    def _persist_event(self, evt: TraceEvent) -> None:
        """Persist an event to SQLite."""
        if not self._store:
            return
        try:
            conn = self._store._get_conn()
            conn.execute("""
                INSERT OR REPLACE INTO trace_events
                (event_id, trace_id, span_id, timestamp, agent, event_type, message, data)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                evt.event_id, evt.trace_id, evt.span_id,
                evt.timestamp, evt.agent, evt.event_type,
                evt.message, json.dumps(evt.data, default=str),
            ))
            conn.commit()
        except Exception as e:
            logger.debug("Failed to persist event: %s", e)

    def _load_trace_from_store(self, trace_id: str) -> list[TraceSpan]:
        """Load a trace's spans from SQLite."""
        if not self._store:
            return []
        try:
            conn = self._store._get_conn()
            rows = conn.execute(
                "SELECT * FROM execution_traces WHERE trace_id = ? ORDER BY start_time",
                (trace_id,)
            ).fetchall()
            spans = []
            for r in rows:
                d = dict(r)
                span = TraceSpan(
                    span_id=d["span_id"],
                    trace_id=d["trace_id"],
                    parent_id=d.get("parent_id", ""),
                    name=d.get("name", ""),
                    agent=d.get("agent", ""),
                    start_time=d.get("start_time", 0),
                    end_time=d.get("end_time", 0),
                    status=SpanStatus(d.get("status", "completed")),
                    attributes=json.loads(d.get("attributes", "{}")) if d.get("attributes") else {},
                    error=d.get("error", ""),
                )
                spans.append(span)
            return spans
        except Exception:
            return []

    def _load_recent_from_store(self, limit: int) -> list[dict]:
        """Load recent trace summaries from SQLite."""
        if not self._store:
            return []
        try:
            conn = self._store._get_conn()
            rows = conn.execute(
                """SELECT trace_id, MIN(name) as command, MIN(start_time) as start_time,
                   SUM(duration_ms) as total_duration, MAX(status) as status,
                   COUNT(*) as span_count
                   FROM execution_traces WHERE parent_id = ''
                   GROUP BY trace_id ORDER BY start_time DESC LIMIT ?""",
                (limit,)
            ).fetchall()
            return [dict(r) for r in rows]
        except Exception:
            return []

    # ── WebSocket notification ─────────────────────────────────

    def _notify(self, event_type: str, data: dict) -> None:
        """Push a trace event to WebSocket clients via callback."""
        if self._ws_callback:
            try:
                self._ws_callback(event_type, data)
            except Exception:
                logger.debug("Trace notification callback failed", exc_info=True)
