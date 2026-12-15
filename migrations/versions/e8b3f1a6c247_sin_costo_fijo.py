"""repuesto: se saca el "costo fijo"; todos se actualizan con listas y compras

Revision ID: e8b3f1a6c247
Revises: d5a1e7c3b902
Create Date: 2026-12-15 22:30:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'e8b3f1a6c247'
down_revision = 'd5a1e7c3b902'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('repuesto', schema=None) as batch_op:
        batch_op.drop_column('costo_manual')


def downgrade():
    with op.batch_alter_table('repuesto', schema=None) as batch_op:
        batch_op.add_column(sa.Column('costo_manual', sa.Boolean(), nullable=True, server_default='0'))
