"""Immutable Stage 3F financial warning and risk signal contracts."""

from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Literal

import yaml
from pydantic import Field

from .analysis import Basis
from .catalog import Contract

Severity = Literal["informational", "low", "moderate", "high", "critical"]
WarningCategory = Literal[
    "liquidity",
    "leverage",
    "profitability",
    "cash_conversion",
    "working_capital",
    "debt_servicing",
    "historical_deterioration",
    "data_quality",
]
SignalKind = Literal["financial_risk", "data_quality"]
SignalStatus = Literal["TRIGGERED", "CLEAR", "INSUFFICIENT_DATA", "REVIEW_REQUIRED"]
Persistence = Literal["single_period", "multi_period", "structural", "not_applicable"]
DataQuality = Literal["validated", "provisional", "unavailable"]

DEFAULT_THRESHOLDS_PATH = (
    Path(__file__).resolve().parents[3] / "config" / "warning_thresholds.yaml"
)


class ThresholdConfig(Contract):
    version: str
    disclaimer: str
    thresholds: dict[str, dict[str, Decimal | int]]


def load_thresholds(path: Path | None = None) -> ThresholdConfig:
    target = Path(path) if path else DEFAULT_THRESHOLDS_PATH
    raw = yaml.safe_load(target.read_text(encoding="utf8"))
    # Parse numeric strings as exact Decimal (preserving integer counts).
    parsed: dict[str, dict[str, Decimal | int]] = {}
    for section, values in raw["thresholds"].items():
        parsed[section] = {
            k: v if isinstance(v, int) and not isinstance(v, bool) else Decimal(str(v))
            for k, v in values.items()
        }
    return ThresholdConfig(
        version=str(raw["version"]),
        disclaimer=str(raw["disclaimer"]),
        thresholds=parsed,
    )


class WarningEvidence(Contract):
    metric_code: str
    source_stage: Literal["3A", "3B", "3C", "3D", "3E"]
    period_end: date | None = None
    value: Decimal | None = None
    status: str
    data_quality: str
    source_id: str | None = None
    observation_ids: tuple[str, ...] = ()


class WarningSignal(Contract):
    warning_id: str
    dedup_key: str
    rule_id: str
    category: WarningCategory
    signal_kind: SignalKind
    threshold_version: str
    basis: Basis
    period_end: date | None = None
    status: SignalStatus
    severity: Severity | None = None
    persistence: Persistence = "not_applicable"
    observed_value: Decimal | None = None
    threshold_value: Decimal | None = None
    trigger_formula: str
    explanation: str
    limitations: tuple[str, ...] = ()
    data_quality: DataQuality
    evidence: tuple[WarningEvidence, ...] = ()
    input_observation_ids: tuple[str, ...] = ()
    reasons: tuple[str, ...] = ()
    credit_disclaimer: str


class WarningReport(Contract):
    stage: str = "3F"
    threshold_version: str
    disclaimer: str
    warnings: tuple[WarningSignal, ...] = Field(default_factory=tuple)
    suppressed_duplicates: int = 0
