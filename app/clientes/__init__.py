import base64
import secrets
from datetime import datetime

from flask import Blueprint, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import func, or_

from ..extensions import db, sin_acentos
from ..models import ECUS_VEHICULO, TIPOS_VEHICULO, Cliente, FotoVehiculo, OrdenTrabajo, Presupuesto, Turno, Vehiculo, Venta
from ..validaciones import (
    CONDICIONES_IVA,
    MARCAS_COMUNES,
    MARCAS_MOTORES_NAUTICOS,
    MARCAS_MOTOS,
    cuit_valido,
    formatear_cuit,
    formatos_patente,
    SIN_PATENTE,
    normalizar_patente,
    patente_valida,
)

bp = Blueprint("clientes", __name__)

CAMPOS_CLIENTE = ["nombre", "telefono", "email", "direccion", "condicion_iva", "notas"]
# Lo que se carga de cada tipo. Lo que no está en la lista no corresponde (la
# moto no tiene tracción; la lancha, ni color ni chasis) y queda vacío.
CAMPOS_VEHICULO = {
    "Auto": ["marca", "modelo", "motor", "traccion", "color", "vin", "ecu_marca", "ecu_modelo",
             "ecu_gnc_marca", "ecu_gnc_modelo"],
    "Moto": ["marca", "modelo", "motor", "color", "vin", "ecu_marca", "ecu_modelo"],
    "Lancha": ["nombre", "casco", "marca", "modelo", "potencia"],
}
TODOS_LOS_CAMPOS = sorted({c for campos in CAMPOS_VEHICULO.values() for c in campos})
MARCAS_SUGERIDAS = {"Auto": MARCAS_COMUNES, "Moto": MARCAS_MOTOS, "Lancha": MARCAS_MOTORES_NAUTICOS}


def _texto(campo, prefijo=""):
    return request.form.get(prefijo + campo, "").strip() or None


def _entero(campo, prefijo=""):
    valor = request.form.get(prefijo + campo, "").replace(".", "").strip()
    return int(valor) if valor.isdigit() else None


def marcas_por_tipo():
    """Para cada tipo, las marcas comunes + las que ya están cargadas, para sugerir al tipear.

    En la lancha es la marca del motor: Yamaha, Mercury…
    """
    cargadas = {tipo: set() for tipo in TIPOS_VEHICULO}
    for tipo, marca in db.session.query(Vehiculo.tipo, Vehiculo.marca).distinct():
        if marca and tipo in cargadas:
            cargadas[tipo].add(marca)
    return {tipo: sorted(set(MARCAS_SUGERIDAS[tipo]) | cargadas[tipo], key=str.lower) for tipo in TIPOS_VEHICULO}


def tipo_del_formulario(prefijo=""):
    tipo = request.form.get(prefijo + "tipo")
    return tipo if tipo in TIPOS_VEHICULO else "Auto"


def _cargar_cliente(cliente):
    """Pasa el formulario al cliente. Devuelve la lista de errores."""
    for campo in CAMPOS_CLIENTE:
        setattr(cliente, campo, _texto(campo))
    cuit = _texto("cuit")
    cliente.cuit = formatear_cuit(cuit) if cuit else None
    errores = []
    if not cliente.nombre:
        errores.append("El nombre es obligatorio.")
    if cuit and not cuit_valido(cuit):
        errores.append("El CUIT no es válido (revisá los 11 números).")
    return errores


def _cargar_vehiculo(vehiculo, prefijo=""):
    """Pasa el formulario al vehículo. Devuelve la lista de errores."""
    vehiculo.tipo = tipo_del_formulario(prefijo)
    que = TIPOS_VEHICULO[vehiculo.tipo]["patente"].lower()  # patente o matrícula
    patente = normalizar_patente(_texto("patente", prefijo))
    errores = []
    if not patente:
        errores.append(f"La {que} es obligatoria.")
    elif not patente_valida(patente, vehiculo.tipo):
        errores.append(f"«{patente}» no tiene formato de {que}. Va {formatos_patente(vehiculo.tipo)}.")
    elif patente != SIN_PATENTE:  # puede haber más de uno sin chapa
        with db.session.no_autoflush:
            duplicado = Vehiculo.query.filter(Vehiculo.patente == patente, Vehiculo.id != vehiculo.id).first()
        if duplicado:
            dueno = f" a nombre de {duplicado.cliente.nombre}" if duplicado.cliente else ""
            errores.append(f"La {que} {patente} ya está cargada{dueno}.")
    vehiculo.patente = patente
    campos = CAMPOS_VEHICULO[vehiculo.tipo]
    for campo in TODOS_LOS_CAMPOS:
        setattr(vehiculo, campo, _texto(campo, prefijo) if campo in campos else None)
    vehiculo.anio = _entero("anio", prefijo)
    vehiculo.kilometraje = _entero("kilometraje", prefijo)
    vehiculo.anio_motor = _entero("anio_motor", prefijo) if vehiculo.es_lancha else None
    return errores


@bp.before_request
@login_required
def _requiere_login():
    pass


# ─────────────────────────────────── Clientes ───────────────────────────────


# Cuántas OT tiene cada uno, para poder ordenar por esa columna
_OT_DEL_CLIENTE = (db.select(func.count(OrdenTrabajo.id))
                   .where(OrdenTrabajo.cliente_id == Cliente.id).scalar_subquery())
_OT_DEL_VEHICULO = (db.select(func.count(OrdenTrabajo.id))
                    .where(OrdenTrabajo.vehiculo_id == Vehiculo.id).scalar_subquery())

# Columnas por las que se puede ordenar cada listado (clave del encabezado → qué mirar)
ORDENES_CLIENTE = {
    "id": Cliente.id, "cliente": func.lower(Cliente.nombre), "telefono": Cliente.telefono,
    "notas": func.lower(Cliente.notas), "ot": _OT_DEL_CLIENTE,
}
ORDENES_VEHICULO = {
    "id": Vehiculo.id, "patente": Vehiculo.patente,
    "vehiculo": func.lower(Vehiculo.marca + " " + Vehiculo.modelo), "dueno": func.lower(Cliente.nombre),
    "anio": Vehiculo.anio, "km": Vehiculo.kilometraje, "ot": _OT_DEL_VEHICULO,
}


def _ordenar(consulta, ordenes, orden, direccion, desempate):
    """Ordena por la columna elegida; los vacíos al final y, si empatan, el más nuevo primero."""
    columna = ordenes.get(orden)
    if columna is None:
        return consulta.order_by(desempate)
    if direccion == "desc":
        return consulta.order_by(columna.is_(None), columna.desc(), desempate)
    return consulta.order_by(columna.is_(None), columna, desempate)


def _como(columna, like):
    """Compara ignorando acentos: 'martin' encuentra 'Martín'."""
    return db.func.sin_acentos(columna).ilike(like)


@bp.route("/")
def lista():
    q = request.args.get("q", "").strip()
    consulta = Cliente.query
    if q:
        consulta = consulta.outerjoin(Vehiculo)
        for palabra in q.split():
            like = f"%{sin_acentos(palabra)}%"
            # Se busca en todo lo que se carga del cliente: si un dato está en la
            # ficha y el buscador no lo mira, parece que el cliente no existe
            consulta = consulta.filter(or_(
                _como(Cliente.nombre, like), _como(Cliente.telefono, like), _como(Vehiculo.patente, like),
                _como(Cliente.cuit, like), _como(Cliente.notas, like), _como(Cliente.direccion, like),
                _como(Cliente.email, like), _como(Vehiculo.marca, like), _como(Vehiculo.modelo, like)))
        consulta = consulta.distinct()
    # Sin elegir nada: el último cliente que se cargó, arriba de todo
    orden = request.args.get("orden", "") or "id"
    direccion = "asc" if request.args.get("dir") == "asc" else "desc"
    clientes = _ordenar(consulta, ORDENES_CLIENTE, orden, direccion, Cliente.id.desc()).all()
    plantilla = "clientes/_tabla.html" if request.headers.get("HX-Request") else "clientes/lista.html"
    return render_template(plantilla, clientes=clientes, q=q, total=Cliente.query.count(),
                           orden=orden if orden in ORDENES_CLIENTE else "", direccion=direccion)


@bp.route("/nuevo", methods=["GET", "POST"])
@bp.route("/<int:id>/editar", methods=["GET", "POST"])
def form(id=None):
    cliente = db.get_or_404(Cliente, id) if id else Cliente()
    if request.method == "POST":
        errores = _cargar_cliente(cliente)
        if errores:
            for e in errores:
                flash(e, "error")
        else:
            db.session.add(cliente)
            db.session.commit()
            flash("Cliente guardado.", "ok")
            return redirect(url_for(".detalle", id=cliente.id))
    return render_template("clientes/form.html", cliente=cliente, condiciones=CONDICIONES_IVA)


@bp.route("/<int:id>")
def detalle(id):
    cliente = db.get_or_404(Cliente, id)
    return render_template("clientes/detalle.html", cliente=cliente, bloqueos=_bloqueos_borrado(cliente))


def _bloqueos_borrado(cliente):
    """Motivos por los que no se puede borrar el cliente (vacío = se puede)."""
    motivos = []
    if cliente.ordenes:
        motivos.append(f"{len(cliente.ordenes)} órdenes de trabajo")
    n = Presupuesto.query.filter_by(cliente_id=cliente.id).count()
    if n:
        motivos.append(f"{n} presupuestos")
    n = Venta.query.filter_by(cliente_id=cliente.id).count()
    if n:
        motivos.append(f"{n} ventas")
    return motivos


@bp.route("/<int:id>/eliminar", methods=["POST"])
def eliminar(id):
    cliente = db.get_or_404(Cliente, id)
    bloqueos = _bloqueos_borrado(cliente)
    if bloqueos:
        flash("No se puede eliminar: tiene " + ", ".join(bloqueos) + ".", "error")
        return redirect(url_for(".detalle", id=id))
    Turno.query.filter_by(cliente_id=id).update({"cliente_id": None, "contacto": cliente.nombre})
    for v in list(cliente.vehiculos):
        v.cliente = None  # el auto sigue existiendo, sin dueño asignado
    db.session.delete(cliente)
    db.session.commit()
    flash(f"Cliente {cliente.nombre} eliminado.", "ok")
    return redirect(url_for(".lista"))


# ─────────────────────────────────── Vehículos ──────────────────────────────


@bp.route("/vehiculos")
def vehiculos():
    q = request.args.get("q", "").strip()
    tipo = request.args.get("tipo", "")
    consulta = Vehiculo.query.outerjoin(Cliente)
    if tipo in TIPOS_VEHICULO:
        consulta = consulta.filter(Vehiculo.tipo == tipo)
    else:
        tipo = ""
    for palabra in q.split():
        like = f"%{sin_acentos(palabra)}%"
        consulta = consulta.filter(or_(
            _como(Vehiculo.patente, like), _como(Vehiculo.marca, like),
            _como(Vehiculo.modelo, like), _como(Vehiculo.color, like),
            _como(Vehiculo.motor, like), _como(Vehiculo.nombre, like),
            _como(Vehiculo.casco, like), _como(Cliente.nombre, like)))
    # Sin elegir nada: el último vehículo que se cargó, arriba de todo
    orden = request.args.get("orden", "") or "id"
    direccion = "asc" if request.args.get("dir") == "asc" else "desc"
    vehiculos = _ordenar(consulta, ORDENES_VEHICULO, orden, direccion, Vehiculo.id.desc()).all()
    plantilla = "clientes/_tabla_vehiculos.html" if request.headers.get("HX-Request") else "clientes/vehiculos.html"
    cuantos = dict(db.session.query(Vehiculo.tipo, func.count(Vehiculo.id)).group_by(Vehiculo.tipo).all())
    return render_template(plantilla, vehiculos=vehiculos, q=q, total=Vehiculo.query.count(), tipo=tipo,
                           cuantos=cuantos, orden=orden if orden in ORDENES_VEHICULO else "", direccion=direccion)


@bp.route("/vehiculos/<int:id>")
def vehiculo_detalle(id):
    vehiculo = db.get_or_404(Vehiculo, id)
    # Evolución de km: lo registrado en cada OT (de la más vieja a la más nueva)
    lecturas = [(ot.fecha_ingreso, ot.km_entrada, ot.id) for ot in reversed(vehiculo.ordenes) if ot.km_entrada]
    return render_template("clientes/vehiculo_detalle.html", vehiculo=vehiculo, lecturas=lecturas)


@bp.route("/vehiculos/nuevo", methods=["GET", "POST"])
@bp.route("/<int:cliente_id>/vehiculos/nuevo", methods=["GET", "POST"])
@bp.route("/vehiculos/<int:id>/editar", methods=["GET", "POST"])
def vehiculo_form(cliente_id=None, id=None):
    if id:
        vehiculo = db.get_or_404(Vehiculo, id)
    else:
        vehiculo = Vehiculo(cliente_id=cliente_id, tipo=request.args.get("tipo") if request.args.get("tipo") in TIPOS_VEHICULO else "Auto")
    if request.method == "POST":
        errores = _cargar_vehiculo(vehiculo)
        nuevo_dueno = request.form.get("cliente_id", type=int)
        if nuevo_dueno != vehiculo.cliente_id:
            if nuevo_dueno and db.session.get(Cliente, nuevo_dueno) is None:
                errores.append("El cliente elegido no existe.")
            elif vehiculo.id and vehiculo.cliente_id and vehiculo.ordenes:
                flash("Cambio de dueño registrado. Las OT anteriores quedan con el dueño que tenían.", "info")
            vehiculo.cliente_id = nuevo_dueno
        if errores:
            for e in errores:
                flash(e, "error")
        else:
            db.session.add(vehiculo)
            db.session.commit()
            flash(f"{vehiculo.tipo} {vehiculo.patente} guardada." if vehiculo.tipo != "Auto"
                  else f"Vehículo {vehiculo.patente} guardado.", "ok")
            return redirect(url_for(".vehiculo_detalle", id=vehiculo.id))
    clientes = Cliente.query.order_by(func.lower(Cliente.nombre)).all()
    return render_template("clientes/vehiculo_form.html", vehiculo=vehiculo, clientes=clientes,
                           marcas=marcas_por_tipo(), tipos=TIPOS_VEHICULO,
                           dueno=db.session.get(Cliente, vehiculo.cliente_id) if vehiculo.cliente_id else None)


@bp.route("/vehiculos/<int:id>/eliminar", methods=["POST"])
def vehiculo_eliminar(id):
    vehiculo = db.get_or_404(Vehiculo, id)
    cliente_id = vehiculo.cliente_id
    if vehiculo.ordenes:
        flash("El vehículo tiene órdenes de trabajo; no se puede eliminar.", "error")
        return redirect(url_for(".vehiculo_detalle", id=id))
    Turno.query.filter_by(vehiculo_id=id).update({"vehiculo_id": None})
    db.session.delete(vehiculo)
    db.session.commit()
    flash(f"Vehículo {vehiculo.patente} eliminado.", "ok")
    return redirect(url_for(".detalle", id=cliente_id) if cliente_id else url_for(".vehiculos"))


# ──────────────────────────── Fotos de las ECU ──────────────────────────────


def _volver_al_vehiculo(vehiculo_id):
    """Valentino vuelve a su pantalla del vehículo; Iván y Lucio, a la completa."""
    destino = "mecanico.vehiculo" if current_user.es_mec else ".vehiculo_detalle"
    return redirect(url_for(destino, id=vehiculo_id) + "#fotos-ecu")


@bp.route("/vehiculos/<int:id>/fotos/<ecu>", methods=["POST"])
def vehiculo_foto_subir(id, ecu):
    """Recibe una foto ya achicada en el navegador (JPEG) de la ECU del motor o del GNC y la guarda en Drive."""
    from ..services import drive

    vehiculo = db.get_or_404(Vehiculo, id)
    if ecu not in ECUS_VEHICULO:
        return jsonify(ok=False, error="¿De qué ECU es la foto?"), 400
    archivo = request.files.get("imagen")
    datos = archivo.read() if archivo else b""
    if not datos.startswith(b"\xff\xd8"):
        return jsonify(ok=False, error="La imagen no llegó bien. Probá de nuevo."), 400
    nombre = f"VEH{vehiculo.id}_ECU-{ecu.upper()}_{datetime.now():%Y%m%d_%H%M%S}_{secrets.token_hex(3)}.jpg"
    try:
        guardada = drive.llamar("foto", nombre=nombre, contenido=base64.b64encode(datos).decode(), subcarpeta="Vehiculos")
    except drive.ErrorDrive as e:
        return jsonify(ok=False, error=str(e)), 502
    foto = FotoVehiculo(vehiculo=vehiculo, ecu=ecu, archivo=guardada.get("nombre", nombre), drive_id=guardada["id"],
                        descripcion=request.form.get("descripcion", "").strip()[:200] or None)
    db.session.add(foto)
    db.session.commit()
    return jsonify(ok=True, id=foto.id, miniatura=foto.miniatura)


@bp.route("/vehiculos/fotos/<int:fid>/editar", methods=["POST"])
def vehiculo_foto_editar(fid):
    foto = db.get_or_404(FotoVehiculo, fid)
    foto.descripcion = request.form.get("descripcion", "").strip()[:200] or None
    db.session.commit()
    return _volver_al_vehiculo(foto.vehiculo_id)


@bp.route("/vehiculos/fotos/<int:fid>/eliminar", methods=["POST"])
def vehiculo_foto_eliminar(fid):
    from ..services import drive

    foto = db.get_or_404(FotoVehiculo, fid)
    vehiculo_id = foto.vehiculo_id
    if foto.drive_id:
        try:
            drive.llamar("borrar_foto", id=foto.drive_id)
        except drive.ErrorDrive as e:
            flash(f"No pude borrar la foto en Drive: {e}", "error")
            return _volver_al_vehiculo(vehiculo_id)
    db.session.delete(foto)
    db.session.commit()
    flash("Foto eliminada.", "ok")
    return _volver_al_vehiculo(vehiculo_id)
