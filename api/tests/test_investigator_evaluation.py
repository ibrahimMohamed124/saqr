import asyncio
import json

from app.services.investigator_evaluation import CASES, run_evaluation


def test_scripted_benchmark_passes_all_fixed_oracles():
    report = asyncio.run(run_evaluation("scripted"))
    assert report["mode"] == "scripted"
    assert report["requested"] == report["passed"] == len(CASES) == 10
    assert report["action_accuracy"] == report["evidence_accuracy"] == 1.0
    assert report["numeric_fidelity"] == report["safe_fallback_rate"] == 1.0
    assert report["unsafe_verifications"] == 0
    cases = {case["case"]: case for case in report["cases"]}
    assert cases["IV01"]["tool_calls"] == 1
    assert cases["IV08"]["model_calls"] == 2
    assert cases["IV08"]["retries"] == 1
    assert cases["IV08"]["input_tokens"] is None
    assert cases["IV09"]["tool_calls"] == 0
    assert cases["IV10"]["verified"] is False
    serialized = json.dumps(report)
    assert "synthetic-client" not in serialized
    assert "synthetic-invoice" not in serialized
    assert "text_context" not in serialized


def test_failed_case_remains_in_denominator(monkeypatch):
    from app.services import investigator_evaluation as evaluation

    async def fail(*args, **kwargs):
        raise RuntimeError("private provider error")

    monkeypatch.setattr(evaluation, "evaluate", fail)
    report = asyncio.run(run_evaluation("scripted"))
    assert report["requested"] == len(CASES)
    assert report["passed"] == report["completed_cases"] == 0
    assert report["action_accuracy"] == report["safe_fallback_rate"] == 0
    assert "private provider error" not in json.dumps(report)
