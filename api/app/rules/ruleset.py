"""Load the provisional engineering ruleset (config.yaml) into typed, frozen objects.

The YAML is an engineering fixture, NOT an approved FTA/legal ruleset (contract 26, D4).
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

import yaml

DEFAULT_RULESET_PATH = Path(__file__).with_name("config.yaml")
DEFAULT_SOURCE_REF = "PENDING_FTA_LEGAL_REVIEW"


@dataclass(frozen=True)
class RequiredDetailsConfig:
    enabled: bool
    required_fields: tuple[str, ...]
    source_ref: str


@dataclass(frozen=True)
class VatArithmeticConfig:
    enabled: bool
    tolerance_fils: int
    source_ref: str


@dataclass(frozen=True)
class CheckRecordConfig:
    enabled: bool
    threshold_fils: int
    accepted_document_kinds: frozenset[str]
    source_ref: str


@dataclass(frozen=True)
class DuplicateConfig:
    enabled: bool
    match_threshold: Decimal
    minimum_comparable_signals: int
    weights: dict[str, Decimal]
    source_ref: str


@dataclass(frozen=True)
class Ruleset:
    version: str
    status: str
    currency: str
    required_details: RequiredDetailsConfig
    vat_arithmetic: VatArithmeticConfig
    check_record: CheckRecordConfig
    possible_duplicate: DuplicateConfig
    severity_map: dict[str, str]


def _dec(value: Any) -> Decimal:
    return Decimal(str(value))


def parse_ruleset(data: dict[str, Any]) -> Ruleset:
    money = data["money"]
    if money.get("rounding") != "ROUND_HALF_UP":
        raise ValueError("Only ROUND_HALF_UP is supported by the arithmetic service")
    checks = data["checks"]
    default_ref = data.get("source_ref", DEFAULT_SOURCE_REF)
    r1, r2, r3, r4 = (
        checks["required_details"],
        checks["vat_arithmetic"],
        checks["check_record"],
        checks["possible_duplicate"],
    )
    if r3.get("comparison") != "greater_than_or_equal":
        raise ValueError("R3 only supports the inclusive greater_than_or_equal comparison")
    severity_map = dict(data["severity_map"])
    if not set(severity_map.values()) <= {"HIGH", "MEDIUM"}:
        raise ValueError("severity_map values must be HIGH or MEDIUM")
    return Ruleset(
        version=data["ruleset_version"],
        status=data["status"],
        currency=data["currency"],
        required_details=RequiredDetailsConfig(
            enabled=bool(r1["enabled"]),
            required_fields=tuple(r1["required_fields"]),
            source_ref=r1.get("source_ref", default_ref),
        ),
        vat_arithmetic=VatArithmeticConfig(
            enabled=bool(r2["enabled"]),
            tolerance_fils=int(r2.get("tolerance_fils", money["arithmetic_tolerance_fils"])),
            source_ref=r2.get("source_ref", default_ref),
        ),
        check_record=CheckRecordConfig(
            enabled=bool(r3["enabled"]),
            threshold_fils=int(r3["threshold_fils"]),
            accepted_document_kinds=frozenset(r3["accepted_document_kinds"]),
            source_ref=r3.get("source_ref", default_ref),
        ),
        possible_duplicate=DuplicateConfig(
            enabled=bool(r4["enabled"]),
            match_threshold=_dec(r4["match_threshold"]),
            minimum_comparable_signals=int(r4["minimum_comparable_signals"]),
            weights={k: _dec(v) for k, v in r4["weights"].items()},
            source_ref=r4.get("source_ref", default_ref),
        ),
        severity_map=severity_map,
    )


def load_ruleset(path: Path | str = DEFAULT_RULESET_PATH) -> Ruleset:
    with open(path, encoding="utf-8") as handle:
        return parse_ruleset(yaml.safe_load(handle))
