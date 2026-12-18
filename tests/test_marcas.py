"""Un código con varias marcas: cada una con su stock, su costo y su precio, y se elige al usarla."""
import re
from datetime import date

from wsgi import app
from app.extensions import db
from app.models import (
    ConfigMarkup, ConsumoOT, IngresoStock, IngresoStockItem, OrdenTrabajo, Proveedor, Repuesto, RepuestoMarca,
)
from app.services.stock import (
    buscar_repuesto, confirmar_ingreso, elegir_repuesto, posibles_duplicados, separar_marcas, usos_del_proveedor,
)
app.config['WTF_CSRF_ENABLED'] = False
c = app.test_client()
B = lambda r: r.get_data(as_text=True)
def post(url, d=None): return B(c.post(url, data=d or {}, follow_redirects=True))

with app.app_context():
    for nombre in ('Maugeri Prueba', 'Gatti Prueba'):
        db.session.add(Proveedor(nombre=nombre))
    db.session.add(ConfigMarkup(proveedor='Maugeri Prueba', marca_envase=None, markup=1.4))
    rep = Repuesto(id=7001, nombre='JUNTA ESCAPE PRUEBA', marca='ILLINOIS', nro_parte='JAE-459', proveedor='Gatti Prueba',
                   cod_proveedor='821485', costo_lista=9500, markup=1.4, stock_actual=1,
                   comp_marca='FIAT', comp_modelo='PALIO / FIORINO', comp_motor='EVO 1.4 8V', estanteria='E2', estante='3')
    db.session.add(rep)
    from app.services.stock import recalcular_precio_venta
    recalcular_precio_venta(rep)
    # Las marcas como se cargaban antes: una que se compra (Sabó, con proveedor y precio) y un número equivalente
    rep.otras_marcas.append(RepuestoMarca(marca='SABÓ', nro_parte='84612J', proveedor='Maugeri Prueba',
                                          cod_proveedor='118857', costo=2437, fecha_costo=date(2026, 12, 16)))
    rep.otras_marcas.append(RepuestoMarca(nro_parte='7S659A299CB'))
    db.session.commit()

# ── Al migrar, la marca que se compra pasa a ser un repuesto propio; el número equivalente queda ──
with app.app_context():
    pasadas = separar_marcas()
    db.session.commit()
    assert len(pasadas) == 1
    sabo = pasadas[0]
    sid = sabo.id
    r = db.session.get(Repuesto, 7001)
    assert sabo.grupo_id == 7001 and (sabo.marca, sabo.proveedor, sabo.cod_proveedor, sabo.nro_parte) == \
        ('SABÓ', 'Maugeri Prueba', '118857', '84612J')
    assert (sabo.costo_lista, sabo.precio_venta, sabo.stock_actual) == (2437, round(2437 * 1.4, 2), 0)
    assert sabo.precio_fecha == date(2026, 12, 16)
    assert (sabo.nombre, sabo.estanteria, sabo.comp_modelo) == ('JUNTA ESCAPE PRUEBA', 'E2', 'PALIO / FIORINO')
    assert r.stock_actual == 1 and r.costo_lista == 9500, 'el stock y el precio del principal no cambian'
    assert [m.nro_parte for m in r.otras_marcas] == ['7S659A299CB']
    assert [m.id for m in r.familia] == [7001, sid] and sabo.nombre_con_marca == 'JUNTA ESCAPE PRUEBA · SABÓ'
    assert separar_marcas() == [], 'la segunda vez no hay nada para pasar'

# ── En la ficha se ven las dos marcas con su stock y su precio; en la de Sabó, de quién es ──
b = B(c.get('/stock/7001'))
assert 'id="variantes"' in b and f'/stock/{sid}' in b and '2 marcas' in b and 'Otros códigos' in b and '7S659A299CB' in b
b = B(c.get(f'/stock/{sid}'))
assert 'Es otra marca del' in b and '#7001 · SABÓ' in b and f'#{sid}' not in b
# en el listado, Sabó va debajo del 1216 aunque se busque solo una de las dos
for q in ('SABÓ', 'ILLINOIS', '84612J', '7S659A299CB'):
    b = B(c.get(f'/stock/?q={q}'))
    assert b.index("/stock/7001'") < b.index(f"/stock/{sid}'") and 'class="clickable variante oculta"' in b, q
    assert 'FerroDesplegar(this, 7001' in b, 'la flechita para ver las marcas' 

# ── Agregar otra marca desde la ficha ──
b = post('/stock/7001/marca-nueva', {'marca': '', 'costo_lista': '1'})
assert 'Poné de qué marca es' in b
b = post('/stock/7001/marca-nueva', {'marca': 'TARANTO', 'proveedor': 'Gatti Prueba', 'costo_lista': '5.000,50'})
assert 'Marca TARANTO agregada al 7001' in b and str(Repuesto.ID_MARCAS) not in b
with app.app_context():
    taranto = Repuesto.query.filter_by(marca='TARANTO').one()
    tid = taranto.id
    assert taranto.grupo_id == 7001 and taranto.costo_lista == 5000.5 and taranto.stock_actual == 0
    assert taranto.id > Repuesto.ID_MARCAS and taranto.codigo == 7001, 'el número de la marca es interno'
    assert sid > Repuesto.ID_MARCAS, 'las marcas separadas también' 
    assert taranto.precio_venta == round(5000.5 * 1.4, 2), 'sin regla para Gatti usa el markup del principal'
    # agregarla desde la ficha de una marca la cuelga igual del principal
    c.post(f'/stock/{sid}/marca-nueva', data={'marca': 'OTRA PRUEBA'})
    assert Repuesto.query.filter_by(marca='OTRA PRUEBA').one().grupo_id == 7001
    # no son duplicados entre ellas aunque se llamen igual
    assert not [o for o, _ in posibles_duplicados(db.session.get(Repuesto, sid)) if o.principal.id == 7001]

# ── Elegir la marca: el código solo no alcanza; el nº de parte de una marca, sí ──
with app.app_context():
    assert elegir_repuesto('7001 · JUNTA ESCAPE PRUEBA')[0] is None
    assert 'varias marcas' in elegir_repuesto('7001 · JUNTA ESCAPE PRUEBA')[1]
    assert elegir_repuesto('7001 · JUNTA ESCAPE PRUEBA', str(sid))[0].id == sid
    assert elegir_repuesto('7001', '7001')[0].id == 7001
    assert 'no es de ese repuesto' in elegir_repuesto('7001', '1000')[1]
    assert elegir_repuesto('84612J')[0].id == sid and buscar_repuesto('84612J').id == sid
    assert elegir_repuesto('7S659A299CB')[0].id == 7001

# ── Comprar la Sabó: entra a la Sabó, con su costo, y el principal no se toca ──
with app.app_context():
    ing = IngresoStock(proveedor='Maugeri Prueba', fecha=date(2026, 12, 17), estado='Borrador')
    db.session.add(ing); db.session.commit(); iid = ing.id
b = post(f'/stock/ingresos/{iid}/items', {'repuesto': '7001 · JUNTA ESCAPE PRUEBA', 'cantidad': '2', 'costo_unitario': '2.500'})
assert 'varias marcas' in b and 'elegí cuál' in b
b = B(c.get(f'/stock/ingresos/{iid}'))
assert 'data-marcas' in b and 'js/marcas.js' in b and '"7001": [' in b
post(f'/stock/ingresos/{iid}/items', {'repuesto': '7001 · JUNTA ESCAPE PRUEBA', 'marca': str(sid), 'cantidad': '2', 'costo_unitario': '2.500'})
post(f'/stock/ingresos/{iid}/confirmar')
with app.app_context():
    s, r = db.session.get(Repuesto, sid), db.session.get(Repuesto, 7001)
    assert (s.stock_actual, s.costo_lista, s.precio_origen) == (2, 2500, 'compra Maugeri Prueba')
    assert (r.stock_actual, r.costo_lista) == (1, 9500)

# ── En la OT: pregunta la marca, descuenta de esa y la descripción la dice ──
with app.app_context():
    ot = OrdenTrabajo.query.filter(OrdenTrabajo.estado != 'Cerrada').first()
    oid = ot.id
b = post(f'/ot/{oid}/repuestos', {'tipo': 'stock', 'repuesto': '7001 · JUNTA ESCAPE PRUEBA', 'cantidad': '1'})
assert 'elegí cuál' in b
b = B(c.get(f'/ot/{oid}'))
assert 'data-marcas' in b and 'SAB\\u00d3 \\u00b7 Maugeri Prueba \\u00b7 stock 2' in b
post(f'/ot/{oid}/repuestos', {'tipo': 'stock', 'repuesto': '7001 · JUNTA ESCAPE PRUEBA', 'marca': str(sid), 'cantidad': '1'})
with app.app_context():
    consumo = ConsumoOT.query.filter_by(ot_id=oid, repuesto_id=sid).one()
    assert consumo.descripcion == 'JUNTA ESCAPE PRUEBA · SABÓ' and consumo.precio_unitario == round(2500 * 1.4, 2)
    assert db.session.get(Repuesto, sid).stock_actual == 1 and db.session.get(Repuesto, 7001).stock_actual == 1
# en la lista para elegir aparece el código una vez, no cada marca suelta
assert not re.search(rf'<option value="{sid} ·', b)

# ── El mecánico también elige la marca, sin ver costos ni precios ──
with app.app_context():
    from app.models import Usuario
    import secrets
    clave = secrets.token_hex(8)
    u = Usuario(email='mec-marcas@ferro.test', nombre='Mec Marcas', rol='MEC'); u.set_password(clave)
    db.session.add(u); db.session.commit()
mec = app.test_client()
mec.post('/login', data={'email': 'mec-marcas@ferro.test', 'password': clave})
b = B(mec.get(f'/mecanico/ot/{oid}'))
i = b.index('FerroMarcas(')
assert 'stock 1' in b[i:i + 900] and 'costo' not in b[i:i + 900] and '$' not in b[i:i + 900], b[i:i + 900]
r = mec.post(f'/mecanico/ot/{oid}/repuestos', data={'tipo': 'stock', 'repuesto': '7001', 'cantidad': '1'}, follow_redirects=True)
assert 'elegí cuál' in B(r)
mec.post(f'/mecanico/ot/{oid}/repuestos', data={'tipo': 'stock', 'repuesto': '7001', 'marca': str(sid), 'cantidad': '1'})
with app.app_context():
    assert db.session.get(Repuesto, sid).stock_actual == 0
b = B(mec.get('/mecanico/stock?q=SAB'))
assert 'class="variante oculta"' in b and 'FerroDesplegar' in b and '2.500' not in b and '3.500' not in b

# ── Mostrador, presupuesto y cotizador también preguntan ──
assert 'elegí cuál' in post('/ventas/mostrador/items', {'tipo': 'stock', 'repuesto': '7001', 'cantidad': '1'})
assert 'elegí cuál' in post('/cotizador/items', {'tipo': 'stock', 'repuesto': '7001', 'cantidad': '1'})
b = post('/cotizador/items', {'tipo': 'stock', 'repuesto': '7001', 'marca': str(tid), 'cantidad': '1'})
assert 'JUNTA ESCAPE PRUEBA · TARANTO' in b

# ── Proveedores: renombrar y borrar ven las marcas como repuestos ──
with app.app_context():
    assert usos_del_proveedor('Maugeri Prueba')['Repuesto'] >= 1
    pid = Proveedor.query.filter_by(nombre='Maugeri Prueba').one().id
c.post(f'/stock/proveedores/{pid}/editar', data={'nombre': 'Maugeri Dos'})
with app.app_context():
    assert db.session.get(Repuesto, sid).proveedor == 'Maugeri Dos'

# ── No se borra un código con marcas colgadas; una marca sin uso sí, y vuelve al principal ──
assert 'tiene otras marcas' in post('/stock/7001/eliminar')
with app.app_context():
    otra = Repuesto.query.filter_by(marca='OTRA PRUEBA').one().id
r = c.post(f'/stock/{otra}/eliminar')
assert r.location.endswith('/stock/7001#variantes'), r.location
with app.app_context():
    assert db.session.get(Repuesto, otra) is None and db.session.get(Repuesto, 7001) is not None

# ── Los autos en burbujas viajan como un solo campo y la ficha los ofrece sueltos ──
b = B(c.get('/stock/7001'))
assert 'data-chips' in b and 'js/chips.js' in b and '<option value="FIORINO">' in b and '<option value="PALIO">' in b

# ── Otros códigos: se agregan y se quitan sin tocar el repuesto ──
b = B(c.post('/stock/7001/marcas', data={'nro_parte': ''}))
assert 'Poné el número' in b
B(c.post('/stock/7001/marcas', data={'nro_parte': 'F000TE146M', 'marca': 'BOSCH'}))
with app.app_context():
    assert buscar_repuesto('F000TE146M').id == 7001
    mid = RepuestoMarca.query.filter_by(nro_parte='F000TE146M').one().id
c.post(f'/stock/marcas/{mid}/eliminar')
with app.app_context():
    assert not RepuestoMarca.query.filter_by(nro_parte='F000TE146M').count()

# ── Ningún listado muestra el número interno de una marca ──
with app.app_context():
    s_ = db.session.get(Repuesto, sid)
    form = {k: getattr(s_, k) or '' for k in ('nombre', 'marca', 'nro_parte', 'marca_proveedor')}
form.update(costo_lista='2.500', proveedor='', ignorar_duplicados='1')
b = post(f'/stock/{sid}', form)
assert 'Marca SABÓ del #7001 guardada' in b and f'#{sid}' not in b
for url in ['/stock/?q=JUNTA', '/stock/7001', f'/stock/ingresos/{iid}', f'/ot/{oid}', '/stock/movimientos']:
    assert f'>{sid}<' not in B(c.get(url)) and f'#{sid}' not in B(c.get(url)), url
# el próximo repuesto nuevo sigue la numeración de los códigos, sin saltar al rango interno
b = post('/stock/nuevo', {'nombre': 'REPUESTO DESPUES DE MARCAS', 'costo_lista': '1', 'ignorar_duplicados': '1'})
with app.app_context():
    nuevo = Repuesto.query.filter_by(nombre='REPUESTO DESPUES DE MARCAS').one()
    assert nuevo.id < Repuesto.ID_MARCAS, nuevo.id

# ── El stock del código suma todas sus marcas, y los filtros miran ese total ──
with app.app_context():
    total = db.session.get(Repuesto, 7001).stock_codigo
    assert total == sum(m.stock_actual for m in db.session.get(Repuesto, 7001).familia)
    db.session.get(Repuesto, 7001).stock_actual = 0
    db.session.get(Repuesto, sid).stock_actual = 3
    db.session.commit()
b = B(c.get('/stock/?q=JUNTA+ESCAPE'))
assert 'title="ILLINOIS: 0 · SABÓ: 3' in b, 'el renglón del código muestra el total, con el detalle'
assert "/stock/7001'" in B(c.get('/stock/?q=JUNTA+ESCAPE&filtro=con_stock'))
assert "/stock/7001'" not in B(c.get('/stock/?q=JUNTA+ESCAPE&filtro=sin_stock')), 'Illinois en 0 no la hace "sin stock"'
assert 'Stock: 3 <small>entre' in B(c.get('/stock/7001'))

# ── Ajustar el stock de una marca desde la ficha del código ──
b = B(c.get('/stock/7001'))
assert 'name="marca" id="ajuste-marca"' in b and 'SABÓ · hay 3' in b
b = post('/stock/7001/ajuste', {'marca': str(sid), 'stock_nuevo': '1', 'motivo': 'conteo'})
assert 'Stock de SABÓ ajustado a 1' in b
with app.app_context():
    assert db.session.get(Repuesto, sid).stock_actual == 1 and db.session.get(Repuesto, 7001).stock_actual == 0
post('/stock/7001/ajuste', {'stock_nuevo': '2', 'motivo': 'conteo'})   # sin elegir: la de la ficha
with app.app_context():
    assert db.session.get(Repuesto, 7001).stock_actual == 2 and db.session.get(Repuesto, sid).stock_actual == 1

# ── Misma marca de dos proveedores (MAHLE de RSF y MAHLE de Goma): se distinguen por el proveedor ──
with app.app_context():
    from app.services.stock import agregar_marca
    kit = Repuesto(nombre='KIT76 FILTROS MAHLE PRUEBA', marca='MAHLE', nro_parte='KIT76P', proveedor='Gatti Prueba', costo_lista=30000)
    db.session.add(kit); db.session.flush()
    goma = agregar_marca(kit, costo_lista=25184.64, marca='MAHLE', nro_parte='KIT76P', proveedor='Maugeri Dos')
    db.session.commit()
    kid, gid = kit.id, goma.id
    assert kit.etiqueta_marca == 'MAHLE · Gatti Prueba' and goma.etiqueta_marca == 'MAHLE · Maugeri Dos'
    assert db.session.get(Repuesto, sid).etiqueta_marca == 'SABÓ', 'con marcas distintas no hace falta el proveedor'
b = B(c.get('/stock/?q=KIT76P'))
assert '<strong>MAHLE · Gatti Prueba</strong>' in b and '<strong>MAHLE · Maugeri Dos</strong>' in b
b = B(c.get(f'/stock/{kid}'))
assert 'MAHLE · Maugeri Dos · hay 0' in b and 'MAHLE · Gatti Prueba · hay 0' in b
assert 'MAHLE · Maugeri Dos' in B(c.get(f'/stock/{gid}'))
with app.app_context():
    assert 'MAHLE · Gatti Prueba, MAHLE · Maugeri Dos' in elegir_repuesto(str(kid))[1]
r = c.post(f'/stock/{gid}/eliminar', follow_redirects=True)
assert 'Marca MAHLE · Maugeri Dos del' in B(r)

print('OK: varias marcas por código, cada una con su stock')
