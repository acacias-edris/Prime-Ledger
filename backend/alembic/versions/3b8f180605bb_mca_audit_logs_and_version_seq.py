"""mca_audit_logs_and_version_seq

Revision ID: 3b8f180605bb
Revises: e39630dc6723
Create Date: 2026-12-02 20:37:31.517985
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = '3b8f180605bb'
down_revision: Union[str, Sequence[str], None] = 'e39630dc6723'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_VOUCHER_BALANCE_PREDICATE = """(
  (SELECT COUNT(*) FROM voucher_lines WHERE voucher_id = NEW.id) < 2 OR
  (SELECT COALESCE(SUM(debit_amount),0) FROM voucher_lines WHERE voucher_id = NEW.id) <= 0 OR
  (SELECT COALESCE(SUM(debit_amount),0) FROM voucher_lines WHERE voucher_id = NEW.id) <>
  (SELECT COALESCE(SUM(credit_amount),0) FROM voucher_lines WHERE voucher_id = NEW.id))"""

_SQLITE_AUDIT_TRIGGERS = (
    "CREATE TRIGGER trg_audit_logs_no_update BEFORE UPDATE ON audit_logs "
    "BEGIN SELECT RAISE(ABORT, 'MCA Rule 3(1): audit_logs is strictly append-only'); END;",
    "CREATE TRIGGER trg_audit_logs_no_delete BEFORE DELETE ON audit_logs "
    "BEGIN SELECT RAISE(ABORT, 'MCA Rule 3(1): audit_logs is strictly append-only'); END;",
)

_SQLITE_VOUCHER_TRIGGERS_V2 = [
    """CREATE TRIGGER trg_vouchers_no_direct_posted BEFORE INSERT ON vouchers
       WHEN NEW.status = 'POSTED'
       BEGIN SELECT RAISE(ABORT, 'ck_vouchers_posted_balanced: insert as DRAFT then post'); END""",
    f"""CREATE TRIGGER trg_vouchers_post_balanced BEFORE UPDATE OF status ON vouchers
       WHEN NEW.status = 'POSTED' AND OLD.status <> 'POSTED' AND {_VOUCHER_BALANCE_PREDICATE}
       BEGIN SELECT RAISE(ABORT, 'ck_vouchers_posted_balanced: SUM(Dr) <> SUM(Cr)'); END""",
    """CREATE TRIGGER trg_vouchers_no_unpost BEFORE UPDATE OF status ON vouchers
       WHEN OLD.status = 'POSTED' AND NEW.status NOT IN ('POSTED','CANCELLED')
         AND NOT (NEW.status = 'DRAFT' AND NEW.version_seq = OLD.version_seq + 1)
       BEGIN SELECT RAISE(ABORT, 'posted voucher may only move to CANCELLED'); END""",
    """CREATE TRIGGER trg_vouchers_no_delete_posted BEFORE DELETE ON vouchers
       WHEN OLD.status IN ('POSTED', 'CANCELLED')
       BEGIN SELECT RAISE(ABORT, 'Cannot delete POSTED or CANCELLED voucher'); END""",
    """CREATE TRIGGER trg_vouchers_cancelled_immutable BEFORE UPDATE ON vouchers
       WHEN OLD.status = 'CANCELLED'
       BEGIN SELECT RAISE(ABORT, 'CANCELLED voucher is immutable'); END""",
    """CREATE TRIGGER trg_vouchers_posted_header_immutable BEFORE UPDATE ON vouchers
       WHEN OLD.status = 'POSTED' AND NOT (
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
       )
       BEGIN SELECT RAISE(ABORT, 'POSTED voucher header is immutable except audited edit or status->CANCELLED'); END""",
] + [
    f"""CREATE TRIGGER trg_voucher_lines_immutable_{ev.lower()} BEFORE {ev} ON voucher_lines
        WHEN (SELECT status FROM vouchers WHERE id = {ref}.voucher_id) IN ('POSTED','CANCELLED')
        BEGIN SELECT RAISE(ABORT, 'voucher_lines immutable once posted'); END"""
    for ev, ref in (("INSERT", "NEW"), ("UPDATE", "OLD"), ("DELETE", "OLD"))
]

_SQLITE_VOUCHER_TRIGGERS_LEGACY = [
    """CREATE TRIGGER trg_vouchers_no_direct_posted BEFORE INSERT ON vouchers
       WHEN NEW.status = 'POSTED'
       BEGIN SELECT RAISE(ABORT, 'ck_vouchers_posted_balanced: insert as DRAFT then post'); END""",
    f"""CREATE TRIGGER trg_vouchers_post_balanced BEFORE UPDATE OF status ON vouchers
       WHEN NEW.status = 'POSTED' AND OLD.status <> 'POSTED' AND {_VOUCHER_BALANCE_PREDICATE}
       BEGIN SELECT RAISE(ABORT, 'ck_vouchers_posted_balanced: SUM(Dr) <> SUM(Cr)'); END""",
    """CREATE TRIGGER trg_vouchers_no_unpost BEFORE UPDATE OF status ON vouchers
       WHEN OLD.status = 'POSTED' AND NEW.status NOT IN ('POSTED','CANCELLED')
       BEGIN SELECT RAISE(ABORT, 'posted voucher may only move to CANCELLED'); END""",
    """CREATE TRIGGER trg_vouchers_no_delete_posted BEFORE DELETE ON vouchers
       WHEN OLD.status IN ('POSTED', 'CANCELLED')
       BEGIN SELECT RAISE(ABORT, 'Cannot delete POSTED or CANCELLED voucher'); END""",
    """CREATE TRIGGER trg_vouchers_cancelled_immutable BEFORE UPDATE ON vouchers
       WHEN OLD.status = 'CANCELLED'
       BEGIN SELECT RAISE(ABORT, 'CANCELLED voucher is immutable'); END""",
    """CREATE TRIGGER trg_vouchers_posted_header_immutable BEFORE UPDATE ON vouchers
       WHEN OLD.status = 'POSTED' AND (
         NEW.status <> 'CANCELLED'
         OR NEW.company_id <> OLD.company_id
         OR NEW.fiscal_year_id <> OLD.fiscal_year_id
         OR NEW.voucher_number <> OLD.voucher_number
         OR NEW.voucher_type <> OLD.voucher_type
         OR NEW.voucher_date <> OLD.voucher_date
         OR COALESCE(NEW.reversed_voucher_id, -1) <> COALESCE(OLD.reversed_voucher_id, -1)
       )
       BEGIN SELECT RAISE(ABORT, 'POSTED voucher header is immutable except status->CANCELLED'); END""",
] + [
    f"""CREATE TRIGGER trg_voucher_lines_immutable_{ev.lower()} BEFORE {ev} ON voucher_lines
        WHEN (SELECT status FROM vouchers WHERE id = {ref}.voucher_id) IN ('POSTED','CANCELLED')
        BEGIN SELECT RAISE(ABORT, 'voucher_lines immutable once posted'); END"""
    for ev, ref in (("INSERT", "NEW"), ("UPDATE", "OLD"), ("DELETE", "OLD"))
]

_SQLITE_VOUCHER_TRIGGER_NAMES = (
    "trg_vouchers_no_direct_posted",
    "trg_vouchers_post_balanced",
    "trg_vouchers_no_unpost",
    "trg_vouchers_no_delete_posted",
    "trg_vouchers_cancelled_immutable",
    "trg_vouchers_posted_header_immutable",
    "trg_voucher_lines_immutable_insert",
    "trg_voucher_lines_immutable_update",
    "trg_voucher_lines_immutable_delete",
)


def _drop_sqlite_voucher_triggers() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "sqlite":
        for name in _SQLITE_VOUCHER_TRIGGER_NAMES:
            op.execute(f"DROP TRIGGER IF EXISTS {name}")


def _install_sqlite_voucher_triggers(stmts: list[str]) -> None:
    bind = op.get_bind()
    if bind.dialect.name == "sqlite":
        for name in _SQLITE_VOUCHER_TRIGGER_NAMES:
            op.execute(f"DROP TRIGGER IF EXISTS {name}")
        for stmt in stmts:
            op.execute(stmt)


def upgrade() -> None:
    op.create_table(
        'audit_logs',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('audit_uuid', sa.String(length=36), nullable=False),
        sa.Column('company_id', sa.Integer(), nullable=False),
        sa.Column('entity_type', sa.String(length=40), nullable=False),
        sa.Column('entity_id', sa.Integer(), nullable=False),
        sa.Column('entity_ref', sa.String(length=64), nullable=False),
        sa.Column('version_seq', sa.Integer(), nullable=False),
        sa.Column('action_type', sa.String(length=16), nullable=False),
        sa.Column('actor_name', sa.String(length=120), server_default='System / Local Admin', nullable=False),
        sa.Column('edit_reason', sa.String(length=255), nullable=True),
        sa.Column('effective_date', sa.Date(), nullable=True),
        sa.Column('logged_at_utc', sa.DateTime(timezone=True), nullable=False),
        sa.Column('before_json', sa.Text(), nullable=True),
        sa.Column('after_json', sa.Text(), nullable=False),
        sa.Column('field_diffs_json', sa.Text(), server_default='[]', nullable=False),
        sa.Column('prev_record_hash', sa.String(length=64), nullable=False),
        sa.Column('record_hash', sa.String(length=64), nullable=False),
        sa.CheckConstraint("action_type IN ('CREATE','UPDATE','CANCEL','LOCK','RECLASSIFY')", name=op.f('ck_audit_logs_valid_action_type')),
        sa.CheckConstraint('version_seq >= 1', name=op.f('ck_audit_logs_version_seq_positive')),
        sa.ForeignKeyConstraint(['company_id'], ['companies.id'], name=op.f('fk_audit_logs_company_id_companies'), ondelete='RESTRICT'),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_audit_logs')),
        sa.UniqueConstraint('audit_uuid', name=op.f('uq_audit_logs_audit_uuid')),
        sa.UniqueConstraint('company_id', 'entity_type', 'entity_id', 'version_seq', name='uq_audit_logs_entity_ver'),
    )
    with op.batch_alter_table('audit_logs', schema=None) as batch_op:
        batch_op.create_index('ix_audit_logs_company_time', ['company_id', 'logged_at_utc'], unique=False)
        batch_op.create_index('ix_audit_logs_entity', ['company_id', 'entity_type', 'entity_id'], unique=False)

    bind = op.get_bind()
    if bind.dialect.name == "sqlite":
        for stmt in _SQLITE_AUDIT_TRIGGERS:
            op.execute(stmt)

    with op.batch_alter_table('invoices', schema=None) as batch_op:
        batch_op.add_column(sa.Column('version_seq', sa.Integer(), server_default='1', nullable=False))

    _drop_sqlite_voucher_triggers()
    with op.batch_alter_table('vouchers', schema=None) as batch_op:
        batch_op.add_column(sa.Column('version_seq', sa.Integer(), server_default='1', nullable=False))
    _install_sqlite_voucher_triggers(_SQLITE_VOUCHER_TRIGGERS_V2)


def downgrade() -> None:
    _drop_sqlite_voucher_triggers()
    with op.batch_alter_table('vouchers', schema=None) as batch_op:
        batch_op.drop_column('version_seq')
    _install_sqlite_voucher_triggers(_SQLITE_VOUCHER_TRIGGERS_LEGACY)

    with op.batch_alter_table('invoices', schema=None) as batch_op:
        batch_op.drop_column('version_seq')

    bind = op.get_bind()
    if bind.dialect.name == "sqlite":
        op.execute("DROP TRIGGER IF EXISTS trg_audit_logs_no_update")
        op.execute("DROP TRIGGER IF EXISTS trg_audit_logs_no_delete")

    with op.batch_alter_table('audit_logs', schema=None) as batch_op:
        batch_op.drop_index('ix_audit_logs_entity')
        batch_op.drop_index('ix_audit_logs_company_time')

    op.drop_table('audit_logs')
