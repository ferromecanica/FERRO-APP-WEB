"""repuesto: cuándo se actualizó el precio por última vez y de dónde salió

Revision ID: d5a1e7c3b902
Revises: c7f2d9a4e815
Create Date: 2026-12-15 21:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'd5a1e7c3b902'
down_revision = 'c7f2d9a4e815'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('repuesto', schema=None) as batch_op:
        batch_op.add_column(sa.Column('precio_fecha', sa.Date(), nullable=True))
        batch_op.add_column(sa.Column('precio_origen', sa.String(length=60), nullable=True))


def downgrade():
    with op.batch_alter_table('repuesto', schema=None) as batch_op:
        batch_op.drop_column('precio_origen')
        batch_op.drop_column('precio_fecha')
