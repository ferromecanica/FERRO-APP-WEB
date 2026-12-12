"""Descuentos: por renglón (%) y sobre el total (% o $), en presupuestos, cotizador y PDF."""
import re
from flask import render_template
from wsgi import app
from app.extensions import db
from app.models import Cliente, ConfigTaller, Presupuesto, monto_descuento
app.config['WTF_CSRF_ENABLED'] = False
c = app.test_client()
B = lambda r: r.get_data(as_text=True)
def post(url, d=None): return B(c.post(url, data=d or {}, follow_redirects=True))
peso = lambda v: '$ ' + f"{v:,.0f}".replace(',', '.')

# la cuenta de base
assert monto_descuento(1000, '%', 20) == 200
assert monto_descuento(1000, '$', 150) == 150
assert monto_descuento(1000, '$', 5000) == 1000      # nunca más que el subtotal
assert monto_descuento(1000, '%', None) == 0 and monto_descuento(0, '%', 20) == 0

c.post('/configuracion', data={'valor_hora': '50.000'})
with app.app_context():
    cid = Cliente.query.first().id

# ── presupuesto ──
b = post('/presupuestos/nuevo', {'cliente_id': cid, 'fecha': '2026-12-11', 'mostrar_precios_detalle': 'on'})
pid = int(re.search(r'Presupuesto #(\d+) creado', b).group(1))
post(f'/presupuestos/{pid}/trabajos', {'descripcion': 'Service'})
post(f'/presupuestos/{pid}/items', {'tipo': 'manual', 'descripcion': 'Filtro', 'cantidad': '2', 'precio': '10.000', 'costo': '6.000'})
post(f'/presupuestos/{pid}/items', {'tipo': 'manual', 'descripcion': 'Aceite', 'cantidad': '1', 'precio': '40.000', 'costo': '20.000'})
post(f'/presupuestos/{pid}/mano-obra', {'modo': 'Por monto', 'monto': '40.000'})
b = B(c.get(f'/presupuestos/{pid}'))
assert 'Descuento sobre el total' in b and 'desc-renglon' not in b

# por renglón: 50 % al filtro → 20.000 pasa a 10.000
fid = int(re.search(r'id="item-(\d+)"', b).group(1))
b = post(f'/presupuestos/items/{fid}/editar', {'cantidad': '2', 'precio': '10.000', 'costo': '6.000', 'descripcion': 'Filtro', 'descuento': '50'})
assert '−50 %' in b and '<s class="muted small">$ 20.000</s>' in b, b
assert 'va de 0 a 100' in post(f'/presupuestos/items/{fid}/editar', {'cantidad': '2', 'precio': '10.000', 'descuento': '150'})
assert 'tiene que ser un número' in post(f'/presupuestos/items/{fid}/editar', {'cantidad': '2', 'precio': '10.000', 'descuento': 'mucho'})
with app.app_context():
    p = db.session.get(Presupuesto, pid)
    assert p.total_repuestos == 50000 and p.subtotal == 90000 and p.total == 90000, (p.total_repuestos, p.total)

# general en %: 20 % de 90.000 = 18.000 → 72.000
b = post(f'/presupuestos/{pid}/descuento', {'tipo': '%', 'valor': '20 %'})
assert 'Descuento 20 %' in b and '− $ 18.000' in b and peso(72000) in b
with app.app_context():
    p = db.session.get(Presupuesto, pid)
    assert p.total == 72000 and p.ganancia == 72000 - 32000, p.ganancia   # ganancia sobre lo que se cobra
    html = render_template('reportes/presupuesto.html', p=p, taller={}, logo='', validez=15)
    assert '<th class="col-plata">Desc.</th>' in html and '−50 %' in html
    assert 'Descuento 20 %:' in html and '− $ 18.000' in html and '$ 72.000' in html
    p.mostrar_precios_detalle = False
    html = render_template('reportes/presupuesto.html', p=p, taller={}, logo='', validez=15)
    assert 'Desc.' not in html and 'Descuento 20 %:' in html   # sin detalle igual se ve el descuento

# general en $: 2.000 → 88.000; más que el total no se puede
b = post(f'/presupuestos/{pid}/descuento', {'tipo': '$', 'valor': '2.000'})
assert '− $ 2.000' in b and peso(88000) in b
assert 'más grande que el total' in post(f'/presupuestos/{pid}/descuento', {'tipo': '$', 'valor': '500.000'})
assert 'va de 0 a 100' in post(f'/presupuestos/{pid}/descuento', {'tipo': '%', 'valor': '120'})
# quitar
b = post(f'/presupuestos/{pid}/descuento', {'tipo': '$', 'valor': '2.000', 'quitar': '1'})
with app.app_context():
    assert db.session.get(Presupuesto, pid).total == 90000
    p = db.session.get(Presupuesto, pid)
    html = render_template('reportes/presupuesto.html', p=p, taller={}, logo='', validez=15)
    assert 'Subtotal:' not in html   # sin descuento general el PDF queda como antes

# aprobado no se toca
post(f'/presupuestos/{pid}/estado', {'estado': 'Aprobado'})
assert 'no se puede modificar' in post(f'/presupuestos/{pid}/descuento', {'tipo': '%', 'valor': '10'})
with app.app_context():
    assert not db.session.get(Presupuesto, pid).descuento_valor
print('PRESUPUESTO OK')

# ── cotizador ──
post('/cotizador/limpiar')
post('/cotizador/items', {'tipo': 'manual', 'descripcion': 'Kit filtros', 'cantidad': '1', 'precio': '100.000', 'costo': '60.000'})
post('/cotizador/mano-obra', {'modo_mo': 'monto', 'monto_mo': '50.000'})
b = B(c.get('/cotizador/'))
iid = int(re.search(r'id="coti-(\d+)"', b).group(1))
b = post(f'/cotizador/items/{iid}/editar', {'cantidad': '1', 'precio': '100.000', 'costo': '60.000', 'descripcion': 'Kit filtros', 'descuento': '10'})
assert '−10 %' in b and peso(140000) in b          # 90.000 + 50.000
b = post('/cotizador/descuento', {'tipo': '%', 'valor': '20'})
assert 'Descuento 20 %' in b and '− $ 28.000' in b and peso(112000) in b
assert peso(112000 - 60000) in b                   # ganancia con el descuento
# formas de pago: el recargo va sobre el total ya descontado
with app.app_context():
    from app.models import CondicionPago
    credito = CondicionPago.query.filter(CondicionPago.activa, CondicionPago.arancel > 0).first()
    if credito:
        assert peso(credito.bruto(112000)) in b
assert 'más grande que el total' in post('/cotizador/descuento', {'tipo': '$', 'valor': '999.999'})

# pasa al presupuesto tal cual
b = post('/cotizador/pasar-a-presupuesto', {'cliente_id': cid, 'trabajos': 'Service'})
assert 'creado con lo cotizado' in b and '−10 %' in b and 'Descuento 20 %' in b and peso(112000) in b
assert 'Descuento 20 %' not in B(c.get('/cotizador/'))   # quedó vacío
print('COTIZADOR OK')
print('TODO OK')
