from __future__ import annotations

from datetime import date
import io
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, Query, Request, UploadFile, status
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import get_current_user
from app.core.database import get_db
from app.core.security import enforce_demo_upload_limit, max_upload_bytes_for_user
from app.core.tenancy import get_active_company_id
from app.models.auth import User
from app.models.banking import CsvPreset, StatementLineStatus
from app.modules.banking import service
from app.modules.banking.exceptions import CsvParseError, PayloadTooLargeError
from app.modules.banking.parser import MAX_CSV_BYTES
from app.modules.banking.schemas import (
    AllocateMatchesRequest,
    AutoReconcileRequest,
    AutoReconcileResponse,
    BankAccountCreate,
    BankAccountRead,
    BankStatementLineRead,
    BrsReportRead,
    IgnoreStatementLineRequest,
    ImportStatementResponse,
    LineSuggestionsRead,
    QuickAddVoucherRequest,
    QuickAddVoucherResponse,
    StatementLinesPageRead,
)

router = APIRouter(prefix="/api/v1/banking", tags=["banking"])


@router.get("/accounts", response_model=list[BankAccountRead])
async def read_bank_accounts(
    db: Annotated[AsyncSession, Depends(get_db)],
    company_id: Annotated[int, Depends(get_active_company_id)],
) -> list[BankAccountRead]:
    return await service.list_bank_accounts(db, company_id=company_id)


@router.post(
    "/accounts", response_model=BankAccountRead, status_code=status.HTTP_201_CREATED
)
async def create_bank_account_endpoint(
    payload: BankAccountCreate,
    db: Annotated[AsyncSession, Depends(get_db)],
    company_id: Annotated[int, Depends(get_active_company_id)],
) -> BankAccountRead:
    return await service.create_bank_account(db, payload, company_id=company_id)


@router.post(
    "/accounts/{account_id}/import-csv",
    response_model=ImportStatementResponse,
    status_code=status.HTTP_201_CREATED,
)
async def import_csv_endpoint(
    account_id: int,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    file: Annotated[UploadFile, File(...)],
    company_id: Annotated[int, Depends(get_active_company_id)],
    current_user: Annotated[User, Depends(get_current_user)],
    preset: Annotated[CsvPreset | None, Form()] = None,
    auto_reconcile: Annotated[bool | None, Form()] = None,
    date_window_days: Annotated[int | None, Form(ge=0, le=30)] = None,
) -> ImportStatementResponse:
    # Support both multipart Form fields and Query parameters cleanly
    qp = request.query_params
    eff_preset = preset
    if eff_preset is None:
        raw_preset = qp.get("preset")
        if raw_preset:
            try:
                eff_preset = CsvPreset(raw_preset.strip().upper())
            except ValueError as exc:
                raise CsvParseError(f"Unsupported CSV preset: {raw_preset!r}") from exc
        else:
            eff_preset = CsvPreset.AUTO

    eff_auto = auto_reconcile
    if eff_auto is None:
        raw_auto = qp.get("auto_reconcile")
        eff_auto = (
            raw_auto.strip().lower() in ("1", "true", "yes", "on")
            if raw_auto is not None
            else False
        )

    eff_window = date_window_days
    if eff_window is None:
        raw_win = qp.get("date_window_days")
        if raw_win is not None:
            try:
                eff_window = int(raw_win)
            except ValueError as exc:
                raise CsvParseError(
                    f"Invalid date_window_days: {raw_win!r}"
                ) from exc
            if eff_window < 0 or eff_window > 30:
                raise CsvParseError("date_window_days must be between 0 and 30.")
        else:
            eff_window = 3

    # Enforce strict 5 MB (or 2 MB demo) streaming ceiling without buffering unbounded payloads into RAM
    eff_limit = max_upload_bytes_for_user(current_user, MAX_CSV_BYTES)
    buf = bytearray()
    total_bytes = 0
    while True:
        chunk = await file.read(65536)
        if not chunk:
            break
        total_bytes += len(chunk)
        enforce_demo_upload_limit(current_user, total_bytes)
        if total_bytes > eff_limit:
            raise PayloadTooLargeError(
                f"CSV upload exceeds the {MAX_CSV_BYTES // (1024 * 1024)} MB maximum file size."
            )
        buf.extend(chunk)

    return await service.import_bank_statement(
        db,
        account_id,
        bytes(buf),
        preset=eff_preset,
        auto_reconcile=eff_auto,
        date_window_days=eff_window,
        company_id=company_id,
    )


@router.get(
    "/accounts/{account_id}/statement-lines", response_model=StatementLinesPageRead
)
async def read_statement_lines(
    account_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    company_id: Annotated[int, Depends(get_active_company_id)],
    line_status: Annotated[StatementLineStatus | None, Query(alias="status")] = None,
    from_date: Annotated[date | None, Query()] = None,
    to_date: Annotated[date | None, Query()] = None,
    search: Annotated[str | None, Query(max_length=120)] = None,
) -> StatementLinesPageRead:
    return await service.list_statement_lines(
        db,
        account_id,
        status=line_status,
        from_date=from_date,
        to_date=to_date,
        search=search,
        company_id=company_id,
    )


@router.get(
    "/accounts/{account_id}/suggestions", response_model=list[LineSuggestionsRead]
)
async def read_match_suggestions(
    account_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    company_id: Annotated[int, Depends(get_active_company_id)],
    statement_line_id: Annotated[int | None, Query(ge=1)] = None,
    date_window_days: Annotated[int, Query(ge=0, le=30)] = 3,
) -> list[LineSuggestionsRead]:
    return await service.get_match_suggestions(
        db,
        account_id,
        statement_line_id=statement_line_id,
        date_window_days=date_window_days,
        company_id=company_id,
    )


@router.post(
    "/accounts/{account_id}/auto-reconcile", response_model=AutoReconcileResponse
)
async def auto_reconcile_endpoint(
    account_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    company_id: Annotated[int, Depends(get_active_company_id)],
    payload: AutoReconcileRequest | None = None,
) -> AutoReconcileResponse:
    req = payload or AutoReconcileRequest()
    return await service.auto_reconcile_statement(
        db,
        account_id,
        date_window_days=req.date_window_days,
        company_id=company_id,
    )


@router.post(
    "/matches", response_model=BankStatementLineRead, status_code=status.HTTP_201_CREATED
)
async def allocate_matches_endpoint(
    payload: AllocateMatchesRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    company_id: Annotated[int, Depends(get_active_company_id)],
) -> BankStatementLineRead:
    return await service.allocate_matches(db, payload, company_id=company_id)


@router.delete("/matches/{match_id}", response_model=BankStatementLineRead)
async def unmatch_allocation_endpoint(
    match_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    company_id: Annotated[int, Depends(get_active_company_id)],
) -> BankStatementLineRead:
    return await service.unmatch_allocation(db, match_id, company_id=company_id)


@router.post(
    "/statement-lines/{statement_line_id}/quick-add",
    response_model=QuickAddVoucherResponse,
    status_code=status.HTTP_201_CREATED,
)
async def quick_add_endpoint(
    statement_line_id: int,
    payload: QuickAddVoucherRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    company_id: Annotated[int, Depends(get_active_company_id)],
) -> QuickAddVoucherResponse:
    return await service.quick_add_and_reconcile(
        db, statement_line_id, payload, company_id=company_id
    )


@router.patch(
    "/statement-lines/{statement_line_id}/ignore",
    response_model=BankStatementLineRead,
)
async def ignore_statement_line_endpoint(
    statement_line_id: int,
    payload: IgnoreStatementLineRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    company_id: Annotated[int, Depends(get_active_company_id)],
) -> BankStatementLineRead:
    return await service.set_statement_line_ignored(
        db, statement_line_id, payload.is_ignored, company_id=company_id
    )


@router.get("/accounts/{account_id}/brs", response_model=BrsReportRead)
async def read_brs_report(
    account_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    company_id: Annotated[int, Depends(get_active_company_id)],
    as_of_date: Annotated[date | None, Query()] = None,
) -> BrsReportRead:
    return await service.compute_brs(
        db, account_id, as_of_date=as_of_date, company_id=company_id
    )


@router.get("/accounts/{account_id}/brs/export-csv")
async def export_brs_csv_endpoint(
    account_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    company_id: Annotated[int, Depends(get_active_company_id)],
    as_of_date: Annotated[date | None, Query()] = None,
) -> StreamingResponse:
    csv_text, filename = await service.export_brs_csv(
        db, account_id, as_of_date=as_of_date, company_id=company_id
    )
    return StreamingResponse(
        io.BytesIO(csv_text.encode("utf-8")),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
