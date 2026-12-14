import base64
import secrets
from datetime import date, datetime, timedelta

from flask import Blueprint, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import or_

from ..extensions import db, sin_acentos
from ..clientes import marcas_por_tipo
from ..models import (
    AREAS_LANCHA,
    CHECKLIST_CAMPOS,
    CLASIFICACIONES_CIERRE,
    TIPOS_VEHICULO,
    MOTIVOS_SIN_CARGO,
    ESTADOS_OT,
    ESTADOS_OT_ABIERTA,
    CondicionPago,
    Cliente,
    ConfigTaller,
    ConsumoOT,
    FotoOT,
    OrdenTrabajo,
    RegistroHoras,
    Repuesto,
    TareaOT,
    Turno,
    Usuario,
    Vehiculo,
    Venta,
    VentaItem,
)
from ..filters import dia
from ..services import cobros, contable, drive, reporte
from ..services.stock import (
    buscar_repuesto, consumir_en_ot, modificar_consumo, para_elegir, repuesto_varios, revertir_consumo,
)
from ..validaciones import SIN_PATENTE, formatos_patente, normalizar_patente, numero_ar, patente_valida

bp = Blueprint("ot", __name__)

TOPE_LISTA = 60  # cuántas OT se dibujan sin pedir "ver todas"

# El checklist de service depende del tipo: ver Vehiculo.checklist


@bp.before_request
@login_required
def _requiere_login():
    pass


def _ot_editable(id):
    """Devuelve la OT si está abierta; si está cerrada, None (y avisa)."""
    ot = db.get_or_404(OrdenTrabajo, id)
    if not ot.abierta:
        flash("La OT está cerrada. Reabrila para modificarla.", "error")
        return None
    return ot


def _en_proceso(ot):
    """Cargar repuestos o mano de obra pone la OT en proceso."""
    if ot.estado == "Pendiente":
        ot.estado = "En proceso"


def _volver(ot_o_id, seccion=None):
    ot_id = ot_o_id if isinstance(ot_o_id, int) else ot_o_id.id
    if current_user.es_mec:  # tiene su propia ficha, sin plata
        destino = "mecanico.ot"
    else:
        destino = "movil.ot" if request.values.get("volver") == "movil" else ".detalle"
    return redirect(url_for(destino, id=ot_id) + (f"#{seccion}" if seccion else ""))


def _fecha(campo, defecto=None):
    try:
        return datetime.strptime(request.form.get(campo, ""), "%Y-%m-%d").date()
    except ValueError:
        return defecto


def _mecanicos():
    """Iván primero, que es el que viene elegido al cargar horas."""
    usados = {m for (m,) in db.session.query(RegistroHoras.mecanico).distinct() if m}
    usados |= {u.firma for u in Usuario.query.filter_by(rol="MEC", activo=True)}
    return ["Iván", "Lucio"] + sorted(usados - {"Iván", "Lucio"})


# ─────────────────────────────── Listado y alta ─────────────────────────────


# Dónde busca el buscador del listado: casi todo lo que cuelga de la OT
CAMPOS_BUSQUEDA_OT = [
    Vehiculo.patente, Vehiculo.marca, Vehiculo.modelo, Vehiculo.motor, Vehiculo.color, Vehiculo.vin,
    Vehiculo.nombre, Vehiculo.casco,
    Cliente.nombre, Cliente.telefono,
    OrdenTrabajo.detalle, OrdenTrabajo.otros, OrdenTrabajo.motivo_sin_cargo, OrdenTrabajo.estado,
    OrdenTrabajo.clasificacion_cierre, OrdenTrabajo.aceite_motor_detalle, OrdenTrabajo.aceite_caja_detalle,
    OrdenTrabajo.aceite_diferencial_detalle,
]


def _como(columna, like):
    """Compara ignorando acentos: 'distribucion' encuentra 'Distribución'."""
    return db.func.sin_acentos(columna).ilike(like)


def _coincide_ot(palabra, campos=CAMPOS_BUSQUEDA_OT):
    """La palabra aparece en la OT, en su vehículo, en su cliente, o en lo que se
    le hizo: las tareas, los repuestos que se usaron o el mecánico que la tocó."""
    like = f"%{sin_acentos(palabra)}%"
    condiciones = [_como(c, like) for c in campos]
    condiciones.append(OrdenTrabajo.tareas.any(_como(TareaOT.descripcion, like)))
    condiciones.append(OrdenTrabajo.consumos.any(_como(ConsumoOT.descripcion, like)))
    condiciones.append(OrdenTrabajo.horas.any(_como(RegistroHoras.mecanico, like)))
    if palabra.isdigit():
        condiciones.append(OrdenTrabajo.id == int(palabra))
        if len(palabra) == 4:
            condiciones.append(Vehiculo.anio == int(palabra))
    return or_(*condiciones)


@bp.route("/")
def lista():
    estado = request.args.get("estado")
    q = request.args.get("q", "").strip()
    consulta = OrdenTrabajo.query.join(Vehiculo).outerjoin(Cliente, OrdenTrabajo.cliente_id == Cliente.id)
    if estado == "por_cobrar":
        consulta = consulta.filter(OrdenTrabajo.filtro_por_cobrar())
    elif estado:
        consulta = consulta.filter(OrdenTrabajo.estado == estado)
    for palabra in q.split():  # todas las palabras tienen que aparecer en algún lado
        consulta = consulta.filter(_coincide_ot(palabra))
    todas = consulta.order_by(OrdenTrabajo.id.desc()).all()
    # Las últimas alcanzan para trabajar; para una vieja está el buscador
    ordenes = todas if request.args.get("todos") else todas[:TOPE_LISTA]
    plantilla = "ot/_tabla.html" if request.headers.get("HX-Request") else "ot/lista.html"
    return render_template(plantilla, ordenes=ordenes, cuantas=len(todas), estados=ESTADOS_OT, estado=estado, q=q,
                           valor_hora=ConfigTaller.get().valor_hora or 0)


def _buscar_cliente(texto):
    """Resuelve lo escrito en el campo Cliente: 'Nombre · CLI-003', o un nombre exacto."""
    texto = (texto or "").strip()
    if "CLI-" in texto:
        codigo = texto.rsplit("CLI-", 1)[1].strip()
        if codigo.isdigit():
            return db.session.get(Cliente, int(codigo))
    coincidencias = Cliente.query.filter(db.func.lower(Cliente.nombre) == texto.lower()).all()
    return coincidencias[0] if len(coincidencias) == 1 else None


@bp.route("/vehiculo")
def vehiculo_info():
    """Datos de una patente para el formulario de nueva OT (lo pide el navegador al tipear)."""
    patente = normalizar_patente(request.args.get("patente"))
    v = Vehiculo.query.filter_by(patente=patente).first() if patente else None
    if v is None:
        tipo = request.args.get("tipo") if request.args.get("tipo") in TIPOS_VEHICULO else "Auto"
        return jsonify(existe=False, patente=patente, valida=patente_valida(patente, tipo))
    turno = _turno_pendiente(v)
    return jsonify(
        existe=True, patente=v.patente, descripcion=v.descripcion, km=v.kilometraje,
        tipo=v.tipo, unidad=v.unidad,
        cliente=v.cliente.etiqueta if v.cliente else None,
        turno=({"id": turno.id, "texto": f"{dia(turno.fecha)}"
                + (f" a las {turno.hora:%H:%M}" if turno.hora else "")
                + (f" · {turno.motivo}" if turno.motivo else "")} if turno else None),
    )


DIAS_CERCA = 7  # cuánto se busca para atrás y para adelante un turno del mismo auto


def _turno_pendiente(vehiculo, cliente=None):
    """El turno sin OT de ese auto (o de ese cliente) que está por estos días.

    Sirve para enganchar la OT con el turno aunque la OT se abra desde Taller.
    Solo devuelve algo si hay uno solo: con dos no adivinamos.
    """
    if vehiculo is None and cliente is None:
        return None
    hoy = date.today()
    consulta = Turno.query.filter(
        Turno.estado.in_(["Pendiente", "Confirmado"]),
        Turno.fecha >= hoy - timedelta(days=DIAS_CERCA),
        Turno.fecha <= hoy + timedelta(days=DIAS_CERCA),
        ~Turno.ot.has(),
    )
    if vehiculo is not None and vehiculo.id:
        candidatos = consulta.filter(Turno.vehiculo_id == vehiculo.id).all()
        if candidatos:
            return _el_unico(candidatos, hoy)
    if cliente is not None and cliente.id:
        return _el_unico(consulta.filter(Turno.cliente_id == cliente.id, Turno.vehiculo_id.is_(None)).all(), hoy)
    return None


def _el_unico(candidatos, hoy):
    """Si hay uno solo, ese. Si hay varios, el de hoy (si es uno solo). Si no, ninguno: que decida él."""
    if len(candidatos) == 1:
        return candidatos[0]
    de_hoy = [t for t in candidatos if t.fecha == hoy]
    return de_hoy[0] if len(de_hoy) == 1 else None


@bp.route("/nueva", methods=["GET", "POST"])
@bp.route("/<int:id>/editar", methods=["GET", "POST"])
def form(id=None):
    ot = db.get_or_404(OrdenTrabajo, id) if id else OrdenTrabajo(fecha_ingreso=date.today())
    if id and not ot.abierta:
        flash("La OT está cerrada. Reabrila para modificarla.", "error")
        return _volver(ot)
    vehiculo = ot.vehiculo
    if not id and request.args.get("vehiculo_id", type=int):
        vehiculo = db.session.get(Vehiculo, request.args.get("vehiculo_id", type=int))

    # Cuando el auto llega con turno, la OT arranca con lo que ya sabíamos
    turno = db.session.get(Turno, request.values.get("turno_id", type=int) or 0) if not id else None
    if turno is not None and request.method == "GET":
        vehiculo = vehiculo or turno.vehiculo
        ot.detalle = turno.motivo

    if request.method == "POST":
        errores = []
        if not id:
            vehiculo, errores = _resolver_vehiculo()
        cliente, errores_cliente = _resolver_cliente(obligatorio=False)
        errores += errores_cliente
        km = numero_ar(request.form.get("km_entrada"))
        ot.km_entrada = int(km) if km is not None else None
        ot.detalle = request.form.get("detalle", "").strip() or None
        destino = vehiculo if not id else ot.vehiculo
        if destino is not None and destino.es_lancha:
            # En la lancha se elige si el trabajo es del motor o del resto de la embarcación
            ot.area = request.form.get("area") if request.form.get("area") in AREAS_LANCHA else None
            if not ot.area:
                errores.append("Elegí si es un servicio del motor o un servicio general de la lancha.")
        else:
            ot.area = None
        ot.presupuesto_cliente = numero_ar(request.form.get("presupuesto_cliente"))
        ot.fecha_ingreso = _fecha("fecha_ingreso", ot.fecha_ingreso or date.today())
        if not ot.detalle:
            errores.append("Contá qué trae (motivo de ingreso).")
        if errores:
            db.session.rollback()
            for e in errores:
                flash(e, "error")
        else:
            if not id:
                ot.id = OrdenTrabajo.proximo_numero()
                ot.vehiculo = vehiculo
                ot.estado = "Pendiente"
                db.session.add(ot)
            _asignar_cliente(ot, cliente)
            if ot.km_entrada and ot.km_entrada > (ot.vehiculo.kilometraje or 0):
                ot.vehiculo.kilometraje = ot.km_entrada
            solo = turno is None and not id
            if solo:  # abrió la OT sin pasar por Turnos: buscamos si había turno
                turno = _turno_pendiente(ot.vehiculo, ot.cliente)
            if turno is not None and turno.ot is None:
                turno.ot = ot
                turno.estado = "Ingresado"
            db.session.commit()
            flash(f"OT #{ot.id} {'creada' if not id else 'guardada'}"
                  f"{' con el turno de ' + turno.quien if turno is not None else ''}.", "ok")
            if solo and turno is not None:
                flash(f"Tenía turno {dia(turno.fecha)}"
                      f"{' a las ' + turno.hora.strftime('%H:%M') if turno.hora else ''}: lo marqué como ingresado. "
                      "Si no era ese turno, desenganchalo desde la agenda.", "info")
            return _volver(ot)

    vehiculos = marcas = []
    if not id:
        vehiculos = Vehiculo.query.outerjoin(Cliente).order_by(Vehiculo.patente).all()
        marcas = marcas_por_tipo()
    return render_template("ot/form.html", ot=ot, vehiculo=vehiculo, vehiculos=vehiculos, clientes=_clientes(),
                           turno=turno, tipos=TIPOS_VEHICULO, areas=AREAS_LANCHA,
                           marcas=marcas, proximo=OrdenTrabajo.proximo_numero())


def _clientes():
    return Cliente.query.order_by(db.func.lower(Cliente.nombre)).all()


def _asignar_cliente(ot, cliente):
    """Pone el cliente en la OT y asocia el vehículo a ese cliente (si tenía otro dueño, lo avisa)."""
    if cliente is None:
        if not ot.cliente and ot.vehiculo.cliente:
            ot.cliente = ot.vehiculo.cliente  # sin cliente elegido: el dueño del auto
        return
    ot.cliente = cliente
    vehiculo = ot.vehiculo
    if vehiculo.cliente is not cliente:
        if vehiculo.cliente is not None:
            flash(f"{vehiculo.patente} pasó de {vehiculo.cliente.nombre} a {cliente.nombre}.", "info")
        vehiculo.cliente = cliente


def _resolver_vehiculo():
    """Del formulario de nueva OT: el vehículo buscado, o el alta del recuadro 'Vehículo nuevo'."""
    if request.form.get("v_nuevo"):
        tipo = request.form.get("v_tipo") if request.form.get("v_tipo") in TIPOS_VEHICULO else "Auto"
        que = TIPOS_VEHICULO[tipo]["patente"].lower()
        patente = normalizar_patente(request.form.get("v_patente"))
        if not patente_valida(patente, tipo):
            return None, [f"La {que} de {'la' if tipo != 'Auto' else 'el'} {tipo.lower()} nuev{'a' if tipo != 'Auto' else 'o'} "
                          f"(«{request.form.get('v_patente', '')}») tiene que ser {formatos_patente(tipo)}."]
        if patente != SIN_PATENTE and Vehiculo.query.filter_by(patente=patente).first():
            return None, [f"La {que} {patente} ya está cargada: buscala en el campo Patente."]
        anio = request.form.get("v_anio", "").strip()

        def texto(campo):
            return request.form.get("v_" + campo, "").strip() or None

        vehiculo = Vehiculo(tipo=tipo, patente=patente, marca=texto("marca"), modelo=texto("modelo"),
                            anio=int(anio) if anio.isdigit() else None)
        if tipo == "Lancha":
            vehiculo.nombre, vehiculo.casco, vehiculo.potencia = texto("nombre"), texto("casco"), texto("potencia")
        else:
            vehiculo.motor = texto("motor")
        db.session.add(vehiculo)
        return vehiculo, []

    patente = normalizar_patente(request.form.get("patente"))
    if not patente:
        return None, ["Buscá la patente o matrícula, o tocá «+ Vehículo nuevo» si no está cargado."]
    vehiculo = Vehiculo.query.filter_by(patente=patente).first()
    if vehiculo is None:
        return None, [f"No encontré la patente o matrícula {patente}. Si es nuevo, tocá «+ Vehículo nuevo»."]
    return vehiculo, []


def _resolver_cliente(obligatorio):
    """Del campo Cliente: uno existente, el alta del recuadro 'Cliente nuevo', o ninguno."""
    if request.form.get("c_nuevo"):
        nombre = request.form.get("c_nombre", "").strip()
        if not nombre:
            return None, ["Escribí nombre y apellido del cliente nuevo."]
        cliente = Cliente(nombre=nombre, telefono=request.form.get("c_telefono", "").strip() or None)
        db.session.add(cliente)
        return cliente, []

    texto = request.form.get("cliente", "").strip()
    if not texto:
        return None, (["Indicá el cliente."] if obligatorio else [])
    cliente = _buscar_cliente(texto)
    if cliente is None:
        return None, [f"No encontré el cliente «{texto}». Si es nuevo, tocá «+ Cliente nuevo»."]
    return cliente, []


@bp.route("/<int:id>")
def detalle(id):
    ot = db.get_or_404(OrdenTrabajo, id)
    repuestos = para_elegir()
    return render_template(
        "ot/detalle.html", ot=ot, estados=ESTADOS_OT_ABIERTA, mecanicos=_mecanicos(), repuestos=repuestos,
        reportes_configurados=reporte.configurado(),
        **_contexto_cierre(ot),
    )


@bp.route("/<int:id>/estado", methods=["POST"])
def cambiar_estado(id):
    ot = _ot_editable(id)
    if ot is None:
        return _volver(id)
    nuevo = request.form.get("estado")
    if nuevo in ESTADOS_OT_ABIERTA:
        ot.estado = nuevo
        db.session.commit()
    return _volver(ot)


@bp.route("/<int:id>/eliminar", methods=["POST"])
def eliminar(id):
    ot = _ot_editable(id)
    if ot is None:
        return _volver(id)
    for consumo in list(ot.consumos):
        revertir_consumo(consumo)
    db.session.flush()
    db.session.expire(ot, ["consumos"])  # ya borrados: que el cascade no los borre otra vez
    db.session.delete(ot)
    db.session.commit()
    flash(f"OT #{id} eliminada. Los repuestos volvieron al stock.", "ok")
    return redirect(url_for(".lista"))


# ─────────────────────────────── Tareas y horas ─────────────────────────────


@bp.route("/<int:id>/tareas", methods=["POST"])
def tarea_agregar(id):
    ot = _ot_editable(id)
    if ot is None:
        return _volver(id)
    texto = request.form.get("descripcion", "").strip()
    if texto:
        db.session.add(TareaOT(ot=ot, descripcion=texto))
        db.session.commit()
    return _volver(ot, "tareas")


@bp.route("/tareas/<int:tid>/eliminar", methods=["POST"])
def tarea_eliminar(tid):
    tarea = db.get_or_404(TareaOT, tid)
    ot_id = tarea.ot_id
    ot = _ot_editable(ot_id)
    if ot is not None:
        db.session.delete(tarea)
        db.session.commit()
    return _volver(ot_id, "tareas")


@bp.route("/<int:id>/horas", methods=["POST"])
def horas_agregar(id):
    ot = _ot_editable(id)
    if ot is None:
        return _volver(id)
    horas = numero_ar(request.form.get("horas"))
    # El MEC carga a su nombre, diga lo que diga el formulario
    mecanico = current_user.firma if current_user.es_mec else request.form.get("mecanico", "").strip()
    if not horas or horas <= 0 or not mecanico:
        flash("Indicá mecánico y horas.", "error")
    else:
        db.session.add(RegistroHoras(ot=ot, mecanico=mecanico, horas=horas, fecha=_fecha("fecha", date.today()),
                                     detalle=request.form.get("detalle", "").strip() or None))
        _en_proceso(ot)
        db.session.commit()
    return _volver(ot, "horas")


@bp.route("/horas/<int:hid>/eliminar", methods=["POST"])
def horas_eliminar(hid):
    registro = db.get_or_404(RegistroHoras, hid)
    ot_id = registro.ot_id
    ot = _ot_editable(ot_id)
    if ot is not None:
        db.session.delete(registro)
        db.session.commit()
    return _volver(ot_id, "horas")


# ────────────────────────────────── Repuestos ───────────────────────────────


@bp.route("/<int:id>/repuestos", methods=["POST"])
def repuesto_agregar(id):
    ot = _ot_editable(id)
    if ot is None:
        return _volver(id)
    cantidad = numero_ar(request.form.get("cantidad")) or 1
    if cantidad <= 0:
        flash("La cantidad tiene que ser mayor a cero.", "error")
        return _volver(ot, "repuestos")

    if request.form.get("tipo") == "varios":
        descripcion = request.form.get("descripcion", "").strip()
        precio = numero_ar(request.form.get("precio"))
        if not descripcion or precio is None:
            flash("Para un ítem varios poné descripción y precio.", "error")
            return _volver(ot, "repuestos")
        consumir_en_ot(ot, repuesto_varios(), cantidad, precio_unitario=precio, descripcion=descripcion,
                       precio_costo=numero_ar(request.form.get("costo")) or 0)
    else:
        texto = request.form.get("repuesto", "").strip()
        codigo = texto.split("·")[0].strip()
        repuesto = db.session.get(Repuesto, int(codigo)) if codigo.isdigit() else None
        repuesto = repuesto or buscar_repuesto(texto)
        if repuesto is None or repuesto.id == Repuesto.ID_VARIOS:
            flash(f"No encontré el repuesto «{texto}».", "error")
            return _volver(ot, "repuestos")
        if repuesto.stock_actual < cantidad:
            flash(f"Ojo: {repuesto.nombre} queda con stock negativo ({repuesto.stock_actual - cantidad:g}).", "info")
        consumir_en_ot(ot, repuesto, cantidad)
    _en_proceso(ot)
    db.session.commit()
    return _volver(ot, "repuestos")


@bp.route("/consumos/<int:cid>/eliminar", methods=["POST"])
def consumo_eliminar(cid):
    consumo = db.get_or_404(ConsumoOT, cid)
    ot_id = consumo.ot_id
    ot = _ot_editable(ot_id)
    if ot is not None:
        revertir_consumo(consumo)
        db.session.commit()
    return _volver(ot_id, "repuestos")


# ────────────────────────────────── Checklist ───────────────────────────────


# ─────────────────────────────── Edición de renglones ───────────────────────


@bp.route("/tareas/<int:tid>/editar", methods=["POST"])
def tarea_editar(tid):
    tarea = db.get_or_404(TareaOT, tid)
    if _ot_editable(tarea.ot_id) is not None:
        texto = request.form.get("descripcion", "").strip()
        if texto:
            tarea.descripcion = texto
            db.session.commit()
    return _volver(tarea.ot_id, "tareas")


@bp.route("/horas/<int:hid>/editar", methods=["POST"])
def horas_editar(hid):
    registro = db.get_or_404(RegistroHoras, hid)
    if _ot_editable(registro.ot_id) is not None:
        horas = numero_ar(request.form.get("horas"))
        mecanico = request.form.get("mecanico", "").strip()
        if not horas or horas <= 0 or not mecanico:
            flash("Indicá mecánico y horas.", "error")
        else:
            registro.mecanico = mecanico
            registro.horas = horas
            registro.fecha = _fecha("fecha", registro.fecha)
            registro.detalle = request.form.get("detalle", "").strip() or None
            db.session.commit()
    return _volver(registro.ot_id, "horas")


@bp.route("/consumos/<int:cid>/editar", methods=["POST"])
def consumo_editar(cid):
    consumo = db.get_or_404(ConsumoOT, cid)
    if _ot_editable(consumo.ot_id) is not None:
        cantidad = numero_ar(request.form.get("cantidad"))
        precio = numero_ar(request.form.get("precio"))
        if not cantidad or cantidad <= 0 or precio is None or precio < 0:
            flash("Revisá cantidad y precio.", "error")
        else:
            es_varios = consumo.repuesto_id == Repuesto.ID_VARIOS
            modificar_consumo(
                consumo, cantidad, precio,
                descripcion=request.form.get("descripcion", "").strip() if es_varios else None,
                precio_costo=(numero_ar(request.form.get("costo")) or 0) if es_varios else None,
            )
            if precio:
                consumo.falta_precio = False
            db.session.commit()
    return _volver(consumo.ot_id, "repuestos")


# ──────────────────────────────────── Fotos ─────────────────────────────────

# Una foto va a un solo lado: o al reporte que ve el cliente, o al uso interno
DESTINOS_FOTO = {"reporte": (True, False), "taller": (False, True)}


@bp.route("/<int:id>/fotos", methods=["POST"])
def foto_subir(id):
    """Recibe una foto ya achicada en el navegador (archivo JPEG) y la guarda en Drive."""
    ot = db.get_or_404(OrdenTrabajo, id)
    destino = request.form.get("destino", "reporte")
    if destino not in DESTINOS_FOTO:
        return jsonify(ok=False, error="Destino inválido."), 400
    archivo = request.files.get("imagen")
    datos = archivo.read() if archivo else b""
    if not datos.startswith(b"\xff\xd8"):
        return jsonify(ok=False, error="La imagen no llegó bien. Probá de nuevo."), 400
    contenido = base64.b64encode(datos).decode()

    nombre = f"OT{ot.id}_{datetime.now():%Y%m%d_%H%M%S}_{secrets.token_hex(3)}.jpg"
    try:
        guardada = drive.llamar("foto", nombre=nombre, contenido=contenido)
    except drive.ErrorDrive as e:
        return jsonify(ok=False, error=str(e)), 502
    en_reporte, en_taller = DESTINOS_FOTO[destino]
    foto = FotoOT(ot=ot, archivo=guardada.get("nombre", nombre), drive_id=guardada["id"], en_reporte=en_reporte,
                  en_taller=en_taller, descripcion=request.form.get("descripcion", "").strip()[:200] or None)
    db.session.add(foto)
    db.session.commit()
    return jsonify(ok=True, id=foto.id, miniatura=foto.miniatura, destino=foto.destino)


@bp.route("/fotos/<int:fid>/editar", methods=["POST"])
def foto_editar(fid):
    foto = db.get_or_404(FotoOT, fid)
    destino = request.form.get("destino")
    if destino in DESTINOS_FOTO:
        foto.en_reporte, foto.en_taller = DESTINOS_FOTO[destino]
    foto.descripcion = request.form.get("descripcion", "").strip()[:200] or None
    db.session.commit()
    return _volver(foto.ot_id, "fotos")


@bp.route("/fotos/<int:fid>/eliminar", methods=["POST"])
def foto_eliminar(fid):
    foto = db.get_or_404(FotoOT, fid)
    ot_id = foto.ot_id
    if foto.drive_id:
        try:
            drive.llamar("borrar_foto", id=foto.drive_id)
        except drive.ErrorDrive as e:
            flash(f"No pude borrar la foto en Drive: {e}", "error")
            return _volver(ot_id, "fotos")
    db.session.delete(foto)
    db.session.commit()
    flash("Foto eliminada.", "ok")
    return _volver(ot_id, "fotos")


# ──────────────────────────────── Cierre de OT ──────────────────────────────


def _contexto_cierre(ot):
    """Lo que necesita el formulario de cierre (ventana emergente en la ficha, o página si hubo errores)."""
    valor_hora = ConfigTaller.get().valor_hora or 0
    return dict(
        valor_hora=valor_hora, mano_obra=ot.horas_insumidas * valor_hora,
        total_calculado=ot.horas_insumidas * valor_hora + ot.total_repuestos,
        # Lo que se le ofrece al cobrar: lo que falta. Con un monto acordado es el
        # saldo (ya pueden haber pagado una parte); sin él, el calculado de hoy
        sugerido=ot.saldo if ot.monto_acordado else (ot.horas_insumidas * valor_hora + ot.total_repuestos),
        condiciones=CondicionPago.query.filter_by(activa=True).order_by(CondicionPago.orden).all(),
        clasificaciones=CLASIFICACIONES_CIERRE, checklist=ot.vehiculo.checklist,
        motivos_sin_cargo=MOTIVOS_SIN_CARGO,
        clientes=_clientes() if ot.cliente is None else [],
    )


def _guardar_checklist(ot, es_servicio):
    """Servicio: toma el checklist del formulario. Otro: todo en NO, sin preguntar."""
    # Lo que no corresponde al tipo (el diferencial de una moto) queda en NO
    corresponde = {campo for campo, _, _ in ot.vehiculo.checklist}
    for campo, detalle in CHECKLIST_CAMPOS:
        va = es_servicio and campo in corresponde
        setattr(ot, campo, va and bool(request.form.get(campo)))
        if detalle:
            setattr(ot, detalle, (request.form.get(detalle, "").strip() or None) if va else None)
    km = numero_ar(request.form.get("km_proximo_service")) if es_servicio else None
    ot.km_proximo_service = int(km) if km else None
    ot.otros = (request.form.get("otros", "").strip() or None) if es_servicio else None


def _costo_de_este_pago(ot, cobrado_ahora, queda_saldo):
    """Qué parte del costo de los materiales carga este pago.

    El costo es uno solo para todo el trabajo. Si se cargara entero en el
    primer pago, esa venta daría pérdida y las siguientes 100 % de ganancia.
    Se reparte a prorrata de lo que cubre cada pago, y el que salda la OT se
    lleva lo que falte, así el total siempre cierra con el costo real.
    """
    total = ot.costo_repuestos
    ya_puesto = sum((i.costo_unitario or 0) * (i.cantidad or 0) for v in ot.ventas for i in v.items)
    falta = max(total - ya_puesto, 0)
    if not queda_saldo or not ot.monto_acordado:
        return falta
    return min(round(total * cobrado_ahora / ot.monto_acordado, 2), falta)


def _registrar_venta(ot, partes, fecha):
    """Registra un cobro de la OT como su propia venta. Devuelve cuánto entró.

    Cada pago es una venta aparte, con su fecha y su forma de pago. Así la
    plata cuenta el mes en que entra y, sobre todo, un pago nuevo no le toca
    los números a una venta de un mes que ya se cerró.
    """
    cobrado = sum(b for _, b in partes)
    queda_saldo = bool(ot.monto_acordado) and (ot.monto_acordado - (ot.total_cobrado or 0) - cobrado) >= 1
    costo = _costo_de_este_pago(ot, cobrado, queda_saldo)

    venta = Venta(fecha=fecha, cliente=ot.cliente)
    cobros.anotar(venta, partes, fecha)
    numero = len(ot.ventas) + 1   # cuántos pagos hará el cliente no se sabe; este es el que es
    venta.items.append(VentaItem(
        descripcion=f"{ot.detalle or 'Trabajo'} - OT {ot.id}" + (f" ({numero}º pago)" if numero > 1 else ""),
        cantidad=1, precio_unitario=cobrado, costo_unitario=costo,
    ))
    db.session.add(venta)
    venta.ot = ot
    ot.total_cobrado = (ot.total_cobrado or 0) + cobrado
    db.session.flush()  # la venta necesita id para atarle el ingreso
    contable.registrar_venta(venta)
    return cobrado


def _datos_cobro(ot):
    """Valida cliente (obligatorio para cobrar) y las partes del cobro del formulario."""
    errores, cliente = [], None
    if ot.cliente is None:
        cliente, errores = _resolver_cliente(obligatorio=True)
    partes, fallas = cobros.leer_del_formulario(request.form)
    return cliente, partes, errores + fallas


@bp.route("/<int:id>/cerrar", methods=["GET", "POST"])
def cerrar(id):
    ot = _ot_editable(id)
    if ot is None:
        return _volver(id)
    if request.method == "GET":
        return _volver(ot, "cerrar")  # el cierre se hace desde la ventana de la ficha

    cobro = request.form.get("cobrado")
    cobra_ahora = cobro == "si"
    sin_cargo = cobro == "sin_cargo"
    clasificacion = request.form.get("clasificacion")
    errores, cliente, partes = [], None, []
    if cobro not in ("si", "no", "sin_cargo"):
        errores.append("Indicá si el trabajo se cobró.")
    elif cobra_ahora:
        cliente, partes, errores = _datos_cobro(ot)
    elif ot.cliente is None:
        cliente, errores = _resolver_cliente(obligatorio=False)
    if clasificacion not in CLASIFICACIONES_CIERRE:
        errores.append("Elegí si es Servicio u Otro.")
    if errores:
        db.session.rollback()
        for e in errores:
            flash(e, "error")
        return render_template("ot/cerrar.html", ot=ot, **_contexto_cierre(ot))

    if ot.cliente is None and cliente is not None:
        _asignar_cliente(ot, cliente)
    _guardar_checklist(ot, clasificacion == "Servicio")
    ot.fecha_fin = _fecha("fecha_fin", date.today())
    ot.clasificacion_cierre = clasificacion
    ot.estado = "Finalizada"
    ot.sin_cargo = sin_cargo
    ot.motivo_sin_cargo = (request.form.get("motivo_sin_cargo", "").strip()[:120] or None) if sin_cargo else None
    if cobra_ahora:
        cobrado = _registrar_venta(ot, partes, ot.fecha_fin)
        mensaje = f"OT #{ot.id} cerrada. Venta registrada por ${cobrado:,.0f}.".replace(",", ".")
    elif sin_cargo:
        ot.total_cobrado = 0
        mensaje = f"OT #{ot.id} cerrada sin cargo{' (' + ot.motivo_sin_cargo + ')' if ot.motivo_sin_cargo else ''}."
    else:
        ot.monto_acordado = numero_ar(request.form.get("monto_acordado"))
        mensaje = f"OT #{ot.id} cerrada. Queda por cobrar"
        mensaje += f": ${ot.monto_acordado:,.0f}.".replace(",", ".") if ot.monto_acordado else "."
    db.session.commit()
    flash(mensaje, "ok")
    # El reporte sale siempre: en las que no son service, el checklist va todo en NO
    if reporte.configurado():
        _generar_reporte(ot)
    return _volver(ot)


def _generar_reporte(ot):
    try:
        reporte.generar_pdf(ot)
        db.session.commit()
        flash("Reporte de mantenimiento generado en Drive.", "ok")
    except reporte.ErrorReporte as e:
        db.session.rollback()
        flash(str(e), "error")


@bp.route("/<int:id>/reporte", methods=["POST"])
def reporte_generar(id):
    ot = db.get_or_404(OrdenTrabajo, id)
    if ot.abierta:
        flash("El reporte se genera con la OT cerrada.", "error")
    else:
        _generar_reporte(ot)
    return _volver(ot)



@bp.route("/<int:id>/cobrar", methods=["GET", "POST"])
def cobrar(id):
    ot = db.get_or_404(OrdenTrabajo, id)
    if not ot.por_cobrar:
        flash("Esta OT no tiene un cobro pendiente.", "error")
        return _volver(ot)
    if request.method == "GET":
        return _volver(ot, "cobrar")

    cliente, partes, errores = _datos_cobro(ot)
    if errores:
        db.session.rollback()
        for e in errores:
            flash(e, "error")
        return render_template("ot/cobrar.html", ot=ot, **_contexto_cierre(ot))
    if ot.cliente is None:
        _asignar_cliente(ot, cliente)
    # Si la OT se cerró sin anotar cuánto era, se puede decir acá: sin ese dato
    # no hay con qué comparar y cualquier cobro la daría por saldada
    if not ot.monto_acordado:
        ot.monto_acordado = numero_ar(request.form.get("monto_acordado"))
    cobrado = _registrar_venta(ot, partes, _fecha("fecha_cobro", date.today()))
    db.session.commit()
    aviso = f"Cobro registrado: ${cobrado:,.0f}.".replace(",", ".")
    if ot.por_cobrar:
        aviso += f" Quedan ${ot.saldo:,.0f} por cobrar.".replace(",", ".")
    flash(aviso, "ok")
    return _volver(ot)


@bp.route("/<int:id>/reabrir", methods=["POST"])
def reabrir(id):
    ot = db.get_or_404(OrdenTrabajo, id)
    if not ot.abierta:
        for venta in list(ot.ventas):
            contable.borrar_venta(venta)
            db.session.delete(venta)
        ot.estado = "En proceso"
        ot.fecha_fin = None
        ot.total_cobrado = None
        ot.monto_acordado = None
        ot.sin_cargo, ot.motivo_sin_cargo = False, None
        db.session.commit()
        flash(f"OT #{ot.id} reabierta. Se anuló la venta asociada.", "info")
    return _volver(ot)
