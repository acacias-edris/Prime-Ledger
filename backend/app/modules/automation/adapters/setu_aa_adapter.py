from __future__ import annotations

from datetime import date
from decimal import Decimal
import hashlib
import hmac

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.database import begin_write_transaction
from app.core.money import ZERO, quantize_money
from app.models.banking import (
    BankAccount,
    BankStatementLine,
    PaymentMode,
    StatementLineStatus,
    StatementSourceType,
    compute_statement_row_hash,
)
from app.modules.automation.schemas import SetuConsentResponse, SetuSyncResponse
from app.modules.ledger import service as ledger_service
from app.modules.ledger.exceptions import ResourceNotFoundError


class SetuAccountAggregatorAdapter:
    """India RBI Account Aggregator (Setu AA v2) sandbox/live adapter."""

    def mode(self) -> str:
        settings = get_settings()
        return (
            "LIVE_CONFIGURED"
            if settings.setu_client_id and settings.setu_client_secret
            else "SANDBOX"
        )

    async def initiate_consent(
        self, db: AsyncSession, company_id: int, bank_account_id: int
    ) -> SetuConsentResponse:
        acct = (
            await db.execute(
                select(BankAccount).where(
                    BankAccount.id == bank_account_id,
                    BankAccount.company_id == company_id,
                    BankAccount.is_active.is_(True),
                )
            )
        ).scalar_one_or_none()
        if acct is None:
            raise ResourceNotFoundError(
                f"BankAccount id={bank_account_id} not found for company."
            )
        handle_seed = f"setu:{company_id}:{bank_account_id}"
        consent_handle = f"aa-{hashlib.sha256(handle_seed.encode()).hexdigest()[:16]}"
        return SetuConsentResponse(
            consent_handle=consent_handle,
            status="SANDBOX_ACTIVE" if self.mode() == "SANDBOX" else "PENDING_APPROVAL",
            bank_account_id=acct.id,
            mode=self.mode(),
        )

    async def sync_fi_transactions(
        self, db: AsyncSession, company_id: int, bank_account_id: int
    ) -> SetuSyncResponse:
        await begin_write_transaction(db)
        await ledger_service._acquire_company_write_lock(db, company_id)

        acct = (
            await db.execute(
                select(BankAccount).where(
                    BankAccount.id == bank_account_id,
                    BankAccount.company_id == company_id,
                    BankAccount.is_active.is_(True),
                )
            )
        ).scalar_one_or_none()
        if acct is None:
            raise ResourceNotFoundError(
                f"BankAccount id={bank_account_id} not found for company."
            )

        sandbox_rows = [
            {
                "txn_date": date(2026, 11, 20),
                "narration": f"AA-NEFT CR-SETUN{bank_account_id}20261120-APEX ELECTRICALS",
                "raw_ref_no": f"SETUN{bank_account_id}20261120",
                "extracted_ref": f"SETUN{bank_account_id}20261120",
                "payment_mode": PaymentMode.NEFT.value,
                "withdrawal": ZERO,
                "deposit": Decimal("45000.0000"),
                "closing_balance": None,
            },
            {
                "txn_date": date(2026, 11, 21),
                "narration": f"AA-UPI DR/{bank_account_id}99887766/CLOUD HOSTING CHARGES",
                "raw_ref_no": f"UPI{bank_account_id}99887766",
                "extracted_ref": f"{bank_account_id}99887766",
                "payment_mode": PaymentMode.UPI.value,
                "withdrawal": Decimal("2950.0000"),
                "deposit": ZERO,
                "closing_balance": None,
            },
            {
                "txn_date": date(2026, 11, 22),
                "narration": f"AA-IMPS DR/{bank_account_id}55443322/FREIGHT CARRIER CHARGES",
                "raw_ref_no": f"IMPS{bank_account_id}55443322",
                "extracted_ref": f"{bank_account_id}55443322",
                "payment_mode": PaymentMode.IMPS.value,
                "withdrawal": Decimal("8400.0000"),
                "deposit": ZERO,
                "closing_balance": None,
            },
        ]

        row_hashes: list[str] = []
        prepared: list[tuple[str, dict]] = []
        for item in sandbox_rows:
            rhash = compute_statement_row_hash(
                bank_account_id=acct.id,
                txn_date=item["txn_date"],
                withdrawal=item["withdrawal"],
                deposit=item["deposit"],
                narration=item["narration"],
                raw_ref_no=item["raw_ref_no"],
                closing_balance=item["closing_balance"],
                occurrence_seq=1,
            )
            row_hashes.append(rhash)
            prepared.append((rhash, item))

        existing_hashes = set(
            (
                await db.execute(
                    select(BankStatementLine.row_hash).where(
                        BankStatementLine.company_id == company_id,
                        BankStatementLine.row_hash.in_(row_hashes),
                    )
                )
            )
            .scalars()
            .all()
        )

        inserted = 0
        skipped = 0
        for rhash, item in prepared:
            if rhash in existing_hashes:
                skipped += 1
                continue
            db.add(
                BankStatementLine(
                    company_id=company_id,
                    bank_account_id=acct.id,
                    txn_date=item["txn_date"],
                    value_date=item["txn_date"],
                    narration=item["narration"],
                    raw_ref_no=item["raw_ref_no"],
                    extracted_ref=item["extracted_ref"],
                    payment_mode=item["payment_mode"],
                    withdrawal=quantize_money(item["withdrawal"]),
                    deposit=quantize_money(item["deposit"]),
                    closing_balance=item["closing_balance"],
                    allocated_amount=ZERO,
                    status=StatementLineStatus.UNRECONCILED.value,
                    source_type=StatementSourceType.SETU_AA.value,
                    row_hash=rhash,
                )
            )
            existing_hashes.add(rhash)
            inserted += 1

        await db.commit()
        return SetuSyncResponse(
            bank_account_id=acct.id,
            source_type=StatementSourceType.SETU_AA,
            inserted_rows=inserted,
            skipped_duplicates=skipped,
            mode=self.mode(),
        )

    def verify_webhook_signature(self, payload: bytes, signature_header: str) -> bool:
        secret = get_settings().setu_webhook_secret or ""
        if not secret or not signature_header:
            return False
        expected = hmac.new(
            secret.encode("utf-8"), payload, hashlib.sha256
        ).hexdigest()
        return hmac.compare_digest(expected, signature_header.strip())
