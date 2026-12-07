"""m8_postgres_rls_and_indexes

Revision ID: c4e91f8a2b10
Revises: 265bf0a8be45
Create Date: 2026-12-07 20:50:00.000000
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "c4e91f8a2b10"
down_revision: Union[str, Sequence[str], None] = "265bf0a8be45"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# All 27 tenant tables carrying a direct company_id column
DIRECT_TENANT_TABLES: tuple[str, ...] = (
    "fiscal_years",
    "account_groups",
    "ledgers",
    "vouchers",
    "voucher_sequences",
    "audit_logs",
    "gst_tax_slabs",
    "hsn_sac_codes",
    "gst_portal_snapshots",
    "gstr2a_records",
    "import_mapping_presets",
    "units_of_measure",
    "godowns",
    "inventory_items",
    "inventory_lots",
    "stock_movements",
    "fifo_lot_allocations",
    "invoices",
    "bank_accounts",
    "bank_statement_lines",
    "reconciliation_matches",
    "gstr2b_records",
    "tds_sections",
    "tds_deductions",
    "categorization_rules",
    "recurring_templates",
    "ocr_documents",
)

# Child tables isolated through parent FK -> company_id
CHILD_TENANT_TABLES: tuple[tuple[str, str, str], ...] = (
    ("voucher_lines", "vouchers", "voucher_id"),
    ("invoice_lines", "invoices", "invoice_id"),
)


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return

    for table in DIRECT_TENANT_TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY;")
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation ON {table};")
        op.execute(
            f"""
            CREATE POLICY tenant_isolation ON {table}
              USING (company_id = NULLIF(current_setting('app.current_company_id', true), '')::bigint)
              WITH CHECK (company_id = NULLIF(current_setting('app.current_company_id', true), '')::bigint);
            """
        )

    for child_table, parent_table, parent_fk in CHILD_TENANT_TABLES:
        op.execute(f"ALTER TABLE {child_table} ENABLE ROW LEVEL SECURITY;")
        op.execute(f"ALTER TABLE {child_table} FORCE ROW LEVEL SECURITY;")
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation ON {child_table};")
        op.execute(
            f"""
            CREATE POLICY tenant_isolation ON {child_table}
              USING (
                EXISTS (
                  SELECT 1 FROM {parent_table} p
                  WHERE p.id = {child_table}.{parent_fk}
                    AND p.company_id = NULLIF(current_setting('app.current_company_id', true), '')::bigint
                )
              )
              WITH CHECK (
                EXISTS (
                  SELECT 1 FROM {parent_table} p
                  WHERE p.id = {child_table}.{parent_fk}
                    AND p.company_id = NULLIF(current_setting('app.current_company_id', true), '')::bigint
                )
              );
            """
        )

    op.execute("REVOKE UPDATE, DELETE, TRUNCATE ON audit_logs FROM PUBLIC;")


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return

    for child_table, _parent_table, _parent_fk in reversed(CHILD_TENANT_TABLES):
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation ON {child_table};")
        op.execute(f"ALTER TABLE {child_table} NO FORCE ROW LEVEL SECURITY;")
        op.execute(f"ALTER TABLE {child_table} DISABLE ROW LEVEL SECURITY;")

    for table in reversed(DIRECT_TENANT_TABLES):
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation ON {table};")
        op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY;")
        op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY;")
