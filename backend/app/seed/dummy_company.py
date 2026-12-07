from __future__ import annotations

import asyncio
import re
from datetime import date
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import hash_password
from app.core.database import AsyncSessionLocal
from app.core.money import ZERO, quantize_money
from app.core.tenancy import bind_postgres_rls_company
from app.models.auth import CompanyMembership, CompanyRole, User
from app.models.banking import BankAccount, CsvPreset
from app.models.company import Company, FiscalYear
from app.models.gst import GstTaxSlab, HsnSacCode, HsnSacType
from app.models.inventory import Godown, InventoryItem, ItemType, UnitOfMeasure, ValuationMethod
from app.models.invoicing import Invoice, InvoiceStatus, InvoiceType, SupplyType
from app.models.ledger import (
    AccountGroup,
    AccountNature,
    DeducteeType,
    DrCr,
    Ledger,
    Voucher,
    VoucherLine,
    VoucherSequence,
    VoucherStatus,
    VoucherType,
)
from app.models.tax_compliance import TdsSection, TdsThresholdBasis
from app.modules.core.schemas import CompanyCreateRequest
from app.modules.core.service import bootstrap_indian_company
from app.modules.invoicing import service as invoicing_service
from app.modules.invoicing.schemas import InvoiceCreate, InvoiceLineCreate
from app.modules.tax_india.validators import compute_gstin_check_char

# Synthetic-only company profile (zero real PII)
SEED_COMPANY_NAME = "Bharat Hardware & Exports Pvt. Ltd."
SEED_COMPANY_GSTIN = "09AAACT0000A1ZD"
SEED_FY_LABEL = "FY 2026-27"

SECOND_COMPANY_NAME = "Deccan Precision Components Pvt. Ltd."
SECOND_COMPANY_GSTIN = "27AAACD1234F1Z" + compute_gstin_check_char("27AAACD1234F1Z")

DEMO_USER_EMAIL = "demo@ledgerprime.in"
DEMO_USER_PASSWORD = "DemoPass@2026"
ADMIN_USER_EMAIL = "admin@ledgerprime.in"
ADMIN_USER_PASSWORD = "AdminPass@2026"

_CACHED_SEED_HASHES: dict[str, str] = {}


def _get_cached_seed_hash(email: str, raw_password: str) -> str:
    if email not in _CACHED_SEED_HASHES:
        _CACHED_SEED_HASHES[email] = hash_password(raw_password)
    return _CACHED_SEED_HASHES[email]


async def ensure_seed_users_and_memberships(
    db: AsyncSession, company_ids: list[int]
) -> dict[str, int]:
    """Idempotently seeds demo@ledgerprime.in + admin@ledgerprime.in and links OWNER memberships."""
    specs = (
        (DEMO_USER_EMAIL, "Portfolio Demo User", DEMO_USER_PASSWORD, True),
        (ADMIN_USER_EMAIL, "Local Admin", ADMIN_USER_PASSWORD, False),
    )
    users_by_email: dict[str, User] = {}
    users_created = 0
    for email, full_name, raw_pw, is_demo in specs:
        user = (
            await db.execute(select(User).where(User.email == email))
        ).scalar_one_or_none()
        if user is None:
            user = User(
                email=email,
                full_name=full_name,
                hashed_password=_get_cached_seed_hash(email, raw_pw),
                is_active=True,
                is_demo_user=is_demo,
            )
            db.add(user)
            await db.flush()
            users_created += 1
        else:
            if not user.is_active:
                user.is_active = True
            if user.is_demo_user != is_demo:
                user.is_demo_user = is_demo
        users_by_email[email] = user

    memberships_created = 0
    for cid in company_ids:
        for user in users_by_email.values():
            existing_m = (
                await db.execute(
                    select(CompanyMembership).where(
                        CompanyMembership.user_id == user.id,
                        CompanyMembership.company_id == cid,
                    )
                )
            ).scalar_one_or_none()
            if existing_m is None:
                db.add(
                    CompanyMembership(
                        user_id=user.id,
                        company_id=cid,
                        role=CompanyRole.OWNER.value,
                        is_active=True,
                    )
                )
                memberships_created += 1
            else:
                if not existing_m.is_active:
                    existing_m.is_active = True
                if existing_m.role != CompanyRole.OWNER.value:
                    existing_m.role = CompanyRole.OWNER.value

    await db.flush()
    return {
        "users_created": users_created,
        "memberships_created": memberships_created,
    }

# All 28 Standard Tally Prime Account Groups (15 Primary + 13 Sub-Groups)
# Tuple: (code, name, parent_code, nature, is_primary, affects_gross_profit, display_order)
TALLY_28_GROUPS: list[
    tuple[str, str, str | None, AccountNature, bool, bool, int]
] = [
    # 15 Primary Groups
    ("GRP-CAP", "Capital Account", None, AccountNature.EQUITY, True, False, 10),
    ("GRP-LOAN", "Loans (Liability)", None, AccountNature.LIABILITY, True, False, 20),
    ("GRP-CLIA", "Current Liabilities", None, AccountNature.LIABILITY, True, False, 30),
    ("GRP-FA", "Fixed Assets", None, AccountNature.ASSET, True, False, 40),
    ("GRP-INV", "Investments", None, AccountNature.ASSET, True, False, 50),
    ("GRP-CASS", "Current Assets", None, AccountNature.ASSET, True, False, 60),
    ("GRP-BRCH", "Branch / Divisions", None, AccountNature.ASSET, True, False, 70),
    ("GRP-MISC", "Misc. Expenses (ASSET)", None, AccountNature.ASSET, True, False, 80),
    ("GRP-SUSP", "Suspense A/c", None, AccountNature.LIABILITY, True, False, 90),
    ("GRP-SALE", "Sales Accounts", None, AccountNature.INCOME, True, True, 100),
    ("GRP-PURC", "Purchase Accounts", None, AccountNature.EXPENSE, True, True, 110),
    ("GRP-DINC", "Direct Incomes", None, AccountNature.INCOME, True, True, 120),
    ("GRP-DEXP", "Direct Expenses", None, AccountNature.EXPENSE, True, True, 130),
    ("GRP-IINC", "Indirect Incomes", None, AccountNature.INCOME, True, False, 140),
    ("GRP-IEXP", "Indirect Expenses", None, AccountNature.EXPENSE, True, False, 150),
    # 13 Sub-Groups
    ("GRP-RES", "Reserves & Surplus", "GRP-CAP", AccountNature.EQUITY, False, False, 15),
    ("GRP-BOD", "Bank OD A/c", "GRP-LOAN", AccountNature.LIABILITY, False, False, 22),
    ("GRP-SLON", "Secured Loans", "GRP-LOAN", AccountNature.LIABILITY, False, False, 24),
    ("GRP-ULON", "Unsecured Loans", "GRP-LOAN", AccountNature.LIABILITY, False, False, 26),
    ("GRP-DUTY", "Duties & Taxes", "GRP-CLIA", AccountNature.LIABILITY, False, False, 32),
    ("GRP-PROV", "Provisions", "GRP-CLIA", AccountNature.LIABILITY, False, False, 34),
    ("GRP-CRED", "Sundry Creditors", "GRP-CLIA", AccountNature.LIABILITY, False, False, 36),
    ("GRP-STCK", "Stock-in-Hand", "GRP-CASS", AccountNature.ASSET, False, False, 62),
    ("GRP-DEP", "Deposits (Asset)", "GRP-CASS", AccountNature.ASSET, False, False, 63),
    ("GRP-LADV", "Loans & Advances (Asset)", "GRP-CASS", AccountNature.ASSET, False, False, 64),
    ("GRP-DEBT", "Sundry Debtors", "GRP-CASS", AccountNature.ASSET, False, False, 65),
    ("GRP-CASH", "Cash-in-Hand", "GRP-CASS", AccountNature.ASSET, False, False, 66),
    ("GRP-BANK", "Bank Accounts", "GRP-CASS", AccountNature.ASSET, False, False, 67),
]

# 20 Realistic Ledgers with STRICTLY BALANCED Opening Balances:
# Sum(Opening DR) = 5,600,000.0000 == Sum(Opening CR) = 5,600,000.0000
# Tuple: (code, name, group_code, opening_bal, dr_cr, party_gstin, party_state, credit_days, is_sys)
SEED_20_LEDGERS: list[
    tuple[str, str, str, str, DrCr, str | None, str | None, int, bool]
] = [
    # Assets & Input Tax Credits (Opening DR = 5,600,000.0000)
    ("1001", "Cash-in-Hand (Head Office)", "GRP-CASH", "150000.0000", DrCr.DR, None, None, 0, True),
    ("1010", "HDFC Bank Current A/c", "GRP-BANK", "1350000.0000", DrCr.DR, None, None, 0, True),
    ("1101", "Apex Industrial Electricals Pvt. Ltd.", "GRP-DEBT", "640000.0000", DrCr.DR, "09AAACA1111A1ZQ", "09", 30, False),
    ("1102", "Western Valves & Fittings LLP", "GRP-DEBT", "420000.0000", DrCr.DR, "27AAACW2222B1ZY", "27", 45, False),
    ("1201", "Stock-in-Hand — Hardware & Copper", "GRP-STCK", "950000.0000", DrCr.DR, None, None, 0, False),
    ("1301", "Plant & Machinery", "GRP-FA", "1640000.0000", DrCr.DR, None, None, 0, False),
    ("2111", "Input CGST 9%", "GRP-DUTY", "120000.0000", DrCr.DR, None, None, 0, True),
    ("2112", "Input SGST 9%", "GRP-DUTY", "120000.0000", DrCr.DR, None, None, 0, True),
    ("2113", "Input IGST 18%", "GRP-DUTY", "210000.0000", DrCr.DR, None, None, 0, True),
    # Equity, Liabilities & Output Tax (Opening CR = 5,600,000.0000)
    ("3001", "Share Capital — Equity", "GRP-CAP", "4600000.0000", DrCr.CR, None, None, 0, True),
    ("2001", "Mahavir Copper Industries", "GRP-CRED", "620000.0000", DrCr.CR, "09AAACM3333C1ZY", "09", 30, False),
    ("2002", "Kalyani Freight & Logistics", "GRP-CRED", "290000.0000", DrCr.CR, "07AAACK4444D1ZW", "07", 15, False),
    ("2101", "Output CGST 9%", "GRP-DUTY", "30000.0000", DrCr.CR, None, None, 0, True),
    ("2102", "Output SGST 9%", "GRP-DUTY", "30000.0000", DrCr.CR, None, None, 0, True),
    ("2103", "Output IGST 18%", "GRP-DUTY", "30000.0000", DrCr.CR, None, None, 0, True),
    # Trading & P&L Ledgers (Opening Balance = 0.0000)
    ("4001", "Sales — Electrical Hardware", "GRP-SALE", "0.0000", DrCr.CR, None, None, 0, False),
    ("4101", "Interest & Discount Received", "GRP-IINC", "0.0000", DrCr.CR, None, None, 0, False),
    ("5001", "Purchases — Copper & Alloys", "GRP-PURC", "0.0000", DrCr.DR, None, None, 0, False),
    ("5101", "Freight & Forwarding Inward", "GRP-DEXP", "0.0000", DrCr.DR, None, None, 0, False),
    ("5201", "Office Rent & Warehouse Utilities", "GRP-IEXP", "0.0000", DrCr.DR, None, None, 0, False),
]

# 15 Balanced Sample Vouchers spanning F4 Contra through F9 Purchase
SEED_15_VOUCHERS: list[dict] = [
    {
        "voucher_number": "CON/26-27/0001",
        "voucher_type": VoucherType.CONTRA,
        "voucher_date": date(2026, 10, 5),
        "reference_no": "SLIP-4011",
        "narration": "Counter cash deposit into HDFC Bank Current A/c",
        "lines": [
            ("1010", "50000.0000", "0.0000", "Cash deposited at branch"),
            ("1001", "0.0000", "50000.0000", "Cash outflow from HO chest"),
        ],
    },
    {
        "voucher_number": "PUR/26-27/0001",
        "voucher_type": VoucherType.PURCHASE,
        "voucher_date": date(2026, 10, 8),
        "reference_no": "MCI/26/9001",
        "narration": "Electrolytic Copper Rod 8mm · Intra-state CGST 9% + SGST 9%",
        "lines": [
            ("5001", "300000.0000", "0.0000", "Taxable purchase value"),
            ("2111", "27000.0000", "0.0000", "Input CGST @ 9%"),
            ("2112", "27000.0000", "0.0000", "Input SGST @ 9%"),
            ("2001", "0.0000", "354000.0000", "Payable to Mahavir Copper"),
        ],
    },
    {
        "voucher_number": "SAL/26-27/0001",
        "voucher_type": VoucherType.SALES,
        "voucher_date": date(2026, 10, 12),
        "reference_no": "PO-APEX-8801",
        "narration": "Copper Wire Coil 2.5mm (240 coils) · Intra-state CGST 9% + SGST 9%",
        "lines": [
            ("1101", "283200.0000", "0.0000", "Invoice receivable from Apex"),
            ("4001", "0.0000", "240000.0000", "Taxable outward supply"),
            ("2101", "0.0000", "21600.0000", "Output CGST @ 9%"),
            ("2102", "0.0000", "21600.0000", "Output SGST @ 9%"),
        ],
    },
    {
        "voucher_number": "PUR/26-27/0002",
        "voucher_type": VoucherType.PURCHASE,
        "voucher_date": date(2026, 10, 15),
        "reference_no": "KFL/26/318",
        "narration": "Inter-state GTA freight inward (Delhi to Hathras) · IGST 18%",
        "lines": [
            ("5101", "45000.0000", "0.0000", "Inward haulage charges"),
            ("2113", "8100.0000", "0.0000", "Input IGST @ 18%"),
            ("2002", "0.0000", "53100.0000", "Payable to Kalyani Freight"),
        ],
    },
    {
        "voucher_number": "PAY/26-27/0001",
        "voucher_type": VoucherType.PAYMENT,
        "voucher_date": date(2026, 10, 18),
        "reference_no": "HDFCN5202610181104",
        "narration": "NEFT part settlement against MCI/26/9001",
        "lines": [
            ("2001", "250000.0000", "0.0000", "Vendor settlement"),
            ("1010", "0.0000", "250000.0000", "HDFC Bank NEFT debit"),
        ],
    },
    {
        "voucher_number": "RCP/26-27/0001",
        "voucher_type": VoucherType.RECEIPT,
        "voucher_date": date(2026, 10, 22),
        "reference_no": "HDFCR5202610220042",
        "narration": "RTGS receipt from Apex Industrial Electricals",
        "lines": [
            ("1010", "220000.0000", "0.0000", "RTGS credit into HDFC Bank"),
            ("1101", "0.0000", "220000.0000", "Part collection against SAL/26-27/0001"),
        ],
    },
    {
        "voucher_number": "SAL/26-27/0002",
        "voucher_type": VoucherType.SALES,
        "voucher_date": date(2026, 10, 26),
        "reference_no": "PO-WVF-409",
        "narration": "Inter-state supply of Brass Terminals to Maharashtra · IGST 18%",
        "lines": [
            ("1102", "354000.0000", "0.0000", "Receivable from Western Valves"),
            ("4001", "0.0000", "300000.0000", "Taxable inter-state sales"),
            ("2103", "0.0000", "54000.0000", "Output IGST @ 18%"),
        ],
    },
    {
        "voucher_number": "JRN/26-27/0001",
        "voucher_type": VoucherType.JOURNAL,
        "voucher_date": date(2026, 10, 31),
        "reference_no": "RENT-OCT-26",
        "narration": "October 2026 warehouse lease & utilities accrual",
        "lines": [
            ("5201", "65000.0000", "0.0000", "Oct rent & power expense"),
            ("2002", "0.0000", "65000.0000", "Accrued payable to logistics depot"),
        ],
    },
    {
        "voucher_number": "PAY/26-27/0002",
        "voucher_type": VoucherType.PAYMENT,
        "voucher_date": date(2026, 11, 4),
        "reference_no": "HDFCN5202611047712",
        "narration": "Settlement of Kalyani Freight & October depot dues",
        "lines": [
            ("2002", "118100.0000", "0.0000", "Freight + Oct rent payout"),
            ("1010", "0.0000", "118100.0000", "HDFC Bank NEFT debit"),
        ],
    },
    {
        "voucher_number": "RCP/26-27/0002",
        "voucher_type": VoucherType.RECEIPT,
        "voucher_date": date(2026, 11, 8),
        "reference_no": "HDFCR5202611080091",
        "narration": "RTGS collection from Western Valves & Fittings LLP",
        "lines": [
            ("1010", "280000.0000", "0.0000", "RTGS credit into HDFC Bank"),
            ("1102", "0.0000", "280000.0000", "Against SAL/26-27/0002"),
        ],
    },
    {
        "voucher_number": "PUR/26-27/0003",
        "voucher_type": VoucherType.PURCHASE,
        "voucher_date": date(2026, 11, 12),
        "reference_no": "MCI/26/9412",
        "narration": "Annealed Copper Strip 1.5mm · Intra-state CGST 9% + SGST 9%",
        "lines": [
            ("5001", "200000.0000", "0.0000", "Taxable purchase value"),
            ("2111", "18000.0000", "0.0000", "Input CGST @ 9%"),
            ("2112", "18000.0000", "0.0000", "Input SGST @ 9%"),
            ("2001", "0.0000", "236000.0000", "Payable to Mahavir Copper"),
        ],
    },
    {
        "voucher_number": "SAL/26-27/0003",
        "voucher_type": VoucherType.SALES,
        "voucher_date": date(2026, 11, 16),
        "reference_no": "PO-APEX-8841",
        "narration": "Heavy-duty Switchgear Busbars · Intra-state CGST 9% + SGST 9%",
        "lines": [
            ("1101", "413000.0000", "0.0000", "Invoice receivable from Apex"),
            ("4001", "0.0000", "350000.0000", "Taxable outward supply"),
            ("2101", "0.0000", "31500.0000", "Output CGST @ 9%"),
            ("2102", "0.0000", "31500.0000", "Output SGST @ 9%"),
        ],
    },
    {
        "voucher_number": "RCP/26-27/0003",
        "voucher_type": VoucherType.RECEIPT,
        "voucher_date": date(2026, 11, 20),
        "reference_no": "INT-Q3-2026",
        "narration": "FD sweep interest & prompt-payment rebate credited",
        "lines": [
            ("1010", "18500.0000", "0.0000", "Bank credit"),
            ("4101", "0.0000", "18500.0000", "Indirect income"),
        ],
    },
    {
        "voucher_number": "CON/26-27/0002",
        "voucher_type": VoucherType.CONTRA,
        "voucher_date": date(2026, 11, 22),
        "reference_no": "CHQ-000490",
        "narration": "Cash withdrawn from HDFC Bank for HO petty cash float",
        "lines": [
            ("1001", "25000.0000", "0.0000", "Petty cash replenishment"),
            ("1010", "0.0000", "25000.0000", "Self cheque withdrawal"),
        ],
    },
    {
        "voucher_number": "JRN/26-27/0002",
        "voucher_type": VoucherType.JOURNAL,
        "voucher_date": date(2026, 11, 26),
        "reference_no": "RENT-NOV-26",
        "narration": "November 2026 warehouse lease & utilities accrual",
        "lines": [
            ("5201", "65000.0000", "0.0000", "Nov rent & power expense"),
            ("2002", "0.0000", "65000.0000", "Accrued payable to logistics depot"),
        ],
    },
]


# Milestone 3 System & Party Ledgers (zero opening balance -> preserves M2 opening equilibrium)
M3_LEDGERS: list[
    tuple[str, str, str, str, DrCr, str | None, str | None, int, bool]
] = [
    ("4010", "Sales Account", "GRP-SALE", "0.0000", DrCr.CR, None, None, 0, True),
    ("4020", "Sales Returns", "GRP-SALE", "0.0000", DrCr.DR, None, None, 0, True),
    ("5010", "Purchase Account", "GRP-PURC", "0.0000", DrCr.DR, None, None, 0, True),
    ("5110", "Cost of Goods Sold", "GRP-DEXP", "0.0000", DrCr.DR, None, None, 0, True),
    ("1210", "Stock-in-Hand", "GRP-CASS", "0.0000", DrCr.DR, None, None, 0, True),
    ("2121", "Input CGST", "GRP-CASS", "0.0000", DrCr.DR, None, None, 0, True),
    ("2122", "Input SGST", "GRP-CASS", "0.0000", DrCr.DR, None, None, 0, True),
    ("2123", "Input IGST", "GRP-CASS", "0.0000", DrCr.DR, None, None, 0, True),
    ("2131", "Output CGST", "GRP-DUTY", "0.0000", DrCr.CR, None, None, 0, True),
    ("2132", "Output SGST", "GRP-DUTY", "0.0000", DrCr.CR, None, None, 0, True),
    ("2133", "Output IGST", "GRP-DUTY", "0.0000", DrCr.CR, None, None, 0, True),
    ("2134", "RCM Output Tax Payable", "GRP-DUTY", "0.0000", DrCr.CR, None, None, 0, True),
    ("2136", "Output CGST (RCM Cash)", "GRP-DUTY", "0.0000", DrCr.CR, None, None, 0, True),
    ("2137", "Output SGST (RCM Cash)", "GRP-DUTY", "0.0000", DrCr.CR, None, None, 0, True),
    ("2138", "Output IGST (RCM Cash)", "GRP-DUTY", "0.0000", DrCr.CR, None, None, 0, True),
    ("2139", "Output Cess (RCM Cash)", "GRP-DUTY", "0.0000", DrCr.CR, None, None, 0, True),
    ("5301", "Round Off", "GRP-IEXP", "0.0000", DrCr.DR, None, None, 0, True),
    ("1111", "Apex Electricals Noida", "GRP-DEBT", "0.0000", DrCr.DR, "09AAACT0001A1ZC", "09", 30, False),
    ("1112", "Deccan Infra Projects Mumbai", "GRP-DEBT", "0.0000", DrCr.DR, "27AAACT0002B1ZB", "27", 45, False),
    ("2011", "Sharda Metals & Cables", "GRP-CRED", "0.0000", DrCr.CR, "09AAACT0003C1Z6", "09", 30, False),
]

M3_GST_SLABS: list[tuple[str, str, str, str, str, str]] = [
    ("GST-0", "GST 0% (Exempt/Nil)", "0.0000", "0.0000", "0.0000", "0.0000"),
    ("GST-5", "GST 5%", "2.5000", "2.5000", "5.0000", "0.0000"),
    ("GST-12", "GST 12%", "6.0000", "6.0000", "12.0000", "0.0000"),
    ("GST-18", "GST 18%", "9.0000", "9.0000", "18.0000", "0.0000"),
    ("GST-28", "GST 28%", "14.0000", "14.0000", "28.0000", "0.0000"),
]

M3_HSN_SAC: list[tuple[str, HsnSacType, str, str, str]] = [
    ("8544", HsnSacType.HSN, "Insulated Wire & Cables", "NOS", "GST-18"),
    ("7318", HsnSacType.HSN, "Screws & Bolts", "KGS", "GST-18"),
    ("8481", HsnSacType.HSN, "Brass Taps & Valves", "NOS", "GST-18"),
    ("8205", HsnSacType.HSN, "Hand Tools", "NOS", "GST-12"),
    ("998314", HsnSacType.SAC, "Engineering & Installation Services", "NA", "GST-18"),
]

M3_UNITS: list[tuple[str, str, str, int]] = [
    ("Nos", "Numbers", "NOS", 0),
    ("Pcs", "Pieces", "PCS", 0),
    ("Pac", "Packs", "PAC", 0),
    ("Box", "Box", "BOX", 0),
    ("Ctn", "Cartons", "CTN", 0),
    ("Bag", "Bags", "BAG", 0),
    ("kg", "Kilograms", "KGS", 3),
    ("gm", "Grams", "GMS", 2),
    ("Ltr", "Litres", "LTR", 3),
    ("m", "Meters", "MTR", 2),
    ("Doz", "Dozens", "DOZ", 0),
    ("Set", "Sets", "SET", 0),
    ("Rol", "Rolls", "ROL", 0),
    ("Sqf", "Square Feet", "SQF", 2),
    ("Sqm", "Square Meters", "SQM", 2),
    ("Oth", "Others", "OTH", 2),
    ("Svc", "Service", "NA", 0),
]

M3_GODOWNS: list[tuple[str, str, str, str, bool]] = [
    ("MAIN-WH", "Main Warehouse (Noida)", "Plot C-14, Sector 63, Noida, UP", "09", True),
    ("SHOWROOM", "Retail Counter (Hathras)", "Shop 4, Sasni Gate Market, Hathras, UP", "09", False),
]

M3_ITEMS: list[tuple[str, str, ItemType, ValuationMethod, str, str, str, str, str, str]] = [
    ("CWC-25", "Copper Wire Coil 2.5mm", ItemType.GOODS, ValuationMethod.FIFO, "Nos", "8544", "GST-18", "1450.0000", "1000.0000", "20.0000"),
    ("SSB-10", "Stainless Steel Bolt M10", ItemType.GOODS, ValuationMethod.FIFO, "kg", "7318", "GST-18", "320.0000", "210.0000", "50.0000"),
    ("BRV-15", "Brass Gate Valve 15mm", ItemType.GOODS, ValuationMethod.WEIGHTED_AVG, "Nos", "8481", "GST-18", "650.0000", "420.0000", "15.0000"),
    ("HMT-01", "Industrial Claw Hammer", ItemType.GOODS, ValuationMethod.WEIGHTED_AVG, "Nos", "8205", "GST-12", "480.0000", "300.0000", "10.0000"),
    ("SRV-INST", "Site Electrical Inspection Service", ItemType.SERVICE, ValuationMethod.FIFO, "Svc", "998314", "GST-18", "5000.0000", "0.0000", "0.0000"),
]


async def seed_dummy_company(
    db: AsyncSession,
    *,
    include_milestone3: bool = False,
    include_milestone5: bool | None = None,
    include_second_company: bool = False,
) -> dict[str, int]:
    """
    Idempotently seeds Bharat Hardware & Exports Pvt. Ltd. (FY 2026-27),
    all 28 Tally Prime Account Groups, 20 balanced opening ledgers, and 15
    balanced sample vouchers (F4–F9). When include_milestone3=True, also seeds
    M3 GST slabs, HSN/SAC codes, UOMs, godowns, items, system/party ledgers,
    and 4 sample posted GST invoices idempotently.
    """
    # 1. Company
    company = (
        await db.execute(
            select(Company).where(
                Company.legal_name == SEED_COMPANY_NAME,
                Company.is_active.is_(True),
            )
        )
    ).scalar_one_or_none()
    if company is None:
        company = Company(
            name=SEED_COMPANY_NAME,
            legal_name=SEED_COMPANY_NAME,
            country_code="IN",
            state_code="09",
            gstin=SEED_COMPANY_GSTIN,
            base_currency="INR",
            number_format="INDIAN_LAKH",
            fy_start_month=4,
            is_active=True,
        )
        db.add(company)
        await db.flush()
    elif include_milestone3 and company.gstin != SEED_COMPANY_GSTIN:
        company.gstin = SEED_COMPANY_GSTIN
        await db.flush()

    await bind_postgres_rls_company(db, company.id)

    # 2. Fiscal Year (FY 2026-27)
    fy = (
        await db.execute(
            select(FiscalYear).where(
                FiscalYear.company_id == company.id,
                FiscalYear.label == SEED_FY_LABEL,
            )
        )
    ).scalar_one_or_none()
    if fy is None:
        fy = FiscalYear(
            company_id=company.id,
            label=SEED_FY_LABEL,
            start_date=date(2026, 4, 1),
            end_date=date(2027, 3, 31),
            is_locked=False,
        )
        db.add(fy)
        await db.flush()

    # 3. All 28 Standard Tally Prime Account Groups (Primary first, then Sub-Groups)
    existing_groups = {
        g.code: g
        for g in (
            await db.execute(
                select(AccountGroup).where(AccountGroup.company_id == company.id)
            )
        )
        .scalars()
        .all()
    }
    groups_created = 0
    for code, name, parent_code, nature, is_primary, affects_gp, order in TALLY_28_GROUPS:
        if code in existing_groups:
            continue
        parent_id = existing_groups[parent_code].id if parent_code else None
        grp = AccountGroup(
            company_id=company.id,
            code=code,
            name=name,
            parent_id=parent_id,
            nature=nature.value,
            is_primary=is_primary,
            affects_gross_profit=affects_gp,
            display_order=order,
        )
        db.add(grp)
        await db.flush()
        existing_groups[code] = grp
        groups_created += 1

    # 4. Verify opening balance equilibrium before seeding ledgers
    open_dr = sum(
        (quantize_money(bal) for _, _, _, bal, side, *_ in SEED_20_LEDGERS if side == DrCr.DR),
        ZERO,
    )
    open_cr = sum(
        (quantize_money(bal) for _, _, _, bal, side, *_ in SEED_20_LEDGERS if side == DrCr.CR),
        ZERO,
    )
    assert open_dr == open_cr, f"Seed opening balances unbalanced: Dr={open_dr} != Cr={open_cr}"

    existing_ledgers = {
        l.code: l
        for l in (
            await db.execute(select(Ledger).where(Ledger.company_id == company.id))
        )
        .scalars()
        .all()
    }
    ledgers_created = 0
    for (
        code,
        name,
        grp_code,
        open_bal,
        dr_cr,
        party_gstin,
        party_state,
        credit_days,
        is_sys,
    ) in SEED_20_LEDGERS:
        if code in existing_ledgers:
            continue
        ledger = Ledger(
            company_id=company.id,
            group_id=existing_groups[grp_code].id,
            code=code,
            name=name,
            opening_balance=quantize_money(open_bal),
            opening_dr_cr=dr_cr.value,
            party_gstin=party_gstin,
            party_state_code=party_state,
            credit_days=credit_days,
            is_system_ledger=is_sys,
            is_active=True,
        )
        db.add(ledger)
        await db.flush()
        existing_ledgers[code] = ledger
        ledgers_created += 1

    # 5. Seed 15 Balanced Vouchers (F4–F9)
    existing_voucher_nos = set(
        (
            await db.execute(
                select(Voucher.voucher_number).where(
                    Voucher.company_id == company.id,
                    Voucher.fiscal_year_id == fy.id,
                )
            )
        )
        .scalars()
        .all()
    )
    vouchers_created = 0
    for vdef in SEED_15_VOUCHERS:
        if vdef["voucher_number"] in existing_voucher_nos:
            continue
        lines = [
            VoucherLine(
                ledger_id=existing_ledgers[l_code].id,
                debit_amount=Decimal(dr),
                credit_amount=Decimal(cr),
                line_narration=l_narr,
            )
            for l_code, dr, cr, l_narr in vdef["lines"]
        ]
        # Two-phase post (DRAFT -> flush lines -> POSTED) so DB integrity triggers succeed
        voucher = Voucher(
            company_id=company.id,
            fiscal_year_id=fy.id,
            voucher_number=vdef["voucher_number"],
            voucher_type=vdef["voucher_type"].value,
            voucher_date=vdef["voucher_date"],
            reference_no=vdef["reference_no"],
            narration=vdef["narration"],
            status=VoucherStatus.DRAFT.value,
            lines=lines,
        )
        db.add(voucher)
        await db.flush()
        voucher.status = VoucherStatus.POSTED.value
        await db.flush()
        vouchers_created += 1

    # Sync gapless VoucherSequence counters with all auto-numbered vouchers in this FY
    seq_pat = re.compile(r"^[A-Z]+/\d{2}-\d{2}/([0-9]+)$")
    all_fy_vouchers = (
        await db.execute(
            select(Voucher.voucher_type, Voucher.voucher_number).where(
                Voucher.company_id == company.id,
                Voucher.fiscal_year_id == fy.id,
            )
        )
    ).all()
    max_seq_by_type: dict[str, int] = {}
    for vtype, vno in all_fy_vouchers:
        match = seq_pat.match(vno or "")
        if match:
            seq_num = int(match.group(1))
            if seq_num >= 1:
                max_seq_by_type[vtype] = max(max_seq_by_type.get(vtype, 0), seq_num)

    existing_seqs = {
        row.voucher_type: row
        for row in (
            await db.execute(
                select(VoucherSequence).where(
                    VoucherSequence.company_id == company.id,
                    VoucherSequence.fiscal_year_id == fy.id,
                )
            )
        )
        .scalars()
        .all()
    }
    for vtype, max_val in max_seq_by_type.items():
        seq_row = existing_seqs.get(vtype)
        if seq_row is None:
            db.add(
                VoucherSequence(
                    company_id=company.id,
                    fiscal_year_id=fy.id,
                    voucher_type=vtype,
                    last_value=max_val,
                )
            )
        elif seq_row.last_value < max_val:
            seq_row.last_value = max_val

    # 6. Idempotent Milestone 4 Bank Account Seed linked to 1010 (HDFC Bank Current A/c)
    bank_accounts_created = 0
    hdfc_ledger = existing_ledgers.get("1010")
    if hdfc_ledger is not None:
        existing_bank_acct = (
            await db.execute(
                select(BankAccount).where(
                    BankAccount.company_id == company.id,
                    BankAccount.ledger_id == hdfc_ledger.id,
                )
            )
        ).scalar_one_or_none()
        if existing_bank_acct is None:
            db.add(
                BankAccount(
                    company_id=company.id,
                    ledger_id=hdfc_ledger.id,
                    bank_name="HDFC Bank",
                    account_holder_name=SEED_COMPANY_NAME,
                    account_number_masked="XXXXXX4821",
                    ifsc_or_routing_code="HDFC0001234",
                    currency_code="INR",
                    default_csv_preset=CsvPreset.HDFC.value,
                    is_active=True,
                )
            )
            await db.flush()
            bank_accounts_created += 1

    user_stats = await ensure_seed_users_and_memberships(db, [company.id])
    await db.commit()
    summary: dict[str, int] = {
        "company_id": company.id,
        "fiscal_year_id": fy.id,
        "groups_created": groups_created,
        "ledgers_created": ledgers_created,
        "vouchers_created": vouchers_created,
        "bank_accounts_created": bank_accounts_created,
        **user_stats,
    }

    if include_milestone3:
        m3_summary = await seed_milestone3_data(db, company_id=company.id)
        summary.update(m3_summary)

    run_m5 = include_milestone3 if include_milestone5 is None else include_milestone5
    if run_m5:
        m5_summary = await seed_milestone5_data(db, company_id=company.id)
        summary.update(m5_summary)

    if include_second_company:
        c2_summary = await seed_second_indian_company(db)
        summary.update(c2_summary)

    return summary


async def seed_milestone3_data(
    db: AsyncSession, *, company_id: int | None = None
) -> dict[str, int]:
    """Idempotently seeds Milestone 3 GST slabs, HSN/SAC, UOMs, Godowns, Items, Ledgers & Invoices."""
    if company_id is not None:
        company = await db.get(Company, company_id)
    else:
        company = (
            await db.execute(
                select(Company).where(Company.legal_name == SEED_COMPANY_NAME)
            )
        ).scalar_one_or_none()
    if company is None:
        raise RuntimeError("Seed company missing; run seed_dummy_company first.")

    await bind_postgres_rls_company(db, company.id)

    if company.gstin != SEED_COMPANY_GSTIN:
        company.gstin = SEED_COMPANY_GSTIN
        await db.flush()

    groups_by_code = {
        g.code: g
        for g in (
            await db.execute(
                select(AccountGroup).where(AccountGroup.company_id == company.id)
            )
        )
        .scalars()
        .all()
    }
    existing_ledgers = {
        l.code: l
        for l in (
            await db.execute(select(Ledger).where(Ledger.company_id == company.id))
        )
        .scalars()
        .all()
    }
    existing_ledger_names = {l.name: l for l in existing_ledgers.values()}

    m3_ledgers_created = 0
    for (
        code,
        name,
        grp_code,
        open_bal,
        dr_cr,
        party_gstin,
        party_state,
        credit_days,
        is_sys,
    ) in M3_LEDGERS:
        if code in existing_ledgers or name in existing_ledger_names:
            continue
        ledger = Ledger(
            company_id=company.id,
            group_id=groups_by_code[grp_code].id,
            code=code,
            name=name,
            opening_balance=quantize_money(open_bal),
            opening_dr_cr=dr_cr.value,
            party_gstin=party_gstin,
            party_state_code=party_state,
            credit_days=credit_days,
            is_system_ledger=is_sys,
            is_active=True,
        )
        db.add(ledger)
        await db.flush()
        existing_ledgers[code] = ledger
        existing_ledger_names[name] = ledger
        m3_ledgers_created += 1

    # GST Tax Slabs
    existing_slabs = {
        s.code: s
        for s in (
            await db.execute(
                select(GstTaxSlab).where(GstTaxSlab.company_id == company.id)
            )
        )
        .scalars()
        .all()
    }
    slabs_created = 0
    for code, name, cgst, sgst, igst, cess in M3_GST_SLABS:
        if code in existing_slabs:
            continue
        slab = GstTaxSlab(
            company_id=company.id,
            code=code,
            name=name,
            cgst_rate=quantize_money(cgst),
            sgst_rate=quantize_money(sgst),
            igst_rate=quantize_money(igst),
            cess_rate=quantize_money(cess),
            is_active=True,
        )
        db.add(slab)
        await db.flush()
        existing_slabs[code] = slab
        slabs_created += 1

    # HSN / SAC Codes
    existing_hsn = {
        h.code: h
        for h in (
            await db.execute(
                select(HsnSacCode).where(HsnSacCode.company_id == company.id)
            )
        )
        .scalars()
        .all()
    }
    hsn_created = 0
    for code, code_type, desc, uqc, slab_code in M3_HSN_SAC:
        if code in existing_hsn:
            continue
        hsn = HsnSacCode(
            company_id=company.id,
            code=code,
            code_type=code_type.value,
            description=desc,
            default_tax_slab_id=existing_slabs[slab_code].id,
            default_uqc=uqc,
            is_active=True,
        )
        db.add(hsn)
        await db.flush()
        existing_hsn[code] = hsn
        hsn_created += 1

    # Units of Measure
    existing_units = {
        u.symbol: u
        for u in (
            await db.execute(
                select(UnitOfMeasure).where(UnitOfMeasure.company_id == company.id)
            )
        )
        .scalars()
        .all()
    }
    units_created = 0
    for symbol, formal, uqc, dp in M3_UNITS:
        if symbol in existing_units:
            continue
        uom = UnitOfMeasure(
            company_id=company.id,
            symbol=symbol,
            formal_name=formal,
            uqc_code=uqc,
            decimal_places=dp,
            is_active=True,
        )
        db.add(uom)
        await db.flush()
        existing_units[symbol] = uom
        units_created += 1

    # Godowns
    existing_godowns = {
        g.code: g
        for g in (
            await db.execute(select(Godown).where(Godown.company_id == company.id))
        )
        .scalars()
        .all()
    }
    godowns_created = 0
    for code, name, addr, st_code, is_def in M3_GODOWNS:
        if code in existing_godowns:
            continue
        gd = Godown(
            company_id=company.id,
            code=code,
            name=name,
            address=addr,
            state_code=st_code,
            is_default=is_def,
            is_active=True,
        )
        db.add(gd)
        await db.flush()
        existing_godowns[code] = gd
        godowns_created += 1

    # Inventory Items
    existing_items = {
        i.sku: i
        for i in (
            await db.execute(
                select(InventoryItem).where(InventoryItem.company_id == company.id)
            )
        )
        .scalars()
        .all()
    }
    items_created = 0
    for (
        sku,
        name,
        itype,
        vmethod,
        unit_sym,
        hsn_code,
        slab_code,
        sell_p,
        buy_p,
        reorder,
    ) in M3_ITEMS:
        if sku in existing_items:
            continue
        item = InventoryItem(
            company_id=company.id,
            sku=sku,
            name=name,
            item_type=itype.value,
            valuation_method=vmethod.value,
            unit_id=existing_units[unit_sym].id,
            hsn_sac_id=existing_hsn[hsn_code].id,
            default_tax_slab_id=existing_slabs[slab_code].id,
            standard_selling_price=quantize_money(sell_p),
            standard_purchase_cost=quantize_money(buy_p),
            reorder_level=quantize_money(reorder),
            is_active=True,
        )
        db.add(item)
        await db.flush()
        existing_items[sku] = item
        items_created += 1

    await db.commit()
    await bind_postgres_rls_company(db, company.id)

    # Sample Posted Invoices (created via InvoicingService ONLY if 0 invoices exist)
    existing_inv_count = int(
        (
            await db.execute(
                select(func.count(Invoice.id)).where(Invoice.company_id == company.id)
            )
        ).scalar_one()
    )
    invoices_created = 0
    if existing_inv_count == 0:
        sharda = existing_ledger_names["Sharda Metals & Cables"]
        apex = existing_ledger_names["Apex Electricals Noida"]
        deccan = existing_ledger_names["Deccan Infra Projects Mumbai"]
        main_wh = existing_godowns["MAIN-WH"]
        showroom = existing_godowns["SHOWROOM"]

        sample_invoices = [
            InvoiceCreate(
                status=InvoiceStatus.POSTED,
                invoice_type=InvoiceType.PURCHASE,
                supply_type=SupplyType.REGULAR,
                invoice_date=date(2026, 4, 5),
                party_ledger_id=sharda.id,
                place_of_supply="09",
                is_rcm=False,
                enable_round_off=True,
                supplier_invoice_no="SMC/26-27/101",
                supplier_invoice_date=date(2026, 4, 5),
                narration="Opening hardware stock inward at Noida Main Warehouse & Hathras Showroom",
                lines=[
                    InvoiceLineCreate(
                        item_id=existing_items["CWC-25"].id,
                        godown_id=main_wh.id,
                        quantity=Decimal("30.0000"),
                        unit_price=Decimal("1000.0000"),
                        batch_ref="LOT-CWC-260405",
                    ),
                    InvoiceLineCreate(
                        item_id=existing_items["SSB-10"].id,
                        godown_id=main_wh.id,
                        quantity=Decimal("80.0000"),
                        unit_price=Decimal("210.0000"),
                        batch_ref="LOT-SSB-260405",
                    ),
                    InvoiceLineCreate(
                        item_id=existing_items["BRV-15"].id,
                        godown_id=main_wh.id,
                        quantity=Decimal("20.0000"),
                        unit_price=Decimal("420.0000"),
                        batch_ref="LOT-BRV-260405",
                    ),
                    InvoiceLineCreate(
                        item_id=existing_items["HMT-01"].id,
                        godown_id=showroom.id,
                        quantity=Decimal("12.0000"),
                        unit_price=Decimal("300.0000"),
                        batch_ref="LOT-HMT-260405",
                    ),
                ],
            ),
            InvoiceCreate(
                status=InvoiceStatus.POSTED,
                invoice_type=InvoiceType.PURCHASE,
                supply_type=SupplyType.REGULAR,
                invoice_date=date(2026, 4, 12),
                party_ledger_id=sharda.id,
                place_of_supply="09",
                is_rcm=False,
                enable_round_off=True,
                supplier_invoice_no="SMC/26-27/148",
                supplier_invoice_date=date(2026, 4, 12),
                narration="Second cost batch inward for FIFO Copper Wire & Weighted-Avg Brass Valves",
                lines=[
                    InvoiceLineCreate(
                        item_id=existing_items["CWC-25"].id,
                        godown_id=main_wh.id,
                        quantity=Decimal("20.0000"),
                        unit_price=Decimal("1050.0000"),
                        batch_ref="LOT-CWC-260412",
                    ),
                    InvoiceLineCreate(
                        item_id=existing_items["BRV-15"].id,
                        godown_id=main_wh.id,
                        quantity=Decimal("20.0000"),
                        unit_price=Decimal("450.0000"),
                        batch_ref="LOT-BRV-260412",
                    ),
                ],
            ),
            InvoiceCreate(
                status=InvoiceStatus.POSTED,
                invoice_type=InvoiceType.SALES,
                supply_type=SupplyType.REGULAR,
                invoice_date=date(2026, 4, 18),
                party_ledger_id=apex.id,
                place_of_supply="09",
                is_rcm=False,
                enable_round_off=True,
                narration="Intra-state supply of Copper Wire Coils (multi-batch FIFO COGS + CGST/SGST)",
                lines=[
                    InvoiceLineCreate(
                        item_id=existing_items["CWC-25"].id,
                        godown_id=main_wh.id,
                        quantity=Decimal("35.0000"),
                        unit_price=Decimal("1450.0000"),
                        discount_pct=Decimal("2.0000"),
                    ),
                ],
            ),
            InvoiceCreate(
                status=InvoiceStatus.POSTED,
                invoice_type=InvoiceType.SALES,
                supply_type=SupplyType.REGULAR,
                invoice_date=date(2026, 4, 22),
                party_ledger_id=deccan.id,
                place_of_supply="27",
                is_rcm=False,
                enable_round_off=True,
                narration="Inter-state Maharashtra supply (Weighted Avg COGS + Site Inspection Service + IGST)",
                lines=[
                    InvoiceLineCreate(
                        item_id=existing_items["BRV-15"].id,
                        godown_id=main_wh.id,
                        quantity=Decimal("10.0000"),
                        unit_price=Decimal("650.0000"),
                    ),
                    InvoiceLineCreate(
                        item_id=existing_items["HMT-01"].id,
                        godown_id=showroom.id,
                        quantity=Decimal("5.0000"),
                        unit_price=Decimal("480.0000"),
                    ),
                    InvoiceLineCreate(
                        item_id=existing_items["SRV-INST"].id,
                        godown_id=None,
                        quantity=Decimal("1.0000"),
                        unit_price=Decimal("5000.0000"),
                    ),
                ],
            ),
        ]

        for inv_payload in sample_invoices:
            await bind_postgres_rls_company(db, company.id)
            await invoicing_service.create_invoice(
                db, inv_payload, company_id=company.id
            )
            invoices_created += 1

    return {
        "m3_ledgers_created": m3_ledgers_created,
        "slabs_created": slabs_created,
        "hsn_sac_created": hsn_created,
        "units_created": units_created,
        "godowns_created": godowns_created,
        "items_created": items_created,
        "invoices_created": invoices_created,
    }


M5_LEDGERS: list[
    tuple[str, str, str, str, DrCr, str | None, str | None, int, bool]
] = [
    ("2120", "GST Electronic Cash Ledger Payable", "GRP-DUTY", "0.0000", DrCr.CR, None, None, 0, True),
    ("2141", "TDS Payable — 194C", "GRP-DUTY", "0.0000", DrCr.CR, None, None, 0, True),
    ("2142", "TDS Payable — 194J", "GRP-DUTY", "0.0000", DrCr.CR, None, None, 0, True),
    ("2143", "TDS Payable — 194I", "GRP-DUTY", "0.0000", DrCr.CR, None, None, 0, True),
    ("2144", "TDS Payable — 194H", "GRP-DUTY", "0.0000", DrCr.CR, None, None, 0, True),
    ("2145", "TDS Payable — 194Q", "GRP-DUTY", "0.0000", DrCr.CR, None, None, 0, True),
]


async def seed_milestone5_data(
    db: AsyncSession, *, company_id: int | None = None
) -> dict[str, int]:
    """Idempotently seeds Milestone 5 GST Cash/TDS payable ledgers, vendor PANs, and default TDS sections."""
    if company_id is not None:
        company = await db.get(Company, company_id)
    else:
        company = (
            await db.execute(
                select(Company).where(Company.legal_name == SEED_COMPANY_NAME)
            )
        ).scalar_one_or_none()
    if company is None:
        raise RuntimeError("Seed company missing; run seed_dummy_company first.")

    await bind_postgres_rls_company(db, company.id)

    groups = {
        g.code: g
        for g in (
            await db.execute(
                select(AccountGroup).where(AccountGroup.company_id == company.id)
            )
        )
        .scalars()
        .all()
    }
    duty_grp = groups.get("GRP-DUTY")
    if duty_grp is None:
        raise RuntimeError("GRP-DUTY group missing; run seed_dummy_company first.")

    ledgers = list(
        (await db.execute(select(Ledger).where(Ledger.company_id == company.id)))
        .scalars()
        .all()
    )
    by_code = {l.code: l for l in ledgers}
    by_name = {l.name: l for l in ledgers}

    m5_ledgers_created = 0
    for (
        code,
        name,
        _grp,
        open_bal,
        dr_cr,
        p_gstin,
        p_state,
        c_days,
        is_sys,
    ) in M5_LEDGERS:
        if code in by_code or name in by_name:
            existing = by_code.get(code) or by_name[name]
            by_code[code] = existing
            by_name[name] = existing
            continue
        ldg = Ledger(
            company_id=company.id,
            group_id=duty_grp.id,
            code=code,
            name=name,
            opening_balance=quantize_money(open_bal),
            opening_dr_cr=dr_cr.value,
            party_gstin=p_gstin,
            party_state_code=p_state,
            credit_days=c_days,
            is_system_ledger=is_sys,
            is_active=True,
        )
        db.add(ldg)
        await db.flush()
        by_code[code] = ldg
        by_name[name] = ldg
        m5_ledgers_created += 1

    # Upgrade legacy synthetic GSTINs on already-seeded DBs to valid Mod-36 GSTINs + add synthetic PANs
    gstin_upgrades = {
        "09AAACA1111A1Z1": "09AAACA1111A1ZQ",
        "27AAACW2222B1Z2": "27AAACW2222B1ZY",
        "09AAACM3333C1Z3": "09AAACM3333C1ZY",
        "07AAACK4444D1Z4": "07AAACK4444D1ZW",
    }
    party_updates: dict[str, tuple[str | None, str, str]] = {
        "1101": ("09AAACA1111A1ZQ", "AAACA1111A", DeducteeType.COMPANY_OTHER.value),
        "1102": ("27AAACW2222B1ZY", "AAACW2222B", DeducteeType.COMPANY_OTHER.value),
        "1111": ("09AAACT0001A1ZC", "AAACT0001A", DeducteeType.COMPANY_OTHER.value),
        "1112": ("27AAACT0002B1ZB", "AAACT0002B", DeducteeType.COMPANY_OTHER.value),
        "2001": ("09AAACM3333C1ZY", "AAACM3333C", DeducteeType.COMPANY_OTHER.value),
        "2002": ("07AAACK4444D1ZW", "AAACK4444D", DeducteeType.COMPANY_OTHER.value),
        "2011": ("09AAACT0003C1Z6", "AAACT0003C", DeducteeType.COMPANY_OTHER.value),
    }
    for code, (valid_gstin, pan, d_type) in party_updates.items():
        ldg = by_code.get(code)
        if ldg is not None:
            if valid_gstin and ldg.party_gstin != valid_gstin:
                ldg.party_gstin = valid_gstin
            if not ldg.party_pan:
                ldg.party_pan = pan
            if not ldg.deductee_type:
                ldg.deductee_type = d_type

    # Keep party_gstin_snapshot valid on previously seeded sample invoices if any used legacy placeholder strings
    for old_g, new_g in gstin_upgrades.items():
        inv_rows = list(
            (
                await db.execute(
                    select(Invoice).where(
                        Invoice.company_id == company.id,
                        Invoice.party_gstin_snapshot == old_g,
                    )
                )
            )
            .scalars()
            .all()
        )
        for inv in inv_rows:
            inv.party_gstin_snapshot = new_g

    await db.flush()

    eff_date = date(2026, 4, 1)
    existing_sections = {
        (s.section_code, s.effective_from): s
        for s in (
            await db.execute(
                select(TdsSection).where(TdsSection.company_id == company.id)
            )
        )
        .scalars()
        .all()
    }

    tds_specs = [
        ("194C", "Payments to Contractors & Sub-Contractors", "1.0000", "2.0000", "20.0000", "30000.0000", "100000.0000", TdsThresholdBasis.CUMULATIVE_FULL, "TDS Payable — 194C"),
        ("194J(a)", "Fees for Technical Services / Call Centre", "2.0000", "2.0000", "20.0000", "0.0000", "30000.0000", TdsThresholdBasis.CUMULATIVE_FULL, "TDS Payable — 194J"),
        ("194J(b)", "Fees for Professional Services / Royalty", "10.0000", "10.0000", "20.0000", "0.0000", "30000.0000", TdsThresholdBasis.CUMULATIVE_FULL, "TDS Payable — 194J"),
        ("194I(b)", "Rent — Land, Building or Furniture", "10.0000", "10.0000", "20.0000", "0.0000", "240000.0000", TdsThresholdBasis.CUMULATIVE_FULL, "TDS Payable — 194I"),
        ("194H", "Commission or Brokerage", "2.0000", "2.0000", "20.0000", "0.0000", "15000.0000", TdsThresholdBasis.CUMULATIVE_FULL, "TDS Payable — 194H"),
        ("194Q", "Purchase of Goods > Rs 50 Lakh Aggregate", "0.1000", "0.1000", "5.0000", "0.0000", "5000000.0000", TdsThresholdBasis.EXCESS_ONLY, "TDS Payable — 194Q"),
    ]
    tds_sections_created = 0
    sections_by_code: dict[str, TdsSection] = {
        s.section_code: s for s in existing_sections.values()
    }
    for (
        s_code,
        desc,
        r_ind,
        r_co,
        r_nopan,
        s_thresh,
        a_thresh,
        basis,
        ldg_name,
    ) in tds_specs:
        if (s_code, eff_date) in existing_sections:
            existing_sec = existing_sections[(s_code, eff_date)]
            if s_code == "194Q" and existing_sec.rate_no_pan != quantize_money(r_nopan):
                existing_sec.rate_no_pan = quantize_money(r_nopan)
            continue
        sec = TdsSection(
            company_id=company.id,
            section_code=s_code,
            description=desc,
            rate_individual_huf=quantize_money(r_ind),
            rate_company_other=quantize_money(r_co),
            rate_no_pan=quantize_money(r_nopan),
            single_txn_threshold=quantize_money(s_thresh),
            annual_agg_threshold=quantize_money(a_thresh),
            threshold_basis=basis.value,
            tds_payable_ledger_id=by_name[ldg_name].id,
            effective_from=eff_date,
            effective_to=None,
            is_active=True,
        )
        db.add(sec)
        await db.flush()
        sections_by_code[s_code] = sec
        tds_sections_created += 1

    # Assign helpful default TDS sections on vendor ledgers if unset
    if "2002" in by_code and by_code["2002"].default_tds_section_id is None and "194C" in sections_by_code:
        by_code["2002"].default_tds_section_id = sections_by_code["194C"].id
    if "2001" in by_code and by_code["2001"].default_tds_section_id is None and "194Q" in sections_by_code:
        by_code["2001"].default_tds_section_id = sections_by_code["194Q"].id

    await db.commit()
    return {
        "m5_ledgers_created": m5_ledgers_created,
        "tds_sections_created": tds_sections_created,
    }


async def seed_second_indian_company(db: AsyncSession) -> dict[str, int]:
    """Idempotently seeds Deccan Precision Components Pvt. Ltd. (Maharashtra · 27, FY 2026-27)."""
    company = (
        await db.execute(
            select(Company).where(
                Company.legal_name == SECOND_COMPANY_NAME,
                Company.is_active.is_(True),
            )
        )
    ).scalar_one_or_none()
    second_created = 0

    if company is None:
        boot = await bootstrap_indian_company(
            db,
            CompanyCreateRequest(
                name=SECOND_COMPANY_NAME,
                legal_name=SECOND_COMPANY_NAME,
                gstin=SECOND_COMPANY_GSTIN,
                state_code="27",
                fy_start_year=2026,
                address="Plot B-14, Bhosari MIDC Industrial Area, Pune, Maharashtra 411026",
            ),
            commit=False,
        )
        company = await db.get(Company, boot.id)
        assert company is not None
        second_created = 1

    await bind_postgres_rls_company(db, company.id)

    fy = (
        await db.execute(
            select(FiscalYear).where(
                FiscalYear.company_id == company.id,
                FiscalYear.label == SEED_FY_LABEL,
            )
        )
    ).scalar_one()

    groups_by_code = {
        g.code: g
        for g in (
            await db.execute(
                select(AccountGroup).where(AccountGroup.company_id == company.id)
            )
        )
        .scalars()
        .all()
    }
    existing_ledgers = {
        l.code: l
        for l in (
            await db.execute(select(Ledger).where(Ledger.company_id == company.id))
        )
        .scalars()
        .all()
    }

    sahyadri_gstin = "27AAACS5678G1Z" + compute_gstin_check_char("27AAACS5678G1Z")
    pune_alloy_gstin = "27AAACP9012H1Z" + compute_gstin_check_char("27AAACP9012H1Z")

    second_ledgers = [
        ("1010", "ICICI Bank Current A/c", "GRP-BANK", DrCr.DR, None, None, 0, True),
        ("1101", "Sahyadri Auto Systems Pvt. Ltd.", "GRP-DEBT", DrCr.DR, sahyadri_gstin, "27", 30, False),
        ("2001", "Pune Alloy Steels", "GRP-CRED", DrCr.CR, pune_alloy_gstin, "27", 30, False),
        ("5201", "CNC Power & Factory Rent", "GRP-IEXP", DrCr.DR, None, None, 0, False),
    ]
    ledgers_added = 0
    for code, name, grp_code, dr_cr, gstin, state_c, cdays, is_sys in second_ledgers:
        if code in existing_ledgers:
            continue
        ldg = Ledger(
            company_id=company.id,
            group_id=groups_by_code[grp_code].id,
            code=code,
            name=name,
            opening_balance=ZERO,
            opening_dr_cr=dr_cr.value,
            party_gstin=gstin,
            party_state_code=state_c,
            credit_days=cdays,
            is_system_ledger=is_sys,
            is_active=True,
        )
        db.add(ldg)
        await db.flush()
        existing_ledgers[code] = ldg
        ledgers_added += 1

    icici_ledger = existing_ledgers["1010"]
    existing_bank = (
        await db.execute(
            select(BankAccount).where(
                BankAccount.company_id == company.id,
                BankAccount.ledger_id == icici_ledger.id,
            )
        )
    ).scalar_one_or_none()
    if existing_bank is None:
        db.add(
            BankAccount(
                company_id=company.id,
                ledger_id=icici_ledger.id,
                bank_name="ICICI Bank",
                account_holder_name=SECOND_COMPANY_NAME,
                account_number_masked="XXXXXX7712",
                ifsc_or_routing_code="ICIC0000142",
                currency_code="INR",
                default_csv_preset=CsvPreset.ICICI.value,
                is_active=True,
            )
        )
        await db.flush()

    existing_vnos = set(
        (
            await db.execute(
                select(Voucher.voucher_number).where(Voucher.company_id == company.id)
            )
        )
        .scalars()
        .all()
    )
    sample_vouchers = [
        {
            "voucher_number": "RCP/26-27/0001",
            "voucher_type": VoucherType.RECEIPT,
            "voucher_date": date(2026, 10, 4),
            "reference_no": "DECCAN-CAP-01",
            "narration": "Promoter equity capital infusion into ICICI Bank Current A/c",
            "lines": [
                ("1010", "2500000.0000", "0.0000", "Equity capital received"),
                ("3001", "0.0000", "2500000.0000", "Issued share capital"),
            ],
        },
        {
            "voucher_number": "PUR/26-27/0001",
            "voucher_type": VoucherType.PURCHASE,
            "voucher_date": date(2026, 10, 10),
            "reference_no": "PAS/26/401",
            "narration": "Alloy steel billets from Pune Alloy Steels (CGST 9% + SGST 9%)",
            "lines": [
                ("5010", "400000.0000", "0.0000", "Taxable steel billet purchase"),
                ("2121", "36000.0000", "0.0000", "Input CGST @ 9%"),
                ("2122", "36000.0000", "0.0000", "Input SGST @ 9%"),
                ("2001", "0.0000", "472000.0000", "Payable to Pune Alloy Steels"),
            ],
        },
        {
            "voucher_number": "SAL/26-27/0001",
            "voucher_type": VoucherType.SALES,
            "voucher_date": date(2026, 10, 16),
            "reference_no": "SAS-PO-708",
            "narration": "CNC machined hubs to Sahyadri Auto Systems (CGST 9% + SGST 9%)",
            "lines": [
                ("1101", "590000.0000", "0.0000", "Receivable from Sahyadri Auto"),
                ("4010", "0.0000", "500000.0000", "Taxable precision components"),
                ("2131", "0.0000", "45000.0000", "Output CGST @ 9%"),
                ("2132", "0.0000", "45000.0000", "Output SGST @ 9%"),
            ],
        },
        {
            "voucher_number": "PAY/26-27/0001",
            "voucher_type": VoucherType.PAYMENT,
            "voucher_date": date(2026, 10, 22),
            "reference_no": "ICICH26295001",
            "narration": "Factory rent & power payment via ICICI NEFT",
            "lines": [
                ("5201", "85000.0000", "0.0000", "Bhosari MIDC unit rent & power"),
                ("1010", "0.0000", "85000.0000", "Paid via ICICI Current A/c"),
            ],
        },
    ]

    vouchers_added = 0
    for vdef in sample_vouchers:
        if vdef["voucher_number"] in existing_vnos:
            continue
        v_lines = [
            VoucherLine(
                ledger_id=existing_ledgers[code].id,
                debit_amount=quantize_money(dr),
                credit_amount=quantize_money(cr),
                line_narration=desc,
            )
            for code, dr, cr, desc in vdef["lines"]
        ]
        v_orm = Voucher(
            company_id=company.id,
            fiscal_year_id=fy.id,
            voucher_number=vdef["voucher_number"],
            voucher_type=vdef["voucher_type"].value,
            voucher_date=vdef["voucher_date"],
            reference_no=vdef["reference_no"],
            narration=vdef["narration"],
            status=VoucherStatus.DRAFT.value,
            lines=v_lines,
        )
        db.add(v_orm)
        await db.flush()
        v_orm.status = VoucherStatus.POSTED.value
        await db.flush()
        vouchers_added += 1

    # Sync VoucherSequence counters for second company
    for vtype in (VoucherType.RECEIPT.value, VoucherType.PURCHASE.value, VoucherType.SALES.value, VoucherType.PAYMENT.value):
        seq_row = (
            await db.execute(
                select(VoucherSequence).where(
                    VoucherSequence.company_id == company.id,
                    VoucherSequence.fiscal_year_id == fy.id,
                    VoucherSequence.voucher_type == vtype,
                )
            )
        ).scalar_one_or_none()
        if seq_row is None:
            db.add(
                VoucherSequence(
                    company_id=company.id,
                    fiscal_year_id=fy.id,
                    voucher_type=vtype,
                    last_value=1,
                )
            )

    await ensure_seed_users_and_memberships(db, [company.id])
    await db.commit()
    return {
        "second_company_id": company.id,
        "second_company_created": second_created,
        "second_company_ledgers": ledgers_added,
        "second_company_vouchers": vouchers_added,
    }


async def seed_demo_data(db: AsyncSession) -> dict[str, int]:
    """Full synthetic portfolio sandbox seed (Bharat Hardware + Deccan Precision + demo/admin users)."""
    return await seed_dummy_company(
        db,
        include_milestone3=True,
        include_milestone5=True,
        include_second_company=True,
    )


async def _main() -> None:
    async with AsyncSessionLocal() as session:
        summary = await seed_dummy_company(
            session,
            include_milestone3=True,
            include_milestone5=True,
            include_second_company=True,
        )
    print(
        f"Seeded {SEED_COMPANY_NAME} ({SEED_FY_LABEL}): "
        f"groups_created={summary['groups_created']}, "
        f"ledgers_created={summary['ledgers_created']}, "
        f"vouchers_created={summary['vouchers_created']}, "
        f"bank_accounts={summary['bank_accounts_created']}, "
        f"m3_ledgers={summary['m3_ledgers_created']}, "
        f"slabs={summary['slabs_created']}, "
        f"hsn_sac={summary['hsn_sac_created']}, "
        f"units={summary['units_created']}, "
        f"godowns={summary['godowns_created']}, "
        f"items={summary['items_created']}, "
        f"invoices={summary['invoices_created']}, "
        f"m5_ledgers={summary.get('m5_ledgers_created', 0)}, "
        f"tds_sections={summary.get('tds_sections_created', 0)}, "
        f"second_company_created={summary.get('second_company_created', 0)}, "
        f"second_company_vouchers={summary.get('second_company_vouchers', 0)}"
    )


if __name__ == "__main__":
    asyncio.run(_main())
