"""Ahorro: se aparta en el cierre antes que los sueldos, no vuelve como colchón y se puede pasar a dólares."""
from datetime import date
from wsgi import app
from app.extensions import db
from app.models import AporteCapital, CierreMensual, MovimientoAhorro, MovimientoContable, Socio
from app.services import cierre as calculo
app.config['WTF_CSRF_ENABLED'] = False
c = app.test_client()
B = lambda r: r.get_data(as_text=True)
def post(url, d=None): return B(c.post(url, data=d or {}, follow_redirects=True))

MES, SIGUIENTE = '2026-10', '2026-11'
with app.app_context():
    MovimientoAhorro.query.delete()
    MovimientoContable.query.delete()
    AporteCapital.query.delete()
    CierreMensual.query.delete()
    Socio.query.delete()
    db.session.add_all([Socio(nombre='Iván', sueldo_base=2000000, participacion=.5, orden=1),
                        Socio(nombre='Lucio', sueldo_base=500000, participacion=.5, orden=2)])
    db.session.add(MovimientoContable(fecha=date(2026, 10, 10), tipo='Ingreso', mes_imputacion=MES, total=3000000,
                                      cobrado=True, concepto='Trabajos'))
    db.session.add(MovimientoContable(fecha=date(2026, 10, 12), tipo='Egreso', mes_imputacion=MES, total=600000,
                                      concepto='Repuestos', clasificacion='Repuestos y Proveedores'))
    db.session.commit()

# ── El ahorro sale antes que el colchón y los sueldos ──
with app.app_context():
    sin = calculo.calcular(MES, colchon_objetivo=300000)
    con = calculo.calcular(MES, colchon_objetivo=300000, ahorro=160000)
    assert sin['disponible'] == con['disponible'] == 2400000
    assert con['ahorro'] == 160000 and con['apartado'] == 300000
    assert abs(con['sueldos'] - (2400000 - 160000 - 300000)) < 1, con['sueldos']
    assert abs((sin['sueldos'] - con['sueldos']) - 160000) < 1, 'se cobra un poco menos'
    # nunca más de lo que hay
    assert calculo.calcular(MES, ahorro=9000000)['ahorro'] == 2400000

# ── En la pantalla del cierre: el campo y la línea de "Qué queda" ──
b = B(c.get(f'/administracion/cierres/{MES}'))
assert 'name="ahorro"' in b and 'Primero sale el ahorro' in b

# ── Al cerrar: sale del mes como ahorro (no como egreso) y queda en la pantalla de Ahorro ──
b = post(f'/administracion/cierres/{MES}', {'accion': 'cerrar', 'modo': 'Automático', 'ahorro': '160.000',
                                             'colchon_objetivo': '300.000', 'cotizacion': '1.450'})
assert 'Se apartaron 160.000 de ahorro' in b, b[:3000]
with app.app_context():
    cierre = CierreMensual.query.filter_by(mes=MES).one()
    assert cierre.ahorro == 160000 and cierre.cerrado
    sale = MovimientoContable.query.filter_by(tipo='Ahorro').one()
    assert (sale.mes_imputacion, sale.total, sale.signo) == (MES, 160000, -1)
    aporte = MovimientoAhorro.query.one()
    assert (aporte.tipo, aporte.pesos, aporte.cierre_id) == ('Aporte', 160000, cierre.id)
    aid = aporte.id
    # no es un egreso: el resultado del mes y Performance no cambian
    n = calculo.numeros_del_mes(MES)
    assert n['egresos'] == 600000 and cierre.resultado == 2400000
    # y no vuelve: el colchón que entra en noviembre es solo el colchón
    assert calculo.numeros_del_mes(SIGUIENTE)['colchon_entrante'] == cierre.colchon
    assert not MovimientoContable.query.filter_by(tipo='Ahorro', mes_imputacion=SIGUIENTE).count()

# ── El mes siguiente viene propuesto con el mismo ahorro ──
b = B(c.get(f'/administracion/cierres/{SIGUIENTE}'))
assert 'name="ahorro" id="ahorro"' in b and 'value="160.000' in b.split('name="ahorro" id="ahorro"')[1][:200]

# ── La pantalla de Ahorro, y pasarlo a dólares con solo la cotización ──
b = B(c.get('/administracion/ahorro'))
assert 'Ahorro' in b and '$ 160.000' in b and 'Pasé a dólares' in b
post(f'/administracion/ahorro/{aid}/editar', {'cotizacion': '1.600', 'destino': 'Banco (dólares)'})
with app.app_context():
    a = db.session.get(MovimientoAhorro, aid)
    assert (a.usd, a.cotizacion, a.destino) == (100, 1600, 'Banco (dólares)')
b = B(c.get('/administracion/ahorro'))
assert 'USD 100,00' in b and 'Banco (dólares)' in b

# ── Usarlo: entra al mes como plata que no es venta (igual que el colchón) ──
b = post('/administracion/ahorro/retiro', {'fecha': '2026-11-05', 'mes': SIGUIENTE, 'usd': '50', 'cotizacion': '1.700',
                                          'notas': 'compra de herramienta'})
assert 'Retiro anotado' in b
with app.app_context():
    r = MovimientoAhorro.query.filter_by(tipo='Retiro').one()
    rid = r.id
    assert (r.pesos, r.usd) == (85000, 50) and r.movimiento.tipo == 'Colchón' and r.movimiento.mes_imputacion == SIGUIENTE
    cierre = CierreMensual.query.filter_by(mes=MES).one()
    assert calculo.numeros_del_mes(SIGUIENTE)['colchon_entrante'] == cierre.colchon + 85000
    total_usd = sum(m.usd_con_signo for m in MovimientoAhorro.query.all())
    assert total_usd == 50
# a un mes cerrado no se puede
assert 'ya está cerrado' in post('/administracion/ahorro/retiro', {'mes': MES, 'pesos': '1.000'})
# un aporte no se borra desde acá (es del cierre); el retiro sí, con lo que había entrado
assert 'reabrí ese mes' in post(f'/administracion/ahorro/{aid}/eliminar')
post(f'/administracion/ahorro/{rid}/eliminar')
with app.app_context():
    assert not MovimientoAhorro.query.filter_by(tipo='Retiro').count()
    assert not MovimientoContable.query.filter_by(clasificacion='Retiro de ahorro').count()

# ── Reabrir el mes se lleva el aporte y la salida ──
post(f'/administracion/cierres/{MES}', {'accion': 'reabrir'})
with app.app_context():
    assert not MovimientoAhorro.query.count() and not MovimientoContable.query.filter_by(tipo='Ahorro').count()

print('AHORRO OK')
