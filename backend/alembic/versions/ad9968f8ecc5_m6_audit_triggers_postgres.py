"""m6_audit_triggers_postgres

Revision ID: ad9968f8ecc5
Revises: 7232e7603021
Create Date: 2026-12-03 00:18:02.573137
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op


revision: str = 'ad9968f8ecc5'
down_revision: Union[str, Sequence[str], None] = '7232e7603021'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

POSTGRES_FUNCTIONS: tuple[tuple[str, str], ...] = (
    (
        "fn_lp_audit_logs_append_only",
        """
        CREATE OR REPLACE FUNCTION fn_lp_audit_logs_append_only()
        RETURNS TRIGGER LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'MCA Rule 3(1): audit_logs is strictly append-only';
        END;
        $$;
        """,
    ),
    (
        "fn_lp_vouchers_no_direct_posted",
        """
        CREATE OR REPLACE FUNCTION fn_lp_vouchers_no_direct_posted()
        RETURNS TRIGGER LANGUAGE plpgsql AS $$
        BEGIN
            IF NEW.status = 'POSTED' THEN
                RAISE EXCEPTION 'ck_vouchers_posted_balanced: insert as DRAFT then post';
            END IF;
            RETURN NEW;
        END;
        $$;
        """,
    ),
    (
        "fn_lp_vouchers_post_balanced",
        """
        CREATE OR REPLACE FUNCTION fn_lp_vouchers_post_balanced()
        RETURNS TRIGGER LANGUAGE plpgsql AS $$
        DECLARE
            v_count BIGINT;
            v_dr NUMERIC(18, 4);
            v_cr NUMERIC(18, 4);
        BEGIN
            IF NEW.status = 'POSTED' AND OLD.status <> 'POSTED' THEN
                SELECT COUNT(*), COALESCE(SUM(debit_amount), 0), COALESCE(SUM(credit_amount), 0)
                INTO v_count, v_dr, v_cr
                FROM voucher_lines
                WHERE voucher_id = NEW.id;

                IF v_count < 2 OR v_dr <= 0 OR v_dr <> v_cr THEN
                    RAISE EXCEPTION 'ck_vouchers_posted_balanced: SUM(Dr) <> SUM(Cr)';
                END IF;
            END IF;
            RETURN NEW;
        END;
        $$;
        """,
    ),
    (
        "fn_lp_vouchers_no_unpost",
        """
        CREATE OR REPLACE FUNCTION fn_lp_vouchers_no_unpost()
        RETURNS TRIGGER LANGUAGE plpgsql AS $$
        BEGIN
            IF OLD.status = 'POSTED'
               AND NEW.status NOT IN ('POSTED', 'CANCELLED')
               AND NOT (NEW.status = 'DRAFT' AND NEW.version_seq = OLD.version_seq + 1) THEN
                RAISE EXCEPTION 'posted voucher may only move to CANCELLED';
            END IF;
            RETURN NEW;
        END;
        $$;
        """,
    ),
    (
        "fn_lp_vouchers_no_delete_posted",
        """
        CREATE OR REPLACE FUNCTION fn_lp_vouchers_no_delete_posted()
        RETURNS TRIGGER LANGUAGE plpgsql AS $$
        BEGIN
            IF OLD.status IN ('POSTED', 'CANCELLED') THEN
                RAISE EXCEPTION 'Cannot delete POSTED or CANCELLED voucher';
            END IF;
            RETURN OLD;
        END;
        $$;
        """,
    ),
    (
        "fn_lp_vouchers_cancelled_immutable",
        """
        CREATE OR REPLACE FUNCTION fn_lp_vouchers_cancelled_immutable()
        RETURNS TRIGGER LANGUAGE plpgsql AS $$
        BEGIN
            IF OLD.status = 'CANCELLED' THEN
                RAISE EXCEPTION 'CANCELLED voucher is immutable';
            END IF;
            RETURN NEW;
        END;
        $$;
        """,
    ),
    (
        "fn_lp_vouchers_posted_header_immutable",
        """
        CREATE OR REPLACE FUNCTION fn_lp_vouchers_posted_header_immutable()
        RETURNS TRIGGER LANGUAGE plpgsql AS $$
        BEGIN
            IF OLD.status = 'POSTED' AND NOT (
                (
                    NEW.status = 'CANCELLED'
                    AND NEW.company_id = OLD.company_id
                    AND NEW.fiscal_year_id = OLD.fiscal_year_id
                    AND NEW.voucher_number = OLD.voucher_number
                    AND NEW.voucher_type = OLD.voucher_type
                    AND NEW.voucher_date = OLD.voucher_date
                    AND COALESCE(NEW.reversed_voucher_id, -1) = COALESCE(OLD.reversed_voucher_id, -1)
                )
                OR (
                    NEW.version_seq = OLD.version_seq + 1
                    AND NEW.status IN ('POSTED', 'DRAFT')
                    AND NEW.company_id = OLD.company_id
                    AND NEW.fiscal_year_id = OLD.fiscal_year_id
                    AND NEW.voucher_number = OLD.voucher_number
                    AND NEW.voucher_type = OLD.voucher_type
                    AND COALESCE(NEW.reversed_voucher_id, -1) = COALESCE(OLD.reversed_voucher_id, -1)
                )
            ) THEN
                RAISE EXCEPTION 'POSTED voucher header is immutable except audited edit or status->CANCELLED';
            END IF;
            RETURN NEW;
        END;
        $$;
        """,
    ),
    (
        "fn_lp_voucher_lines_immutable",
        """
        CREATE OR REPLACE FUNCTION fn_lp_voucher_lines_immutable()
        RETURNS TRIGGER LANGUAGE plpgsql AS $$
        DECLARE
            v_vid INTEGER;
            v_status TEXT;
        BEGIN
            IF TG_OP = 'INSERT' THEN
                v_vid := NEW.voucher_id;
            ELSE
                v_vid := OLD.voucher_id;
            END IF;

            SELECT status INTO v_status FROM vouchers WHERE id = v_vid;
            IF v_status IN ('POSTED', 'CANCELLED') THEN
                RAISE EXCEPTION 'voucher_lines immutable once posted';
            END IF;

            IF TG_OP = 'DELETE' THEN
                RETURN OLD;
            END IF;
            RETURN NEW;
        END;
        $$;
        """,
    ),
)

POSTGRES_TRIGGER_SPECS: tuple[tuple[str, str, str], ...] = (
    (
        "trg_audit_logs_no_update",
        "audit_logs",
        "CREATE TRIGGER trg_audit_logs_no_update BEFORE UPDATE ON audit_logs "
        "FOR EACH ROW EXECUTE FUNCTION fn_lp_audit_logs_append_only();",
    ),
    (
        "trg_audit_logs_no_delete",
        "audit_logs",
        "CREATE TRIGGER trg_audit_logs_no_delete BEFORE DELETE ON audit_logs "
        "FOR EACH ROW EXECUTE FUNCTION fn_lp_audit_logs_append_only();",
    ),
    (
        "trg_vouchers_no_direct_posted",
        "vouchers",
        "CREATE TRIGGER trg_vouchers_no_direct_posted BEFORE INSERT ON vouchers "
        "FOR EACH ROW EXECUTE FUNCTION fn_lp_vouchers_no_direct_posted();",
    ),
    (
        "trg_vouchers_post_balanced",
        "vouchers",
        "CREATE TRIGGER trg_vouchers_post_balanced BEFORE UPDATE OF status ON vouchers "
        "FOR EACH ROW EXECUTE FUNCTION fn_lp_vouchers_post_balanced();",
    ),
    (
        "trg_vouchers_no_unpost",
        "vouchers",
        "CREATE TRIGGER trg_vouchers_no_unpost BEFORE UPDATE OF status ON vouchers "
        "FOR EACH ROW EXECUTE FUNCTION fn_lp_vouchers_no_unpost();",
    ),
    (
        "trg_vouchers_no_delete_posted",
        "vouchers",
        "CREATE TRIGGER trg_vouchers_no_delete_posted BEFORE DELETE ON vouchers "
        "FOR EACH ROW EXECUTE FUNCTION fn_lp_vouchers_no_delete_posted();",
    ),
    (
        "trg_vouchers_cancelled_immutable",
        "vouchers",
        "CREATE TRIGGER trg_vouchers_cancelled_immutable BEFORE UPDATE ON vouchers "
        "FOR EACH ROW EXECUTE FUNCTION fn_lp_vouchers_cancelled_immutable();",
    ),
    (
        "trg_vouchers_posted_header_immutable",
        "vouchers",
        "CREATE TRIGGER trg_vouchers_posted_header_immutable BEFORE UPDATE ON vouchers "
        "FOR EACH ROW EXECUTE FUNCTION fn_lp_vouchers_posted_header_immutable();",
    ),
    (
        "trg_voucher_lines_immutable_insert",
        "voucher_lines",
        "CREATE TRIGGER trg_voucher_lines_immutable_insert BEFORE INSERT ON voucher_lines "
        "FOR EACH ROW EXECUTE FUNCTION fn_lp_voucher_lines_immutable();",
    ),
    (
        "trg_voucher_lines_immutable_update",
        "voucher_lines",
        "CREATE TRIGGER trg_voucher_lines_immutable_update BEFORE UPDATE ON voucher_lines "
        "FOR EACH ROW EXECUTE FUNCTION fn_lp_voucher_lines_immutable();",
    ),
    (
        "trg_voucher_lines_immutable_delete",
        "voucher_lines",
        "CREATE TRIGGER trg_voucher_lines_immutable_delete BEFORE DELETE ON voucher_lines "
        "FOR EACH ROW EXECUTE FUNCTION fn_lp_voucher_lines_immutable();",
    ),
)


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return

    for _fn_name, fn_sql in POSTGRES_FUNCTIONS:
        op.execute(fn_sql)

    for trg_name, tbl_name, trg_sql in POSTGRES_TRIGGER_SPECS:
        op.execute(f"DROP TRIGGER IF EXISTS {trg_name} ON {tbl_name};")
        op.execute(trg_sql)


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return

    for trg_name, tbl_name, _trg_sql in reversed(POSTGRES_TRIGGER_SPECS):
        op.execute(f"DROP TRIGGER IF EXISTS {trg_name} ON {tbl_name};")

    for fn_name, _fn_sql in reversed(POSTGRES_FUNCTIONS):
        op.execute(f"DROP FUNCTION IF EXISTS {fn_name}();")
