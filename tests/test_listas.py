"""Listas de precios: leer el archivo del proveedor, mapear columnas y aplicar."""
import io
import re
from wsgi import app
from app.extensions import db
from app.models import PerfilLista, Repuesto
app.config['WTF_CSRF_ENABLED'] = False
c = app.test_client()
B = lambda r: r.get_data(as_text=True)
def post(url, d=None, **kw): return B(c.post(url, data=d or {}, follow_redirects=True, **kw))

# repuestos propios de esta prueba, para no depender de lo que haya en la base
with app.app_context():
    datos = []
    for i, (parte, marca, costo) in enumerate([('AP-1001', 'MAHLE', 10000.0), ('AP 1002', 'SKF', 25500.5),
                                               ('AP-1003', 'SACHS', 1200.0)]):
        r = Repuesto.query.filter_by(nro_parte=parte).first() or Repuesto(nro_parte=parte)
        r.nombre, r.marca, r.proveedor, r.costo_lista = f'Repuesto de prueba {i + 1}', marca, 'RSF', costo
        db.session.add(r)
        db.session.flush()
        datos.append((r.id, parte, marca, costo))
    db.session.commit()

# RSF ya viene configurado de fábrica: columnas con nombre y elegidas sin tocar nada
como_rsf = ''.join(f'"{m}","{c}","RUBRO","descripción",{costo * 2:.2f},0.00,"","R01","{c}"\n'
                   for _, c, m, costo in datos)
b = post('/stock/listas', {'proveedor': 'RSF', 'archivo': (io.BytesIO(('">>>>>","FECHA","EQUIVALENCIAS","18/09/2026",0.00,0.00,"","R0",""\n' + como_rsf).encode()), 'RSF-Lista.TXT')},
         content_type='multipart/form-data')
assert 'Artículo' in b and 'Código RSF' in b, 'no usó los nombres de columna de RSF'
assert f'{len(datos)} cambian' in b, 'no vino mapeado de fábrica'
assert 'tocá para cambiar' in b, 'no plegó el mapeo'
assert 'FECHA' not in b, 'mostró la fila de fecha como si fuera un artículo'
post('/stock/listas/cancelar')

# el perfil de fábrica de FGC sale de la lista en PDF
from app.services import listas as srv
assert srv.conocido('FGC Lubes')['col_envase'] == 'Envase'
assert srv.equivalencias('16=4, 20=20') == {16.0: 4.0, 20.0: 20.0}

# el proveedor manda un CSV con el precio de venta: el costo es el 57,11 %
archivo = 'ARTICULO;MARCA;DESCRIPCION;PRECIOVTA\n' + '\n'.join(
    f'{parte};{marca};lo que sea;{costo * 2:,.2f}'.replace(',', 'X').replace('.', ',').replace('X', '.')
    for _, parte, marca, costo in datos) + '\nZZZ999;OTRA;no la tenemos;1.000,00\n'
b = post('/stock/listas', {'proveedor': 'RSF', 'archivo': (io.BytesIO(archivo.encode()), 'lista.csv')},
         content_type='multipart/form-data')
assert 'ARTICULO' in b and 'PRECIOVTA' in b, b[:600]

# sin decirle qué columna es cuál no calcula nada
assert 'qué columna trae el código' in post('/stock/listas/revisar', {'col_codigo': '', 'col_precio': ''})

mapeo = {'col_codigo': 'ARTICULO', 'col_marca': 'MARCA', 'col_precio': 'PRECIOVTA',
         'campo_codigo': 'nro_parte', 'factor': '0,5711'}
b = post('/stock/listas/revisar', mapeo)
assert f'{len(datos)} cambian' in b, b[b.find('Qué cambiaría'):][:400]
assert '1 filas del archivo que no tenemos' in b

# aplicar
b = post('/stock/listas/revisar', dict(mapeo, accion='aplicar'))
assert f'Lista de RSF: {len(datos)} cambiaron de precio' in b, b[:2000]
with app.app_context():
    for rid, _, _, viejo in datos:
        r = db.session.get(Repuesto, rid)
        esperado = round(viejo * 2 * 0.5711, 2)
        assert abs(r.costo_lista - esperado) < 0.02, (rid, r.costo_lista, esperado)
        from app.services.stock import markup_para
        assert abs(r.precio_venta - round(r.precio_costo * markup_para(r), 2)) < 0.02, (rid, r.precio_venta)
    perfil = PerfilLista.query.filter_by(proveedor='RSF').one()
    assert (perfil.col_codigo, perfil.col_precio, round(perfil.factor, 4)) == ('ARTICULO', 'PRECIOVTA', 0.5711)
    assert perfil.actualizada is not None

# el mapeo queda puesto la próxima vez
b = post('/stock/listas', {'proveedor': 'RSF', 'archivo': (io.BytesIO(archivo.encode()), 'lista.csv')},
         content_type='multipart/form-data')
assert re.search(r'<option value="ARTICULO" selected', b), 'no recordó el mapeo'
assert 'quedan igual' in b and '0 cambian' in b.replace('\n', ' ')
assert 'Anotar la fecha de hoy' in b, 'sin cambios igual tiene que dejar anotar la fecha'
post('/stock/listas/cancelar')


# envase: el precio del archivo es por bidón y el de 16 rinde 4
with app.app_context():
    r = Repuesto.query.filter_by(proveedor='Shell').first()
    r.nro_parte = 'L73351'; db.session.commit(); rid = r.id
archivo2 = 'Codigo,Pcio. Final,Env.\nL73351,"64.000,00",16\n'
post('/stock/listas', {'proveedor': 'Shell', 'archivo': (io.BytesIO(archivo2.encode()), 'fgc.csv')},
     content_type='multipart/form-data')
b = post('/stock/listas/revisar', {'col_codigo': 'Codigo', 'col_precio': 'Pcio. Final', 'col_envase': 'Env.',
                                   'campo_codigo': 'nro_parte', 'factor': '0,88', 'equivalencias': '16=4'})
assert '1 cambian' in b
b = post('/stock/listas/revisar', {'col_codigo': 'Codigo', 'col_precio': 'Pcio. Final', 'col_envase': 'Env.',
                                   'campo_codigo': 'nro_parte', 'factor': '0,88', 'equivalencias': '16=4',
                                   'accion': 'aplicar'})
assert 'Lista de Shell: 1 cambiaron de precio' in b
with app.app_context():
    assert db.session.get(Repuesto, rid).costo_lista == round(64000 / 4 * 0.88, 2)

# control: si el archivo viene con otra forma, no toca nada
with app.app_context():
    r0 = Repuesto.query.filter_by(proveedor='RSF').filter(Repuesto.costo_lista > 0).first()
    rid0, costo0 = r0.id, r0.costo_lista
recortado = 'ARTICULO;MARCA;PRECIOVTA\n' + f'{datos[0][1]};{datos[0][2]};1.000,00\n'
post('/stock/listas', {'proveedor': 'RSF', 'archivo': (io.BytesIO(recortado.encode()), 'lista.csv')},
     content_type='multipart/form-data')
b = post('/stock/listas/revisar', {'col_codigo': 'ARTICULO', 'col_marca': 'MARCA', 'col_precio': 'PRECIOVTA',
                                   'campo_codigo': 'nro_parte', 'factor': '0,5711', 'accion': 'aplicar'})
assert 'no vino como se esperaba' in b, b[:800]
assert '3 columnas' in b and 'siempre trae 4' in b
assert 'Aplicar los' not in b, 'no tendría que dejar aplicar'
with app.app_context():
    assert db.session.get(Repuesto, rid0).costo_lista == costo0, 'tocó un precio con el archivo mal'
post('/stock/listas/cancelar')

# archivo sin fila de títulos (como el TXT de RSF): las columnas se llaman "Columna N"
with app.app_context():
    r = Repuesto(nombre='Repuesto de prueba 4', nro_parte='AP-2001', marca='FRAM',
                 proveedor='Gatti', costo_lista=500.0)
    db.session.add(r); db.session.commit()
    rid, parte, marca = r.id, r.nro_parte, r.marca
sin_titulos = f'"{marca}","{parte}","RUBRO","lo que sea",1234.50,0.00,"","R01",""\n"OTRA","ZZZ","X","y",99.00,0.00,"","R02",""\n'
b = post('/stock/listas', {'proveedor': 'Gatti', 'archivo': (io.BytesIO(sin_titulos.encode()), 'lista.TXT')},
         content_type='multipart/form-data')
assert 'Columna 5' in b and 'RUBRO' in b, 'no tomó las columnas genéricas'
b = post('/stock/listas/revisar', {'col_codigo': 'Columna 2', 'col_marca': 'Columna 1', 'col_precio': 'Columna 5',
                                   'campo_codigo': 'nro_parte', 'factor': '0,5711', 'accion': 'aplicar'})
assert '1 cambiaron de precio' in b
with app.app_context():
    assert db.session.get(Repuesto, rid).costo_lista == round(1234.50 * 0.5711, 2)

# archivo que no se puede leer
assert 'No pude' in post('/stock/listas', {'proveedor': 'RSF', 'archivo': (io.BytesIO(b'%PDF-1.4 roto'), 'lista.pdf')},
                          content_type='multipart/form-data')
assert 'tiene que ser Excel' in post('/stock/listas', {'proveedor': 'RSF', 'archivo': (io.BytesIO(b'x'), 'lista.docx')},
                                     content_type='multipart/form-data')
# mismo código, distinta marca: cada uno con su precio (el KIT26 de MAHLE no es el de BOSCH)
with app.app_context():
    for marca_rsf, marca, costo in [('MAHFI', 'MAHLE', 52698.05), ('BOSFI', 'BOSCH', 80000.0)]:
        db.session.add(Repuesto(nombre=f'KIT26 FILTROS {marca}', nro_parte='KIT26', marca=marca,
                                marca_proveedor=marca_rsf, proveedor='Maugeri', costo_lista=costo))
    db.session.add(Repuesto(nombre='KIT26 sin marca cargada', nro_parte='KIT26-SM', marca='', marca_proveedor='',
                            proveedor='Maugeri', costo_lista=1000.0))
    db.session.commit()
    ids = {r.marca_proveedor or 'sin': r.id for r in Repuesto.query.filter_by(proveedor='Maugeri').all()}
# el archivo trae las tres marcas, y la de Bosch primero
kit26 = ('"BOSFI","KIT26","RUBRO","desc",158880.98,0.00,"","R1","KIT26"\n'
         '"FREMA","KIT26","RUBRO","desc",342497.01,0.00,"","R2","KIT26"\n'
         '"MAHFI","KIT26","RUBRO","desc",101502.12,0.00,"","R3","KIT26"\n'
         '"LOQUESEA","KIT26-SM","RUBRO","desc",10000.00,0.00,"","R4","KIT26-SM"\n')
post('/stock/listas', {'proveedor': 'Maugeri', 'archivo': (io.BytesIO(kit26.encode()), 'lista.TXT')},
     content_type='multipart/form-data')
mapeo_rsf = {'col_codigo': 'Columna 2', 'col_marca': 'Columna 1', 'col_precio': 'Columna 5',
             'campo_codigo': 'nro_parte', 'factor': '0,5711'}
b = post('/stock/listas/revisar', dict(mapeo_rsf, accion='aplicar'))
assert '3 cambiaron de precio' in b, b[b.find('Qué cambiaría'):][:300]
with app.app_context():
    assert db.session.get(Repuesto, ids['MAHFI']).costo_lista == round(101502.12 * 0.5711, 2), 'tomó otra marca'
    assert db.session.get(Repuesto, ids['BOSFI']).costo_lista == round(158880.98 * 0.5711, 2)
    # el que no tiene marca cargada sí se lleva la fila de cualquier marca
    assert db.session.get(Repuesto, ids['sin']).costo_lista == round(10000.00 * 0.5711, 2)


# ── Fecha del precio y los que la lista deja afuera, cada uno con su motivo ──
from datetime import date
with app.app_context():
    nuevos = {}
    for clave, parte, marca, marca_prov, fijo in [('igual', 'FE-1', 'BOSCH', 'BOSFI', False), ('cambia', 'FE-2', 'BOSCH', 'BOSFI', False),
                                                  ('fijo', 'FE-3', 'BOSCH', 'BOSFI', True), ('otra_marca', 'OC266', 'MAHLE', None, False),
                                                  ('sin_precio', 'FE-5', 'FRG', 'FRG', False), ('no_esta', 'FE-6', 'NAKATA', 'NAKTA', False)]:
        r = Repuesto(nombre=f'Fecha {clave}', nro_parte=parte, marca=marca, marca_proveedor=marca_prov,
                     proveedor='Fechas', costo_lista=round(1000 * 0.5711, 2), costo_manual=fijo)
        db.session.add(r); db.session.flush(); nuevos[clave] = r.id
    db.session.commit()
fechas = ('"BOSFI","FE-1","R","d",1000.00,0.00,"","R1",""\n"BOSFI","FE-2","R","d",2000.00,0.00,"","R2",""\n'
          '"BOSFI","FE-3","R","d",3000.00,0.00,"","R3",""\n"MAHFI","OC266","R","d",500.00,0.00,"","R4",""\n'
          '"FRG","FE-5","R","d",0.00,0.00,"","R5",""\n')
post('/stock/listas', {'proveedor': 'Fechas', 'archivo': (io.BytesIO(fechas.encode()), 'lista.TXT')},
     content_type='multipart/form-data')
b = post('/stock/listas/revisar', mapeo_rsf)
assert '1 cambian' in b and '1 quedan igual' in b and '4 no se actualizan' in b.replace('\n', ' '), b[b.find('Qué cambiaría'):][:400]
assert 'tiene costo fijo' in b and 'con la marca MAHFI' in b and 'en la lista está sin precio' in b and 'no está en la lista' in b
b = post('/stock/listas/revisar', dict(mapeo_rsf, accion='aplicar'))
assert 'Lista de Fechas: 1 cambiaron de precio y 1 siguen igual' in b and '4 no se actualizaron' in b, b[:3000]
assert 'Fecha otra_marca (en la lista el código está con la marca MAHFI' in b
with app.app_context():
    R = lambda k: db.session.get(Repuesto, nuevos[k])
    assert (R('igual').precio_fecha, R('igual').precio_origen) == (date.today(), 'lista Fechas')
    assert R('cambia').precio_fecha == date.today() and R('cambia').costo_lista == round(2000 * 0.5711, 2)
    assert R('fijo').costo_lista == round(1000 * 0.5711, 2) and R('fijo').precio_fecha is None, 'pisó un costo fijo'
    assert all(R(k).precio_fecha is None for k in ('otra_marca', 'sin_precio', 'no_esta'))
assert 'Precio del ' + date.today().strftime('%d/%m/%Y') + ' · lista Fechas' in B(c.get(f"/stock/{nuevos['igual']}"))

# cambiarlo a mano también deja la fecha; guardar sin tocar el costo no
with app.app_context():
    r = db.session.get(Repuesto, nuevos['no_esta'])
    form = {k: getattr(r, k) or '' for k in ('nombre', 'marca', 'nro_parte', 'proveedor', 'marca_proveedor')}
form.update(costo_lista='571,10', proveedor='')  # sin proveedor: no hace falta darlo de alta
post(f"/stock/{nuevos['no_esta']}", form)
with app.app_context():
    assert db.session.get(Repuesto, nuevos['no_esta']).precio_fecha is None, 'guardó sin cambiar el costo y puso fecha'
form.update(costo_lista='900')
post(f"/stock/{nuevos['no_esta']}", form)
with app.app_context():
    r = db.session.get(Repuesto, nuevos['no_esta'])
    assert (r.costo_lista, r.precio_fecha, r.precio_origen) == (900, date.today(), 'a mano'), (r.costo_lista, r.precio_fecha)

print('TODO OK')
