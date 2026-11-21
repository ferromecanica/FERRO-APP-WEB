"""Un repuesto con varias marcas y proveedores: una sola ficha, un solo stock."""
from datetime import date

from wsgi import app
from app.extensions import db
from app.models import ConfigMarkup, IngresoStock, IngresoStockItem, Proveedor, Repuesto, RepuestoMarca
from app.services.stock import buscar_repuesto, confirmar_ingreso, posibles_duplicados, usos_del_proveedor
app.config['WTF_CSRF_ENABLED'] = False
c = app.test_client()
B = lambda r: r.get_data(as_text=True)

with app.app_context():
    for nombre in ('Maugeri Prueba', 'Gatti Prueba'):
        db.session.add(Proveedor(nombre=nombre))
    db.session.add(ConfigMarkup(proveedor='Maugeri Prueba', marca_envase=None, markup=1.4))
    rep = Repuesto(id=7001, nombre='DEPOSITO AGUA PRUEBA', marca='RESERPLAST', nro_parte='33227/50', proveedor='Maugeri Prueba',
                   cod_proveedor='146133', costo_lista=20000, precio_costo=20000, precio_venta=28000, stock_actual=2,
                   comp_marca='FIAT', comp_modelo='PALIO / FIORINO', comp_motor='EVO 1.4 8V')
    db.session.add(rep)
    db.session.commit()

# ── (+) Agregar marca: queda como otra línea, sin tocar stock ni costo ──
b = B(c.post('/stock/7001/marcas', data={'marca': 'TYC', 'nro_parte': 'TYC-777', 'proveedor': 'Gatti Prueba',
                                         'cod_proveedor': '813661', 'costo': '15.000,50'}))
assert 'TYC-777' in b and 'Agregar marca' in b, b[:300]
with app.app_context():
    r = db.session.get(Repuesto, 7001)
    assert len(r.otras_marcas) == 1 and r.otras_marcas[0].costo == 15000.5 and r.otras_marcas[0].fecha_costo == date.today()
    assert (r.stock_actual, r.precio_costo, r.marca) == (2, 20000, 'RESERPLAST')
    mid = r.otras_marcas[0].id

# ── Sin ningún dato, o con un precio raro, no guarda y no pierde lo escrito ──
b = B(c.post('/stock/7001/marcas', data={'nota': 'algo'}))
assert 'al menos el fabricante' in b
b = B(c.post('/stock/7001/marcas', data={'marca': 'OTRA', 'costo': 'abc'}))
assert 'no se entiende' in b and 'value="OTRA"' in b
with app.app_context():
    assert RepuestoMarca.query.filter_by(repuesto_id=7001).count() == 1

# ── Editar la línea ──
b = B(c.get(f'/stock/7001/marcas?form={mid}'))
assert 'Editar marca' in b and 'value="TYC"' in b
c.post('/stock/7001/marcas', data={'linea_id': mid, 'marca': 'TYC', 'nro_parte': 'TYC-778', 'proveedor': 'Gatti Prueba',
                                   'cod_proveedor': '813661', 'costo': '15.000,50'})
with app.app_context():
    assert RepuestoMarca.query.filter_by(repuesto_id=7001).count() == 1
    assert db.session.get(RepuestoMarca, mid).nro_parte == 'TYC-778'

# ── Se encuentra por cualquiera de sus marcas y códigos ──
for q in ('TYC', 'TYC-778', '813661'):
    assert 'DEPOSITO AGUA PRUEBA' in B(c.get(f'/stock/?q={q}')), q
assert 'DEPOSITO AGUA PRUEBA' in B(c.get('/stock/?f_marca=tyc'))
assert 'DEPOSITO AGUA PRUEBA' in B(c.get('/stock/?f_proveedor=gatti'))
assert 'DEPOSITO AGUA PRUEBA' not in B(c.get('/stock/?f_marca=bosch'))
assert 'mas-marcas' in B(c.get('/stock/?q=TYC'))
with app.app_context():
    assert buscar_repuesto('TYC-778').id == 7001 and buscar_repuesto('813661').id == 7001
    # El control de repetidos también lo ve
    nuevo = Repuesto(nombre='OTRO NOMBRE CUALQUIERA', marca='TYC', nro_parte='TYC-778')
    motivos = [m for o, m in posibles_duplicados(nuevo) if o.id == 7001]
    db.session.rollback()
    assert motivos and 'otra marca' in motivos[0], motivos

# ── Comprarle a la otra marca: el precio queda en su línea, el costo del repuesto no cambia ──
with app.app_context():
    ing = IngresoStock(proveedor='Gatti Prueba', fecha=date(2026, 11, 20), estado='Borrador')
    ing.items.append(IngresoStockItem(repuesto_id=7001, cantidad=1, costo_unitario=16000))
    db.session.add(ing)
    db.session.flush()
    otras = confirmar_ingreso(ing)
    db.session.commit()
    r = db.session.get(Repuesto, 7001)
    assert len(otras) == 1 and r.stock_actual == 3 and r.costo_lista == 20000
    assert r.otras_marcas[0].costo == 16000 and r.otras_marcas[0].fecha_costo == date(2026, 11, 20)
    # A la principal, como siempre
    ing = IngresoStock(proveedor='Maugeri Prueba', fecha=date(2026, 11, 21), estado='Borrador')
    ing.items.append(IngresoStockItem(repuesto_id=7001, cantidad=1, costo_unitario=21000))
    db.session.add(ing)
    db.session.flush()
    assert confirmar_ingreso(ing) == []
    db.session.commit()
    r = db.session.get(Repuesto, 7001)
    assert r.costo_lista == 21000 and r.precio_venta == 29400 and r.otras_marcas[0].costo == 16000

# ── Pasar a principal intercambia todo; sin regla de markup no se vende al costo ──
r = c.post(f'/stock/marcas/{mid}/principal')
assert r.headers.get('HX-Redirect') == '/stock/7001', r.headers
assert 'costo $16.000, venta $22.400' in B(c.get('/stock/7001'))
with app.app_context():
    r = db.session.get(Repuesto, 7001)
    assert (r.marca, r.proveedor, r.cod_proveedor, r.costo_lista) == ('TYC', 'Gatti Prueba', '813661', 16000)
    assert r.precio_venta == 22400, r.precio_venta   # conserva el 1,4 que tenía
    l = r.otras_marcas[0]
    assert (l.marca, l.proveedor, l.cod_proveedor, l.costo) == ('RESERPLAST', 'Maugeri Prueba', '146133', 21000)
    assert r.stock_actual == 4

# ── Un proveedor en uso por una línea se renombra junto y no se puede borrar ──
with app.app_context():
    assert usos_del_proveedor('Maugeri Prueba')['RepuestoMarca'] == 1
    pid = Proveedor.query.filter_by(nombre='Maugeri Prueba').one().id
b = B(c.post(f'/stock/proveedores/{pid}/eliminar', follow_redirects=True))
assert 'No se puede borrar' in b and 'otras marcas' in b
c.post(f'/stock/proveedores/{pid}/editar', data={'nombre': 'Maugeri Dos'})
with app.app_context():
    assert db.session.get(RepuestoMarca, mid).proveedor == 'Maugeri Dos'

# ── Los autos en burbujas viajan como un solo campo y la ficha los ofrece sueltos ──
b = B(c.get('/stock/7001'))
assert 'data-chips' in b and 'js/chips.js' in b and '<option value="FIORINO">' in b and '<option value="PALIO">' in b

# ── Quitar la línea no toca el repuesto, y borrar el repuesto se lleva sus líneas ──
c.post(f'/stock/marcas/{mid}/eliminar')
with app.app_context():
    r = db.session.get(Repuesto, 7001)
    assert not r.otras_marcas and r.stock_actual == 4
    extra = Repuesto(id=7002, nombre='SIN USAR PRUEBA', costo_lista=1)
    extra.otras_marcas.append(RepuestoMarca(marca='X'))
    db.session.add(extra)
    db.session.commit()
c.post('/stock/7002/eliminar')
with app.app_context():
    assert db.session.get(Repuesto, 7002) is None and not RepuestoMarca.query.filter_by(marca='X').count()

print('OK: varias marcas por repuesto')
