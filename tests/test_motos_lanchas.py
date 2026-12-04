"""Motos y lanchas: alta con sus propios datos, OT y reporte con lo que corresponde a cada una."""
from datetime import date
from wsgi import app
from app.extensions import db
from app.models import OrdenTrabajo, Vehiculo
from app.services import reporte
app.config['WTF_CSRF_ENABLED'] = False
c = app.test_client()
B = lambda r: r.get_data(as_text=True)


def post(url, datos):
    return B(c.post(url, data=datos, follow_redirects=True))


def vehiculo(patente):
    with app.app_context():
        return Vehiculo.query.filter_by(patente=patente).first()


# ── Moto: igual que un auto, con cilindrada y sin tracción ──
b = post('/clientes/vehiculos/nuevo', {'tipo': 'Moto', 'patente': '123 abc', 'marca': 'Honda', 'modelo': 'CB 250',
                                       'motor': '250 cc', 'anio': '2015', 'kilometraje': '30.000',
                                       'traccion': '4x4', 'color': 'Roja', 'vin': 'ABC'})
assert 'Moto 123ABC guardada' in b, b[-1500:]
m = vehiculo('123ABC')
assert (m.tipo, m.motor, m.color, m.kilometraje) == ('Moto', '250 cc', 'Roja', 30000)
assert m.traccion is None, 'la moto no tiene tracción'
assert 'Cilindrada' in b and '123 ABC' in b, 'la ficha de la moto'
# La patente vieja de moto (123ABC) no vale para un auto
b = post('/clientes/vehiculos/nuevo', {'tipo': 'Auto', 'patente': '456DEF'})
assert 'no tiene formato de patente' in b

# ── Lancha: nombre, matrícula, casco, motor y horas de marcha ──
b = post('/clientes/vehiculos/nuevo', {'tipo': 'Lancha', 'nombre': 'Nemo', 'patente': 'rey 017018',
                                       'casco': 'Campanili 590', 'anio': '2010', 'marca': 'Yamaha', 'modelo': 'F90',
                                       'potencia': '90 HP', 'anio_motor': '2018', 'kilometraje': '350',
                                       'color': 'Blanca', 'vin': 'X', 'traccion': 'Trasera', 'motor': '1.6'})
assert 'Lancha REY017018 guardada' in b, b[-1500:]
l = vehiculo('REY017018')
assert (l.tipo, l.nombre, l.casco, l.potencia, l.anio, l.anio_motor, l.kilometraje) == \
    ('Lancha', 'Nemo', 'Campanili 590', '90 HP', 2010, 2018, 350)
assert (l.color, l.vin, l.traccion, l.motor) == (None, None, None, None), 'lo que no es de lancha queda vacío'
assert l.descripcion == 'Nemo · Campanili 590 · Yamaha F90 90 HP'
lid = l.id
assert 'REY 017018' in b and 'Horas de marcha' in b and '350 hs' in b, 'la ficha de la lancha'
assert 'Tracción' not in b and 'VIN' not in b
# Matrícula sin números, o repetida
assert 'no tiene formato de matrícula' in post('/clientes/vehiculos/nuevo', {'tipo': 'Lancha', 'patente': 'REY'})
assert 'ya está cargada' in post('/clientes/vehiculos/nuevo', {'tipo': 'Lancha', 'patente': 'REY-017018'})

# ── El listado filtra por tipo y busca por nombre de la embarcación ──
b = B(c.get('/clientes/vehiculos?tipo=Lancha'))
assert 'Nemo' in b and 'CB 250' not in b
assert 'Nemo' in B(c.get('/clientes/vehiculos?q=nemo'))
b = B(c.get('/clientes/vehiculos?tipo=Moto'))
assert 'CB 250' in b and 'Nemo' not in b

# ── OT de lancha: hay que decir si es del motor o general ──
datos = {'patente': 'REY017018', 'km_entrada': '380', 'detalle': 'Service 100 horas',
         'fecha_ingreso': date.today().isoformat()}
b = post('/ot/nueva', datos)
assert 'servicio del motor o un servicio general' in b
b = post('/ot/nueva', dict(datos, area='Motor'))
with app.app_context():
    ot = OrdenTrabajo.query.filter_by(vehiculo_id=lid).first()
    assert ot is not None and ot.area == 'Motor', b[-1500:]
    assert db.session.get(Vehiculo, lid).kilometraje == 380, 'las horas de la OT actualizan las de la lancha'
    otid = ot.id
assert 'Servicio motor' in B(c.get(f'/ot/{otid}'))

# Una OT de auto no guarda área aunque venga en el formulario
with app.app_context():
    auto = Vehiculo.query.filter_by(tipo='Auto').first(); apat = auto.patente
post('/ot/nueva', {'patente': apat, 'detalle': 'Frenos', 'area': 'Motor', 'fecha_ingreso': date.today().isoformat()})
with app.app_context():
    assert OrdenTrabajo.query.filter_by(detalle='Frenos').first().area is None

# ── Alta de lancha desde la OT ──
b = post('/ot/nueva', {'v_nuevo': '1', 'v_tipo': 'Lancha', 'v_patente': 'ROS 1234', 'v_nombre': 'Gaviota',
                       'v_casco': 'Canestrari 168', 'v_marca': 'Mercury', 'v_potencia': '60 HP',
                       'v_motor': 'no va', 'area': 'General', 'detalle': 'Cambiar herrajes',
                       'fecha_ingreso': date.today().isoformat()})
g = vehiculo('ROS1234')
assert g is not None and (g.tipo, g.nombre, g.casco, g.potencia, g.motor) == \
    ('Lancha', 'Gaviota', 'Canestrari 168', '60 HP', None), b[-1500:]
with app.app_context():
    gid = OrdenTrabajo.query.filter_by(vehiculo_id=g.id).first().id

# ── Cierre de service de lancha: el checklist es el de la lancha ──
b = post(f'/ot/{otid}/cerrar', {'cobrado': 'sin_cargo', 'motivo_sin_cargo': 'Cortesía', 'clasificacion': 'Servicio',
                                'fecha_fin': date.today().isoformat(), 'aceite_motor': '1',
                                'aceite_motor_detalle': 'Yamalube 10W30', 'aceite_caja': '1',
                                'aceite_caja_detalle': 'Yamalube gear', 'filtro_aire': '1', 'filtro_habitaculo': '1',
                                'aceite_diferencial': '1', 'scaneo': '1', 'km_proximo_service': '480'})
with app.app_context():
    ot = db.session.get(OrdenTrabajo, otid)
    assert ot.estado == 'Finalizada', b[-1500:]
    assert ot.aceite_caja and ot.aceite_caja_detalle == 'Yamalube gear'
    assert not ot.filtro_aire and not ot.filtro_habitaculo and not ot.aceite_diferencial and not ot.scaneo, \
        'lo que la lancha no tiene queda en NO'
    html = reporte.armar_html(ot)
assert 'Embarcación' in html and 'Nemo' in html and 'REY 017018' in html and 'Campanili 590' in html
assert 'Yamaha F90 90 HP' in html and '380 HS' in html and '480 HS' in html
assert 'Aceite de pata' in html and 'Yamalube gear' in html
assert 'habitáculo' not in html.lower() and 'diferencial' not in html.lower() and 'Escaneo' not in html
assert 'Motores fuera de borda' in html
b = B(c.get(f'/ot/{otid}'))
assert 'Aceite de pata' in b and '480 hs' in b

# El servicio general no lleva checklist ni horas
with app.app_context():
    html = reporte.armar_html(db.session.get(OrdenTrabajo, gid))
assert 'Gaviota' in html and 'Lubricantes' not in html and 'PRÓXIMO SERVICIO' not in html

# ── Reporte de moto: sin diferencial ni habitáculo; el de auto, como siempre ──
with app.app_context():
    moto = db.session.get(Vehiculo, m.id)
    ot_moto = OrdenTrabajo(id=OrdenTrabajo.proximo_numero(), vehiculo=moto, km_entrada=31000,
                           detalle='Service', estado='Pendiente')
    db.session.add(ot_moto); db.session.commit()
    html = reporte.armar_html(ot_moto)
    assert 'Moto' in html and '123 ABC' in html and 'Aceite de transmisión' in html and '31.000 KM' in html
    assert 'diferencial' not in html.lower() and 'habitáculo' not in html.lower()
    ot_auto = OrdenTrabajo.query.filter(OrdenTrabajo.vehiculo.has(tipo='Auto')).first()
    html = reporte.armar_html(ot_auto)
    assert 'Aceite de diferencial' in html and 'Filtro de habitáculo' in html and ' KM' in html
    assert 'Embarcación' not in html

# Las pantallas abren con los tres tipos mezclados
for url in ['/clientes/vehiculos', f'/clientes/vehiculos/{lid}', f'/clientes/vehiculos/{lid}/editar',
            f'/clientes/vehiculos/{m.id}/editar', '/ot/', '/ot/nueva', f'/ot/{gid}', f'/ot/{gid}/editar', '/clientes/']:
    r = c.get(url)
    assert r.status_code == 200, (url, r.status_code)

print('MOTOS Y LANCHAS OK')
