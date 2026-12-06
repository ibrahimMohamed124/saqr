"""Load the provisional engineering ruleset (config.yaml) into typed, frozen objects.

The YAML is an engineering fixture, NOT an approved FTA/legal ruleset (contract 26, D4).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from types import MappingProxyType
from typing import Any, Literal, cast

import yaml

from app.rules.types import Severity

DEFAULT_RULESET_PATH = Path(__file__).with_name("config.yaml")
DEFAULT_SOURCE_REF = "PENDING_FTA_LEGAL_REVIEW"
_DUPLICATE_SIGNALS = frozenset({"invoice_number", "invoice_date", "grand_total_fils"})
_REQUIRED_SEVERITY_KEYS = frozenset(
    {
        "missing_required_tax_identifier",
        "missing_required_detail",
        "vat_total_mismatch",
        "missing_large_purchase_record",
        "possible_duplicate",
    }
)


@dataclass(frozen=True, slots=True)
class RequiredDetailsConfig:
    enabled: bool
    required_fields: tuple[str, ...]
    source_ref: str


@dataclass(frozen=True, slots=True)
class VatArithmeticConfig:
    enabled: bool
    tolerance_fils: int
    rounding: Literal["ROUND_HALF_UP"]
    source_ref: str


@dataclass(frozen=True, slots=True)
class CheckRecordConfig:
    enabled: bool
    input_fact: Literal["check_record_attached"]
    threshold_fils: int
    comparison: Literal["greater_than_or_equal"]
    accepted_document_kinds: frozenset[str]
    source_ref: str


@dataclass(frozen=True, slots=True)
class DuplicateConfig:
    enabled: bool
    scope: Literal["same_client_all_batches"]
    match_threshold: Decimal
    minimum_comparable_signals: int
    weights: Mapping[str, Decimal]
    source_ref: str


@dataclass(frozen=True, slots=True)
class Ruleset:
    version: str
    status: Literal["provisional"]
    currency: Literal["AED"]
    required_details: RequiredDetailsConfig
    vat_arithmetic: VatArithmeticConfig
    check_record: CheckRecordConfig
    possible_duplicate: DuplicateConfig
    severity_map: Mapping[str, Severity]


def _mapping(value: Any, path: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError(f"Invalid ruleset: {path} must be a mapping")
    return value


def _string(value: Any, path: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Invalid ruleset: {path} must be a non-empty string")
    return value


def _boolean(value: Any, path: str) -> bool:
    if type(value) is not bool:
        raise ValueError(f"Invalid ruleset: {path} must be a boolean")
    return value


def _integer(value: Any, path: str, *, minimum: int = 0) -> int:
    if type(value) is not int or value < minimum:
        raise ValueError(f"Invalid ruleset: {path} must be an integer >= {minimum}")
    return value


def _string_list(value: Any, path: str, *, allow_empty: bool = False) -> tuple[str, ...]:
    if not isinstance(value, list) or (not value and not allow_empty):
        raise ValueError(f"Invalid ruleset: {path} must be a non-empty list of strings")
    values = tuple(_string(item, f"{path}[{index}]") for index, item in enumerate(value))
    if len(set(values)) != len(values):
        raise ValueError(f"Invalid ruleset: {path} must not contain duplicates")
    return values


def _decimal(value: Any, path: str) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (str, int, float, Decimal)):
        raise ValueError(f"Invalid ruleset: {path} must be a finite decimal")
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise ValueError(f"Invalid ruleset: {path} must be a finite decimal") from None
    if not result.is_finite():
        raise ValueError(f"Invalid ruleset: {path} must be a finite decimal")
    return result


def _source_ref(config: dict[str, Any], key: str, default: str) -> str:
    return _string(config.get(key, default), f"{key}")


def parse_ruleset(data: dict[str, Any]) -> Ruleset:
    """Validate all executable policy values and freeze nested collections."""
    root = _mapping(data, "root")
    version = _string(root.get("ruleset_version"), "ruleset_version")
    if root.get("status") != "provisional":
        raise ValueError("Invalid ruleset: status must be explicitly 'provisional'")
    if root.get("currency") != "AED":
        raise ValueError("Invalid ruleset: only AED is supported")

    money = _mapping(root.get("money"), "money")
    if money.get("minor_unit") != "fils":
        raise ValueError("Invalid ruleset: money.minor_unit must be 'fils'")
    rounding = money.get("rounding")
    if rounding != "ROUND_HALF_UP":
        raise ValueError("Invalid ruleset: only ROUND_HALF_UP is supported")
    top_tolerance = _integer(
        money.get("arithmetic_tolerance_fils"), "money.arithmetic_tolerance_fils"
    )

    checks = _mapping(root.get("checks"), "checks")
    r1 = _mapping(checks.get("required_details"), "checks.required_details")
    r2 = _mapping(checks.get("vat_arithmetic"), "checks.vat_arithmetic")
    r3 = _mapping(checks.get("check_record"), "checks.check_record")
    r4 = _mapping(checks.get("possible_duplicate"), "checks.possible_duplicate")
    root_source_ref = _string(root.get("source_ref", DEFAULT_SOURCE_REF), "source_ref")

    r2_rounding = r2.get("rounding")
    if r2_rounding != rounding:
        raise ValueError(
            "Invalid ruleset: checks.vat_arithmetic.rounding must match money.rounding"
        )
    r2_tolerance = _integer(r2.get("tolerance_fils"), "checks.vat_arithmetic.tolerance_fils")
    if r2_tolerance != top_tolerance:
        raise ValueError(
            "Invalid ruleset: VAT arithmetic tolerance entries must use the same configured value"
        )

    required_fields = _string_list(
        r1.get("required_fields"), "checks.required_details.required_fields"
    )

    input_fact = r3.get("input_fact")
    if input_fact != "check_record_attached":
        raise ValueError("Invalid ruleset: R3 input_fact must be check_record_attached")
    comparison = r3.get("comparison")
    if comparison != "greater_than_or_equal":
        raise ValueError("Invalid ruleset: R3 only supports inclusive greater_than_or_equal")
    threshold = _integer(r3.get("threshold_fils"), "checks.check_record.threshold_fils")
    thresholds = root.get("thresholds")
    if thresholds is not None:
        threshold_map = _mapping(thresholds, "thresholds")
        if "large_purchase_fils" in threshold_map:
            duplicate_threshold = _integer(
                threshold_map["large_purchase_fils"], "thresholds.large_purchase_fils"
            )
            if duplicate_threshold != threshold:
                raise ValueError("Invalid ruleset: duplicate R3 threshold values must match")
    accepted_kinds = frozenset(
        _string_list(
            r3.get("accepted_document_kinds"), "checks.check_record.accepted_document_kinds"
        )
    )

    scope = r4.get("scope")
    if scope != "same_client_all_batches":
        raise ValueError("Invalid ruleset: R4 scope must be same_client_all_batches")
    match_threshold = _decimal(
        r4.get("match_threshold"), "checks.possible_duplicate.match_threshold"
    )
    if not Decimal(0) <= match_threshold <= Decimal(1):
        raise ValueError("Invalid ruleset: R4 match_threshold must be between 0 and 1")
    minimum_signals = _integer(
        r4.get("minimum_comparable_signals"),
        "checks.possible_duplicate.minimum_comparable_signals",
        minimum=2,
    )
    if minimum_signals > len(_DUPLICATE_SIGNALS):
        raise ValueError("Invalid ruleset: R4 minimum signals exceeds the supported signal count")
    weight_data = _mapping(r4.get("weights"), "checks.possible_duplicate.weights")
    if set(weight_data) != _DUPLICATE_SIGNALS:
        raise ValueError("Invalid ruleset: R4 weights must define exactly the supported signals")
    weights = {
        key: _decimal(value, f"checks.possible_duplicate.weights.{key}")
        for key, value in weight_data.items()
    }
    if any(weight < 0 for weight in weights.values()) or sum(weights.values(), Decimal(0)) <= 0:
        raise ValueError("Invalid ruleset: R4 weights must be non-negative with a positive total")

    severity_data = _mapping(root.get("severity_map"), "severity_map")
    severity_map: dict[str, Severity] = {}
    for key, value in severity_data.items():
        if (
            not isinstance(key, str)
            or not isinstance(value, str)
            or value not in {"HIGH", "MEDIUM"}
        ):
            raise ValueError("Invalid ruleset: severity_map values must be HIGH or MEDIUM")
        severity_map[key] = cast(Severity, value)
    missing_severities = _REQUIRED_SEVERITY_KEYS - severity_map.keys()
    if missing_severities:
        raise ValueError(
            "Invalid ruleset: severity_map is missing " + ", ".join(sorted(missing_severities))
        )

    return Ruleset(
        version=version,
        status="provisional",
        currency="AED",
        required_details=RequiredDetailsConfig(
            enabled=_boolean(r1.get("enabled"), "checks.required_details.enabled"),
            required_fields=required_fields,
            source_ref=_source_ref(r1, "source_ref", root_source_ref),
        ),
        vat_arithmetic=VatArithmeticConfig(
            enabled=_boolean(r2.get("enabled"), "checks.vat_arithmetic.enabled"),
            tolerance_fils=r2_tolerance,
            rounding=cast(Literal["ROUND_HALF_UP"], rounding),
            source_ref=_source_ref(r2, "source_ref", root_source_ref),
        ),
        check_record=CheckRecordConfig(
            enabled=_boolean(r3.get("enabled"), "checks.check_record.enabled"),
            input_fact="check_record_attached",
            threshold_fils=threshold,
            comparison="greater_than_or_equal",
            accepted_document_kinds=accepted_kinds,
            source_ref=_source_ref(r3, "source_ref", root_source_ref),
        ),
        possible_duplicate=DuplicateConfig(
            enabled=_boolean(r4.get("enabled"), "checks.possible_duplicate.enabled"),
            scope="same_client_all_batches",
            match_threshold=match_threshold,
            minimum_comparable_signals=minimum_signals,
            weights=MappingProxyType(weights),
            source_ref=_source_ref(r4, "source_ref", root_source_ref),
        ),
        severity_map=MappingProxyType(severity_map),
    )


def load_ruleset(path: Path | str = DEFAULT_RULESET_PATH) -> Ruleset:
    with open(path, encoding="utf-8") as handle:
        data = yaml.safe_load(handle)
    if not isinstance(data, dict):
        raise ValueError("Invalid ruleset: YAML root must be a mapping")
    return parse_ruleset(data)
