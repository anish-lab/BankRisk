from enum import StrEnum
from pathlib import Path
from types import MappingProxyType
from typing import Annotated

import yaml
from pydantic import BaseModel, ConfigDict, StringConstraints, TypeAdapter

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class StatementType(StrEnum):
    BALANCE = "balance_sheet"
    INCOME = "income_statement"
    CASH = "cash_flow"


class Measure(StrEnum):
    MONEY = "money"
    PER_SHARE = "per_share"
    COUNT = "count"
    PERCENT = "percent"


class Definition(Contract):
    code: Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]*$")]
    statement: StatementType
    measure: Measure
    definition: Text


CATALOG_PATH = Path(__file__).resolve().parents[3] / "config" / "financial_fields.yaml"


def load_catalog(path: Path = CATALOG_PATH) -> MappingProxyType[str, Definition]:
    rows = TypeAdapter(list[Definition]).validate_python(
        yaml.safe_load(path.read_text(encoding="utf-8"))
    )
    index = {row.code: row for row in rows}
    if not rows or len(index) != len(rows):
        raise ValueError("Expected a non-empty catalogue with unique metric codes")
    return MappingProxyType(index)


CATALOG = load_catalog()
