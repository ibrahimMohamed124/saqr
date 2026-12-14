"""Serializable ordered investigator execution record; no raw evidence or model text."""

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Literal

from pydantic import Field, model_validator

from app.schemas.agent import AgentModel, FindingScope, ToolName, safe_id

EventKind = Literal[
    "started", "model_admitted", "model_result", "tool_admitted", "tool_result",
    "candidate", "verified", "fallback",
]
Outcome = Literal[
    "ok", "invalid", "failed", "timeout", "found", "not_found", "unavailable",
    "rejected", "interrupted", "budget_exhausted", "invalid_decision",
    "manual_review", "pending_guard",
]
RunStatus = Literal["running", "candidate_pending_guard", "verified", "fallback"]


class ModelObservation(AgentModel):
    provider: str
    model: str
    actual_model: str | None
    prompt_version: str
    schema_version: str
    input_tokens: int | None
    output_tokens: int | None

    @model_validator(mode="after")
    def validate_metadata(self) -> "ModelObservation":
        labels = (self.provider, self.model, self.prompt_version, self.schema_version)
        if (
            not all(safe_id(label) for label in labels)
            or (self.actual_model is not None and not safe_id(self.actual_model))
            or any(count is not None and count < 0 for count in (
                self.input_tokens, self.output_tokens,
            ))
        ):
            raise ValueError("Invalid sanitized model metadata")
        return self


class RunEvent(AgentModel):
    sequence: int
    kind: EventKind
    at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    call_id: str | None = None
    tool: ToolName | None = None
    outcome: Outcome | None = None
    duration_ms: int | None = None
    model: ModelObservation | None = None
    fact_ids: tuple[str, ...] = ()
    template_id: str | None = None
    guard_version: str | None = None

    @model_validator(mode="after")
    def validate_event(self) -> "RunEvent":
        if (
            self.sequence < 1 or self.at.utcoffset() != timedelta(0)
            or (self.call_id is not None and not safe_id(self.call_id))
            or (self.duration_ms is not None and self.duration_ms < 0)
            or len(self.fact_ids) > 128 or not all(safe_id(key) for key in self.fact_ids)
            or len(set(self.fact_ids)) != len(self.fact_ids)
        ):
            raise ValueError("Invalid event fields")
        if (self.kind.startswith("tool_")) != (self.tool is not None):
            raise ValueError("Invalid event tool")
        if (self.kind.startswith(("model_", "tool_"))) != (self.call_id is not None):
            raise ValueError("Invalid event call ID")
        if self.kind.endswith("_admitted") or self.kind == "started":
            if self.outcome is not None or self.duration_ms is not None:
                raise ValueError("Admission must precede result")
        elif self.kind == "model_result":
            if self.outcome not in ("ok", "invalid", "failed", "timeout", "interrupted"):
                raise ValueError("Invalid model outcome")
        elif self.kind == "tool_result":
            if self.outcome not in (
                "found", "not_found", "unavailable", "rejected", "failed", "timeout", "interrupted",
            ):
                raise ValueError("Invalid tool outcome")
        elif self.kind == "candidate" and self.outcome != "pending_guard":
            raise ValueError("Candidate requires semantic guard")
        elif self.kind == "verified" and self.outcome != "ok":
            raise ValueError("Verified result requires successful guard")
        elif self.kind == "fallback" and self.outcome not in (
            "budget_exhausted", "invalid_decision", "failed", "timeout", "manual_review",
            "interrupted",
        ):
            raise ValueError("Invalid fallback outcome")
        if self.model is not None and self.kind != "model_result":
            raise ValueError("Unexpected model metadata")
        if self.fact_ids and (
            self.kind not in ("tool_result", "candidate", "verified")
            or (self.kind == "tool_result" and self.outcome != "found")
        ):
            raise ValueError("Unexpected fact references")
        if self.kind in ("candidate", "verified") and not self.fact_ids:
            raise ValueError("Candidate requires referenced evidence")
        if self.kind == "tool_result" and self.outcome == "found" and not self.fact_ids:
            raise ValueError("Found tool result requires referenced evidence")
        if self.kind == "verified":
            if (
                self.template_id is None or not safe_id(self.template_id)
                or self.guard_version is None or not safe_id(self.guard_version)
            ):
                raise ValueError("Missing verified template identity")
        elif self.template_id is not None or self.guard_version is not None:
            raise ValueError("Unexpected verified template identity")
        return self


class RunSnapshot(AgentModel):
    run_id: str
    scope: FindingScope
    events: tuple[RunEvent, ...]

    @property
    def tool_calls(self) -> int:
        return sum(event.kind == "tool_admitted" for event in self.events)

    @property
    def model_calls(self) -> int:
        return sum(event.kind == "model_admitted" for event in self.events)

    @property
    def status(self) -> RunStatus:
        last = self.events[-1].kind
        if last == "candidate":
            return "candidate_pending_guard"
        if last == "verified":
            return "verified"
        if last == "fallback":
            return "fallback"
        return "running"

    @property
    def pending(self) -> RunEvent | None:
        last = self.events[-1]
        return last if last.kind in ("model_admitted", "tool_admitted") else None

    @model_validator(mode="after")
    def validate_stream(self) -> "RunSnapshot":
        if (
            not safe_id(self.run_id) or len(self.run_id) > 120 or not 1 <= len(self.events) <= 25
            or self.events[0].kind != "started"
        ):
            raise ValueError("Invalid investigator run start")
        models = tools = 0
        previous: RunEvent | None = None
        for sequence, event in enumerate(self.events, 1):
            if event.sequence != sequence:
                raise ValueError("Duplicate or unordered run event")
            if previous is None:
                previous = event
                continue
            if previous.kind in ("verified", "fallback") or event.kind == "started":
                raise ValueError("Invalid terminal transition")
            if previous.kind == "candidate" and event.kind not in ("verified", "fallback"):
                raise ValueError("Invalid terminal transition")
            if event.kind == "model_admitted":
                models += 1
                if (
                    (
                        previous.kind not in ("started", "tool_result")
                        and not (
                            previous.kind == "model_result"
                            and previous.outcome in ("failed", "timeout")
                        )
                    ) or models > 6
                    or previous.outcome == "interrupted"
                    or event.call_id != f"{self.run_id}:model:{models}"
                ):
                    raise ValueError("Invalid model admission")
            elif event.kind == "tool_admitted":
                tools += 1
                if (
                    previous.kind != "model_result" or previous.outcome != "ok" or tools > 5
                    or event.call_id != f"{self.run_id}:tool:{tools}"
                ):
                    raise ValueError("Invalid tool admission")
            elif event.kind in ("model_result", "tool_result"):
                expected = "model_admitted" if event.kind == "model_result" else "tool_admitted"
                if (
                    previous.kind != expected or previous.call_id != event.call_id
                    or previous.tool != event.tool
                ):
                    raise ValueError("Uncorrelated call result")
            elif event.kind == "candidate":
                if previous.kind != "model_result" or previous.outcome != "ok":
                    raise ValueError("No successful decision for candidate")
            elif event.kind == "verified":
                if previous.kind != "candidate" or set(previous.fact_ids) != set(event.fact_ids):
                    raise ValueError("Guard result does not match candidate evidence")
            elif event.kind == "fallback":
                if previous.kind == "candidate" and event.outcome not in (
                    "manual_review", "interrupted",
                ):
                    raise ValueError("Invalid guard fallback")
                if previous.kind not in ("started", "model_result", "tool_result", "candidate"):
                    raise ValueError("Close admitted call before fallback")
            previous = event
        return self


Checkpoint = Callable[[RunSnapshot], Awaitable[None]]


async def append_event(
    snapshot: RunSnapshot, event: RunEvent, checkpoint: Checkpoint | None,
) -> RunSnapshot:
    updated = RunSnapshot(
        run_id=snapshot.run_id, scope=snapshot.scope, events=(*snapshot.events, event),
    )
    if checkpoint is not None:
        await checkpoint(updated)
    return updated
