"""Vista para el celular: OT abiertas, fotos, tareas y horas.

Es también lo único que ve un usuario MEC (el mecánico), así que acá no puede
aparecer ningún costo, precio ni total. Ver permisos.py.
"""
from datetime import date, timedelta

from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import or_

from ..extensions import db, sin_acentos
from ..models import (
    ESTADOS_OT_ABIERTA, AComprar, Cliente, OrdenTrabajo, Repuesto, RepuestoMarca, Turno, Vehiculo,
)
from ..ot import _en_proceso, _mecanicos
from ..stock import _lo_que_se_anoto
from ..services.stock import buscar_repuesto, consumir_en_ot, para_elegir, repuesto_varios
from ..validaciones import numero_ar

bp = Blueprint("movil", __name__)

TOPE = 40  # cuántos renglones se muestran por búsqueda


@bp.before_request
@login_required
def _requiere_login():
    pass


@bp.route("/")
def inicio():
    q = request.args.get("q", "").strip().upper().replace(" ", "")
    consulta = OrdenTrabajo.query.join(Vehiculo)
    if q:
        consulta = consulta.filter(Vehiculo.patente.contains(q))
    abiertas = consulta.filter(OrdenTrabajo.estado.in_(ESTADOS_OT_ABIERTA)).order_by(OrdenTrabajo.id.desc()).all()
    terminadas = consulta.filter(OrdenTrabajo.estado == "Finalizada")
    if not q:  # sin buscar, solo las de la última semana; buscando, todas las de esa patente
        terminadas = terminadas.filter(OrdenTrabajo.fecha_fin >= date.today() - timedelta(days=7))
    recientes = terminadas.order_by(OrdenTrabajo.fecha_fin.desc(), OrdenTrabajo.id.desc()).limit(30).all()
    return render_template("movil/inicio.html", abiertas=abiertas, recientes=recientes, q=q)


@bp.route("/ot/<int:id>")
def ot(id):
    orden = db.get_or_404(OrdenTrabajo, id)
    repuestos = para_elegir() if current_user.es_mec and orden.abierta else []
    return render_template("movil/ot.html", ot=orden, mecanicos=_mecanicos(), repuestos=repuestos,
                           anotados=_ya_anotado())


@bp.route("/ot/<int:id>/repuestos", methods=["POST"])
def repuesto_agregar(id):
    """El mecánico carga lo que usó, sin precios.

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
            flash(f"No encontré «{texto}» en el stock. Si no está, anotalo abajo.", "error")
            return volver
        consumo = consumir_en_ot(orden, repuesto, cantidad)
        consumo.falta_precio = not repuesto.precio_venta
        flash(f"Cargado: {repuesto.nombre}.", "ok")
        if repuesto.stock_actual < 0:
            flash("El sistema decía que no había tantos: avisale a Iván, así revisa el stock.", "info")
    _en_proceso(orden)
    db.session.commit()
    return volver


# ─────────────────────────── Vehículos y clientes ───────────────────────────


def _buscar(consulta, q, campos):
    """Cada palabra tiene que aparecer en alguno de los campos, sin mirar acentos."""
    for palabra in q.split():
        like = f"%{sin_acentos(palabra)}%"
        consulta = consulta.filter(or_(*[db.func.sin_acentos(c).ilike(like) for c in campos]))
    return consulta


@bp.route("/vehiculos")
def vehiculos():
    q = request.args.get("q", "").strip()
    consulta = _buscar(Vehiculo.query.outerjoin(Cliente), q, [
        Vehiculo.patente, Vehiculo.marca, Vehiculo.modelo, Vehiculo.motor, Vehiculo.color, Vehiculo.nombre,
        Vehiculo.casco, Cliente.nombre])
    return render_template("movil/vehiculos.html", q=q, cuantos=consulta.count(),
                           vehiculos=consulta.order_by(Vehiculo.id.desc()).limit(TOPE).all())


@bp.route("/vehiculo/<int:id>")
def vehiculo(id):
    """Qué se le hizo antes: trabajos, repuestos y aceites. Sin plata."""
    return render_template("movil/vehiculo.html", v=db.get_or_404(Vehiculo, id))


@bp.route("/clientes")
def clientes():
    q = request.args.get("q", "").strip()
    # No se busca por teléfono ni por notas: si no se ven, tampoco se confirman buscando
    consulta = _buscar(Cliente.query.outerjoin(Vehiculo), q, [
        Cliente.nombre, Vehiculo.patente, Vehiculo.marca, Vehiculo.modelo]).distinct()
    return render_template("movil/clientes.html", q=q, cuantos=consulta.count(),
                           clientes=consulta.order_by(Cliente.id.desc()).limit(TOPE).all())


@bp.route("/cliente/<int:id>")
def cliente(id):
    """Quién es, qué vehículos tiene y qué se le hizo. Ni teléfono, ni dirección, ni CUIT, ni notas."""
    return render_template("movil/cliente.html", c=db.get_or_404(Cliente, id))


# ──────────────────────────────── A comprar ─────────────────────────────────


def _ya_anotado():
    """Lo que ya está en la libreta, para no anotarlo dos veces: ids del stock y textos a mano."""
    pendientes = AComprar.query.filter_by(comprado=False).all()
    return {p.repuesto_id or (p.texto or "").lower() for p in pendientes}


@bp.route("/comprar")
def comprar():
    """La misma libreta que ven Iván y Lucio, sin lo que sale."""
    pendientes = AComprar.query.filter_by(comprado=False).order_by(AComprar.creado.desc()).all()
    return render_template("movil/comprar.html", pendientes=pendientes, repuestos=para_elegir())


@bp.route("/comprar", methods=["POST"])
def comprar_nuevo():
    """Anota en la libreta. Se llama desde la propia lista, desde el stock o desde una OT."""
    repuesto, texto = _lo_que_se_anoto(request.form.get("que"))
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
    if request.form.get("q"):
        return redirect(url_for(".stock", q=request.form["q"]))
    return redirect(url_for(".comprar"))


# En qué se busca: nada de proveedores, códigos de proveedor ni notas internas
CAMPOS_STOCK = [
    Repuesto.nombre, Repuesto.marca, Repuesto.nro_parte, Repuesto.codigo_barras,
    Repuesto.comp_marca, Repuesto.comp_modelo, Repuesto.comp_motor, Repuesto.estanteria, Repuesto.estante,
]


@bp.route("/stock")
def stock():
    """¿Hay? ¿Dónde está? Nada más."""
    q = request.args.get("q", "").strip()
    encontrados, cuantos = [], 0
    if q:
        consulta = Repuesto.query.filter(Repuesto.id != Repuesto.ID_VARIOS)
        for palabra in q.split():
            like = f"%{sin_acentos(palabra)}%"
            condiciones = [db.func.sin_acentos(c).ilike(like) for c in CAMPOS_STOCK]
            condiciones.append(Repuesto.otras_marcas.any(or_(
                db.func.sin_acentos(RepuestoMarca.marca).ilike(like), RepuestoMarca.nro_parte.ilike(like))))
            if palabra.isdigit():
                condiciones.append(Repuesto.id == int(palabra))
            consulta = consulta.filter(or_(*condiciones))
        cuantos = consulta.count()
        encontrados = consulta.order_by(Repuesto.nombre).limit(TOPE).all()
    return render_template("movil/stock.html", q=q, repuestos=encontrados, cuantos=cuantos, anotados=_ya_anotado())


@bp.route("/turnos")
def turnos():
    """Lo que viene, de hoy en adelante. Solo para mirar, y sin teléfonos."""
    proximos = Turno.query.filter(Turno.fecha >= date.today(), Turno.estado != "Cancelado") \
        .order_by(Turno.fecha, Turno.hora).limit(60).all()
    return render_template("movil/turnos.html", turnos=proximos)
