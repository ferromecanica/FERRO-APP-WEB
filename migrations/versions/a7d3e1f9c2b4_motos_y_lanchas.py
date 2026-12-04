"""motos y lanchas: tipo de vehículo, datos de la embarcación y área de la OT

Revision ID: a7d3e1f9c2b4
Revises: e9c5a17f3b62
Create Date: 2026-12-03 10:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'a7d3e1f9c2b4'
down_revision = 'e9c5a17f3b62'
branch_labels = None
depends_on = None


def upgrade():
    # Todo lo cargado hasta hoy son autos
    with op.batch_alter_table('vehiculo', schema=None) as batch_op:
        batch_op.add_column(sa.Column('tipo', sa.String(length=10), nullable=False, server_default='Auto'))
        batch_op.add_column(sa.Column('nombre', sa.String(length=60), nullable=True))
        batch_op.add_column(sa.Column('casco', sa.String(length=80), nullable=True))
        batch_op.add_column(sa.Column('potencia', sa.String(length=20), nullable=True))
        batch_op.add_column(sa.Column('anio_motor', sa.Integer(), nullable=True))

    with op.batch_alter_table('orden_trabajo', schema=None) as batch_op:
        batch_op.add_column(sa.Column('area', sa.String(length=20), nullable=True))


def downgrade():
    with op.batch_alter_table('orden_trabajo', schema=None) as batch_op:
        batch_op.drop_column('area')

    with op.batch_alter_table('vehiculo', schema=None) as batch_op:
        batch_op.drop_column('anio_motor')
        batch_op.drop_column('potencia')
        batch_op.drop_column('casco')
        batch_op.drop_column('nombre')
        batch_op.drop_column('tipo')
