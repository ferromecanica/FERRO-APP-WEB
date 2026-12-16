"""repuesto: cada marca de un código es un repuesto propio que cuelga del principal

Revision ID: f4c9a2d81b35
Revises: e8b3f1a6c247
Create Date: 2026-12-16 10:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'f4c9a2d81b35'
down_revision = 'e8b3f1a6c247'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('repuesto', schema=None) as batch_op:
        batch_op.add_column(sa.Column('grupo_id', sa.Integer(), nullable=True))
        batch_op.create_index('ix_repuesto_grupo_id', ['grupo_id'], unique=False)
        batch_op.create_foreign_key('fk_repuesto_grupo', 'repuesto', ['grupo_id'], ['id'])


def downgrade():
    with op.batch_alter_table('repuesto', schema=None) as batch_op:
        batch_op.drop_constraint('fk_repuesto_grupo', type_='foreignkey')
        batch_op.drop_index('ix_repuesto_grupo_id')
        batch_op.drop_column('grupo_id')
