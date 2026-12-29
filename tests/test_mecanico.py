"""Usuario MEC: carga trabajo en las OT y no llega a ver un solo precio."""
import os
import re
import secrets

os.environ['LOGIN_OBLIGATORIO'] = '1'

from datetime import date, timedelta

from wsgi import app
from app.extensions import db
from app.models import (AComprar, Cliente, ConsumoOT, FotoOT, OrdenTrabajo, RegistroHoras, Repuesto, Turno, Usuario, Vehiculo)
from app.permisos import PERMITIDO_MEC

app.config['WTF_CSRF_ENABLED'] = False
B = lambda r: r.get_data(as_text=True)
CLAVE = secrets.token_hex(8)      # solo para esta corrida
sufijo = secrets.token_hex(3)

with app.app_context():
    for mail, nombre, rol in [('mec', 'Bruno Prueba', 'MEC'), ('ivan', 'Iván Prueba', 'Mecanico')]:
        u = Usuario(email=f'{mail}-{sufijo}@ferro.test', nombre=nombre, rol=rol)
        u.set_password(CLAVE)
        db.session.add(u)
    cli = Cliente(nombre='Dueño de Prueba', telefono='3415557788', email='secreto@ejemplo.com',
                  direccion='Calle Oculta 123', cuit='20-11111111-2', notas='NOTAINTERNA')
    veh = Vehiculo(patente=f'P{sufijo.upper()}', cliente=cli, marca='VW', modelo='Gol', kilometraje=90000)
    # precios bien reconocibles, para buscarlos en el HTML
    rep = Repuesto(nombre=f'Filtro prueba {sufijo}', marca='MAHLE', proveedor='PROVEESECRETO', stock_actual=5,
                   precio_venta=77123, precio_costo=55321, costo_lista=55321, estanteria='E4', estante='2')
    sinp = Repuesto(nombre=f'Junta prueba {sufijo}', stock_actual=1, precio_venta=0)
    vieja = OrdenTrabajo(id=OrdenTrabajo.proximo_numero(), cliente=cli, vehiculo=veh, estado='Finalizada',
                         fecha_fin=date.today(), detalle='Service viejo', monto_acordado=66999,
                         presupuesto_cliente=66999, total_cobrado=0, aceite_motor=True, aceite_motor_detalle='5W-30')
    db.session.add_all([cli, veh, rep, sinp, vieja])
    db.session.flush()
    db.session.add(ConsumoOT(ot=vieja, repuesto=rep, cantidad=1, precio_unitario=77123, precio_costo=55321,
                             descripcion=rep.nombre))
    ot = OrdenTrabajo(id=vieja.id + 1, cliente=cli, vehiculo=veh, estado='Pendiente', detalle='Ruido al frenar',
                      presupuesto_cliente=66999)
    db.session.add(ot)
    db.session.add(FotoOT(ot=ot, archivo='x.jpg'))
    db.session.add(Turno(fecha=date.today() + timedelta(days=1), cliente=cli, vehiculo=veh, motivo='Embrague',
                         telefono='3415557788'))
    db.session.commit()
    oid, vieja_id, vid, rid, sid, cid = ot.id, vieja.id, veh.id, rep.id, sinp.id, cli.id

mec, ivan = app.test_client(), app.test_client()
b = B(mec.post('/login', data={'email': f'mec-{sufijo}@ferro.test', 'password': CLAVE}, follow_redirects=True))
assert 'class="sidebar"' in b and '/mecanico/comprar' in b, 'cae en su taller, con el menú a la izquierda'
assert 'no está habilitada' not in b, 'al ingresar no se lo reta'
for ajeno in ['Cotizador', 'Presupuestos', 'Ventas', 'Movimientos', 'Caja chica', 'Configuración', 'Nueva OT']:
    assert ajeno not in re.sub(r'<script.*?</script>', '', b, flags=re.S), ajeno
assert 'no está habilitada' not in B(mec.get('/movil/', follow_redirects=True)), 'el acceso directo viejo lo lleva al nuevo'
b = B(ivan.post('/login', data={'email': f'ivan-{sufijo}@ferro.test', 'password': CLAVE}, follow_redirects=True))
assert 'Tablero' in b and 'Movimientos' in b, 'a Iván no le cambia nada'

# ── Todas las rutas de la app, una por una: lo que no está en la lista, cerrado ──
cerradas = 0
for regla in app.url_map.iter_rules():
    if regla.endpoint in PERMITIDO_MEC:
        continue
    url = re.sub(r'<(?:(\w+):)?\w+>', lambda m: '1' if m.group(1) == 'int' else 'x', regla.rule)
    for metodo in regla.methods & {'GET', 'POST'}:
        r = mec.open(url, method=metodo)
        if metodo == 'POST':
            assert r.status_code == 403, (url, r.status_code)
        else:
            assert r.status_code == 302 and r.location.endswith('/mecanico/'), (url, r.status_code, r.location)
        cerradas += 1
assert cerradas > 100, cerradas
with app.app_context():
    assert db.session.get(OrdenTrabajo, oid).estado == 'Pendiente'

# ── Lo que sí ve: sin plata, sin teléfono, sin proveedor ──
def limpia(url):
    r = mec.get(url)
    assert r.status_code == 200, (url, r.status_code)
    h = B(r)
    visible = re.sub(r'<script.*?</script>', '', h, flags=re.S)
    for malo in ['$', '77.123', '77123', '55.321', '55321', '66.999', '66999', '5557788', 'PROVEESECRETO',
                 'secreto@', 'Oculta', '11111111', 'NOTAINTERNA', 'wa.me', 'cost', 'recio', 'anancia']:
        assert malo not in visible, (url, malo)
    return h
for url in ['/mecanico/', f'/mecanico/?q=P{sufijo}', '/mecanico/?estado=Finalizada', '/mecanico/?todos=1',
            f'/mecanico/ot/{oid}', f'/mecanico/ot/{vieja_id}', f'/mecanico/vehiculos/{vid}',
            '/mecanico/stock', '/mecanico/stock?filtro=bajo&orden=costo', '/mecanico/turnos', '/mecanico/turnos?vista=todos',
            '/mecanico/turnos?vista=mes', f'/mecanico/turnos?vista=dia&fecha={date.today() + timedelta(days=1)}',
            '/mecanico/vehiculos', f'/mecanico/vehiculos?q=P{sufijo}&tipo=Auto&orden=km', '/mecanico/clientes',
            '/mecanico/clientes?q=dueno+gol&orden=telefono', f'/mecanico/clientes/{cid}', '/mecanico/comprar']:
    b = limpia(url)
    assert 'class="sidebar"' in b, url
    # ningún enlace ni botón lleva a una pantalla que tiene cerrada
    for destino in re.findall(r'(?:href|action|hx-get|data-url)="(/[^"#?]*)|location=\'(/[^\'?]*)', b):
        destino = destino[0] or destino[1]
        assert destino.startswith(('/mecanico/', '/static/', '/logout', f'/ot/{oid}/', f'/ot/{vieja_id}/', '/ot/fotos/',
                                     f'/clientes/vehiculos/{vid}/fotos/', '/clientes/vehiculos/fotos/')), (url, destino)
# al buscar, htmx recibe solo la tabla
for url in ['/mecanico/', '/mecanico/vehiculos', '/mecanico/clientes', '/mecanico/stock']:
    b = B(mec.get(url, headers={'HX-Request': 'true'}))
    assert '<table' in b and 'class="sidebar"' not in b, url
# ni buscando ni ordenando se confirma lo que no ve
assert 'Ruido al frenar' in B(mec.get('/mecanico/?q=dueno')) and 'Embrague' in B(mec.get('/mecanico/turnos?q=embrague'))
assert 'Ruido al frenar' not in B(mec.get('/mecanico/?q=5557788')) and 'Embrague' not in B(mec.get('/mecanico/turnos?q=5557788'))
assert 'Embrague' in B(ivan.get('/turnos/?q=5557788')), 'Iván sí busca por teléfono'
assert '5W-30' in B(mec.get(f'/mecanico/vehiculos/{vid}')) and 'Embrague' in B(mec.get('/mecanico/turnos'))
assert 'E4 · 2' in limpia(f'/mecanico/stock?q={sufijo}+mahle')
assert f'Filtro prueba {sufijo}' not in B(mec.get('/mecanico/stock?q=PROVEESECRETO'))
assert 'Eliminar' not in B(mec.get(f'/mecanico/ot/{oid}')), 'no puede borrar fotos'

# ── Carga: horas a su nombre aunque mande otro, tareas y repuestos ──
mec.post(f'/ot/{oid}/horas', data={'mecanico': 'Iván', 'horas': '1,5'})
r = mec.post(f'/ot/{oid}/tareas', data={'descripcion': 'Cambio de pastillas'})
assert '/mecanico/ot/' in r.location, r.location       # vuelve a su vista sin pedirlo
P = lambda d, o=oid: B(mec.post(f'/mecanico/ot/{o}/repuestos', data=d, follow_redirects=True))
assert 'Cargado' in P({'tipo': 'stock', 'repuesto': f'{rid} · Filtro', 'cantidad': '2', 'precio': '1', 'costo': '1'})
assert 'Anotado' in P({'tipo': 'varios', 'descripcion': 'Abrazadera', 'cantidad': '1', 'precio': '999'})
assert 'Cargado' in P({'tipo': 'stock', 'repuesto': str(sid), 'cantidad': '1'})
assert 'No encontré' in P({'tipo': 'stock', 'repuesto': 'zzz', 'cantidad': '1'})
assert 'Revisá la cantidad' in P({'tipo': 'stock', 'repuesto': str(rid), 'cantidad': '-3'})
assert 'Escribí qué usaste' in P({'tipo': 'varios', 'descripcion': ' ', 'cantidad': '1'})
assert 'ya está cerrada' in P({'tipo': 'stock', 'repuesto': str(rid), 'cantidad': '1'}, vieja_id)
limpia(f'/mecanico/ot/{oid}')
with app.app_context():
    ot = db.session.get(OrdenTrabajo, oid)
    assert [h.mecanico for h in ot.horas] == ['Bruno'] and ot.estado == 'En proceso'
    stock, varios, sinp = ot.consumos
    assert (stock.precio_unitario, stock.precio_costo, stock.falta_precio) == (77123, 55321, False)
    assert (varios.precio_unitario, varios.falta_precio, sinp.falta_precio) == (0, True, True)
    assert db.session.get(Repuesto, rid).stock_actual == 3 and ot.sin_precio == 2
    varios_id = varios.id

# ── Vehículos y clientes: ve las OT, y el teléfono no se confirma ni buscándolo ──
b = B(mec.get(f'/mecanico/clientes/{cid}'))
assert 'Service viejo' in b and f'/mecanico/vehiculos/{vid}' in b and f'/mecanico/ot/{vieja_id}' in b
assert 'Dueño de Prueba' in B(mec.get('/mecanico/clientes?q=dueno')) and 'Dueño de Prueba' in B(mec.get(f'/mecanico/vehiculos/{vid}'))
for secreto in ['5557788', 'Oculta', 'NOTAINTERNA', '11111111']:
    assert 'Dueño de Prueba' not in B(mec.get(f'/mecanico/clientes?q={secreto}')), secreto

# ── Stock: la misma tabla configurable, y los filtros por columna solo en lo que ve ──
b = limpia(f'/mecanico/stock?q={sufijo}')
assert 'tabla-config' in b and 'Filtrar por columna' in b and 'name="f_costo"' not in b and 'name="f_proveedor"' not in b
assert 'Reponer' not in b and 'Reponer' not in limpia(f'/mecanico/ot/{oid}')
assert f'Filtro prueba {sufijo}' in limpia(f'/mecanico/stock?q={sufijo}&f_marca=mahl')
assert f'Filtro prueba {sufijo}' not in B(mec.get(f'/mecanico/stock?q={sufijo}&f_marca=bosch'))
# lo que no ve no se puede usar para adivinar: el filtro se ignora y salen los dos repuestos de prueba
for f in ['f_proveedor=NOEXISTE', 'f_costo=>999999999', 'f_venta=<0']:
    b = limpia(f'/mecanico/stock?q={sufijo}&{f}')
    assert f'Filtro prueba {sufijo}' in b and f'Junta prueba {sufijo}' in b, f

# ── A comprar: anota a mano o del stock; no se repite ni se tilda ──
C = lambda **d: mec.post('/mecanico/comprar', data=d)
assert C(que=str(rid), cantidad='2', nota=f'Se usó en la OT {oid}').location.endswith('/mecanico/comprar')
C(que=f'{rid} · repetido'); C(que='Trapos'); C(que='trapos'); C(que='  '); C(que='Guantes', cantidad='-1')
C(que=str(sid))
with app.app_context():
    suyos = AComprar.query.filter_by(anotado_por='Bruno Prueba').order_by(AComprar.id).all()
    assert [(a.repuesto_id, a.texto, a.cantidad) for a in suyos] == [(rid, None, 2), (None, 'Trapos', 1), (sid, None, 1)]
    aid = suyos[0].id
b = limpia('/mecanico/comprar')
assert 'Trapos' in b and f'Se usó en la OT {oid}' in b
assert mec.post(f'/stock/comprar/{aid}/listo').status_code == 403 and mec.post(f'/stock/comprar/{aid}/eliminar').status_code == 403
b = B(ivan.get('/stock/comprar'))
assert 'Bruno Prueba' in b and '$ 110.642' in b     # Iván ve quién lo anotó y cuánto sale (2 × 55.321)
print('MECÁNICO OK')

# ── Iván ve todo, con el aviso, y lo completa ──
b = B(ivan.get(f'/ot/{oid}'))
assert '77.123' in b and 'Hay 2 repuestos cargados' in b and b.count('Falta precio') == 2
assert 'Falta precio' in B(ivan.get('/ot/'))
b = B(ivan.post(f'/ot/consumos/{varios_id}/editar', follow_redirects=True,
                data={'cantidad': '1', 'precio': '2.500', 'costo': '1.000', 'descripcion': 'Abrazadera'}))
assert 'Hay un repuesto cargado' in b and '2.500' in b
b = B(ivan.get(f'/movil/ot/{oid}'))
assert 'name="mecanico"' in b and '<option selected>Iván</option>' in b and '<option >Bruno</option>' in b
assert 'id="repuestos"' not in b

# ── Si se va, se desactiva y queda afuera en el momento, con la sesión abierta ──
with app.app_context():
    Usuario.query.filter_by(email=f'mec-{sufijo}@ferro.test').one().activo = False
    db.session.commit()
assert '/login' in mec.get('/mecanico/').location
print('TODO OK')
