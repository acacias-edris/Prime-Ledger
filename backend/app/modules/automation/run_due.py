from __future__ import annotations

import argparse
import asyncio
from datetime import date
import json
import sys

from sqlalchemy import select

from app.core.database import AsyncSessionLocal
from app.models.company import Company
from app.modules.automation.recurring_service import run_due_templates


async def _run_cli(as_of: date, company_id: int | None) -> list[dict]:
    results: list[dict] = []
    async with AsyncSessionLocal() as db:
        if company_id is not None:
            company_ids = [company_id]
        else:
            company_ids = list(
                (
                    await db.execute(
                        select(Company.id)
                        .where(Company.is_active.is_(True))
                        .order_by(Company.id.asc())
                    )
                )
                .scalars()
                .all()
            )
        for cid in company_ids:
            res = await run_due_templates(db, cid, as_of_date=as_of)
            results.append(
                {
                    "company_id": cid,
                    "as_of_date": res.as_of_date.isoformat(),
                    "processed_templates": res.processed_templates,
                    "created_vouchers": res.created_vouchers,
                    "skipped_existing": res.skipped_existing,
                    "voucher_ids": res.voucher_ids,
                }
            )
    return results


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="LedgerPrime low-RAM cron runner for due recurring vouchers."
    )
    parser.add_argument(
        "--as-of",
        dest="as_of",
        default=None,
        help="Evaluation date YYYY-MM-DD (default: today)",
    )
    parser.add_argument(
        "--company-id",
        dest="company_id",
        type=int,
        default=None,
        help="Optional single company_id filter",
    )
    args = parser.parse_args(argv)
    eff_date = date.fromisoformat(args.as_of) if args.as_of else date.today()
    summary = asyncio.run(_run_cli(eff_date, args.company_id))
    print(json.dumps({"status": "ok", "results": summary}, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
