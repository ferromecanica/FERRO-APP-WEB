"""usuario MEC: repuestos cargados sin precio, para completar después

Revision ID: c7f2d9a4e815
Revises: b4e8c2a6d913
Create Date: 2026-12-14 10:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'c7f2d9a4e815'
down_revision = 'b4e8c2a6d913'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('consumo_ot', schema=None) as batch_op:
        batch_op.add_column(sa.Column('falta_precio', sa.Boolean(), nullable=False, server_default='0'))


def downgrade():
    with op.batch_alter_table('consumo_ot', schema=None) as batch_op:
        batch_op.drop_column('falta_precio')
