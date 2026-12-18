import base64
import re
import secrets
import time
from datetime import date, datetime
from pathlib import Path
from urllib.parse import parse_qsl, urlencode

from flask import Blueprint, current_app, flash, jsonify, redirect, render_template, request, session, url_for
from flask_login import current_user, login_required
from sqlalchemy import func, or_
from sqlalchemy.orm import selectinload

from ..extensions import db, sin_acentos
from ..models import (
    AComprar,
    Categoria,
    IngresoStock,
    ConfigMarkup,
    ConsumoOT,
    FotoRepuesto,
    IngresoStockItem,
    MovimientoStock,
    PerfilLista,
    PresupuestoItem,
    Proveedor,
    Repuesto,
    RepuestoMarca,
    Subcategoria,
    VentaItem,
)
from ..services import drive, listas
from ..services.stock import (
    agregar_marca, agrupar_marcas, anular_ingreso, buscar_repuesto, confirmar_ingreso, elegir_repuesto, familias_para_elegir,
    marcar_precio, para_elegir,
    posibles_duplicados, recalcular_precio_venta, regla_markup, renombrar_proveedor, repuesto_con_ese_codigo,
    usos_del_proveedor, registrar_movimiento,
)
from ..validaciones import numero_ar

bp = Blueprint("stock", __name__)


CAMPOS_TEXTO = ["nombre", "marca", "nro_parte", "codigo_barras", "proveedor", "cod_proveedor", "marca_proveedor",
                "comp_marca", "comp_modelo", "comp_motor", "detalle", "estanteria", "estante"]


@bp.before_request
@login_required
def _requiere_login():
    pass


def _texto(campo):
    return request.form.get(campo, "").strip() or None


def _distintos(columna):
    return sorted({v for (v,) in db.session.query(columna).distinct() if v}, key=str.lower)


def _opciones(columna):
    """Los valores ya usados en un campo de varios valores ("PALIO / FIORINO"), uno por uno."""
    sueltos = {x.strip() for (v,) in db.session.query(columna).distinct() if v for x in v.split(" / ")}
    return sorted((x for x in sueltos if x), key=str.lower)


def _proveedores():
    return [p.nombre for p in Proveedor.query.order_by(func.lower(Proveedor.nombre)).all()]


def _arbol_categorias():
    """Categorías con sus subcategorías, para los desplegables (la subcategoría depende de la categoría)."""
    return [{"id": c.id, "nombre": c.nombre, "subs": [{"id": sc.id, "nombre": sc.nombre} for sc in c.subcategorias]}
            for c in Categoria.query.order_by(Categoria.nombre).all()]


# ─────────────────────────────────── Repuestos ──────────────────────────────


# Campos de texto del repuesto donde busca el buscador (además de categoría, subcategoría y número)
CAMPOS_BUSQUEDA = [
    Repuesto.nombre, Repuesto.marca, Repuesto.nro_parte, Repuesto.codigo_barras, Repuesto.detalle,
    Repuesto.proveedor, Repuesto.cod_proveedor, Repuesto.marca_proveedor,
    Repuesto.comp_marca, Repuesto.comp_modelo, Repuesto.comp_motor, Repuesto.estanteria, Repuesto.estante,
]


# Lo mismo en las otras marcas del repuesto: tiene que aparecer buscando cualquiera
CAMPOS_BUSQUEDA_MARCA = [RepuestoMarca.marca, RepuestoMarca.nro_parte, RepuestoMarca.proveedor,
                         RepuestoMarca.cod_proveedor, RepuestoMarca.nota]


def _como(columna, like):
    """Compara ignorando acentos: 'distribucion' encuentra 'Distribución'."""
    return db.func.sin_acentos(columna).ilike(like)


def _coincide(palabra):
    """La palabra aparece en algún campo del repuesto, en su categoría o subcategoría, o es su número."""
    like = f"%{sin_acentos(palabra)}%"
    condiciones = [_como(c, like) for c in CAMPOS_BUSQUEDA]
    condiciones.append(Repuesto.id.in_(db.session.query(RepuestoMarca.repuesto_id).filter(
        or_(*[_como(c, like) for c in CAMPOS_BUSQUEDA_MARCA]))))
    condiciones.append(Repuesto.categoria_id.in_(
        db.session.query(Categoria.id).filter(_como(Categoria.nombre, like))))
    condiciones.append(Repuesto.subcategoria_id.in_(
        db.session.query(Subcategoria.id).filter(_como(Subcategoria.nombre, like))))
    if palabra.isdigit():
        condiciones.append(Repuesto.id == int(palabra))
    return or_(*condiciones)


# Columnas por las que se puede ordenar el listado (clave del encabezado → columna)
ORDENES = {
    # La celda de Material muestra "1243 · NOMBRE": ordena por ese número, que es
    # el que dice cuál se cargó último, y no por el texto del nombre
    "material": Repuesto.id, "marca": Repuesto.marca, "parte": Repuesto.nro_parte, "stock": Repuesto.stock_actual,
    "ubicacion": Repuesto.estanteria, "costo": Repuesto.precio_costo, "venta": Repuesto.precio_venta,
    "comp_marca": Repuesto.comp_marca, "comp_modelo": Repuesto.comp_modelo, "comp_motor": Repuesto.comp_motor,
    "detalle": Repuesto.detalle, "descuento": Repuesto.descuento_oferta, "cod_prov": Repuesto.cod_proveedor,
    "proveedor": Repuesto.proveedor, "categoria": Categoria.nombre, "subcategoria": Subcategoria.nombre,
}


# Las columnas del listado: clave, título, si va a la izquierda y si es un número.
# De acá salen los encabezados de la tabla y los filtros por columna.
COLUMNAS = [
    ("material", "Material", True, False), ("marca", "Marca", False, False),
    ("parte", "Nº parte", False, False), ("stock", "Stock", False, True),
    ("ubicacion", "Ubicación", False, False), ("costo", "Costo", False, True),
    ("venta", "Venta", False, True), ("comp_marca", "Comp. marca", False, False),
    ("comp_modelo", "Comp. modelo", False, False), ("comp_motor", "Comp. motor", False, False),
    ("detalle", "Detalle", False, False), ("descuento", "Desc.", False, True),
    ("cod_prov", "Cód. prov.", False, False), ("proveedor", "Proveedor", False, False),
    ("categoria", "Categoría", False, False), ("subcategoria", "Subcategoría", False, False),
]
NUMERICAS = {col for col, _, _, numerica in COLUMNAS if numerica}

# Con qué comparar cuando se filtra por una columna. La ubicación son dos campos
# (estantería y estante), así que se busca en cualquiera de los dos.
COMPARACION = re.compile(r"^(>=|<=|>|<|=)?\s*(-?[\d.,]+)\s*%?$")


# Por qué columna se filtra cada una. Casi siempre es la misma por la que se
# ordena, pero no siempre: Material se ordena por el código —que es lo que
# muestra la celda, "1243 · NOMBRE"— y se filtra por el nombre, que es lo que
# uno escribe. Compartir el mapa hacía que buscar "KIT" en Material lo buscara
# adentro del número de repuesto y no encontrara nunca nada.
FILTROS = dict(ORDENES, material=Repuesto.nombre)
# Estas columnas también miran las otras marcas: filtrar "Reserplast" encuentra el
# repuesto aunque esa no sea la principal
FILTROS_EN_MARCAS = {"marca": RepuestoMarca.marca, "parte": RepuestoMarca.nro_parte,
                     "proveedor": RepuestoMarca.proveedor, "cod_prov": RepuestoMarca.cod_proveedor}


def _filtro_numero(columna, texto, escala=1):
    """'> 10', '<=3' o '5' a secas. Devuelve None si no se entiende lo escrito."""
    partido = COMPARACION.match(texto)
    if not partido:
        return None
    valor = numero_ar(partido.group(2))
    if valor is None:
        return None
    valor /= escala
    operador = partido.group(1) or "="
    return {">": columna > valor, ">=": columna >= valor,
            "<": columna < valor, "<=": columna <= valor}.get(operador, columna == valor)


def _filtrar_por_columna(consulta, filtros):
    """Filtra por lo escrito en cada columna: los textos por 'contiene', los números comparando."""
    for col, texto in filtros.items():
        like = f"%{sin_acentos(texto)}%"
        if col == "ubicacion":
            consulta = consulta.filter(or_(_como(Repuesto.estanteria, like), _como(Repuesto.estante, like)))
        elif col == "categoria":
            consulta = consulta.filter(Repuesto.categoria_id.in_(
                db.session.query(Categoria.id).filter(_como(Categoria.nombre, like))))
        elif col == "subcategoria":
            consulta = consulta.filter(Repuesto.subcategoria_id.in_(
                db.session.query(Subcategoria.id).filter(_como(Subcategoria.nombre, like))))
        elif col in NUMERICAS:
            # El descuento se escribe en % ("20") pero se guarda como fracción (0,20)
            escala = 100 if col == "descuento" else 1
            condicion = _filtro_numero(FILTROS[col], texto, escala)
            consulta = consulta.filter(condicion if condicion is not None else db.false())
        elif col in FILTROS_EN_MARCAS:
            consulta = consulta.filter(or_(_como(FILTROS[col], like), Repuesto.id.in_(
                db.session.query(RepuestoMarca.repuesto_id).filter(_como(FILTROS_EN_MARCAS[col], like)))))
        else:
            consulta = consulta.filter(_como(FILTROS[col], like))
    return consulta


def _filtros_pedidos():
    """Lo que se escribió en cada columna, como {columna: texto}."""
    puestos = {}
    for col, _, _, _ in COLUMNAS:
        texto = request.args.get(f"f_{col}", "").strip()
        if texto:
            puestos[col] = texto
    return puestos


# Lo que puede viajar en "volver": la búsqueda, los filtros y el orden del listado
PARAMETROS_LISTADO = ({"q", "categoria", "subcategoria", "filtro", "orden", "dir"} |
                      {f"f_{col}" for col, _, _, _ in COLUMNAS})


def _volver_al_listado():
    """El listado como lo dejó la persona —su búsqueda y sus filtros—, para el botón Volver.

    Viene como query string en "volver". La URL se arma acá a partir de la ruta
    del listado y solo con los parámetros conocidos: lo que llegó no se usa tal
    cual, así un link preparado no puede mandar a ninguna otra parte.
    """
    guardado = request.args.get("volver", "")
    if not guardado:
        return url_for(".lista")
    conocidos = [(clave, valor) for clave, valor in parse_qsl(guardado.lstrip("?"))
                 if clave in PARAMETROS_LISTADO and valor]
    return url_for(".lista") + ("?" + urlencode(conocidos) if conocidos else "")


def _ordenar(consulta, orden, direccion):
    """Ordena por la columna elegida; los vacíos siempre al final. Desempata por número de repuesto."""
    columna = ORDENES.get(orden)
    if columna is None:   # sin elegir nada: el último que se cargó, arriba
        return consulta.order_by(Repuesto.id.desc())
    if orden == "categoria":
        consulta = consulta.outerjoin(Categoria, Repuesto.categoria_id == Categoria.id)
    elif orden == "subcategoria":
        consulta = consulta.outerjoin(Subcategoria, Repuesto.subcategoria_id == Subcategoria.id)
    valor = func.lower(columna) if orden in ("material", "marca", "proveedor", "detalle") else columna
    extra = [Repuesto.estante] if orden == "ubicacion" else []
    if direccion == "desc":
        return consulta.order_by(columna.is_(None), valor.desc(), *[e.desc() for e in extra], Repuesto.id.desc())
    return consulta.order_by(columna.is_(None), valor, *extra, Repuesto.id.desc())


@bp.route("/")
def lista():
    q = request.args.get("q", "").strip()
    categoria_id = request.args.get("categoria", type=int)
    subcategoria_id = request.args.get("subcategoria", type=int)
    filtro = request.args.get("filtro", "")
    orden = request.args.get("orden", "") or "material"
    direccion = "asc" if request.args.get("dir") == "asc" else "desc"
    consulta = Repuesto.query.filter(Repuesto.id != Repuesto.ID_VARIOS)
    if q:
        for palabra in q.split():  # todas las palabras tienen que aparecer en algún campo
            consulta = consulta.filter(_coincide(palabra))
    if categoria_id:
        consulta = consulta.filter(Repuesto.categoria_id == categoria_id)
    if subcategoria_id:
        consulta = consulta.filter(Repuesto.subcategoria_id == subcategoria_id)
    if filtro == "sin_stock":
        consulta = consulta.filter(Repuesto.stock_actual <= 0)
    elif filtro == "con_stock":
        consulta = consulta.filter(Repuesto.stock_actual > 0)
    elif filtro == "bajo":
        consulta = consulta.filter(Repuesto.stock_actual <= func.coalesce(Repuesto.stock_minimo, 0))
    por_columna = _filtros_pedidos()
    consulta = _filtrar_por_columna(consulta, por_columna)
    repuestos = agrupar_marcas(_ordenar(consulta, orden, direccion)
                               .options(selectinload(Repuesto.otras_marcas), selectinload(Repuesto.variantes)).all(),
                               filtro)
    plantilla = "stock/_tabla.html" if request.headers.get("HX-Request") else "stock/lista.html"
    return render_template(plantilla, repuestos=repuestos, q=q, arbol=_arbol_categorias(),
                           categoria_id=categoria_id, subcategoria_id=subcategoria_id, filtro=filtro,
                           columnas=COLUMNAS, por_columna=por_columna,
                           orden=orden if orden in ORDENES else "", direccion=direccion)


@bp.route("/nuevo", methods=["GET", "POST"])
@bp.route("/<int:id>", methods=["GET", "POST"])
def ficha(id=None):
    if id == Repuesto.ID_VARIOS:
        flash("«Varios / Mano de Obra» es un ítem del sistema y no se edita.", "info")
        return redirect(url_for(".lista"))
    repuesto = db.get_or_404(Repuesto, id) if id else Repuesto(stock_actual=0)

    if request.method == "POST":
        errores = []
        for campo in CAMPOS_TEXTO:
            setattr(repuesto, campo, _texto(campo))
        antes = (repuesto.costo_lista, repuesto.descuento_oferta)
        costo = numero_ar(request.form.get("costo_lista"))
        repuesto.costo_lista = costo or 0
        repuesto.markup = numero_ar(request.form.get("markup")) or None
        descuento = numero_ar(request.form.get("descuento_oferta"))
        repuesto.descuento_oferta = (descuento / 100) if descuento else None
        if not repuesto.id or antes != (repuesto.costo_lista, repuesto.descuento_oferta):
            marcar_precio(repuesto, "a mano")
        repuesto.stock_minimo = numero_ar(request.form.get("stock_minimo")) or 0
        repuesto.categoria = db.session.get(Categoria, request.form.get("categoria_id", type=int) or 0)
        sub = db.session.get(Subcategoria, request.form.get("subcategoria_id", type=int) or 0)
        repuesto.subcategoria = sub if sub and repuesto.categoria and sub.categoria_id == repuesto.categoria.id else None
        if repuesto.proveedor and repuesto.proveedor not in _proveedores():
            errores.append(f"El proveedor «{repuesto.proveedor}» no está en la lista: agregalo con el +.")
        if not repuesto.nombre:
            errores.append("El nombre es obligatorio.")
        if costo is None or costo < 0:
            errores.append("Poné el costo (puede ser 0).")
        if repuesto.markup is not None and repuesto.markup < 1:
            errores.append("El markup es un multiplicador: 1,4 = 40 % sobre el costo.")
        if repuesto.descuento_oferta and not 0 < repuesto.descuento_oferta < 1:
            errores.append("El descuento va en porcentaje, entre 0 y 100.")
        duplicados = [] if request.form.get("ignorar_duplicados") else posibles_duplicados(repuesto)
        if errores or duplicados:
            db.session.rollback()
            for e in errores:
                flash(e, "error")
        else:
            nuevo = not repuesto.id
            if nuevo:
                ultimo = db.session.query(func.max(Repuesto.id)).filter(Repuesto.id < Repuesto.ID_MARCAS).scalar() or 999
                repuesto.id = max(ultimo + 1, 1000)
                db.session.add(repuesto)
                inicial = numero_ar(request.form.get("stock_inicial")) or 0
                if inicial:
                    db.session.flush()
                    registrar_movimiento(repuesto, inicial, "Ajuste", detalle="Stock inicial")
            recalcular_precio_venta(repuesto)
            db.session.commit()
            cual = f"Marca {repuesto.etiqueta_marca} del #{repuesto.codigo}" if repuesto.grupo_id else f"Repuesto #{repuesto.id}"
            flash(f"{cual} {'creado' if nuevo else 'guardada' if repuesto.grupo_id else 'guardado'}.", "ok")
            volver_ingreso = request.args.get("volver_ingreso", type=int)
            if volver_ingreso:
                return redirect(url_for(".ingreso", id=volver_ingreso, repuesto=repuesto.id) + "#items")
            return redirect(url_for(".ficha", id=repuesto.id, volver=request.args.get("volver")))

    duplicados = locals().get("duplicados") or []
    markup, origen = regla_markup(repuesto) if repuesto.proveedor or repuesto.markup else (1.0, "sin regla de markup")
    movimientos = (MovimientoStock.query.filter_by(repuesto_id=repuesto.id).order_by(MovimientoStock.fecha.desc())
                   .limit(50).all() if repuesto.id else [])
    usos = repuesto.usos if repuesto.id else []
    return render_template(
        "stock/ficha.html", r=repuesto, movimientos=movimientos, usos=usos,
        total_usado=sum(u["cantidad"] or 0 for u in usos), markup_actual=markup, origen_markup=origen,
        arbol=_arbol_categorias(),
        proveedores=_proveedores(), marcas=_distintos(Repuesto.marca),
        estanterias=_distintos(Repuesto.estanteria), estantes=_distintos(Repuesto.estante),
        autos_marca=_opciones(Repuesto.comp_marca), autos_modelo=_opciones(Repuesto.comp_modelo),
        autos_motor=_opciones(Repuesto.comp_motor),
        reglas=[{"proveedor": m.proveedor, "marca": m.marca_envase, "markup": m.markup} for m in ConfigMarkup.query.all()],
        usado=_en_uso(repuesto) if repuesto.id else False, duplicados=duplicados,
        volver=_volver_al_listado(), volver_q=request.args.get("volver", ""),
    )


def _en_uso(repuesto):
    return any(model.query.filter_by(repuesto_id=repuesto.id).first()
               for model in (ConsumoOT, VentaItem, IngresoStockItem, PresupuestoItem, MovimientoStock))


@bp.route("/<int:id>/ajuste", methods=["POST"])
def ajuste(id):
    visto = db.get_or_404(Repuesto, id)
    # en un código con varias marcas se ajusta la que se elija (por defecto, la de esta ficha)
    marca = request.form.get("marca", type=int)
    repuesto = next((m for m in visto.familia if m.id == marca), visto) if marca else visto
    nuevo = numero_ar(request.form.get("stock_nuevo"))
    motivo = request.form.get("motivo", "").strip()
    if nuevo is None or nuevo < 0:
        flash("Poné la cantidad que hay realmente en el taller.", "error")
    elif not motivo:
        flash("Contá el motivo del ajuste (ej.: conteo, rotura, devolución).", "error")
    elif nuevo == repuesto.stock_actual:
        flash("El stock ya era ese: no hubo cambios.", "info")
    else:
        diferencia = nuevo - repuesto.stock_actual
        registrar_movimiento(repuesto, diferencia, "Ajuste", detalle=motivo)
        db.session.commit()
        de = f" de {repuesto.etiqueta_marca}" if repuesto.multimarca else ""
        flash(f"Stock{de} ajustado a {nuevo:g} ({'+' if diferencia > 0 else ''}{diferencia:g}).", "ok")
    return redirect(url_for(".ficha", id=id) + "#stock")


@bp.route("/<int:id>/eliminar", methods=["POST"])
def eliminar(id):
    repuesto = db.get_or_404(Repuesto, id)
    if id == Repuesto.ID_VARIOS or _en_uso(repuesto):
        flash("No se puede eliminar: tiene movimientos, OT, ventas o compras asociadas.", "error")
        return redirect(url_for(".ficha", id=id))
    if repuesto.variantes:
        flash("No se puede eliminar: tiene otras marcas colgadas. Borrá primero esas.", "error")
        return redirect(url_for(".ficha", id=id))
    volver_a = repuesto.grupo_id
    etiqueta = repuesto.etiqueta_marca   # antes de borrarlo: después ya no tiene a sus hermanas
    for foto in repuesto.fotos:
        if foto.drive_id:
            try:
                drive.llamar("borrar_foto", id=foto.drive_id)
            except drive.ErrorDrive:
                pass  # la foto queda en Drive; el repuesto se borra igual
    db.session.delete(repuesto)
    db.session.commit()
    flash(f"Marca {etiqueta} del #{volver_a} eliminada." if volver_a else f"Repuesto #{id} eliminado.", "ok")
    return redirect(url_for(".ficha", id=volver_a) + "#variantes" if volver_a else url_for(".lista"))


# ──────────────────────── Otras marcas del mismo repuesto ────────────────────


def _seccion_marcas(repuesto, abierta=False, linea_id=None, datos=None, error=None, aviso=None):
    return render_template("stock/_marcas.html", r=repuesto, abierta=abierta, linea_id=linea_id, d=datos or {},
                           error=error, aviso=aviso, proveedores=_proveedores(), marcas=_distintos(Repuesto.marca),
                           volver_q=request.args.get("volver", ""))


def _datos_de(linea):
    return {"marca": linea.marca, "nro_parte": linea.nro_parte, "nota": linea.nota}


@bp.route("/<int:id>/marca-nueva", methods=["POST"])
def marca_nueva(id):
    """Otra marca del mismo código, con su stock, su proveedor y su precio."""
    cabeza = db.get_or_404(Repuesto, id).principal
    destino = redirect(url_for(".ficha", id=cabeza.id, volver=request.args.get("volver") or None) + "#variantes")
    datos = {c: _texto(c) for c in ("marca", "nro_parte", "proveedor", "cod_proveedor", "marca_proveedor")}
    texto_costo = request.form.get("costo_lista", "").strip()
    costo = numero_ar(texto_costo) if texto_costo else None
    if not datos["marca"]:
        flash("Poné de qué marca es.", "error")
    elif datos["proveedor"] and datos["proveedor"] not in _proveedores():
        flash(f"El proveedor «{datos['proveedor']}» no está en la lista: agregalo con el +.", "error")
    elif texto_costo and (costo is None or costo < 0):
        flash("El costo no se entiende: escribilo como 19.922 o 19922,50.", "error")
    else:
        nueva = agregar_marca(cabeza, costo_lista=costo, **datos)
        db.session.commit()
        flash(f"Marca {nueva.marca} agregada al {cabeza.id}, con stock 0. "
              "Entra al stock con un ingreso, eligiendo esa marca.", "ok")
        otro = repuesto_con_ese_codigo(nueva, nueva.marca, nueva.nro_parte, nueva.proveedor, nueva.cod_proveedor)
        if otro and otro.principal.id != cabeza.id:
            flash(f"Ojo: ese código también está en el repuesto #{otro.id} · {otro.nombre}.", "info")
    return destino


@bp.route("/<int:id>/marcas", methods=["GET", "POST"])
def marcas(id):
    repuesto = db.get_or_404(Repuesto, id)
    if request.method == "GET":
        que = request.args.get("form", "")
        if que == "nueva":
            return _seccion_marcas(repuesto, abierta=True)
        linea = next((m for m in repuesto.otras_marcas if str(m.id) == que), None)
        return _seccion_marcas(repuesto, abierta=True, linea_id=linea.id, datos=_datos_de(linea)) if linea \
            else _seccion_marcas(repuesto)

    linea_id = request.form.get("linea_id", type=int)
    linea = next((m for m in repuesto.otras_marcas if m.id == linea_id), None)
    datos = {c: _texto(c) for c in ("marca", "nro_parte", "nota")}
    if not datos["nro_parte"]:
        return _seccion_marcas(repuesto, abierta=True, linea_id=linea_id, datos=datos, error="Poné el número.")
    if linea is None:
        linea = RepuestoMarca(repuesto=repuesto)
        db.session.add(linea)
    for campo in ("marca", "nro_parte", "nota"):
        setattr(linea, campo, datos[campo])
    db.session.commit()
    otro = repuesto_con_ese_codigo(repuesto, linea.marca, linea.nro_parte, None, None)
    aviso = f"Ojo: ese código también está en el repuesto #{otro.id} · {otro.nombre}." if otro else None
    return _seccion_marcas(repuesto, aviso=aviso)


@bp.route("/marcas/<int:mid>/eliminar", methods=["POST"])
def marca_eliminar(mid):
    linea = db.get_or_404(RepuestoMarca, mid)
    repuesto = linea.repuesto
    repuesto.otras_marcas.remove(linea)
    db.session.commit()
    return _seccion_marcas(repuesto)


# ─────────────────────────── Categorías (alta rápida) ────────────────────────


@bp.route("/categorias", methods=["POST"])
def categoria_nueva():
    nombre = request.form.get("nombre", "").strip().upper()
    if not nombre:
        return jsonify(ok=False, error="Escribí el nombre."), 400
    if Categoria.query.filter(func.upper(Categoria.nombre) == nombre).first():
        return jsonify(ok=False, error=f"La categoría {nombre} ya existe."), 400
    cat = Categoria(nombre=nombre)
    db.session.add(cat)
    db.session.commit()
    return jsonify(ok=True, id=cat.id, nombre=cat.nombre)


@bp.route("/proveedores", methods=["POST"])
def proveedor_nuevo():
    nombre = " ".join(request.form.get("nombre", "").split())
    if not nombre:
        return jsonify(ok=False, error="Escribí el nombre."), 400
    if Proveedor.query.filter(func.lower(Proveedor.nombre) == nombre.lower()).first():
        return jsonify(ok=False, error=f"El proveedor {nombre} ya existe."), 400
    db.session.add(Proveedor(nombre=nombre))
    db.session.commit()
    return jsonify(ok=True, id=nombre, nombre=nombre)


@bp.route("/proveedores/<int:pid>/editar", methods=["POST"])
def proveedor_editar(pid):
    prov = db.get_or_404(Proveedor, pid)
    nombre = " ".join(request.form.get("nombre", "").split())
    repetido = Proveedor.query.filter(func.lower(Proveedor.nombre) == nombre.lower(),
                                      Proveedor.id != prov.id).first()
    if not nombre:
        flash("Escribí el nombre del proveedor.", "error")
        return redirect(url_for(".markups") + "#proveedores")
    if nombre == prov.nombre:
        return redirect(url_for(".markups") + "#proveedores")

    anterior, arrastrados = prov.nombre, sum(usos_del_proveedor(prov.nombre).values())
    donde = (f" Se cambió en {arrastrados} lugar{'es' if arrastrados != 1 else ''} "
             "entre repuestos, ingresos, reglas de markup y listas de precios." if arrastrados else "")
    if repetido:
        # Quedó cargado dos veces ("GATTI" y "Gatti"): se juntan en uno. Si no,
        # no habría salida: renombrarlo choca y borrarlo no se puede porque está en uso.
        renombrar_proveedor(prov, repetido.nombre)
        db.session.delete(prov)
        db.session.commit()
        flash(f"«{anterior}» y «{repetido.nombre}» eran el mismo proveedor cargado dos veces: "
              f"quedó «{repetido.nombre}».{donde}", "ok")
    else:
        renombrar_proveedor(prov, nombre)
        db.session.commit()
        flash(f"«{anterior}» ahora se llama «{nombre}».{donde}", "ok")
    return redirect(url_for(".markups") + "#proveedores")


@bp.route("/proveedores/<int:pid>/eliminar", methods=["POST"])
def proveedor_eliminar(pid):
    prov = db.get_or_404(Proveedor, pid)
    usos = usos_del_proveedor(prov.nombre)
    if any(usos.values()):
        detalle = ", ".join(f"{cuantos} {COMO_SE_LLAMA[modelo]}" for modelo, cuantos in usos.items() if cuantos)
        flash(f"No se puede borrar «{prov.nombre}»: lo usan {detalle}. "
              "Cambiáselos de proveedor primero, o renombralo.", "error")
    else:
        db.session.delete(prov)
        db.session.commit()
        flash(f"Proveedor «{prov.nombre}» eliminado.", "ok")
    return redirect(url_for(".markups") + "#proveedores")


@bp.route("/subcategorias", methods=["POST"])
def subcategoria_nueva():
    nombre = request.form.get("nombre", "").strip().upper()
    cat = db.session.get(Categoria, request.form.get("categoria_id", type=int) or 0)
    if not nombre or cat is None:
        return jsonify(ok=False, error="Elegí la categoría y escribí el nombre."), 400
    if Subcategoria.query.filter(Subcategoria.categoria_id == cat.id, func.upper(Subcategoria.nombre) == nombre).first():
        return jsonify(ok=False, error=f"{nombre} ya existe en {cat.nombre}."), 400
    sub = Subcategoria(nombre=nombre, categoria=cat)
    db.session.add(sub)
    db.session.commit()
    return jsonify(ok=True, id=sub.id, nombre=sub.nombre)


# ─────────────────────────────── Fotos del repuesto ─────────────────────────


@bp.route("/<int:id>/fotos", methods=["POST"])
def foto_subir(id):
    repuesto = db.get_or_404(Repuesto, id)
    archivo = request.files.get("imagen")
    datos = archivo.read() if archivo else b""
    if not datos.startswith(b"\xff\xd8"):
        return jsonify(ok=False, error="La imagen no llegó bien. Probá de nuevo."), 400
    nombre = f"REP{repuesto.id}_{datetime.now():%Y%m%d_%H%M%S}_{secrets.token_hex(3)}.jpg"
    try:
        guardada = drive.llamar("foto", nombre=nombre, contenido=base64.b64encode(datos).decode(), subcarpeta="Repuestos")
    except drive.ErrorDrive as e:
        return jsonify(ok=False, error=str(e)), 502
    foto = FotoRepuesto(repuesto=repuesto, archivo=guardada.get("nombre", nombre), drive_id=guardada["id"],
                        descripcion=request.form.get("descripcion", "").strip()[:200] or None)
    db.session.add(foto)
    db.session.commit()
    return jsonify(ok=True, id=foto.id, miniatura=foto.miniatura)


@bp.route("/fotos/<int:fid>/editar", methods=["POST"])
def foto_editar(fid):
    foto = db.get_or_404(FotoRepuesto, fid)
    foto.descripcion = request.form.get("descripcion", "").strip()[:200] or None
    db.session.commit()
    return redirect(url_for(".ficha", id=foto.repuesto_id) + "#fotos")


@bp.route("/fotos/<int:fid>/eliminar", methods=["POST"])
def foto_eliminar(fid):
    foto = db.get_or_404(FotoRepuesto, fid)
    repuesto_id = foto.repuesto_id
    if foto.drive_id:
        try:
            drive.llamar("borrar_foto", id=foto.drive_id)
        except drive.ErrorDrive as e:
            flash(f"No pude borrar la foto en Drive: {e}", "error")
            return redirect(url_for(".ficha", id=repuesto_id) + "#fotos")
    db.session.delete(foto)
    db.session.commit()
    flash("Foto eliminada.", "ok")
    return redirect(url_for(".ficha", id=repuesto_id) + "#fotos")


# ──────────────────────────────────── Markups ───────────────────────────────


# ───────────────────────── Listas de precios del proveedor ──────────────────

CARPETA_LISTAS = "listas"
VIDA_ARCHIVO = 24 * 60 * 60  # se borran solos al día siguiente
MAX_ARCHIVOS = 3  # las listas pesan (la de RSF, 18 MB) y el disco del servidor es chico


def _carpeta_listas():
    """La carpeta donde esperan las listas subidas, ya limpia de lo que quedó a medias."""
    carpeta = Path(current_app.instance_path) / CARPETA_LISTAS
    carpeta.mkdir(parents=True, exist_ok=True)
    quedan = []
    for archivo in carpeta.iterdir():
        if time.time() - archivo.stat().st_mtime > VIDA_ARCHIVO:
            archivo.unlink(missing_ok=True)
        else:
            quedan.append(archivo)
    for archivo in sorted(quedan, key=lambda a: a.stat().st_mtime)[:-MAX_ARCHIVOS]:
        archivo.unlink(missing_ok=True)  # si se subieron varias seguidas, queda la última
    return carpeta


def _archivo_en_curso():
    """(ruta, datos de la subida) de la lista que se está revisando, o (None, None)."""
    datos = session.get("lista_precios")
    if not datos:
        return None, None
    ruta = _carpeta_listas() / datos["archivo"]
    return (ruta, datos) if ruta.exists() else (None, None)


CAMPOS_PERFIL = ("col_codigo", "col_marca", "col_precio", "col_envase", "campo_codigo", "factor", "equivalencias")


def _perfil_guardado(proveedor):
    """Lo que ya sabemos de las listas de ese proveedor: lo guardado o el perfil de fábrica."""
    perfil = {"proveedor": proveedor, "campo_codigo": "nro_parte", "factor": 1.0}
    perfil.update({c: v for c, v in (listas.conocido(proveedor) or {}).items() if c in CAMPOS_PERFIL})
    guardado = PerfilLista.query.filter_by(proveedor=proveedor).first()
    if guardado is not None:
        perfil.update({c: getattr(guardado, c) for c in CAMPOS_PERFIL})
    return perfil


@bp.route("/listas", methods=["GET", "POST"])
def lista_precios():
    """Paso 1: elegir proveedor y subir el archivo que mandó."""
    if request.method == "POST":
        proveedor = request.form.get("proveedor", "").strip()
        archivo = request.files.get("archivo")
        if not proveedor or not archivo or not archivo.filename:
            flash("Elegí el proveedor y el archivo con la lista.", "error")
            return redirect(url_for(".lista_precios"))
        extension = Path(archivo.filename).suffix.lower()
        if extension not in listas.EXTENSIONES:
            flash("El archivo tiene que ser Excel (.xlsx), CSV, TXT o PDF.", "error")
            return redirect(url_for(".lista_precios"))
        nombre = f"{secrets.token_hex(8)}{extension}"
        ruta = _carpeta_listas() / nombre
        archivo.save(ruta)  # puede pesar bastante: va derecho al disco
        try:
            listas.muestra(ruta, archivo.filename, proveedor)
        except listas.ErrorLista as e:
            ruta.unlink(missing_ok=True)
            flash(str(e), "error")
            return redirect(url_for(".lista_precios"))
        except Exception:
            ruta.unlink(missing_ok=True)
            flash("No pude leer el archivo. ¿Es el que manda el proveedor?", "error")
            return redirect(url_for(".lista_precios"))
        session["lista_precios"] = {"archivo": nombre, "original": archivo.filename, "proveedor": proveedor}
        return redirect(url_for(".lista_precios_revisar"))

    perfiles = {p.proveedor: p for p in PerfilLista.query.all()}
    nombres = {p for (p,) in db.session.query(Repuesto.proveedor).filter(Repuesto.proveedor.isnot(None)).distinct()}
    resumen = [{"proveedor": p, "perfil": perfiles.get(p),
                "repuestos": Repuesto.query.filter_by(proveedor=p).count()}
               for p in sorted(nombres | set(_proveedores()), key=str.lower)]
    return render_template("stock/listas.html", resumen=[r for r in resumen if r["repuestos"]])


def _ajustar_al_archivo(perfil, columnas, proveedor):
    """Si las columnas guardadas no están en este archivo, probamos con las que ya conocemos."""
    if perfil.get("col_codigo") in columnas and perfil.get("col_precio") in columnas:
        return perfil
    base = listas.conocido(proveedor) or {}
    if base.get("col_codigo") in columnas and base.get("col_precio") in columnas:
        perfil.update({c: v for c, v in base.items() if c in CAMPOS_PERFIL})
    return perfil


@bp.route("/listas/revisar", methods=["GET", "POST"])
def lista_precios_revisar():
    """Paso 2: decir qué columna es cuál y ver qué cambiaría antes de aplicar."""
    ruta, subida = _archivo_en_curso()
    if ruta is None:
        flash("Subí de nuevo el archivo: el anterior ya no está.", "error")
        return redirect(url_for(".lista_precios"))
    perfil = _perfil_guardado(subida["proveedor"])
    try:
        columnas, primeras = listas.muestra(ruta, subida["original"], subida["proveedor"], perfil)
    except listas.ErrorLista as e:
        flash(str(e), "error")
        return redirect(url_for(".lista_precios"))

    antes = perfil.get("col_precio")
    perfil = _ajustar_al_archivo(perfil, columnas, subida["proveedor"])
    if perfil.get("col_precio") != antes:  # ahora sí sabemos cuál es el precio: la muestra mejora
        columnas, primeras = listas.muestra(ruta, subida["original"], subida["proveedor"], perfil)
    if request.method == "POST":
        perfil.update({
            "col_codigo": request.form.get("col_codigo") or None,
            "col_marca": request.form.get("col_marca") or None,
            "col_precio": request.form.get("col_precio") or None,
            "col_envase": request.form.get("col_envase") or None,
            "campo_codigo": request.form.get("campo_codigo") or "nro_parte",
            "factor": numero_ar(request.form.get("factor")) or 1.0,
            "equivalencias": request.form.get("equivalencias", "").strip() or None,
        })
    guardado = PerfilLista.query.filter_by(proveedor=subida["proveedor"]).first()
    problemas, avisos = [], []
    resultado = {"cambios": [], "sin_cambio": [], "afuera": [], "sobrantes": 0, "filas": 0}
    if perfil.get("col_codigo") not in columnas or perfil.get("col_precio") not in columnas:
        if request.method == "POST":
            flash("Decime al menos qué columna trae el código y cuál el precio.", "error")
    else:
        resultado = listas.previsualizar(ruta, subida["original"], perfil)
        problemas, avisos = listas.revisar(guardado, resultado, subida["proveedor"])
        if request.form.get("accion") == "aplicar" and not problemas:
            cantidad = listas.aplicar(resultado, perfil["proveedor"])
            _guardar_perfil(perfil, resultado)
            db.session.commit()
            session.pop("lista_precios", None)
            ruta.unlink(missing_ok=True)
            flash(_resumen_lista(perfil["proveedor"], cantidad, resultado), "ok")
            return redirect(url_for(".lista"))
        if request.form.get("accion") == "aplicar":
            flash("No actualicé nada: el archivo no vino como se esperaba.", "error")

    return render_template("stock/listas_revisar.html", columnas=columnas, filas=primeras, perfil=perfil,
                           subida=subida, problemas=problemas, avisos=avisos, guardado=guardado,
                           cambios=resultado["cambios"], sin_cambio=resultado["sin_cambio"],
                           afuera=resultado["afuera"], sobrantes=resultado["sobrantes"],
                           total_filas=resultado["filas"], campos_codigo=listas.CAMPOS_CODIGO,
                           ejemplos={c: next((str(f[c]) for f in primeras if str(f.get(c) or "").strip()), "")
                                     for c in columnas})


def _resumen_lista(proveedor, cambiaron, resultado):
    """El cartel del final: cuántos cambiaron, cuántos siguen igual y cuáles no se tocaron y por qué."""
    igual, afuera = len(resultado["sin_cambio"]), resultado["afuera"]
    texto = (f"Lista de {proveedor}: {cambiaron} cambiaron de precio y {igual} siguen igual "
             f"(todos quedan con fecha de hoy).")
    if afuera:
        detalle = "; ".join(f"{d['repuesto'].nombre} ({d['motivo']})" for d in afuera[:6])
        resto = f" y {len(afuera) - 6} más" if len(afuera) > 6 else ""
        texto += f" {len(afuera)} no se actualizaron: {detalle}{resto}."
    return texto


def _guardar_perfil(perfil, resultado):
    """Se acuerda del mapeo y de la forma del archivo para la próxima lista del proveedor."""
    guardado = PerfilLista.query.filter_by(proveedor=perfil["proveedor"]).first()
    if guardado is None:
        guardado = PerfilLista(proveedor=perfil["proveedor"])
        db.session.add(guardado)
    for campo in CAMPOS_PERFIL:
        setattr(guardado, campo, perfil.get(campo))
    guardado.columnas = "|".join(resultado["columnas"])
    guardado.filas = resultado["filas"]
    guardado.actualizada = datetime.now()


@bp.route("/listas/cancelar", methods=["POST"])
def lista_precios_cancelar():
    ruta, _ = _archivo_en_curso()
    if ruta is not None:
        ruta.unlink(missing_ok=True)
    session.pop("lista_precios", None)
    return redirect(url_for(".lista_precios"))


@bp.route("/markups", methods=["GET", "POST"])
def markups():
    if request.method == "POST":
        proveedor = request.form.get("proveedor", "").strip()
        marca = request.form.get("marca_envase", "").strip() or None
        markup = numero_ar(request.form.get("markup"))
        if proveedor not in _proveedores():
            flash("Elegí un proveedor de la lista.", "error")
        elif not markup or markup < 1:
            flash("Completá proveedor y un markup de 1 o más (1,4 = 40 %).", "error")
        elif ConfigMarkup.query.filter_by(proveedor=proveedor, marca_envase=marca).first():
            flash("Ya hay una regla para ese proveedor y marca: editala.", "error")
        else:
            db.session.add(ConfigMarkup(proveedor=proveedor, marca_envase=marca, markup=markup))
            db.session.commit()
            flash("Regla agregada. Tocá «Recalcular precios» para aplicarla.", "ok")
        return redirect(url_for(".markups"))
    reglas = ConfigMarkup.query.order_by(ConfigMarkup.proveedor, ConfigMarkup.marca_envase).all()
    uso = {}
    for r in Repuesto.query.filter(Repuesto.id != Repuesto.ID_VARIOS, Repuesto.markup.is_(None)).all():
        _, origen = regla_markup(r)
        uso[origen] = uso.get(origen, 0) + 1
    detalle = []
    for prov in Proveedor.query.order_by(func.lower(Proveedor.nombre)).all():
        usos = usos_del_proveedor(prov.nombre)
        detalle.append({"id": prov.id, "nombre": prov.nombre, "usos": usos, "en_uso": any(usos.values())})
    return render_template("stock/markups.html", reglas=reglas, uso=uso, proveedores=_proveedores(),
                           proveedores_detalle=detalle, marcas=_distintos(Repuesto.marca_proveedor))


@bp.route("/markups/<int:mid>/editar", methods=["POST"])
def markup_editar(mid):
    regla = db.get_or_404(ConfigMarkup, mid)
    markup = numero_ar(request.form.get("markup"))
    if not markup or markup < 1:
        flash("El markup tiene que ser 1 o más (1,4 = 40 %).", "error")
    else:
        regla.markup = markup
        db.session.commit()
        flash("Regla guardada. Tocá «Recalcular precios» para aplicarla.", "ok")
    return redirect(url_for(".markups"))


@bp.route("/markups/<int:mid>/eliminar", methods=["POST"])
def markup_eliminar(mid):
    db.session.delete(db.get_or_404(ConfigMarkup, mid))
    db.session.commit()
    flash("Regla eliminada.", "ok")
    return redirect(url_for(".markups"))


@bp.route("/markups/recalcular", methods=["POST"])
def recalcular():
    cambiados = 0
    for r in Repuesto.query.filter(Repuesto.id != Repuesto.ID_VARIOS).all():
        antes = r.precio_venta
        if recalcular_precio_venta(r) != antes:
            cambiados += 1
    db.session.commit()
    flash(f"Precios recalculados: {cambiados} repuesto{'s' if cambiados != 1 else ''} cambiaron de precio.", "ok")
    return redirect(url_for(".markups"))


# ─────────────────────────────── Movimientos e ingresos ─────────────────────


TIPOS_MOVIMIENTO = {
    "Ajuste": "Ajustes de inventario",
    "": "Todo el libro",
}


@bp.route("/movimientos")
def movimientos():
    """Por defecto, los ajustes a mano: lo demás (ingresos, consumos, ventas) se ve en su pantalla."""
    tipo = request.args.get("tipo", "Ajuste")
    q = request.args.get("q", "").strip()
    consulta = MovimientoStock.query.join(Repuesto)
    if tipo in ("Ajuste",):
        consulta = consulta.filter(MovimientoStock.tipo == tipo)
    if q:
        like = f"%{q}%"
        consulta = consulta.filter(db.or_(Repuesto.nombre.ilike(like), Repuesto.nro_parte.ilike(like),
                                          MovimientoStock.detalle.ilike(like)))
    movs = consulta.order_by(MovimientoStock.fecha.desc()).limit(300).all()
    return render_template("stock/movimientos.html", movimientos=movs, tipo=tipo, q=q,
                           tipos=TIPOS_MOVIMIENTO)


@bp.route("/ingresos")
def ingresos():
    estado = request.args.get("estado", "")
    consulta = IngresoStock.query
    if estado:
        consulta = consulta.filter(IngresoStock.estado == estado)
    lista_ingresos = consulta.order_by(IngresoStock.fecha.desc(), IngresoStock.id.desc()).all()
    return render_template("stock/ingresos.html", ingresos=lista_ingresos, estado=estado)


@bp.route("/ingresos/nuevo", methods=["GET", "POST"])
@bp.route("/ingresos/<int:id>", methods=["GET", "POST"])
def ingreso(id=None):
    ing = db.get_or_404(IngresoStock, id) if id else IngresoStock(fecha=date.today(), estado="Borrador")
    if request.method == "POST":
        if id and not ing.editable:
            flash("El ingreso ya está confirmado: no se puede editar.", "error")
            return redirect(url_for(".ingreso", id=id))
        proveedor = request.form.get("proveedor", "").strip()
        if proveedor not in _proveedores():
            flash("Elegí un proveedor de la lista.", "error")
        else:
            ing.proveedor = proveedor
            ing.nro_factura = _texto("nro_factura")
            ing.notas = _texto("notas")
            try:
                ing.fecha = datetime.strptime(request.form.get("fecha", ""), "%Y-%m-%d").date()
            except ValueError:
                ing.fecha = ing.fecha or date.today()
            if not id:
                db.session.add(ing)
            db.session.commit()
            flash("Ingreso guardado." if id else "Ingreso creado: ahora cargá los repuestos.", "ok")
            return redirect(url_for(".ingreso", id=ing.id))
    repuestos = para_elegir()
    elegido = db.session.get(Repuesto, request.args.get("repuesto", type=int) or 0)
    return render_template("stock/ingreso.html", ing=ing, proveedores=_proveedores(), repuestos=repuestos,
                           elegido=elegido, familias=familias_para_elegir())


def _ingreso_editable(id):
    ing = db.get_or_404(IngresoStock, id)
    if not ing.editable:
        flash("El ingreso ya está confirmado.", "error")
        return None
    return ing


@bp.route("/ingresos/<int:id>/items", methods=["POST"])
def ingreso_item_agregar(id):
    ing = _ingreso_editable(id)
    if ing is None:
        return redirect(url_for(".ingreso", id=id))
    repuesto, error = elegir_repuesto(request.form.get("repuesto"), request.form.get("marca"))
    cantidad = numero_ar(request.form.get("cantidad")) or 0
    costo = numero_ar(request.form.get("costo_unitario"))
    if error:
        flash(error, "error")
    elif cantidad <= 0:
        flash("La cantidad tiene que ser mayor a cero.", "error")
    else:
        item = next((i for i in ing.items if i.repuesto_id == repuesto.id), None)
        if item:  # el mismo repuesto cargado dos veces: se suma la cantidad
            item.cantidad += cantidad
            if costo is not None:
                item.costo_unitario = costo
        else:
            db.session.add(IngresoStockItem(ingreso=ing, repuesto=repuesto, cantidad=cantidad,
                                            costo_unitario=costo if costo is not None else repuesto.costo_lista))
        db.session.commit()
    return redirect(url_for(".ingreso", id=id) + "#items")


@bp.route("/ingresos/items/<int:iid>/editar", methods=["POST"])
def ingreso_item_editar(iid):
    item = db.get_or_404(IngresoStockItem, iid)
    if _ingreso_editable(item.ingreso_id) is not None:
        cantidad = numero_ar(request.form.get("cantidad"))
        costo = numero_ar(request.form.get("costo_unitario"))
        if not cantidad or cantidad <= 0:
            flash("La cantidad tiene que ser mayor a cero.", "error")
        else:
            item.cantidad = cantidad
            item.costo_unitario = costo
            db.session.commit()
    return redirect(url_for(".ingreso", id=item.ingreso_id) + "#items")


@bp.route("/ingresos/items/<int:iid>/eliminar", methods=["POST"])
def ingreso_item_eliminar(iid):
    item = db.get_or_404(IngresoStockItem, iid)
    ingreso_id = item.ingreso_id
    if _ingreso_editable(ingreso_id) is not None:
        db.session.delete(item)
        db.session.commit()
    return redirect(url_for(".ingreso", id=ingreso_id) + "#items")


@bp.route("/ingresos/<int:id>/confirmar", methods=["POST"])
def ingreso_confirmar(id):
    ing = _ingreso_editable(id)
    if ing is None:
        return redirect(url_for(".ingreso", id=id))
    if not ing.items:
        flash("Cargá al menos un repuesto antes de confirmar.", "error")
    else:
        cambios = sum(1 for i in ing.items if i.costo_unitario and i.costo_unitario != i.repuesto.costo_lista)
        confirmar_ingreso(ing)
        db.session.commit()
        aviso = f" Se actualizó el costo de {cambios} repuesto{'s' if cambios != 1 else ''}." if cambios else ""
        flash(f"Ingreso confirmado: entraron {len(ing.items)} repuestos al stock.{aviso}", "ok")
    return redirect(url_for(".ingreso", id=id))


@bp.route("/ingresos/<int:id>/anular", methods=["POST"])
def ingreso_anular(id):
    ing = db.get_or_404(IngresoStock, id)
    try:
        anular_ingreso(ing)
        db.session.commit()
        flash("Ingreso anulado: se descontó del stock lo que había entrado.", "ok")
    except ValueError as e:
        flash(str(e), "error")
    return redirect(url_for(".ingreso", id=id))


@bp.route("/ingresos/<int:id>/eliminar", methods=["POST"])
def ingreso_eliminar(id):
    ing = db.get_or_404(IngresoStock, id)
    if ing.estado == "Confirmado":
        flash("Un ingreso confirmado no se elimina: primero anulalo.", "error")
        return redirect(url_for(".ingreso", id=id))
    db.session.delete(ing)
    db.session.commit()
    flash("Ingreso eliminado.", "ok")
    return redirect(url_for(".ingresos"))


# ───────────────────────────── A comprar (pendientes) ───────────────────────

COMO_SE_LLAMA = {"Repuesto": "repuestos", "ConfigMarkup": "reglas de markup",
                 "IngresoStock": "ingresos", "PerfilLista": "listas de precios",
                 "RepuestoMarca": "otros códigos de repuestos"}

TOPE_COMPRADOS = 20   # los archivados se ven los últimos; el resto, a un click


def _cant(n):
    """1,5 se lee así; 2 se lee '2' y no '2,00'."""
    return f"{n:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".").replace(",00", "")


def _lo_que_se_anoto(texto):
    """Lo escrito en el campo: o es un repuesto del stock, o es texto a mano."""
    texto = (texto or "").strip()
    codigo = texto.split("·")[0].strip()
    repuesto = db.session.get(Repuesto, int(codigo)) if codigo.isdigit() else None
    repuesto = repuesto or buscar_repuesto(texto)
    if repuesto is None:  # por si escribió el nombre tal cual, sin elegirlo de la lista
        repuesto = Repuesto.query.filter(func.lower(Repuesto.nombre) == texto.lower()).first()
    if repuesto is not None and repuesto.id != Repuesto.ID_VARIOS:
        return repuesto, None
    return None, texto


@bp.route("/comprar")
def comprar():
    pendientes = (AComprar.query.filter_by(comprado=False)
                  .order_by(AComprar.creado.desc()).all())
    listos = (AComprar.query.filter_by(comprado=True)
              .order_by(AComprar.fecha_comprado.desc(), AComprar.id.desc()).all())
    todos = bool(request.args.get("todos"))
    # Cuánto sale comprar lo pendiente. Lo escrito a mano no tiene precio, así
    # que se cuenta aparte en vez de sumar cero y mentir sobre el total.
    con_precio = [p for p in pendientes if p.costo]
    return render_template("stock/comprar.html", pendientes=pendientes,
                           total_pendiente=sum(p.costo for p in con_precio),
                           sin_precio=len(pendientes) - len(con_precio),
                           comprados=listos if todos else listos[:TOPE_COMPRADOS],
                           cuantos_comprados=len(listos), todos=todos,
                           repuestos=para_elegir(), hoy=date.today())


@bp.route("/comprar/nuevo", methods=["POST"])
def comprar_nuevo():
    repuesto, texto = _lo_que_se_anoto(request.form.get("que"))
    cantidad = numero_ar(request.form.get("cantidad"))
    if not repuesto and not texto:
        flash("Escribí qué hay que comprar.", "error")
    elif cantidad is not None and cantidad <= 0:
        flash("La cantidad tiene que ser mayor a cero.", "error")
    else:
        db.session.add(AComprar(repuesto=repuesto, texto=texto, nota=_texto("nota"),
                                cantidad=cantidad or 1, anotado_por=current_user.nombre))
        db.session.commit()
    return redirect(url_for(".comprar"))


@bp.route("/comprar/<int:id>/listo", methods=["POST"])
def comprar_listo(id):
    p = db.get_or_404(AComprar, id)
    if p.comprado:                                  # se había tildado por error
        p.comprado, p.fecha_comprado = False, None
        db.session.commit()
        return redirect(url_for(".comprar"))

    compradas = numero_ar(request.form.get("cantidad"))
    if compradas is None:
        compradas = p.cantidad
    if compradas <= 0:
        flash("Poné cuántos compraste, que tiene que ser más de cero.", "error")
    elif compradas < p.cantidad:
        # Se compró una parte nomás: lo comprado se archiva y el resto sigue anotado
        db.session.add(AComprar(repuesto_id=p.repuesto_id, texto=p.texto, nota=p.nota,
                                cantidad=compradas, comprado=True, fecha_comprado=date.today(),
                                anotado_por=p.anotado_por))
        p.cantidad -= compradas
        db.session.commit()
        flash(f"Anotado: compraste {_cant(compradas)} y quedan {_cant(p.cantidad)} pendientes.", "ok")
    else:
        p.cantidad = compradas                      # compró de más: queda lo que realmente trajo
        p.comprado, p.fecha_comprado = True, date.today()
        db.session.commit()
    return redirect(url_for(".comprar"))


@bp.route("/comprar/<int:id>/eliminar", methods=["POST"])
def comprar_eliminar(id):
    db.session.delete(db.get_or_404(AComprar, id))
    db.session.commit()
    return redirect(url_for(".comprar"))
