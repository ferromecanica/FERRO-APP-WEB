"""ahorro: lo que se aparta en cada cierre, en pesos o en dólares, y no vuelve como colchón

Revision ID: b8e4f2c6a913
Revises: a7d3e5b19c62
Create Date: 2026-12-18 12:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'b8e4f2c6a913'
down_revision = 'a7d3e5b19c62'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('cierre_mensual', schema=None) as batch_op:
        batch_op.add_column(sa.Column('ahorro', sa.Float(), nullable=True, server_default='0'))
    op.create_table(
        'movimiento_ahorro',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('fecha', sa.Date(), nullable=False),
        sa.Column('tipo', sa.String(length=10), nullable=False),
        sa.Column('pesos', sa.Float(), nullable=False),
        sa.Column('usd', sa.Float(), nullable=True),
        sa.Column('cotizacion', sa.Float(), nullable=True),
        sa.Column('destino', sa.String(length=60), nullable=True),
        sa.Column('notas', sa.String(length=300), nullable=True),
        sa.Column('cierre_id', sa.Integer(), nullable=True),
        sa.Column('movimiento_id', sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(['cierre_id'], ['cierre_mensual.id']),
        sa.ForeignKeyConstraint(['movimiento_id'], ['movimiento_contable.id']),
        sa.PrimaryKeyConstraint('id'),
    )
    with op.batch_alter_table('movimiento_ahorro', schema=None) as batch_op:
        batch_op.create_index('ix_movimiento_ahorro_fecha', ['fecha'], unique=False)


def downgrade():
    with op.batch_alter_table('movimiento_ahorro', schema=None) as batch_op:
        batch_op.drop_index('ix_movimiento_ahorro_fecha')
    op.drop_table('movimiento_ahorro')
    with op.batch_alter_table('cierre_mensual', schema=None) as batch_op:
        batch_op.drop_column('ahorro')
