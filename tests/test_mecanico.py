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
assert 'En el taller' in b and 'movil-nav' in b, 'el mecánico cae en la vista del celular'
assert 'no está habilitada' not in b, 'al ingresar no se lo reta'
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
            assert r.status_code == 302 and r.location.endswith('/movil/'), (url, r.status_code, r.location)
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
for url in ['/movil/', f'/movil/?q=P{sufijo}', f'/movil/ot/{oid}', f'/movil/ot/{vieja_id}', f'/movil/vehiculo/{vid}',
            '/movil/stock', '/movil/turnos', '/movil/vehiculos', f'/movil/vehiculos?q=P{sufijo}', '/movil/clientes',
            '/movil/clientes?q=dueno+gol', f'/movil/cliente/{cid}', '/movil/comprar']:
    limpia(url)
assert '5W-30' in B(mec.get(f'/movil/vehiculo/{vid}')) and 'Embrague' in B(mec.get('/movil/turnos'))
assert 'E4 · 2' in limpia(f'/movil/stock?q={sufijo}+mahle')
assert f'Filtro prueba {sufijo}' not in B(mec.get('/movil/stock?q=PROVEESECRETO'))
assert 'Eliminar' not in B(mec.get(f'/movil/ot/{oid}')), 'no puede borrar fotos'

# ── Carga: horas a su nombre aunque mande otro, tareas y repuestos ──
mec.post(f'/ot/{oid}/horas', data={'mecanico': 'Iván', 'horas': '1,5'})
r = mec.post(f'/ot/{oid}/tareas', data={'descripcion': 'Cambio de pastillas'})
assert '/movil/ot/' in r.location, r.location       # vuelve a su vista sin pedirlo
P = lambda d, o=oid: B(mec.post(f'/movil/ot/{o}/repuestos', data=d, follow_redirects=True))
assert 'Cargado' in P({'tipo': 'stock', 'repuesto': f'{rid} · Filtro', 'cantidad': '2', 'precio': '1', 'costo': '1'})
assert 'Anotado' in P({'tipo': 'varios', 'descripcion': 'Abrazadera', 'cantidad': '1', 'precio': '999'})
assert 'Cargado' in P({'tipo': 'stock', 'repuesto': str(sid), 'cantidad': '1'})
assert 'No encontré' in P({'tipo': 'stock', 'repuesto': 'zzz', 'cantidad': '1'})
assert 'Revisá la cantidad' in P({'tipo': 'stock', 'repuesto': str(rid), 'cantidad': '-3'})
assert 'Escribí qué usaste' in P({'tipo': 'varios', 'descripcion': ' ', 'cantidad': '1'})
assert 'ya está cerrada' in P({'tipo': 'stock', 'repuesto': str(rid), 'cantidad': '1'}, vieja_id)
limpia(f'/movil/ot/{oid}')
with app.app_context():
    ot = db.session.get(OrdenTrabajo, oid)
    assert [h.mecanico for h in ot.horas] == ['Bruno'] and ot.estado == 'En proceso'
    stock, varios, sinp = ot.consumos
    assert (stock.precio_unitario, stock.precio_costo, stock.falta_precio) == (77123, 55321, False)
    assert (varios.precio_unitario, varios.falta_precio, sinp.falta_precio) == (0, True, True)
    assert db.session.get(Repuesto, rid).stock_actual == 3 and ot.sin_precio == 2
    varios_id = varios.id

# ── Vehículos y clientes: ve las OT, y el teléfono no se confirma ni buscándolo ──
b = B(mec.get(f'/movil/cliente/{cid}'))
assert 'Service viejo' in b and f'/movil/vehiculo/{vid}' in b and f'/movil/ot/{vieja_id}' in b
assert 'Dueño de Prueba' in B(mec.get('/movil/clientes?q=dueno')) and 'Dueño de Prueba' in B(mec.get(f'/movil/vehiculo/{vid}'))
for secreto in ['5557788', 'Oculta', 'NOTAINTERNA', '11111111']:
    assert 'Dueño de Prueba' not in B(mec.get(f'/movil/clientes?q={secreto}')), secreto

# ── A comprar: anota desde la OT, desde el stock o a mano; no se repite ni se tilda ──
C = lambda **d: mec.post('/movil/comprar', data=d)
b = limpia(f'/movil/ot/{oid}')
assert 'Reponer' in b and 'name="cantidad" value="2,00"' in b   # con coma: '1.375' se leería 1375
assert C(que=str(rid), cantidad='2.0', nota=f'Se usó en la OT {oid}', ot=str(oid)).location.endswith(f'/movil/ot/{oid}#repuestos')
assert 'Ya anotado' in limpia(f'/movil/ot/{oid}') and 'Ya anotado' in limpia(f'/movil/stock?q={sufijo}+mahle')
C(que=f'{rid} · repetido'); C(que='Trapos'); C(que='trapos'); C(que='  '); C(que='Guantes', cantidad='-1')
assert '/movil/stock?q=mahle' in C(que=str(sid), cantidad='1', q='mahle').location
with app.app_context():
    suyos = AComprar.query.filter_by(anotado_por='Bruno Prueba').order_by(AComprar.id).all()
    assert [(a.repuesto_id, a.texto, a.cantidad) for a in suyos] == [(rid, None, 2), (None, 'Trapos', 1), (sid, None, 1)]
    aid = suyos[0].id
b = limpia('/movil/comprar')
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
assert 'id="repuestos"' not in b and 'movil-nav' not in b

# ── Si se va, se desactiva y queda afuera en el momento, con la sesión abierta ──
with app.app_context():
    Usuario.query.filter_by(email=f'mec-{sufijo}@ferro.test').one().activo = False
    db.session.commit()
assert '/login' in mec.get('/movil/').location
print('TODO OK')
