"""repuesto: las otras marcas pasan a un número interno (desde 1.000.001) que no se muestra

Así los códigos que ve el usuario siguen seguidos: las marcas separadas el 16/12
habían tomado el 1299, 1300 y 1301, y el próximo repuesto nuevo vuelve a ser el 1299.

Revision ID: a7d3e5b19c62
Revises: f4c9a2d81b35
Create Date: 2026-12-16 16:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'a7d3e5b19c62'
down_revision = 'f4c9a2d81b35'
branch_labels = None
depends_on = None

ID_MARCAS = 1_000_000


def upgrade():
    con = op.get_bind()
    tablas = [t for t in sa.inspect(con).get_table_names()
              if t != 'repuesto' and 'repuesto_id' in [c['name'] for c in sa.inspect(con).get_columns(t)]]
    viejas = [r[0] for r in con.execute(sa.text(
        "SELECT id FROM repuesto WHERE grupo_id IS NOT NULL AND id < :tope ORDER BY id"), {"tope": ID_MARCAS})]
    if not viejas:
        return
    proximo = con.execute(sa.text("SELECT MAX(id) FROM repuesto WHERE id > :tope"), {"tope": ID_MARCAS}).scalar() or ID_MARCAS
    if con.dialect.name == 'sqlite':
        con.execute(sa.text("PRAGMA foreign_keys=OFF"))
    for vieja in viejas:
        proximo += 1
        con.execute(sa.text("UPDATE repuesto SET id = :n WHERE id = :v"), {"n": proximo, "v": vieja})
        con.execute(sa.text("UPDATE repuesto SET grupo_id = :n WHERE grupo_id = :v"), {"n": proximo, "v": vieja})
        for t in tablas:
            con.execute(sa.text(f"UPDATE {t} SET repuesto_id = :n WHERE repuesto_id = :v"), {"n": proximo, "v": vieja})


def downgrade():
    pass  # los números internos no se vuelven a mezclar con los códigos
