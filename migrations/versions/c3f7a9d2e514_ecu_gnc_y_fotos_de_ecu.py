"""vehículos: ECU del GNC (marca y modelo) y fotos de cada ECU

Revision ID: c3f7a9d2e514
Revises: b8e4f2c6a913
Create Date: 2026-12-29 12:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'c3f7a9d2e514'
down_revision = 'b8e4f2c6a913'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('vehiculo', schema=None) as batch_op:
        batch_op.add_column(sa.Column('ecu_gnc_marca', sa.String(length=40), nullable=True))
        batch_op.add_column(sa.Column('ecu_gnc_modelo', sa.String(length=60), nullable=True))
    op.create_table(
        'foto_vehiculo',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('vehiculo_id', sa.Integer(), nullable=False),
        sa.Column('ecu', sa.String(length=10), nullable=False),
        sa.Column('archivo', sa.String(length=300), nullable=False),
        sa.Column('drive_id', sa.String(length=100), nullable=True),
        sa.Column('descripcion', sa.String(length=200), nullable=True),
        sa.Column('fecha_hora', sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(['vehiculo_id'], ['vehiculo.id']),
        sa.PrimaryKeyConstraint('id'),
    )
    with op.batch_alter_table('foto_vehiculo', schema=None) as batch_op:
        batch_op.create_index('ix_foto_vehiculo_vehiculo_id', ['vehiculo_id'], unique=False)


def downgrade():
    with op.batch_alter_table('foto_vehiculo', schema=None) as batch_op:
        batch_op.drop_index('ix_foto_vehiculo_vehiculo_id')
    op.drop_table('foto_vehiculo')
    with op.batch_alter_table('vehiculo', schema=None) as batch_op:
        batch_op.drop_column('ecu_gnc_modelo')
        batch_op.drop_column('ecu_gnc_marca')
