"""descuentos en presupuestos: por renglón (%) y general (% o $)

Revision ID: b4e8c2a6d913
Revises: a7d3e1f9c2b4
Create Date: 2026-12-11 10:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'b4e8c2a6d913'
down_revision = 'a7d3e1f9c2b4'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('presupuesto', schema=None) as batch_op:
        batch_op.add_column(sa.Column('descuento_tipo', sa.String(length=1), nullable=False, server_default='%'))
        batch_op.add_column(sa.Column('descuento_valor', sa.Float(), nullable=True))

    with op.batch_alter_table('presupuesto_item', schema=None) as batch_op:
        batch_op.add_column(sa.Column('descuento', sa.Float(), nullable=True))


def downgrade():
    with op.batch_alter_table('presupuesto_item', schema=None) as batch_op:
        batch_op.drop_column('descuento')

    with op.batch_alter_table('presupuesto', schema=None) as batch_op:
        batch_op.drop_column('descuento_valor')
        batch_op.drop_column('descuento_tipo')
