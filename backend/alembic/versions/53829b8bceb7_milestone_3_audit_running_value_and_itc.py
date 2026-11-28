"""milestone_3_audit_running_value_and_itc

Revision ID: 53829b8bceb7
Revises: b0d200d12f4c
Create Date: 2026-11-28 02:28:32.666983
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from app.core.money import ZERO, MoneyNumeric18_4, quantize_money

revision: str = '53829b8bceb7'
down_revision: Union[str, Sequence[str], None] = 'b0d200d12f4c'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table('invoice_lines', schema=None) as batch_op:
        batch_op.add_column(
            sa.Column('is_itc_eligible', sa.Boolean(), server_default='1', nullable=False)
        )

    with op.batch_alter_table('stock_movements', schema=None) as batch_op:
        batch_op.add_column(
            sa.Column('running_value', MoneyNumeric18_4(), server_default='0', nullable=False)
        )
        batch_op.create_check_constraint(
            'non_negative_movement_running_value',
            'running_value >= 0',
        )

    # Backfill running_value strictly in Python (never SQL qty*avg over scaled integers).
    conn = op.get_bind()
    sm = sa.table(
        'stock_movements',
        sa.column('id', sa.Integer()),
        sa.column('company_id', sa.Integer()),
        sa.column('item_id', sa.Integer()),
        sa.column('godown_id', sa.Integer()),
        sa.column('direction', sa.String(3)),
        sa.column('total_cost', MoneyNumeric18_4()),
        sa.column('running_qty', MoneyNumeric18_4()),
        sa.column('running_value', MoneyNumeric18_4()),
    )
    rows = conn.execute(
        sa.select(
            sm.c.id,
            sm.c.company_id,
            sm.c.item_id,
            sm.c.godown_id,
            sm.c.direction,
            sm.c.total_cost,
            sm.c.running_qty,
        ).order_by(sm.c.id.asc())
    ).all()
    running_vals: dict[tuple[int, int, int], object] = {}
    for rid, cid, iid, gid, direction, total_cost, rq in rows:
        key = (int(cid), int(iid), int(gid))
        prev = running_vals.get(key, ZERO)
        tc = quantize_money(total_cost)
        cur = quantize_money(prev + tc) if direction == 'IN' else quantize_money(prev - tc)
        if quantize_money(rq) == ZERO:
            cur = ZERO
        running_vals[key] = cur
        conn.execute(sm.update().where(sm.c.id == rid).values(running_value=cur))


def downgrade() -> None:
    with op.batch_alter_table('stock_movements', schema=None) as batch_op:
        batch_op.drop_constraint(
            'non_negative_movement_running_value', type_='check'
        )
        batch_op.drop_column('running_value')

    with op.batch_alter_table('invoice_lines', schema=None) as batch_op:
        batch_op.drop_column('is_itc_eligible')
