"""fotos del vehículo: generales, ya no separadas por ECU del motor y del GNC

Revision ID: e6b2d8f4a731
Revises: c3f7a9d2e514
Create Date: 2026-12-29 15:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'e6b2d8f4a731'
down_revision = 'c3f7a9d2e514'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('foto_vehiculo', schema=None) as batch_op:
        batch_op.drop_column('ecu')


def downgrade():
    with op.batch_alter_table('foto_vehiculo', schema=None) as batch_op:
        batch_op.add_column(sa.Column('ecu', sa.String(length=10), nullable=False, server_default='motor'))
