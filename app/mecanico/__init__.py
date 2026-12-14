"""Lo que ve un usuario MEC (el mecánico del taller).

Mismo aspecto que la versión completa —el mismo menú, las mismas tablas—, pero
con pantallas propias: acá no puede aparecer ningún costo, precio ni total, ni
el teléfono, la dirección, el CUIT o las notas de un cliente. Ver permisos.py.
"""
from urllib.parse import parse_qsl, urlencode

from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import func, or_
from sqlalchemy.orm import selectinload

from .. import clientes as _clientes
from .. import ot as _ot
from .. import stock as _stock
from ..extensions import db, sin_acentos
from ..models import (
    ESTADOS_OT, TIPOS_VEHICULO, AComprar, Categoria, Cliente, OrdenTrabajo, Repuesto, RepuestoMarca, Subcategoria,
    Vehiculo,
)
from ..services.stock import buscar_repuesto, consumir_en_ot, para_elegir, repuesto_varios
from ..turnos import agenda
from ..validaciones import numero_ar

bp = Blueprint("mecanico", __name__)


@bp.before_request
@login_required
def _requiere_login():
    pass


def _buscar(consulta, q, campos):
    """Cada palabra tiene que aparecer en alguno de los campos, sin mirar acentos."""
    for palabra in q.split():
        like = f"%{sin_acentos(palabra)}%"
        consulta = consulta.filter(or_(*[db.func.sin_acentos(c).ilike(like) for c in campos]))
    return consulta


def _orden_pedido(permitidos, defecto="id"):
    """Columna y sentido. Solo las columnas que se ven: ordenar por otra también cuenta cosas."""
    orden = request.args.get("orden") or defecto
    return (orden if orden in permitidos else defecto), ("asc" if request.args.get("dir") == "asc" else "desc")


def _plantilla(tabla, pantalla):
    """Al buscar, htmx pide solo la tabla."""
    return f"mecanico/{tabla if request.headers.get('HX-Request') else pantalla}.html"


# ─────────────────────────────── Órdenes de trabajo ─────────────────────────

# Lo que no ve, tampoco lo confirma buscando
CAMPOS_OT = [c for c in _ot.CAMPOS_BUSQUEDA_OT if c not in (Cliente.telefono, OrdenTrabajo.motivo_sin_cargo)]


@bp.route("/")
def inicio():
    estado = request.args.get("estado")
    estado = estado if estado in ESTADOS_OT else None
    q = request.args.get("q", "").strip()
    consulta = OrdenTrabajo.query.join(Vehiculo).outerjoin(Cliente, OrdenTrabajo.cliente_id == Cliente.id)
    if estado:
        consulta = consulta.filter(OrdenTrabajo.estado == estado)
    for palabra in q.split():
        consulta = consulta.filter(_ot._coincide_ot(palabra, CAMPOS_OT))
    cuantas = consulta.count()
    consulta = consulta.order_by(OrdenTrabajo.id.desc())
    if not request.args.get("todos"):
        consulta = consulta.limit(_ot.TOPE_LISTA)
    return render_template(_plantilla("_tabla_ot", "inicio"), ordenes=consulta.all(), cuantas=cuantas,
                           estados=ESTADOS_OT, estado=estado, q=q)


@bp.route("/ot/<int:id>")
def ot(id):
    orden = db.get_or_404(OrdenTrabajo, id)
    return render_template("mecanico/ot.html", ot=orden, estados=[e for e in ESTADOS_OT if e != "Finalizada"],
                           repuestos=para_elegir() if orden.abierta else [], anotados=_ya_anotado())


@bp.route("/ot/<int:id>/repuestos", methods=["POST"])
def repuesto_agregar(id):
    """Carga lo que usó, sin precios.

    Del stock, el precio se guarda solo. Lo que no sale con precio queda marcado
    para que lo completen Iván o Lucio desde la ficha de la OT.
    """
    orden = db.get_or_404(OrdenTrabajo, id)
    volver = redirect(url_for(".ot", id=id) + "#repuestos")
    if not orden.abierta:
        flash("La OT ya está cerrada: pedile a Iván que la reabra.", "error")
        return volver
    cantidad = numero_ar(request.form.get("cantidad"))
    if not cantidad or cantidad <= 0:
        flash("Revisá la cantidad.", "error")
        return volver

    if request.form.get("tipo") == "varios":
        descripcion = request.form.get("descripcion", "").strip()[:300]
        if not descripcion:
            flash("Escribí qué usaste.", "error")
            return volver
        consumo = consumir_en_ot(orden, repuesto_varios(), cantidad, precio_unitario=0, precio_costo=0,
                                 descripcion=descripcion)
        consumo.falta_precio = True
        flash(f"Anotado: {descripcion}.", "ok")
    else:
        texto = request.form.get("repuesto", "").strip()
        codigo = texto.split("·")[0].strip()
        repuesto = db.session.get(Repuesto, int(codigo)) if codigo.isdigit() else None
        repuesto = repuesto or buscar_repuesto(texto)
        if repuesto is None or repuesto.id == Repuesto.ID_VARIOS:
            flash(f"No encontré «{texto}» en el stock. Si no está, cargalo en «Varios».", "error")
            return volver
        consumo = consumir_en_ot(orden, repuesto, cantidad)
        consumo.falta_precio = not repuesto.precio_venta
        flash(f"Cargado: {repuesto.nombre}.", "ok")
        if repuesto.stock_actual < 0:
            flash("El sistema decía que no había tantos: avisale a Iván, así revisa el stock.", "info")
    _ot._en_proceso(orden)
    db.session.commit()
    return volver


# ─────────────────────────────────── Turnos ─────────────────────────────────


@bp.route("/turnos")
def turnos():
    """La agenda, solo para mirar y sin teléfonos."""
    return agenda("mecanico/turnos.html", con_telefono=False)


# ─────────────────────────── Vehículos y clientes ───────────────────────────


@bp.route("/vehiculos")
def vehiculos():
    q = request.args.get("q", "").strip()
    tipo = request.args.get("tipo", "")
    tipo = tipo if tipo in TIPOS_VEHICULO else ""
    consulta = _buscar(Vehiculo.query.outerjoin(Cliente), q, [
        Vehiculo.patente, Vehiculo.marca, Vehiculo.modelo, Vehiculo.motor, Vehiculo.color, Vehiculo.nombre,
        Vehiculo.casco, Cliente.nombre])
    if tipo:
        consulta = consulta.filter(Vehiculo.tipo == tipo)
    orden, direccion = _orden_pedido(_clientes.ORDENES_VEHICULO)
    cuantos = dict(db.session.query(Vehiculo.tipo, func.count(Vehiculo.id)).group_by(Vehiculo.tipo).all())
    return render_template(
        _plantilla("_tabla_vehiculos", "vehiculos"), q=q, tipo=tipo, cuantos=cuantos, total=Vehiculo.query.count(),
        orden=orden, direccion=direccion,
        vehiculos=_clientes._ordenar(consulta, _clientes.ORDENES_VEHICULO, orden, direccion, Vehiculo.id.desc()).all())


@bp.route("/vehiculos/<int:id>")
def vehiculo(id):
    """Sus datos y qué se le hizo antes: trabajos, repuestos y aceites."""
    return render_template("mecanico/vehiculo.html", vehiculo=db.get_or_404(Vehiculo, id))


@bp.route("/clientes")
def clientes():
    q = request.args.get("q", "").strip()
    # Ni el teléfono ni las notas se buscan: si no se ven, tampoco se confirman buscando
    consulta = _buscar(Cliente.query.outerjoin(Vehiculo), q, [
        Cliente.nombre, Vehiculo.patente, Vehiculo.marca, Vehiculo.modelo]).distinct()
    orden, direccion = _orden_pedido({"id", "cliente", "ot"})
    return render_template(
        _plantilla("_tabla_clientes", "clientes"), q=q, total=Cliente.query.count(), orden=orden, direccion=direccion,
        clientes=_clientes._ordenar(consulta, _clientes.ORDENES_CLIENTE, orden, direccion, Cliente.id.desc()).all())


@bp.route("/clientes/<int:id>")
def cliente(id):
    """Quién es, qué vehículos tiene y qué se les hizo."""
    return render_template("mecanico/cliente.html", cliente=db.get_or_404(Cliente, id))


# ─────────────────────────────────── Stock ──────────────────────────────────

# Nada de costo, venta, descuento, proveedor ni el detalle (ahí se escriben cosas internas)
COLUMNAS_STOCK = [c for c in _stock.COLUMNAS if c[0] in (
    "material", "marca", "parte", "stock", "ubicacion", "comp_marca", "comp_modelo", "comp_motor",
    "categoria", "subcategoria")]
CAMPOS_STOCK = [
    Repuesto.nombre, Repuesto.marca, Repuesto.nro_parte, Repuesto.codigo_barras,
    Repuesto.comp_marca, Repuesto.comp_modelo, Repuesto.comp_motor, Repuesto.estanteria, Repuesto.estante,
]
FILTROS_STOCK = ("q", "categoria", "subcategoria", "filtro", "orden", "dir")


def _coincide_repuesto(palabra):
    like = f"%{sin_acentos(palabra)}%"

    def como(columna):
        return db.func.sin_acentos(columna).ilike(like)
    condiciones = [como(c) for c in CAMPOS_STOCK]
    condiciones.append(Repuesto.otras_marcas.any(or_(como(RepuestoMarca.marca), como(RepuestoMarca.nro_parte))))
    condiciones.append(Repuesto.categoria.has(como(Categoria.nombre)))
    condiciones.append(Repuesto.subcategoria.has(como(Subcategoria.nombre)))
    if palabra.isdigit():
        condiciones.append(Repuesto.id == int(palabra))
    return or_(*condiciones)


@bp.route("/stock")
def stock():
    """Qué hay, cuánto y dónde está."""
    q = request.args.get("q", "").strip()
    categoria_id = request.args.get("categoria", type=int)
    subcategoria_id = request.args.get("subcategoria", type=int)
    filtro = request.args.get("filtro", "")
    consulta = Repuesto.query.filter(Repuesto.id != Repuesto.ID_VARIOS)
    for palabra in q.split():
        consulta = consulta.filter(_coincide_repuesto(palabra))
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
    orden, direccion = _orden_pedido({c[0] for c in COLUMNAS_STOCK}, "material")
    pedido = dict(q=q, categoria=categoria_id, subcategoria=subcategoria_id, filtro=filtro, orden=orden, dir=direccion)
    repuestos = _stock._ordenar(consulta, orden, direccion).options(selectinload(Repuesto.otras_marcas)).all()
    return render_template(
        _plantilla("_tabla_stock", "stock"), repuestos=repuestos, q=q, arbol=_stock._arbol_categorias(),
        categoria_id=categoria_id, subcategoria_id=subcategoria_id, filtro=filtro, columnas=COLUMNAS_STOCK,
        orden=orden, direccion=direccion, anotados=_ya_anotado(), como_quedo=urlencode({k: v for k, v in pedido.items() if v}))


# ──────────────────────────────── A comprar ─────────────────────────────────


def _ya_anotado():
    """Lo que ya está en la libreta, para no anotarlo dos veces: ids del stock y textos a mano."""
    pendientes = AComprar.query.filter_by(comprado=False).all()
    return {p.repuesto_id or (p.texto or "").lower() for p in pendientes}


@bp.route("/comprar")
def comprar():
    """La misma libreta que ven Iván y Lucio, sin lo que sale. Tildar y borrar queda para ellos."""
    pendientes = AComprar.query.filter_by(comprado=False).order_by(AComprar.creado.desc()).all()
    return render_template("mecanico/comprar.html", pendientes=pendientes, repuestos=para_elegir())


@bp.route("/comprar", methods=["POST"])
def comprar_nuevo():
    """Anota en la libreta. Se llama desde la propia lista, desde el stock o desde una OT."""
    repuesto, texto = _stock._lo_que_se_anoto(request.form.get("que"))
    texto = texto[:200] if texto else None
    cantidad = numero_ar(request.form.get("cantidad") or "1")
    if not repuesto and not texto:
        flash("Escribí qué hay que comprar.", "error")
    elif not cantidad or cantidad <= 0:
        flash("Revisá la cantidad.", "error")
    elif (repuesto.id if repuesto else texto.lower()) in _ya_anotado():
        flash(f"{repuesto.nombre if repuesto else texto}: ya estaba anotado. Si hacen falta más, avisale a Iván.", "info")
    else:
        nota = request.form.get("nota", "").strip()[:300] or None
        db.session.add(AComprar(repuesto=repuesto, texto=texto, nota=nota, cantidad=cantidad,
                                anotado_por=current_user.nombre))
        db.session.commit()
        flash(f"Anotado para comprar: {repuesto.nombre if repuesto else texto}.", "ok")
    if request.form.get("ot", type=int):
        return redirect(url_for(".ot", id=request.form.get("ot", type=int)) + "#repuestos")
    if "stock" in request.form:  # vuelve al listado como estaba, con su búsqueda
        pedido = {k: v for k, v in parse_qsl(request.form["stock"]) if k in FILTROS_STOCK}
        return redirect(url_for(".stock", **pedido))
    return redirect(url_for(".comprar"))
