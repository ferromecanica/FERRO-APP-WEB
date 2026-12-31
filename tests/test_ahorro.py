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
    # si se pasa de lo que hay, queda como se escribió y el «sin repartir» lo marca en negativo
    pasado = calculo.calcular(MES, ahorro=9000000)
    assert pasado['ahorro'] == 9000000 and pasado['sueldos'] == 0 and pasado['sin_repartir'] == 2400000 - 9000000

# ── En la pantalla del cierre: el campo y la línea de "Qué queda" ──
b = B(c.get(f'/administracion/cierres/{MES}'))
assert 'name="ahorro"' in b and 'El ahorro y el colchón quedan como los escribas' in b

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

# ── El ahorro se ve: en la pantalla del cierre, en la lista de meses y en la circular ──
b = B(c.get(f'/administracion/cierres/{MES}'))
assert 'Ahorro' in b.split('Cómo se reparte')[1] and '$ 160.000' in b.split('Cómo se reparte')[1]
b = B(c.get('/administracion/cierres'))
assert '<th class="num hide-sm">Ahorro</th>' in b
fila = b.split(f"/administracion/cierres/{MES}'")[1].split('</tr>')[0]
assert 'data-titulo="Ahorro">$ 160.000' in fila, fila
from app.services import drive, reporte
enviados = []
drive.llamar, _llamar = (lambda accion, **d: (enviados.append(d), {'ok': True, 'url': 'https://drive.google.com/x'})[1]), drive.llamar
reporte.configurado, _cfg = (lambda: True), reporte.configurado
assert 'Circular generada' in post(f'/administracion/cierres/{MES}/circular')
html = enviados[-1]['html']
seccion = html.split('6) Ahorro')[1].split('7) Salarios')[0]
assert 'Ahorro del mes' in seccion and '$ 160.000' in seccion, seccion
assert 'Ahorro acumulado en pesos' in seccion
drive.llamar, reporte.configurado = _llamar, _cfg

# ── El mes siguiente viene propuesto con el mismo ahorro ──
b = B(c.get(f'/administracion/cierres/{SIGUIENTE}'))
assert 'name="ahorro" id="ahorro"' in b and 'value="160.000' in b.split('name="ahorro" id="ahorro"')[1][:200]

# ── La pantalla de Ahorro y «Comprar dólares»: una parte, con pesos y cotización ──
b = B(c.get('/administracion/ahorro'))
assert '$ 160.000' in b and 'Comprar dólares' in b and 'hay $ 160.000 en pesos' in b and 'Pasé a dólares' not in b
b = post('/administracion/ahorro/comprar', {'fecha': '2026-11-03', 'pesos': '100.000', 'cotizacion': '1.250',
                                           'destino': 'Banco (dólares)'})
assert 'Compra anotada: USD 80,00 a $1.250,00' in b, b[:2000]
# con dólares y cotización también, y no deja usar más pesos de los que hay
b = post('/administracion/ahorro/comprar', {'usd': '40', 'cotizacion': '1.500'})
assert 'Compra anotada: USD 40,00' in b
assert 'No alcanza' in post('/administracion/ahorro/comprar', {'pesos': '1.000', 'cotizacion': '1.500'})
assert 'dos de estos tres' in post('/administracion/ahorro/comprar', {'pesos': '1.000'})
with app.app_context():
    from app.contable import _saldos_ahorro
    assert _saldos_ahorro() == {'total_pesos': 160000, 'en_dolares': 120, 'en_pesos': 0}, _saldos_ahorro()
    compras = MovimientoAhorro.query.filter_by(tipo='Compra').order_by(MovimientoAhorro.id).all()
    assert [(x.pesos, x.usd, x.cotizacion) for x in compras] == [(100000, 80, 1250), (60000, 40, 1500)]
    cid = compras[1].id
b = B(c.get('/administracion/ahorro'))
assert '+USD 80,00' in b and 'Compra de dólares' in b and 'Banco (dólares)' in b
# una compra mal cargada se borra y la plata vuelve a pesos
post(f'/administracion/ahorro/{cid}/eliminar')
with app.app_context():
    assert _saldos_ahorro() == {'total_pesos': 160000, 'en_dolares': 80, 'en_pesos': 60000}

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
    assert _saldos_ahorro() == {'total_pesos': 75000, 'en_dolares': 30, 'en_pesos': 60000}, _saldos_ahorro()
# no se puede sacar más de lo que hay
assert 'No alcanza' in post('/administracion/ahorro/retiro', {'mes': SIGUIENTE, 'usd': '31', 'cotizacion': '1.700'})
assert 'No alcanza' in post('/administracion/ahorro/retiro', {'mes': SIGUIENTE, 'pesos': '60.001'})
# a un mes cerrado no se puede
assert 'ya está cerrado' in post('/administracion/ahorro/retiro', {'mes': MES, 'pesos': '1.000'})
# un aporte no se borra desde acá (es del cierre); el retiro sí, con lo que había entrado
assert 'reabrí ese mes' in post(f'/administracion/ahorro/{aid}/eliminar')
post(f'/administracion/ahorro/{rid}/eliminar')
with app.app_context():
    assert not MovimientoAhorro.query.filter_by(tipo='Retiro').count()
    assert not MovimientoContable.query.filter_by(clasificacion='Retiro de ahorro').count()

# ── Reabrir el mes se lleva el aporte y la salida, pero no si ya se compraron dólares con él ──
assert 'ya se compraron dólares' in post(f'/administracion/cierres/{MES}', {'accion': 'reabrir'})
with app.app_context():
    assert CierreMensual.query.filter_by(mes=MES).one().cerrado
    compra = MovimientoAhorro.query.filter_by(tipo='Compra').one().id
post(f'/administracion/ahorro/{compra}/eliminar')
post(f'/administracion/cierres/{MES}', {'accion': 'reabrir'})
with app.app_context():
    assert not MovimientoAhorro.query.count() and not MovimientoContable.query.filter_by(tipo='Ahorro').count()

print('AHORRO OK')
