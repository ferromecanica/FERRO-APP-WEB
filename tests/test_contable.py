"""Administración: movimientos, capital y el cierre del mes."""
import re
from datetime import date
from wsgi import app
from app.extensions import db
from app.models import AporteCapital, CierreMensual, MovimientoContable, Socio
from app.services import cierre as calculo
app.config['WTF_CSRF_ENABLED'] = False
c = app.test_client()
B = lambda r: r.get_data(as_text=True)
def post(url, d=None): return B(c.post(url, data=d or {}, follow_redirects=True))

MES = '2026-08'
with app.app_context():
    MovimientoContable.query.delete()
    AporteCapital.query.delete()
    CierreMensual.query.delete()
    Socio.query.delete()
    ivan = Socio(nombre='Iván', sueldo_base=2449987, participacion=.5, orden=1)
    lucio = Socio(nombre='Lucio', sueldo_base=435000, participacion=.5, orden=2)
    db.session.add_all([ivan, lucio])
    db.session.flush()
    # Lucio puso el 88 % del capital
    db.session.add_all([AporteCapital(fecha=date(2026, 1, 23), socio=lucio, pesos=3375556, cotizacion=1429),
                        AporteCapital(fecha=date(2026, 3, 5), socio=ivan, pesos=450000, cotizacion=1415)])
    db.session.commit()
    ivan_id, lucio_id = ivan.id, lucio.id

# ── movimientos ──
b = post('/administracion/nuevo', {'tipo': 'Ingreso', 'fecha': '2026-08-15', 'mes_imputacion': MES,
                                   'quien': 'Cotraser S.A', 'concepto': 'Trabajos', 'total': '7.141.326',
                                   'clasificacion': 'Ventas', 'comprobante': 'Factura A', 'cobrado': '1'})
assert 'Movimiento registrado' in b
post('/administracion/nuevo', {'tipo': 'Ingreso', 'fecha': '2026-08-20', 'mes_imputacion': MES,
                               'quien': 'GTI', 'concepto': 'Sin cobrar', 'total': '350.000'})
post('/administracion/nuevo', {'tipo': 'Egreso', 'fecha': '2026-08-10', 'mes_imputacion': MES,
                               'quien': 'Filtros San Pablo', 'concepto': 'Aceite', 'total': '407.795,20',
                               'clasificacion': 'Repuestos y Proveedores'})
post('/administracion/nuevo', {'tipo': 'Colchón', 'fecha': '2026-08-01', 'mes_imputacion': MES,
                               'concepto': 'Colchón de julio', 'total': '900.000'})
# un egreso que NO cuenta: liquidación de sueldo
post('/administracion/nuevo', {'tipo': 'Egreso', 'fecha': '2026-08-31', 'mes_imputacion': MES,
                               'quien': 'Iván', 'concepto': 'Sueldo', 'total': '1.000.000',
                               'clasificacion': 'Sueldos', 'comprobante': 'Liquidación'})
# el importe se arma solo con neto + iva si no se pone total
post('/administracion/nuevo', {'tipo': 'Egreso', 'fecha': '2026-08-05', 'mes_imputacion': MES,
                               'quien': 'Proveedor', 'concepto': 'Con IVA', 'neto': '100.000', 'iva': '21.000',
                               'total': '', 'clasificacion': 'Gasto Operativo'})
with app.app_context():
    con_iva = MovimientoContable.query.filter_by(concepto='Con IVA').one()
    assert con_iva.total == 121000, con_iva.total

# se puede escribir una clasificación que no está en la lista
post('/administracion/nuevo', {'tipo': 'Egreso', 'fecha': '2026-08-12', 'mes_imputacion': MES,
                               'quien': 'Municipalidad', 'concepto': 'Habilitación', 'total': '80.000',
                               'clasificacion': 'Impuestos y tasas'})
with app.app_context():
    assert MovimientoContable.query.filter_by(clasificacion='Impuestos y tasas').count() == 1
assert 'Impuestos y tasas' in B(c.get('/administracion/nuevo')), 'la nueva clasificación tiene que quedar en la lista'
with app.app_context():
    MovimientoContable.query.filter_by(clasificacion='Impuestos y tasas').delete()
    db.session.commit()

# ── la cuenta del mes ──
with app.app_context():
    n = calculo.numeros_del_mes(MES)
    assert n['ingresos'] == 7141326 and n['sin_cobrar'] == 350000
    assert n['egresos'] == 407795.20 + 121000, n['egresos']   # sin la liquidación
    assert n['colchon_entrante'] == 900000

    p = calculo.calcular(MES)
    assert p['resultado'] == round(7141326 - 528795.20 + 900000, 2)
    # los dos cobran el mismo porcentaje de su sueldo base
    sueldos = {f['socio'].nombre: f['sueldo'] for f in p['reparto']}
    assert sueldos['Iván'] == 2449987 and sueldos['Lucio'] == 435000  # alcanza para los dos enteros

    # apartando un colchón, los sueldos bajan a prorrata (como los cierres reales)
    con_colchon = calculo.calcular(MES, colchon_objetivo=5000000)
    s = {f['socio'].nombre: f['sueldo'] for f in con_colchon['reparto']}
    proporcion = (con_colchon['disponible'] - 5000000) / (2449987 + 435000)
    assert abs(s['Iván'] - 2449987 * proporcion) < 1 and abs(s['Lucio'] - 435000 * proporcion) < 1
    assert abs(s['Iván'] / s['Lucio'] - 2449987 / 435000) < 0.01, 'la proporción entre socios se mantiene'
    assert con_colchon['colchon'] == 5000000, 'el colchón queda exacto en lo que se escribió'
    # con deuda de capital, de entrada 40 % repago y 30 % ganancia; el 30 % que queda está sin repartir
    assert abs(p['repago'] - p['remanente'] * .40) < 1
    assert abs(p['ganancia'] - p['remanente'] * .30) < 1
    assert p['colchon'] == 0 and abs(p['sin_repartir'] - p['remanente'] * .30) < 1
    # el repago va proporcional a lo aportado, la ganancia mitad y mitad
    repagos = {f['socio'].nombre: f['repago'] for f in p['reparto']}
    assert repagos['Lucio'] > repagos['Iván'] * 6, repagos
    ganancias = {f['socio'].nombre: f['ganancia'] for f in p['reparto']}
    assert abs(ganancias['Lucio'] - ganancias['Iván']) < 1

# ── cerrar el mes: mientras quede plata sin repartir no se puede ──
b = post(f'/administracion/cierres/{MES}', {'accion': 'cerrar', 'modo': 'Automático',
                                            'fecha_cierre': '2026-08-31', 'cotizacion': '1.535'})
assert 'sin repartir' in b and 'tiene que quedar en $ 0' in b, b[:3000]
with app.app_context():
    assert CierreMensual.query.filter_by(mes=MES).one().estado == 'Abierto', 'quedó como borrador'
    assert not MovimientoContable.query.filter(MovimientoContable.cierre_id.isnot(None)).count()
# la pantalla lo muestra en la celda de «sin repartir»
b = B(c.get(f'/administracion/cierres/{MES}'))
assert 'class="saldo-reparto sobra"' in b and 'Sumarlo al colchón' in b
# lo que sobra se pasa al colchón (como el botón: la tabla queda igual y el colchón suma lo que faltaba)
with app.app_context():
    ids = {s.nombre: s.id for s in Socio.query.all()}
    filas = {f['socio'].nombre: f for f in p['reparto']}
    sobrante = p['sin_repartir']
manual = {'accion': 'cerrar', 'modo': 'Manual', 'fecha_cierre': '2026-08-31', 'cotizacion': '1.535',
          'colchon_objetivo': f'{sobrante:.2f}'.replace('.', ',')}
for nombre, f in filas.items():
    for campo in ('sueldo', 'repago', 'ganancia'):
        manual[f'{campo}_{ids[nombre]}'] = f'{f[campo]:.2f}'.replace('.', ',')
b = post(f'/administracion/cierres/{MES}', manual)
assert 'cerrado' in b.lower(), b[:3000]
with app.app_context():
    cierre = CierreMensual.query.filter_by(mes=MES).one()
    assert cierre.cerrado and cierre.colchon > 0
    # quedaron las liquidaciones de sueldo y el colchón del mes que viene
    generados = MovimientoContable.query.filter_by(cierre_id=cierre.id).all()
    assert any(m.comprobante == 'Liquidación' and m.quien == 'Iván' for m in generados)
    colchon = [m for m in generados if m.tipo == 'Colchón']
    assert len(colchon) == 1 and colchon[0].mes_imputacion == '2026-09'
    assert abs(colchon[0].total - cierre.colchon) < 0.01
    # y la devolución de capital
    devoluciones = AporteCapital.query.filter_by(cierre_id=cierre.id).all()
    assert devoluciones and all(d.devuelve for d in devoluciones)
    capital_despues = Socio.query.filter_by(id=lucio_id).one().capital_pesos

# los generados no se editan a mano
with app.app_context():
    uno = MovimientoContable.query.filter_by(cierre_id=cierre.id).first()
    assert uno.automatico
    uno_id = uno.id
assert 'no se borra desde acá' in post(f'/administracion/{uno_id}/eliminar')

# ── reabrir: se borra lo generado, pero el reparto queda como borrador ──
with app.app_context():
    cerrado = CierreMensual.query.filter_by(mes=MES).one()
    como_estaba = (cerrado.colchon, cerrado.ahorro, cerrado.pct_repago, cerrado.pct_ganancia,
                   {f.socio_id: (f.sueldo, f.repago, f.ganancia) for f in cerrado.socios})
b = post(f'/administracion/cierres/{MES}', {'accion': 'reabrir'})
assert 'abierto de nuevo' in b and 'quedó como borrador' in b
with app.app_context():
    borrador = CierreMensual.query.filter_by(mes=MES).one()
    assert not borrador.cerrado and borrador.estado == 'Abierto'
    assert (borrador.colchon, borrador.ahorro, borrador.pct_repago, borrador.pct_ganancia,
            {f.socio_id: (f.sueldo, f.repago, f.ganancia) for f in borrador.socios}) == como_estaba
    assert not borrador.movimientos and not borrador.devoluciones
    assert MovimientoContable.query.filter_by(tipo='Colchón', mes_imputacion='2026-09').count() == 0
    assert AporteCapital.query.filter(AporteCapital.tipo == 'Devolución de Capital').count() == 0
# al volver a entrar está todo repartido como antes de reabrir (no aparece plata «sin repartir»)
b = B(c.get(f'/administracion/cierres/{MES}'))
assert 'class="saldo-reparto ok"' in b, 'al reabrir, la cuenta tiene que seguir en cero'
assert 'Cerrar el mes' in b

# ── sin deuda de capital, el reparto es 0 / 50 / 50 ──
with app.app_context():
    AporteCapital.query.delete()
    db.session.commit()
    p = calculo.calcular(MES)
    assert p['repago'] == 0
    assert abs(p['ganancia'] - p['remanente'] * .50) < 1
    assert abs(p['sin_repartir'] - p['remanente'] * .50) < 1
    # con los porcentajes en 0 / 100 queda todo repartido
    assert abs(calculo.calcular(MES, pct_repago=0, pct_ganancia=1)['sin_repartir']) < 1
# ── bajarse el sueldo a mano: lo que se guarda es lo que queda ──
with app.app_context():
    ids = {s.nombre: s.id for s in Socio.query.all()}
b = post(f'/administracion/cierres/{MES}', {'accion': 'guardar', 'modo': 'Manual', 'colchon_objetivo': '900.000',
                                            f'sueldo_{ids["Iván"]}': '1.726.364',
                                            f'sueldo_{ids["Lucio"]}': '200.000',
                                            f'repago_{ids["Iván"]}': '0', f'repago_{ids["Lucio"]}': '0',
                                            f'ganancia_{ids["Iván"]}': '0', f'ganancia_{ids["Lucio"]}': '0'})
assert 'Borrador guardado' in b
with app.app_context():
    guardado = {f.socio.nombre: f.sueldo for f in CierreMensual.query.filter_by(mes=MES).one().socios}
    assert guardado['Lucio'] == 200000, guardado
# y al volver a entrar, sigue estando el sueldo que puse (no el calculado)
b = B(c.get(f'/administracion/cierres/{MES}'))
assert 'value="200.000"' in b, 'la pantalla pisó el sueldo escrito a mano'

# "Recalcular" sí vuelve a la propuesta
b = post(f'/administracion/cierres/{MES}', {'accion': 'recalcular', 'colchon_objetivo': '900.000'})
assert 'recalculados' in b
with app.app_context():
    guardado = {f.socio.nombre: f.sueldo for f in CierreMensual.query.filter_by(mes=MES).one().socios}
    assert guardado['Lucio'] != 200000, 'recalcular tenía que volver a la propuesta'
# y el colchón sigue siendo el que se escribió (antes volvía con el colchón calculado y crecía en cada vuelta)
for _ in range(2):
    post(f'/administracion/cierres/{MES}', {'accion': 'recalcular', 'colchon_objetivo': '900.000', 'ahorro': '150.000'})
    b = B(c.get(f'/administracion/cierres/{MES}'))
    assert 'value="900.000"' in b.split('id="objetivo"')[1][:200], b.split('id="objetivo"')[1][:200]
    assert 'value="150.000"' in b.split('name="ahorro" id="ahorro"')[1][:200]
with app.app_context():
    cc = CierreMensual.query.filter_by(mes=MES).one()
    assert cc.colchon == 900000 and cc.ahorro == 150000

# ── los porcentajes del reparto se pueden cambiar ──
with app.app_context():
    # que haya remanente: sin colchón apartado y con sueldos bajos
    ids = {s.nombre: s.id for s in Socio.query.all()}
b = post(f'/administracion/cierres/{MES}', {'accion': 'guardar', 'modo': 'Manual', 'colchon_objetivo': '0',
                                            'pct_repago': '10', 'pct_ganancia': '20',
                                            f'sueldo_{ids["Iván"]}': '0', f'sueldo_{ids["Lucio"]}': '0'})
with app.app_context():
    cc = CierreMensual.query.filter_by(mes=MES).one()
    assert abs(cc.pct_repago - 0.10) < 0.001 and abs(cc.pct_ganancia - 0.20) < 0.001
b = B(c.get(f'/administracion/cierres/{MES}'))
assert 'value="10"' in b and 'value="20"' in b, 'no recordó los porcentajes'

# ── con un borrador guardado, entra una venta nueva: la lista de meses muestra la cuenta al día ──
with app.app_context():
    antes = calculo.numeros_del_mes(MES)['ingresos']
    nuevo = MovimientoContable(fecha=date(2026, 8, 30), tipo='Ingreso', mes_imputacion=MES, total=123457,
                               cobrado=True, concepto='Venta que entró después del borrador')
    db.session.add(nuevo); db.session.commit()
    nuevo_id = nuevo.id
    pesos = app.jinja_env.filters['pesos']
    assert CierreMensual.query.filter_by(mes=MES).one().ingresos == antes, 'el borrador tiene los números viejos'
b = B(c.get('/administracion/cierres'))
fila = b.split(f"/administracion/cierres/{MES}'")[1].split('</tr>')[0]
assert pesos(antes + 123457) in fila, ('la lista mostró los ingresos del borrador, no los de ahora', fila)
with app.app_context():
    db.session.delete(db.session.get(MovimientoContable, nuevo_id)); db.session.commit()

# ── la circular para el equipo ──
from app.services import drive, reporte
enviados = []
def falso(accion, **datos):
    enviados.append(dict(datos, accion=accion))
    return {"ok": True, "url": "https://drive.google.com/file/d/xyz/view"}
drive.llamar, original = falso, drive.llamar
reporte.configurado, original_cfg = (lambda: True), reporte.configurado

# Meses viejos, para que la circular pueda mostrar de dónde viene el mes
with app.app_context():
    from app.models import CierreSocio
    los_socios = Socio.query.order_by(Socio.orden, Socio.nombre).all()
    for mes_viejo, ingresos, sueldo in [('2026-04', 1000000, 100000), ('2026-05', 2000000, 200000),
                                        ('2026-06', 3000000, 300000), ('2026-07', 4000000, 400000)]:
        viejo_c = CierreMensual(mes=mes_viejo, estado='Cerrado', ingresos=ingresos, egresos=0,
                                colchon_entrante=0)
        db.session.add(viejo_c)
        db.session.flush()
        for s in los_socios:
            db.session.add(CierreSocio(cierre_id=viejo_c.id, socio_id=s.id, sueldo=sueldo))
    db.session.commit()

# con el mes abierto sale el preliminar, con sus compromisos y observaciones
post(f'/administracion/cierres/{MES}', {'accion': 'guardar', 'colchon_objetivo': '900.000',
                                        'compromiso_concepto': 'Alquiler', 'compromiso_total': '988.735',
                                        'compromiso_dejar': '800.000', 'caja_chica': '947.800',
                                        'banco': '1.992.931', 'observaciones': 'Compramos herramientas.'})
b = post(f'/administracion/cierres/{MES}/circular')
assert 'Circular generada' in b and 'PRELIMINAR' in b
html = enviados[-1]['html']
assert 'CIRCULAR CONTABLE' in html.upper()
assert 'Alquiler' in html and '988.735' in html
assert 'Compramos herramientas' in html
assert '947.800' in html and '1.992.931' in html
assert 'PRELIMINAR' in html, 'con el mes abierto tiene que avisar que es preliminar'
with app.app_context():
    cc = CierreMensual.query.filter_by(mes=MES).one()
    assert cc.link_circular and cc.numero and cc.compromisos
    assert cc.compromisos[0].concepto == 'Alquiler'

# ── De dónde viene el mes: los 3 anteriores, en el R.O. y en los sueldos ──
assert 'R.O. de los meses anteriores' in html
for etiqueta, resultado, sueldo in [('Jul 2026', '4.000.000', '400.000'),
                                    ('Jun 2026', '3.000.000', '300.000'),
                                    ('May 2026', '2.000.000', '200.000')]:
    assert etiqueta in html, f'falta {etiqueta} en la circular'
    assert resultado in html and sueldo in html, f'faltan los números de {etiqueta}'
assert 'Abr 2026' not in html, 'tiene que traer 3 meses, no más'
assert 'Lo cobrado en los meses anteriores' in html
# Lo que termina cobrando cada socio (sueldo + repago + ganancia), sin tener que ir a la app
assert 'Total a cobrar por socio' in html
tabla = html.split('Total a cobrar por socio')[1].split('</table>')[0]
with app.app_context():
    pesos = app.jinja_env.filters['pesos']
    cc = CierreMensual.query.filter_by(mes=MES).one()
    for fila in cc.socios:
        renglon = tabla.split(fila.socio.nombre)[1].split('</tr>')[0]
        assert pesos(fila.total) in renglon, (fila.socio.nombre, renglon)
    assert pesos(cc.sueldos + (cc.repago or 0) + (cc.ganancia or 0)) in tabla.split('class="total"')[1]
# Cada socio con su fila de sueldos viejos
with app.app_context():
    for s in Socio.query.all():
        assert s.nombre in html.split('Lo cobrado en los meses anteriores')[1]

# ── La preliminar se abre desde la app, sin ir a buscarla a Drive ──
b = B(c.get(f'/administracion/cierres/{MES}'))
assert 'Ver la preliminar' in b, 'falta el botón para abrir la circular preliminar'
with app.app_context():
    assert CierreMensual.query.filter_by(mes=MES).one().link_circular in b

# ── Regenerar después de cambiar algo: primero guarda, después arma el PDF ──
post(f'/administracion/cierres/{MES}', {'accion': 'circular', 'colchon_objetivo': '900.000',
                                        'compromiso_concepto': 'Alquiler', 'compromiso_total': '988.735',
                                        'compromiso_dejar': '800.000', 'caja_chica': '947.800',
                                        'banco': '1.992.931',
                                        'observaciones': 'Cambiamos el proveedor de aceites.'})
with app.app_context():
    assert CierreMensual.query.filter_by(mes=MES).one().observaciones == 'Cambiamos el proveedor de aceites.'
assert 'Cambiamos el proveedor de aceites' in enviados[-1]['html'], \
    'la circular salió con lo de antes: no guardó el cambio antes de armarla'
# Y el botón avisa que está trabajando, porque armar el PDF tarda
b = B(c.get(f'/administracion/cierres/{MES}'))
assert 'data-ocupado=' in b, 'el botón tiene que avisar que está armando el PDF' 

# ya cerrado, la circular sale definitiva
post(f'/administracion/cierres/{MES}', {'accion': 'cerrar', 'modo': 'Automático', 'colchon_objetivo': '900.000',
                                        'pct_repago': '0', 'pct_ganancia': '100',
                                        'fecha_cierre': '2026-08-31', 'cotizacion': '1.535',
                                        'compromiso_concepto': 'Alquiler', 'compromiso_total': '988.735',
                                        'compromiso_dejar': '800.000'})
# al cerrar se armó sola la definitiva, con el mismo nombre que la preliminar (así la reemplaza en Drive)
assert 'PRELIMINAR' not in enviados[-1]['html'], 'al cerrar tenía que armarse la circular definitiva'
assert enviados[-1]['nombre'] == enviados[-2]['nombre'], (enviados[-2]['nombre'], enviados[-1]['nombre'])
# y con el mes cerrado hay botón para regenerarla y para verla
b = B(c.get(f'/administracion/cierres/{MES}'))
# el botón tiene que estar en un formulario propio que apunte a la circular (con formaction quedaba suelto y no hacía nada)
boton = b.split('Regenerar la circular')[0]
assert boton.rfind(f'<form method="post" action="/administracion/cierres/{MES}/circular"') > boton.rfind('</form>'), \
    'el botón de la circular quedó fuera de su formulario'
assert 'formaction=' not in b
assert 'Ver la circular de' in b
b = post(f'/administracion/cierres/{MES}/circular')
assert 'Circular generada' in b and 'PRELIMINAR' not in b
assert 'PRELIMINAR' not in enviados[-1]['html']

drive.llamar, reporte.configurado = original, original_cfg

# ── Filtrar los movimientos del mes por clasificación ──
# El filtro y el total son del navegador: acá se revisa que la pantalla le dé
# todo lo que necesita (los chips de ese mes y, en cada fila, de qué es y cuánto).
with app.app_context():
    for clas, total in [('Bien de uso', 295000), ('Bien de uso', 60000), ('Gasto menor', 12000)]:
        db.session.add(MovimientoContable(fecha=date(2026, 8, 5), tipo='Egreso', mes_imputacion=MES,
                                          clasificacion=clas, concepto=f'Prueba {clas} {total}',
                                          total=total, cobrado=True))
    db.session.add(MovimientoContable(fecha=date(2026, 8, 6), tipo='Egreso', mes_imputacion=MES,
                                      clasificacion=None, concepto='Sin clasificar', total=5000, cobrado=True))
    db.session.commit()

b = B(c.get(f'/administracion/?mes={MES}'))
for clas in ('Bien de uso', 'Gasto menor', 'Sin clasificar'):
    assert f'data-clasif="{clas}"' in b, f'falta el chip de {clas}'
assert b.count('data-clasif="Bien de uso"') == 3, 'un chip y sus dos filas'
assert 'data-total="295000.0"' in b and 'data-tipo="Egreso"' in b, 'las filas no dicen cuánto ni de qué son'
# Se ofrecen exactamente las clasificaciones que ese mes tiene, ni una más
with app.app_context():
    delmes = MovimientoContable.query.filter_by(mes_imputacion=MES).all()
    hay = {m.clasificacion for m in delmes if m.clasificacion}
    if any(not m.clasificacion for m in delmes):
        hay.add('Sin clasificar')
chips = set(re.findall(r'<button type="button" class="chip" data-clasif="([^"]+)"', b))
assert chips == hay, (chips - hay, hay - chips)
print('TODO OK')
