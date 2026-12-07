from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.models.imports import ImportTarget


class ImportPresetCreate(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    import_target: ImportTarget
    column_map: dict[str, str]


class ImportPresetRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    company_id: int
    name: str
    import_target: ImportTarget
    column_map: dict[str, str]
    created_at: datetime


class CellValidationIssue(BaseModel):
    row_number: int
    field: str
    message: str


class MissingMasterPreview(BaseModel):
    name: str
    suggested_group: str | None = None
    uqc_code: str | None = None
    reason: str


class BulkImportRowPreview(BaseModel):
    row_number: int
    status: Literal["VALID", "WARNING", "ERROR"]
    parsed_data: dict[str, Any]
    errors: list[CellValidationIssue]
    warnings: list[str]


class BulkImportDryRunResponse(BaseModel):
    import_target: ImportTarget
    headers: list[str]
    suggested_column_map: dict[str, str]
    total_rows: int
    valid_count: int
    warning_count: int
    error_count: int
    can_commit: bool
    missing_ledgers: list[MissingMasterPreview]
    missing_items: list[MissingMasterPreview]
    rows: list[BulkImportRowPreview]


class BulkImportCommitResponse(BaseModel):
    import_target: ImportTarget
    created_count: int
    auto_created_ledgers_count: int
    auto_created_items_count: int
    created_ids: list[int]
    audit_log_id: int
