"""ECU del motor y del GNC (marca y modelo) y las fotos generales del vehículo."""
import os
import secrets

os.environ['LOGIN_OBLIGATORIO'] = '1'

from wsgi import app
from app.extensions import db
from app.models import FotoVehiculo, Usuario, Vehiculo
from app.services import drive

app.config['WTF_CSRF_ENABLED'] = False
B = lambda r: r.get_data(as_text=True)
CLAVE = secrets.token_hex(8)
sufijo = secrets.token_hex(3)
JPEG = b'\xff\xd8\xff\xe0' + b'0' * 100

with app.app_context():
    for mail, rol in [('admin', 'Admin'), ('mec', 'MEC')]:
        u = Usuario(email=f'{mail}-{sufijo}@ferro.test', nombre=mail, rol=rol)
        u.set_password(CLAVE)
        db.session.add(u)
    db.session.commit()

pedidos = []
def falso(accion, **datos):
    pedidos.append(dict(datos, accion=accion))
    return {'ok': True, 'id': f'drv{len(pedidos)}', 'nombre': datos.get('nombre')}
drive.llamar = falso

yo, mec = app.test_client(), app.test_client()
yo.post('/login', data={'email': f'admin-{sufijo}@ferro.test', 'password': CLAVE})
mec.post('/login', data={'email': f'mec-{sufijo}@ferro.test', 'password': CLAVE})

# ── se cargan las dos ECU desde el formulario ──
r = yo.post('/clientes/vehiculos/nuevo', data={'tipo': 'Auto', 'patente': 'AB123CD', 'marca': 'Fiat', 'modelo': 'Siena',
            'ecu_marca': 'Marelli', 'ecu_modelo': 'IAW 59F', 'ecu_gnc_marca': 'Tomasetto', 'ecu_gnc_modelo': 'Alaska'})
assert r.status_code == 302, B(r)
with app.app_context():
    v = Vehiculo.query.filter_by(patente='AB123CD').one()
    vid = v.id
    assert (v.ecu_motor, v.ecu_gnc) == ('Marelli IAW 59F', 'Tomasetto Alaska')
f = B(yo.get(f'/clientes/vehiculos/{vid}/editar'))
for texto in ['ECU motor marca', 'ECU motor modelo', 'ECU GNC marca', 'ECU GNC modelo', 'value="Tomasetto"']:
    assert texto in f, texto

b = B(yo.get(f'/clientes/vehiculos/{vid}'))
assert 'ECU motor</dt><dd>Marelli IAW 59F' in b and 'ECU GNC</dt><dd>Tomasetto Alaska' in b
assert 'Fotos del vehículo' in b and 'Todavía no hay fotos.' in b and f'data-url="/clientes/vehiculos/{vid}/fotos"' in b

# ── fotos generales del vehículo, sin separar por ECU; van a la subcarpeta Vehiculos ──
from io import BytesIO
def subir(cliente, desc=''):
    return cliente.post(f'/clientes/vehiculos/{vid}/fotos',
                        data={'imagen': (BytesIO(JPEG), 'f.jpg'), 'descripcion': desc}, content_type='multipart/form-data')
assert subir(yo, 'Etiqueta Marelli').get_json()['ok']
assert subir(mec, 'Centralita GNC').get_json()['ok'], 'Valentino también saca fotos'
assert subir(yo).get_json()['ok'], 'sin descripción también'
r = yo.post(f'/clientes/vehiculos/{vid}/fotos', data={'imagen': (BytesIO(b'no es jpeg'), 'f.jpg')}, content_type='multipart/form-data')
assert r.status_code == 400
assert pedidos[0]['subcarpeta'] == 'Vehiculos' and pedidos[0]['nombre'].startswith(f'VEH{vid}_')
with app.app_context():
    v = db.session.get(Vehiculo, vid)
    assert [f.descripcion for f in v.fotos] == ['Etiqueta Marelli', 'Centralita GNC', None]
    fid_gnc = v.fotos[1].id

b = B(yo.get(f'/clientes/vehiculos/{vid}'))
assert 'Etiqueta Marelli' in b and 'Centralita GNC' in b
assert '<h3' not in b.split('id="fotos"')[1].split('</main>')[0], 'las fotos ya no se separan por ECU: van todas juntas'

# ── Valentino lo ve en su pantalla, edita la descripción pero no borra ──
b = B(mec.get(f'/mecanico/vehiculos/{vid}'))
assert 'ECU GNC</dt><dd>Tomasetto Alaska' in b and 'Centralita GNC' in b and 'eliminar' not in b.split('id="fotos"')[1]
r = mec.post(f'/clientes/vehiculos/fotos/{fid_gnc}/editar', data={'descripcion': 'Centralita Tomasetto'})
assert r.location.endswith(f'/mecanico/vehiculos/{vid}#fotos'), r.location
assert mec.post(f'/clientes/vehiculos/fotos/{fid_gnc}/eliminar').status_code == 403

r = yo.post(f'/clientes/vehiculos/fotos/{fid_gnc}/eliminar')
assert r.location.endswith(f'/clientes/vehiculos/{vid}#fotos')
assert pedidos[-1] == {'accion': 'borrar_foto', 'id': 'drv2'}
with app.app_context():
    assert db.session.get(FotoVehiculo, fid_gnc) is None

# ── la moto tiene ECU del motor pero no de GNC; fotos tienen todos ──
yo.post('/clientes/vehiculos/nuevo', data={'tipo': 'Moto', 'patente': '123ABC', 'ecu_marca': 'Keihin', 'ecu_gnc_marca': 'Nada'})
with app.app_context():
    m = Vehiculo.query.filter_by(patente='123ABC').one()
    assert m.ecu_motor == 'Keihin' and m.ecu_gnc_marca is None
    mid = m.id
b = B(yo.get(f'/clientes/vehiculos/{mid}'))
assert 'ECU motor' in b and 'ECU GNC' not in b and 'Fotos del vehículo' in b
yo.post('/clientes/vehiculos/nuevo', data={'tipo': 'Lancha', 'patente': 'REY-017019', 'nombre': 'Nemo'})
with app.app_context():
    lid = Vehiculo.query.filter_by(nombre='Nemo').one().id
assert 'Fotos del vehículo' in B(yo.get(f'/clientes/vehiculos/{lid}'))
# ── con la clave de seguridad prendida, como en el servidor: vehículo con OT y sin fotos
#    (no hay ningún otro formulario en la página; la clave tiene que venir en la caja de fotos) ──
import re
from app.models import OrdenTrabajo
with app.app_context():
    con_ot = Vehiculo(patente='AC456EF', marca='Ford', modelo='Ka')
    db.session.add(con_ot)
    db.session.flush()
    db.session.add(OrdenTrabajo(id=OrdenTrabajo.proximo_numero(), vehiculo=con_ot, estado='Finalizada', detalle='Falla motor'))
    db.session.commit()
    oid = con_ot.id
app.config['WTF_CSRF_ENABLED'] = True
for cliente, pagina in [(yo, f'/clientes/vehiculos/{oid}'), (mec, f'/mecanico/vehiculos/{oid}')]:
    b = B(cliente.get(pagina))
    caja = b.split('data-subir-fotos')[1].split('</div>')[0]
    clave = re.search(r'name="csrf_token" value="([^"]+)"', caja).group(1)
    sin = cliente.post(f'/clientes/vehiculos/{oid}/fotos', data={'imagen': (BytesIO(JPEG), 'f.jpg')}, content_type='multipart/form-data')
    assert sin.status_code == 400, 'sin la clave se rechaza'
    con = cliente.post(f'/clientes/vehiculos/{oid}/fotos', data={'imagen': (BytesIO(JPEG), 'f.jpg')},
                       content_type='multipart/form-data', headers={'X-CSRFToken': clave})
    assert con.status_code == 200 and con.get_json()['ok'], (pagina, con.status_code)
app.config['WTF_CSRF_ENABLED'] = False
print('ECU OK')
