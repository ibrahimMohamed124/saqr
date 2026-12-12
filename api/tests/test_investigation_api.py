import uuid

from app.models.agent_run import AgentRun, AgentToolCall
from app.models.enums import AgentRunStatus
from app.schemas.investigation import InvestigationRead
from app.api.v1.invoices import _public_investigation


def make_run(
    *,
    status: AgentRunStatus,
    verified: bool,
    recommendation_en: str | None,
    recommendation_ar: str | None,
) -> AgentRun:
    run = AgentRun(
        invoice_id=uuid.uuid4(),
        finding_id=uuid.uuid4(),
        attempt_id=uuid.uuid4(),
        status=status,
        recommendation_verified=verified,
        action="REQUEST_CORRECTED_INVOICE",
        recommendation_en=recommendation_en,
        recommendation_ar=recommendation_ar,
        guard_version="semantic-v1",
    )
    run.tool_calls = [
        AgentToolCall(
            id=uuid.uuid4(),
            agent_run_id=uuid.uuid4(),
            sequence=1,
            tool_name="vat_calculator",
            arguments_json={"secret": "must-not-leak"},
            result_json={"outcome": "found", "fact_ids": ["private-fact-1"]},
            status="found",
            duration_ms=12,
        )
    ]
    return run


def test_verified_investigation_projects_only_approved_text_and_tool_metadata():
    run = make_run(
        status=AgentRunStatus.SUCCEEDED,
        verified=True,
        recommendation_en="Ask the supplier for a corrected invoice.",
        recommendation_ar="اطلب من المورد فاتورة مصححة.",
    )

    result = _public_investigation(run)

    assert isinstance(result, InvestigationRead)
    assert result.status == "VERIFIED"
    assert result.recommendation_verified is True
    assert result.action == "REQUEST_CORRECTED_INVOICE"
    assert result.recommendation_en == "Ask the supplier for a corrected invoice."
    assert result.recommendation_ar == "اطلب من المورد فاتورة مصححة."
    assert result.guard_version == "semantic-v1"
    assert len(result.tool_calls) == 1
    assert result.tool_calls[0].tool == "vat_calculator"
    assert result.tool_calls[0].outcome == "found"
    assert result.tool_calls[0].duration_ms == 12
    serialized = result.model_dump_json()
    assert "private-fact-1" not in serialized
    assert "must-not-leak" not in serialized
    assert "secret" not in serialized
    assert "result_json" not in serialized
    assert "arguments_json" not in serialized


def test_unverified_fallback_never_exposes_candidate_text_or_action():
    run = make_run(
        status=AgentRunStatus.FALLBACK,
        verified=False,
        recommendation_en="Unverified model candidate with an unsupported claim.",
        recommendation_ar="نص غير متحقق منه.",
    )

    result = _public_investigation(run)

    assert result is not None
    assert result.status == "MANUAL_REVIEW"
    assert result.recommendation_verified is False
    assert result.action is None
    assert result.recommendation_en is None
    assert result.recommendation_ar is None
    assert result.guard_version is None
    assert "unsupported claim" not in result.model_dump_json()


def test_failed_investigation_has_no_recommendation():
    run = make_run(
        status=AgentRunStatus.FAILED,
        verified=False,
        recommendation_en=None,
        recommendation_ar=None,
    )

    result = _public_investigation(run)

    assert result is not None
    assert result.status == "FAILED"
    assert result.recommendation_verified is False
    assert result.action is None
    assert result.recommendation_en is None
    assert result.recommendation_ar is None
