"""un mismo repuesto, varias marcas y proveedores

Revision ID: e9c5a17f3b62
Revises: d8b41e9c2f07
Create Date: 2026-11-21 10:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'e9c5a17f3b62'
down_revision = 'd8b41e9c2f07'
branch_labels = None
depends_on = None


def upgrade():
    # La marca principal sigue en el repuesto: acá van solo las otras.
    op.create_table(
        'repuesto_marca',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('repuesto_id', sa.Integer(), sa.ForeignKey('repuesto.id'), nullable=False),
        sa.Column('marca', sa.String(60)),
        sa.Column('nro_parte', sa.String(60)),
        sa.Column('proveedor', sa.String(60)),
        sa.Column('cod_proveedor', sa.String(60)),
        sa.Column('marca_proveedor', sa.String(60)),
        sa.Column('costo', sa.Float()),
        sa.Column('fecha_costo', sa.Date()),
        sa.Column('nota', sa.String(200)),
    )
    op.create_index('ix_repuesto_marca_repuesto_id', 'repuesto_marca', ['repuesto_id'])
    op.create_index('ix_repuesto_marca_nro_parte', 'repuesto_marca', ['nro_parte'])


def downgrade():
    op.drop_index('ix_repuesto_marca_nro_parte', table_name='repuesto_marca')
    op.drop_index('ix_repuesto_marca_repuesto_id', table_name='repuesto_marca')
    op.drop_table('repuesto_marca')
