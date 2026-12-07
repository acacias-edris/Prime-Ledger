from __future__ import annotations

import json
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import get_current_user
from app.core.database import get_db
from app.core.security import enforce_demo_upload_limit, max_upload_bytes_for_user
from app.core.tenancy import get_active_company_id
from app.models.auth import User
from app.models.imports import ImportTarget
from app.modules.imports import parser, service
from app.modules.imports.schemas import (
    BulkImportCommitResponse,
    BulkImportDryRunResponse,
    ImportPresetCreate,
    ImportPresetRead,
)
from app.modules.ledger.exceptions import AccountingError

router = APIRouter(prefix="/api/v1/imports", tags=["bulk-imports"])


def _parse_column_map(column_map_json: str | None) -> dict[str, str]:
    if not column_map_json or not column_map_json.strip():
        return {}
    try:
        parsed = json.loads(column_map_json)
    except Exception as exc:
        raise AccountingError(
            f"Invalid column_map_json: {exc}",
            status_code=422,
            error_code="INVALID_COLUMN_MAP",
        ) from exc
    if not isinstance(parsed, dict):
        raise AccountingError(
            "column_map_json must decode to a JSON object.",
            status_code=422,
            error_code="INVALID_COLUMN_MAP",
        )
    return {str(k): str(v) for k, v in parsed.items() if v is not None and str(v).strip()}


@router.get("/presets", response_model=list[ImportPresetRead])
async def list_import_presets_endpoint(
    db: Annotated[AsyncSession, Depends(get_db)],
    company_id: Annotated[int, Depends(get_active_company_id)],
    import_target: Annotated[ImportTarget | None, Query()] = None,
) -> list[ImportPresetRead]:
    return await service.list_presets(db, company_id, import_target=import_target)


@router.post(
    "/presets",
    response_model=ImportPresetRead,
    status_code=status.HTTP_201_CREATED,
)
async def create_import_preset_endpoint(
    payload: ImportPresetCreate,
    db: Annotated[AsyncSession, Depends(get_db)],
    company_id: Annotated[int, Depends(get_active_company_id)],
) -> ImportPresetRead:
    return await service.create_preset(db, company_id, payload)


@router.delete("/presets/{preset_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_import_preset_endpoint(
    preset_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    company_id: Annotated[int, Depends(get_active_company_id)],
) -> None:
    await service.delete_preset(db, company_id, preset_id)


@router.post("/dry-run", response_model=BulkImportDryRunResponse)
async def dry_run_bulk_import_endpoint(
    db: Annotated[AsyncSession, Depends(get_db)],
    company_id: Annotated[int, Depends(get_active_company_id)],
    current_user: Annotated[User, Depends(get_current_user)],
    file: Annotated[UploadFile, File()],
    import_target: Annotated[ImportTarget, Form()],
    column_map_json: Annotated[str, Form()] = "{}",
    auto_create_masters: Annotated[bool, Form()] = False,
) -> BulkImportDryRunResponse:
    limit = max_upload_bytes_for_user(current_user, parser.MAX_IMPORT_BYTES)
    raw = await parser.read_upload_bounded(file, max_bytes=limit)
    enforce_demo_upload_limit(current_user, len(raw))
    col_map = _parse_column_map(column_map_json)
    return await service.dry_run_import(
        db,
        company_id,
        filename=file.filename,
        raw_bytes=raw,
        import_target=import_target,
        column_map=col_map,
        auto_create_masters=auto_create_masters,
    )


@router.post("/commit", response_model=BulkImportCommitResponse)
async def commit_bulk_import_endpoint(
    db: Annotated[AsyncSession, Depends(get_db)],
    company_id: Annotated[int, Depends(get_active_company_id)],
    current_user: Annotated[User, Depends(get_current_user)],
    file: Annotated[UploadFile, File()],
    import_target: Annotated[ImportTarget, Form()],
    column_map_json: Annotated[str, Form()] = "{}",
    auto_create_masters: Annotated[bool, Form()] = False,
) -> BulkImportCommitResponse:
    limit = max_upload_bytes_for_user(current_user, parser.MAX_IMPORT_BYTES)
    raw = await parser.read_upload_bounded(file, max_bytes=limit)
    enforce_demo_upload_limit(current_user, len(raw))
    col_map = _parse_column_map(column_map_json)
    return await service.commit_import(
        db,
        company_id,
        filename=file.filename,
        raw_bytes=raw,
        import_target=import_target,
        column_map=col_map,
        auto_create_masters=auto_create_masters,
    )
