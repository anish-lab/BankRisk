"""Typed options for the existing job payload contract."""

from typing import Literal

from pydantic import Field, model_validator

from .analysis_api import AnalysisRequest
from .api import APIRequest


class WorkbookContext(APIRequest):
    sheet: str = Field(min_length=1, max_length=255)
    scope: Literal["consolidated", "standalone"]
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    evidence: str = Field(min_length=1, max_length=2048)


class JobOptions(AnalysisRequest):
    ocr: bool = False
    workbook_context: WorkbookContext | None = None

    @model_validator(mode="after")
    def job_key(self):
        if self.idempotency_key is not None:
            raise ValueError("Specify the idempotency key on the job itself")
        return self
