"""Deterministic OpenAI-compatible-style Investigator transport for tests.

It never invents facts: it only selects a template whose required roles are present in the
trusted context it was sent, and cites those exact fact IDs. Whether the recommendation is
*verified* is decided afterwards by the semantic guard, not by this mock.
"""

from __future__ import annotations

import json

from app.integrations.llm_provider import LLMError, LLMReply, LLMRequest, TokenUsage


class RuleBasedMockTransport:
    def __init__(self) -> None:
        self.calls = 0

    async def complete(self, request: LLMRequest) -> LLMReply:
        self.calls += 1
        assert request.text_context is not None
        context = json.loads(request.text_context)
        facts = {fact["role"]: fact["id"] for fact in context["facts"]}
        for template in context["allowed_templates"]:
            roles = template["required_roles"]
            if all(role in facts for role in roles):
                decision = {
                    "kind": "recommendation",
                    "tool": None,
                    "action": template["action"],
                    "template_id": template["template_id"],
                    "evidence": [{"role": r, "fact_id": facts[r]} for r in roles],
                }
                return LLMReply(json.dumps(decision), TokenUsage(50, 10), "mock-model")
        return LLMReply("{}", TokenUsage(50, 2), "mock-model")  # nothing supportable


class TimeoutTransport:
    def __init__(self) -> None:
        self.calls = 0

    async def complete(self, request: LLMRequest) -> LLMReply:
        self.calls += 1
        raise LLMError("PROVIDER_TIMEOUT")
