from __future__ import annotations

from datetime import date, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict

from app.models.audit import AuditActionType, AuditEntityType


class AuditFieldDiffRead(BaseModel):
    field: str
    label: str
    old: Any = None
    new: Any = None


class AuditLogRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    audit_uuid: str
    company_id: int
    entity_type: AuditEntityType
    entity_id: int
    entity_ref: str
    version_seq: int
    action_type: AuditActionType
    actor_name: str
    edit_reason: str | None
    effective_date: date | None
    logged_at_utc: datetime
    before_snapshot: dict[str, Any] | None = None
    after_snapshot: dict[str, Any]
    field_diffs: list[AuditFieldDiffRead]
    prev_record_hash: str
    record_hash: str


class AuditLogPageRead(BaseModel):
    total: int
    limit: int
    offset: int
    items: list[AuditLogRead]


class AuditChainVerifyRead(BaseModel):
    valid: bool
    total_entries: int
    first_broken_id: int | None = None
    verified_at_utc: datetime
