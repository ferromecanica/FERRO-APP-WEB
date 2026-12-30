"""Búsqueda inteligente en Ventas, con el total de lo encontrado."""
import re
from datetime import date

from wsgi import app
from app.extensions import db
from app.models import Cliente, OrdenTrabajo, TareaOT, Vehiculo, Venta, VentaItem
from app.services import busqueda

app.config['WTF_CSRF_ENABLED'] = False
c = app.test_client()
B = lambda r: r.get_data(as_text=True)

# ── la función ──
p = busqueda.palabras
assert busqueda.coincide(p('service'), 'Servicio 10.000 km')
assert busqueda.coincide(p('servicio'), 'Service 10000Km + pastillas')
assert busqueda.coincide(p('10000'), 'Servicio 10.000 km') and busqueda.coincide(p('10.000'), 'Service 10000Km')
assert busqueda.coincide(p('distribucion'), 'Pérdidas de aceite y agua + Distribución.')
assert busqueda.coincide(p('pastilla freno'), 'cambio de PASTILLAS de freno delanteras')
assert busqueda.coincide(p('freno pastilla'), 'cambio de pastillas de freno'), 'en cualquier orden'
assert not busqueda.coincide(p('service turbo'), 'Service 10000Km'), 'tienen que estar todas las palabras'
assert not busqueda.coincide(p('turbo'), 'Servicio 10.000 km')

# ── las ventas ──
with app.app_context():
    flota = Cliente(nombre='Flota Prueba S.A')
    otro = Cliente(nombre='Juan Particular')
    auto = Vehiculo(patente='AF123ZZ', marca='Peugeot', modelo='Partner', cliente=flota)
    suyo = Vehiculo(patente='AG456YY', marca='Fiat', modelo='Uno', cliente=otro)
    db.session.add_all([flota, otro, auto, suyo]); db.session.flush()
    datos = [  # cliente, detalle de la OT, tarea, total, costo
        (flota, 'Service 10000Km + cambio pastillas de freno delanteras.', None, 258000, 95000),
        (flota, 'Servicio 10.000 km', None, 145000, 61000),
        (flota, 'Falla motor.', 'Cambio de bujías', 2370000, 831000),
        (otro, 'Cambio de turbo', None, 500000, 300000),
    ]
    ids = []
    for i, (cli, det, tarea, total, costo) in enumerate(datos):
        ot = OrdenTrabajo(id=OrdenTrabajo.proximo_numero(), cliente=cli, vehiculo=auto if cli is flota else suyo,
                          estado='Finalizada', detalle=det)
        if tarea:
            ot.tareas.append(TareaOT(descripcion=tarea))
        db.session.add(ot); db.session.flush()
        v = Venta(fecha=date(2026, 8 + i, 10), cliente=cli, ot=ot, metodo_pago='Transferencia')
        v.items.append(VentaItem(descripcion='Trabajo', cantidad=1, precio_unitario=total, costo_unitario=costo))
        db.session.add(v); db.session.flush()
        ids.append(v.id)
    db.session.commit()
    esperado = {}
    for clave, quienes in [('service', ids[:2]), ('bujia', [ids[2]]), ('partner', ids[:3])]:
        vs = [db.session.get(Venta, i) for i in quienes]
        esperado[clave] = (sum(v.cobrado for v in vs), sum(v.costo_total for v in vs))

def encontradas(q):
    b = B(c.get('/ventas/', query_string={'q': q}))
    return {int(n) for n in re.findall(r"location='/ventas/(\d+)'", b)} & set(ids), b

for q, quienes in [('service', ids[:2]), ('servicio', ids[:2]), ('SERVICÉ', ids[:2]), ('10000', ids[:2]),
                   ('pastillas', [ids[0]]), ('bujia', [ids[2]]), ('partner', ids[:3]), ('af123zz', ids[:3]),
                   ('flota service', ids[:2]), ('juan turbo', [ids[3]]), ('turbo service', []), (str(ids[3]), [ids[3]])]:
    hallo, _ = encontradas(q)
    assert hallo == set(quienes), (q, hallo, quienes)

# ── el total de lo encontrado: solo al buscar ──
for q in ['service', 'bujia', 'partner']:
    _, b = encontradas(q)
    assert 'Total de lo encontrado' in b, q
    fila = b.split('class="total-busqueda"')[1].split('</tr>')[0]
    total, costo = esperado[q]
    with app.app_context():
        pesos = app.jinja_env.filters['pesos']
        for valor in (total, costo, total - costo):
            assert pesos(valor) in fila, (q, pesos(valor), fila)
b = B(c.get('/ventas/'))
assert 'Total de lo encontrado' not in b, 'sin buscar no aparece: cada mes ya tiene su total'
b = B(c.get('/ventas/', query_string={'q': 'nadaqueverxyz'}))
assert 'Total de lo encontrado' not in b and 'No hay ventas que coincidan' in b
print('BUSQUEDA OK')
