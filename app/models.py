"""Modelo de datos de Ferro.

Refleja las hojas del sistema AppSheet (Taller_Mec). Los totales que en
Sheets eran columnas calculadas (subtotales, horas insumidas, costo de mano
de obra) acá son propiedades, así nunca quedan desactualizados.

Los IDs de OT (10000…), presupuestos (40000…) y repuestos se conservan
como PK numérica para que la migración mantenga los números que ya conocen.
"""
from datetime import date, datetime, timedelta

from flask_login import UserMixin
from werkzeug.security import check_password_hash, generate_password_hash

from .extensions import db, login_manager


class TimestampMixin:
    # Hora argentina, como todo el resto (la zona se fija en config.py)
    creado = db.Column(db.DateTime, default=datetime.now, nullable=False)
    actualizado = db.Column(db.DateTime, default=datetime.now, onupdate=datetime.now)


# ───────────────────────── Usuarios y configuración ─────────────────────────


class Usuario(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    email = db.Column(db.String(120), unique=True, nullable=False)  # con qué ingresa: un email o un usuario corto
    nombre = db.Column(db.String(120), nullable=False)
    rol = db.Column(db.String(20), default="Mecanico", nullable=False)  # Admin | Mecanico | MEC
    telefono = db.Column(db.String(30))
    password_hash = db.Column(db.String(256), nullable=False)
    activo = db.Column(db.Boolean, default=True, nullable=False)

    def set_password(self, password):
        # pbkdf2 funciona en cualquier build de Python (scrypt no siempre está disponible)
        self.password_hash = generate_password_hash(password, method="pbkdf2:sha256")

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)

    @property
    def es_admin(self):
        return self.rol == "Admin"

    @property
    def es_mec(self):
        """El mecánico del taller: solo lo habilitado en permisos.py, y nada de plata.

        "Mecanico" es otra cosa: es el rol de Iván, que ve todo.
        """
        return self.rol == "MEC"

    @property
    def firma(self):
        """Con qué nombre quedan sus horas: el de pila, como Iván y Lucio."""
        return (self.nombre.split() or ["?"])[0][:60]


@login_manager.user_loader
def load_user(user_id):
    """Un usuario desactivado queda afuera en el momento, aunque tenga la sesión abierta."""
    usuario = db.session.get(Usuario, int(user_id))
    return usuario if usuario is not None and usuario.activo else None


class ConfigTaller(db.Model):
    """Una sola fila con los parámetros del taller (ex Datos_Taller)."""

    id = db.Column(db.Integer, primary_key=True)
    valor_hora = db.Column(db.Float, default=0, nullable=False)
    razon_social = db.Column(db.String(120))
    cuit = db.Column(db.String(20))
    direccion = db.Column(db.String(200))
    telefono = db.Column(db.String(30))
    carpeta_circulares = db.Column(db.String(60))  # id de la carpeta de Drive donde van las circulares

    @classmethod
    def get(cls):
        cfg = db.session.get(cls, 1)
        if cfg is None:
            cfg = cls(id=1, valor_hora=0)
            db.session.add(cfg)
            db.session.commit()
        return cfg


# ───────────────────────────── Clientes y vehículos ─────────────────────────


class Cliente(TimestampMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    nombre = db.Column(db.String(120), nullable=False, index=True)
    telefono = db.Column(db.String(30))
    email = db.Column(db.String(120))
    direccion = db.Column(db.String(200))
    cuit = db.Column(db.String(20))
    condicion_iva = db.Column(db.String(40), default="Consumidor Final")
    notas = db.Column(db.Text)

    vehiculos = db.relationship("Vehiculo", back_populates="cliente", order_by="Vehiculo.patente")
    ordenes = db.relationship("OrdenTrabajo", back_populates="cliente", order_by="OrdenTrabajo.id.desc()")

    @property
    def codigo(self):
        return f"CLI-{self.id:03d}"

    @property
    def etiqueta(self):
        """Texto para elegirlo en un buscador: 'Nombre · CLI-003'."""
        return f"{self.nombre} · {self.codigo}"


# El checklist de service: (columna, columna del detalle)
CHECKLIST_CAMPOS = [
    ("aceite_motor", "aceite_motor_detalle"),
    ("aceite_caja", "aceite_caja_detalle"),
    ("aceite_diferencial", "aceite_diferencial_detalle"),
    ("filtro_aceite", None),
    ("filtro_aire", None),
    ("filtro_habitaculo", None),
    ("filtro_combustible", None),
    ("scaneo", None),
]

# Qué cambia según lo que entra al taller. En el checklist, lo que no figura no
# corresponde a ese tipo (la moto no tiene diferencial; la lancha, ni habitáculo
# ni escaneo por ahora) y la misma columna puede tener otro nombre: en la lancha
# el aceite de caja es el de la pata.
TIPOS_VEHICULO = {
    "Auto": {
        "icono": "fa-car-side", "patente": "Patente", "unidad": "km", "uso": "Kilometraje",
        "checklist": {
            "aceite_motor": "Aceite de motor", "aceite_caja": "Aceite de caja",
            "aceite_diferencial": "Aceite de diferencial", "filtro_aceite": "Filtro de aceite",
            "filtro_aire": "Filtro de aire", "filtro_habitaculo": "Filtro de habitáculo",
            "filtro_combustible": "Filtro de combustible", "scaneo": "Escaneo",
        },
    },
    "Moto": {
        "icono": "fa-motorcycle", "patente": "Patente", "unidad": "km", "uso": "Kilometraje",
        "checklist": {
            "aceite_motor": "Aceite de motor", "aceite_caja": "Aceite de transmisión",
            "filtro_aceite": "Filtro de aceite", "filtro_aire": "Filtro de aire",
            "filtro_combustible": "Filtro de combustible", "scaneo": "Escaneo",
        },
    },
    "Lancha": {
        "icono": "fa-ship", "patente": "Matrícula", "unidad": "hs", "uso": "Horas de marcha",
        "checklist": {
            "aceite_motor": "Aceite de motor", "aceite_caja": "Aceite de pata",
            "filtro_aceite": "Filtro de aceite", "filtro_combustible": "Filtro de combustible / separador",
        },
    },
}

# En la lancha la OT es del motor (service, con horas de marcha) o del resto de
# la embarcación (instrumental, comandos, fibra, herrajes)
AREAS_LANCHA = ["Motor", "General"]


class Vehiculo(TimestampMixin, db.Model):
    # La patente es única, salvo SIN PATENTE: de esos puede haber varios (0 km,
    # chapa perdida, sin papeles), así que el índice los deja afuera
    __table_args__ = (
        db.Index("ix_vehiculo_patente", "patente", unique=True,
                 sqlite_where=db.text("patente <> 'SINPATENTE'")),
    )

    id = db.Column(db.Integer, primary_key=True)
    # Auto, Moto o Lancha. Las tres usan las mismas columnas con otro nombre:
    # en la lancha la patente es la matrícula, el kilometraje son las horas de
    # marcha, marca y modelo son los del motor, y el año es el del casco.
    tipo = db.Column(db.String(10), nullable=False, default="Auto", server_default="Auto")
    patente = db.Column(db.String(12), nullable=False)
    cliente_id = db.Column(db.Integer, db.ForeignKey("cliente.id"))  # puede no tener dueño asignado todavía
    marca = db.Column(db.String(40))
    modelo = db.Column(db.String(60))
    motor = db.Column(db.String(40))  # en la moto, la cilindrada
    traccion = db.Column(db.String(20))
    color = db.Column(db.String(30))
    anio = db.Column(db.Integer)
    kilometraje = db.Column(db.Integer)
    vin = db.Column(db.String(30))
    # La ECU del motor y, en los autos a gas, la del equipo de GNC (cada una con sus fotos)
    ecu_marca = db.Column(db.String(40))
    ecu_modelo = db.Column(db.String(60))
    ecu_gnc_marca = db.Column(db.String(40))
    ecu_gnc_modelo = db.Column(db.String(60))
    # Solo lanchas
    nombre = db.Column(db.String(60))      # nombre de la embarcación
    casco = db.Column(db.String(80))       # astillero y modelo: Campanili 590
    potencia = db.Column(db.String(20))    # del motor: 90 HP
    anio_motor = db.Column(db.Integer)

    cliente = db.relationship("Cliente", back_populates="vehiculos")
    ordenes = db.relationship("OrdenTrabajo", back_populates="vehiculo", order_by="OrdenTrabajo.id.desc()")
    fotos = db.relationship("FotoVehiculo", back_populates="vehiculo", order_by="FotoVehiculo.id",
                            cascade="all, delete-orphan")

    @property
    def codigo(self):
        return f"VEH-{self.id:03d}"

    @property
    def ecu_motor(self):
        return " ".join(x for x in (self.ecu_marca, self.ecu_modelo) if x)

    @property
    def ecu_gnc(self):
        return " ".join(x for x in (self.ecu_gnc_marca, self.ecu_gnc_modelo) if x)

    def fotos_de(self, ecu):
        """Las fotos de la ECU del motor ("motor") o de la del GNC ("gnc")."""
        return [f for f in self.fotos if f.ecu == ecu]

    @property
    def es_lancha(self):
        return self.tipo == "Lancha"

    @property
    def es_moto(self):
        return self.tipo == "Moto"

    @property
    def datos_tipo(self):
        return TIPOS_VEHICULO.get(self.tipo) or TIPOS_VEHICULO["Auto"]

    @property
    def icono(self):
        return self.datos_tipo["icono"]

    @property
    def unidad(self):
        """Cómo se mide el uso: km, o horas de marcha en la lancha."""
        return self.datos_tipo["unidad"]

    @property
    def motor_lancha(self):
        """Yamaha F90 90 HP."""
        return " ".join(p for p in [self.marca, self.modelo, self.potencia] if p)

    @property
    def descripcion(self):
        if self.es_lancha:
            return " · ".join(p for p in [self.nombre, self.casco, self.motor_lancha] if p)
        return " ".join(p for p in [self.marca, self.modelo, self.motor] if p)

    @property
    def corto(self):
        """Lo que entra debajo de la chapa en un listado."""
        if self.es_lancha:
            return self.nombre or self.casco or self.motor_lancha
        return " ".join(p for p in [self.marca, self.modelo] if p)

    @property
    def checklist(self):
        """Los ítems del service que corresponden a este tipo, con su nombre."""
        return [(campo, nombre, detalle) for campo, detalle in CHECKLIST_CAMPOS
                if (nombre := self.datos_tipo["checklist"].get(campo))]


# ─────────────────────────────────── Turnos ─────────────────────────────────


ESTADOS_TURNO = ["Pendiente", "Confirmado", "Ingresado", "Cancelado"]


class Turno(TimestampMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    fecha = db.Column(db.Date, nullable=False, index=True)
    hora = db.Column(db.Time)
    cliente_id = db.Column(db.Integer, db.ForeignKey("cliente.id"))
    vehiculo_id = db.Column(db.Integer, db.ForeignKey("vehiculo.id"))
    contacto = db.Column(db.String(120))  # para turnos de gente que todavía no es cliente
    telefono = db.Column(db.String(30))
    motivo = db.Column(db.String(200))
    estado = db.Column(db.String(20), default="Pendiente")  # Pendiente | Confirmado | Cancelado | Ingresado
    observaciones = db.Column(db.Text)
    duracion_valor = db.Column(db.Float)
    duracion_unidad = db.Column(db.String(10))  # Horas | Días

    cliente = db.relationship("Cliente")
    vehiculo = db.relationship("Vehiculo")
    ot = db.relationship("OrdenTrabajo", back_populates="turno", uselist=False)  # la OT que salió del turno

    @property
    def quien(self):
        """Nombre a mostrar: el cliente si está cargado, si no el contacto suelto."""
        return self.cliente.nombre if self.cliente else (self.contacto or "Sin nombre")

    @property
    def telefono_util(self):
        return self.telefono or (self.cliente.telefono if self.cliente else None)

    @property
    def duracion(self):
        if not self.duracion_valor:
            return None
        valor = int(self.duracion_valor) if self.duracion_valor == int(self.duracion_valor) else self.duracion_valor
        unidad = (self.duracion_unidad or "Horas").lower()
        return f"{valor} {unidad[:-1] if valor == 1 else unidad}"


# ───────────────────────────── Órdenes de trabajo ───────────────────────────

ESTADOS_OT = ["Pendiente", "En proceso", "Finalizada"]
ESTADOS_OT_ABIERTA = ESTADOS_OT[:2]
CLASIFICACIONES_CIERRE = ["Servicio", "Otro"]  # "Servicio" = mantenimiento con reporte
MOTIVOS_SIN_CARGO = ["Auto propio", "Cortesía", "Garantía", "Otro"]


class OrdenTrabajo(TimestampMixin, db.Model):
    __tablename__ = "orden_trabajo"

    id = db.Column(db.Integer, primary_key=True)  # número de OT (10000…)
    cliente_id = db.Column(db.Integer, db.ForeignKey("cliente.id"))  # se puede completar al cerrar
    vehiculo_id = db.Column(db.Integer, db.ForeignKey("vehiculo.id"), nullable=False)
    turno_id = db.Column(db.Integer, db.ForeignKey("turno.id"))
    fecha_ingreso = db.Column(db.Date, default=date.today, nullable=False)
    km_entrada = db.Column(db.Integer)  # en la lancha, horas de marcha
    area = db.Column(db.String(20))  # solo lanchas: "Motor" o "General" (AREAS_LANCHA)
    detalle = db.Column(db.Text)
    estado = db.Column(db.String(30), default="Pendiente", nullable=False)
    presupuesto_cliente = db.Column(db.Float)
    # Lo que se arregló con el cliente al cerrar sin cobrar. El calculado puede
    # cambiar después (se agrega un repuesto, cambia el valor hora), y lo que se
    # pactó de palabra se olvida: por eso se anota cuando todavía está fresco.
    monto_acordado = db.Column(db.Float)
    total_cobrado = db.Column(db.Float)
    fecha_fin = db.Column(db.Date)
    clasificacion_cierre = db.Column(db.String(40))
    sin_cargo = db.Column(db.Boolean, default=False, nullable=False)  # auto propio, cortesía, garantía
    motivo_sin_cargo = db.Column(db.String(120))
    km_proximo_service = db.Column(db.Integer)
    link_reporte = db.Column(db.String(300))

    # Checklist de service para el reporte de mantenimiento
    aceite_motor = db.Column(db.Boolean, default=False)
    aceite_motor_detalle = db.Column(db.String(120))
    aceite_caja = db.Column(db.Boolean, default=False)
    aceite_caja_detalle = db.Column(db.String(120))
    aceite_diferencial = db.Column(db.Boolean, default=False)
    aceite_diferencial_detalle = db.Column(db.String(120))
    filtro_aceite = db.Column(db.Boolean, default=False)
    filtro_aire = db.Column(db.Boolean, default=False)
    filtro_habitaculo = db.Column(db.Boolean, default=False)
    filtro_combustible = db.Column(db.Boolean, default=False)
    scaneo = db.Column(db.Boolean, default=False)
    otros = db.Column(db.Text)

    cliente = db.relationship("Cliente", back_populates="ordenes")
    vehiculo = db.relationship("Vehiculo", back_populates="ordenes")
    turno = db.relationship("Turno", back_populates="ot")
    tareas = db.relationship("TareaOT", back_populates="ot", cascade="all, delete-orphan")
    horas = db.relationship("RegistroHoras", back_populates="ot", cascade="all, delete-orphan")
    consumos = db.relationship("ConsumoOT", back_populates="ot", cascade="all, delete-orphan")
    fotos = db.relationship("FotoOT", back_populates="ot", cascade="all, delete-orphan")
    ventas = db.relationship("Venta", back_populates="ot", order_by="Venta.fecha, Venta.id")

    @property
    def horas_insumidas(self):
        return sum(h.horas or 0 for h in self.horas)

    @property
    def total_repuestos(self):
        return sum(c.subtotal for c in self.consumos)

    @property
    def costo_repuestos(self):
        return sum(c.subtotal_costo for c in self.consumos)

    @property
    def sin_precio(self):
        """Cuántos repuestos cargó el mecánico que todavía no tienen precio."""
        return sum(1 for c in self.consumos if c.falta_precio)

    @property
    def abierta(self):
        return self.estado in ESTADOS_OT_ABIERTA

    @property
    def venta(self):
        return self.ventas[0] if self.ventas else None

    @property
    def cobros(self):
        """Cada pago que entró, de la más vieja a la más nueva.

        Un trabajo se puede cobrar en varias veces, y cada cobro es su propia
        venta: así un pago de noviembre no le cambia los números a octubre, que
        quizá ya está cerrado.
        """
        return [p for v in self.ventas for p in v.pagos]

    @property
    def saldo(self):
        """Lo que falta cobrar, cuando se sabe cuánto se arregló.

        Sin monto acordado no hay con qué comparar: ahí la primera venta cierra
        el tema, como fue siempre.
        """
        if not self.monto_acordado:
            return 0
        return max(self.monto_acordado - (self.total_cobrado or 0), 0)

    @property
    def por_cobrar(self):
        """Trabajo terminado al que todavía le falta entrar plata.

        Puede ser que no se haya cobrado nada, o que el cliente haya pagado una
        parte: mientras quede saldo, la OT sigue en la lista de por cobrar.
        Las que se cerraron sin cargo no cuentan: no hay nada que cobrar.
        """
        if self.estado != "Finalizada" or self.sin_cargo:
            return False
        if not self.ventas:
            return True
        return self.saldo >= 1      # con menos de un peso ya está saldada

    @classmethod
    def filtro_por_cobrar(cls):
        """Lo mismo que `por_cobrar`, pero para filtrar en la base.

        Tiene que decir exactamente lo mismo que la propiedad: si se separan,
        el listado y el tablero muestran una cosa y la ficha de la OT otra.
        """
        return db.and_(
            cls.estado == "Finalizada",
            cls.sin_cargo.is_(False),
            db.or_(
                ~cls.ventas.any(),                       # no entró nada todavía
                db.and_(                                 # pagó una parte y falta el resto
                    cls.monto_acordado.isnot(None),
                    cls.monto_acordado - db.func.coalesce(cls.total_cobrado, 0) >= 1,
                ),
            ),
        )

    @property
    def falta_cobrar(self):
        """Cuánta plata falta entrar por esta OT.

        Con un monto acordado es el saldo. Sin él no sabemos cuánto se arregló,
        así que vale lo calculado, que es lo mejor que tenemos.
        """
        if self.monto_acordado:
            return self.saldo
        return self.total_repuestos + self.horas_insumidas * (ConfigTaller.get().valor_hora or 0)

    @classmethod
    def proximo_numero(cls):
        ultimo = db.session.query(db.func.max(cls.id)).scalar()
        return (ultimo or 9999) + 1


class TareaOT(db.Model):
    """Tareas extra detectadas/realizadas en la OT (ex Tareas_extra_OT)."""

    id = db.Column(db.Integer, primary_key=True)
    ot_id = db.Column(db.Integer, db.ForeignKey("orden_trabajo.id"), nullable=False)
    descripcion = db.Column(db.String(300), nullable=False)

    ot = db.relationship("OrdenTrabajo", back_populates="tareas")


class RegistroHoras(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    ot_id = db.Column(db.Integer, db.ForeignKey("orden_trabajo.id"), nullable=False)
    fecha = db.Column(db.Date, default=date.today, nullable=False)
    mecanico = db.Column(db.String(60), nullable=False)
    horas = db.Column(db.Float, nullable=False)
    detalle = db.Column(db.String(300))

    ot = db.relationship("OrdenTrabajo", back_populates="horas")


class ConsumoOT(db.Model):
    """Repuesto/insumo usado en una OT. Al crearlo descuenta stock (ver services.stock)."""

    id = db.Column(db.Integer, primary_key=True)
    ot_id = db.Column(db.Integer, db.ForeignKey("orden_trabajo.id"), nullable=False)
    repuesto_id = db.Column(db.Integer, db.ForeignKey("repuesto.id"), nullable=False)
    descripcion = db.Column(db.String(300))  # nombre registrado o detalle de "Varios"
    cantidad = db.Column(db.Float, nullable=False)
    precio_unitario = db.Column(db.Float, default=0, nullable=False)
    precio_costo = db.Column(db.Float, default=0, nullable=False)  # congelado al momento del consumo
    # Lo cargó el mecánico, que no ve precios, y no salió con uno: hay que completarlo
    falta_precio = db.Column(db.Boolean, default=False, nullable=False, server_default="0")
    fecha = db.Column(db.Date, default=date.today, nullable=False)

    ot = db.relationship("OrdenTrabajo", back_populates="consumos")
    repuesto = db.relationship("Repuesto", back_populates="consumos")

    @property
    def subtotal(self):
        return (self.cantidad or 0) * (self.precio_unitario or 0)

    @property
    def subtotal_costo(self):
        return (self.cantidad or 0) * (self.precio_costo or 0)


class FotoOT(db.Model):
    """Foto de una OT, guardada en la carpeta de fotos de Drive.

    Cada foto va a un solo lado: al reporte (el registro fotográfico del PDF que
    ve el cliente) o al taller (uso interno).
    """

    id = db.Column(db.Integer, primary_key=True)
    ot_id = db.Column(db.Integer, db.ForeignKey("orden_trabajo.id"), nullable=False)
    archivo = db.Column(db.String(300), nullable=False)  # nombre del archivo en la carpeta de fotos de Drive
    drive_id = db.Column(db.String(100))  # id del archivo en Drive (para mostrarla)
    en_reporte = db.Column(db.Boolean, default=True, nullable=False)
    en_taller = db.Column(db.Boolean, default=False, nullable=False)
    descripcion = db.Column(db.String(200))
    fecha_hora = db.Column(db.DateTime, default=datetime.now)

    ot = db.relationship("OrdenTrabajo", back_populates="fotos")

    @property
    def destino(self):
        return "reporte" if self.en_reporte else "taller"

    @property
    def miniatura(self):
        return f"https://drive.google.com/thumbnail?id={self.drive_id}&sz=w600" if self.drive_id else None

    @property
    def grande(self):
        return f"https://drive.google.com/thumbnail?id={self.drive_id}&sz=w1600" if self.drive_id else None

    @property
    def url(self):
        return f"https://drive.google.com/file/d/{self.drive_id}/view" if self.drive_id else None


# ─────────────────────────────────── Stock ──────────────────────────────────


class Categoria(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    nombre = db.Column(db.String(60), unique=True, nullable=False)

    subcategorias = db.relationship("Subcategoria", back_populates="categoria", order_by="Subcategoria.nombre")


class Subcategoria(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    nombre = db.Column(db.String(60), nullable=False)
    categoria_id = db.Column(db.Integer, db.ForeignKey("categoria.id"), nullable=False)

    categoria = db.relationship("Categoria", back_populates="subcategorias")


class Proveedor(db.Model):
    """Proveedores de repuestos (el nombre es lo que usan repuestos, markups e ingresos)."""

    id = db.Column(db.Integer, primary_key=True)
    nombre = db.Column(db.String(120), unique=True, nullable=False)


class FotoRepuesto(db.Model):
    """Foto de un repuesto, guardada en Drive (subcarpeta Repuestos de la carpeta de fotos)."""

    id = db.Column(db.Integer, primary_key=True)
    repuesto_id = db.Column(db.Integer, db.ForeignKey("repuesto.id"), nullable=False)
    archivo = db.Column(db.String(300), nullable=False)
    drive_id = db.Column(db.String(100))
    descripcion = db.Column(db.String(200))
    fecha_hora = db.Column(db.DateTime, default=datetime.now)

    repuesto = db.relationship("Repuesto", back_populates="fotos")

    @property
    def miniatura(self):
        return f"https://drive.google.com/thumbnail?id={self.drive_id}&sz=w600" if self.drive_id else None

    @property
    def grande(self):
        return f"https://drive.google.com/thumbnail?id={self.drive_id}&sz=w1600" if self.drive_id else None

    @property
    def url(self):
        return f"https://drive.google.com/file/d/{self.drive_id}/view" if self.drive_id else None


# Las fotos de un vehículo son de sus ECU: la del motor y la del equipo de GNC
ECUS_VEHICULO = {"motor": "ECU del motor", "gnc": "ECU del GNC"}


class FotoVehiculo(db.Model):
    """Foto de la ECU de un vehículo, guardada en Drive (subcarpeta Vehiculos de la carpeta de fotos)."""

    id = db.Column(db.Integer, primary_key=True)
    vehiculo_id = db.Column(db.Integer, db.ForeignKey("vehiculo.id"), nullable=False, index=True)
    ecu = db.Column(db.String(10), nullable=False)  # "motor" o "gnc"
    archivo = db.Column(db.String(300), nullable=False)
    drive_id = db.Column(db.String(100))
    descripcion = db.Column(db.String(200))
    fecha_hora = db.Column(db.DateTime, default=datetime.now)

    vehiculo = db.relationship("Vehiculo", back_populates="fotos")

    @property
    def miniatura(self):
        return f"https://drive.google.com/thumbnail?id={self.drive_id}&sz=w600" if self.drive_id else None

    @property
    def grande(self):
        return f"https://drive.google.com/thumbnail?id={self.drive_id}&sz=w1600" if self.drive_id else None

    @property
    def url(self):
        return f"https://drive.google.com/file/d/{self.drive_id}/view" if self.drive_id else None


class ConfigMarkup(db.Model):
    """Markup por proveedor + marca/envase (ex Config_Markups)."""

    id = db.Column(db.Integer, primary_key=True)
    proveedor = db.Column(db.String(60), nullable=False)
    marca_envase = db.Column(db.String(60))
    markup = db.Column(db.Float, nullable=False)


class PerfilLista(db.Model):
    """Cómo leer la lista de precios de un proveedor (qué columna es cuál).

    Se guarda cuando se actualizan precios, así la próxima vez ya viene elegido.
    """

    id = db.Column(db.Integer, primary_key=True)
    proveedor = db.Column(db.String(60), nullable=False, unique=True)
    col_codigo = db.Column(db.String(120))
    col_marca = db.Column(db.String(120))
    col_precio = db.Column(db.String(120), nullable=False)
    col_envase = db.Column(db.String(120))
    campo_codigo = db.Column(db.String(20), default="nro_parte")  # nro_parte | cod_proveedor | codigo_barras
    factor = db.Column(db.Float, default=1.0)  # lo que hay que multiplicar para llegar al costo
    equivalencias = db.Column(db.String(120))  # envases que se cuentan distinto, ej. "16=4"
    actualizada = db.Column(db.DateTime)
    # Forma del último archivo que se aplicó bien, para avisar si el próximo viene distinto
    columnas = db.Column(db.Text)  # nombres de las columnas separados por |
    filas = db.Column(db.Integer)

    @property
    def nombres_columnas(self):
        return [c for c in (self.columnas or "").split("|") if c]


class Repuesto(TimestampMixin, db.Model):
    ID_VARIOS = 99  # "Varios / Mano de Obra": ítem genérico sin control de stock
    # Las otras marcas de un código llevan un número interno desde acá, que nunca se muestra:
    # así no se comen los códigos de los repuestos nuevos (después del 1298 viene el 1299).
    ID_MARCAS = 1_000_000

    id = db.Column(db.Integer, primary_key=True)
    nombre = db.Column(db.String(200), nullable=False, index=True)
    proveedor = db.Column(db.String(60))
    marca = db.Column(db.String(60))
    nro_parte = db.Column(db.String(60), index=True)
    codigo_barras = db.Column(db.String(60), index=True)
    cod_proveedor = db.Column(db.String(60))
    marca_proveedor = db.Column(db.String(60))  # ex Marca_RSF, clave para el markup
    categoria_id = db.Column(db.Integer, db.ForeignKey("categoria.id"))
    subcategoria_id = db.Column(db.Integer, db.ForeignKey("subcategoria.id"))
    stock_actual = db.Column(db.Float, default=0, nullable=False)
    stock_minimo = db.Column(db.Float, default=0)
    # Costo: costo_lista (de la lista del proveedor o cargado a mano) menos el descuento de oferta
    # = precio_costo (costo final, el que se usa para la ganancia). Venta = costo final × markup.
    costo_lista = db.Column(db.Float, default=0, nullable=False)
    descuento_oferta = db.Column(db.Float)  # fracción: 0.05 = 5 %
    precio_costo = db.Column(db.Float, default=0, nullable=False)
    # Cuándo se tocó el costo por última vez y de dónde salió ("lista RSF", "compra Goma 2000", "a mano").
    # La lista también la pone aunque el precio no cambie: quiere decir que se confirmó ese día.
    precio_fecha = db.Column(db.Date)
    precio_origen = db.Column(db.String(60))
    markup = db.Column(db.Float)  # si es None se toma de ConfigMarkup
    precio_venta = db.Column(db.Float, default=0, nullable=False)
    comp_marca = db.Column(db.String(60))
    comp_modelo = db.Column(db.String(120))
    comp_motor = db.Column(db.String(60))
    detalle = db.Column(db.Text)
    estanteria = db.Column(db.String(30))  # ubicación en el taller (opcional)
    estante = db.Column(db.String(30))
    foto = db.Column(db.String(300))
    # Otra marca del mismo repuesto: apunta al código principal (ej. la junta Sabó cuelga del 1216).
    # Cada marca tiene su stock, su costo y su precio; el principal es el que tiene grupo_id vacío.
    grupo_id = db.Column(db.Integer, db.ForeignKey("repuesto.id"), index=True)

    categoria = db.relationship("Categoria")
    grupo = db.relationship("Repuesto", remote_side=[id], back_populates="variantes")
    variantes = db.relationship("Repuesto", back_populates="grupo", order_by="Repuesto.id")
    subcategoria = db.relationship("Subcategoria")
    movimientos = db.relationship("MovimientoStock", back_populates="repuesto", order_by="MovimientoStock.fecha.desc()")
    consumos = db.relationship("ConsumoOT", back_populates="repuesto")      # dónde se usó, en OTs
    ventas = db.relationship("VentaItem", back_populates="repuesto")        # y en ventas de mostrador
    fotos = db.relationship("FotoRepuesto", back_populates="repuesto", order_by="FotoRepuesto.id",
                            cascade="all, delete-orphan")
    # Otros números con los que se conoce este mismo repuesto (equivalencias): sirven para buscarlo
    otras_marcas = db.relationship("RepuestoMarca", back_populates="repuesto", order_by="RepuestoMarca.id",
                                   cascade="all, delete-orphan")

    @property
    def usos(self):
        """Dónde se usó el repuesto: consumos de OT y renglones de ventas, del más nuevo al más viejo."""
        salidas = [
            {"fecha": c.fecha, "ot": c.ot, "venta": None, "cantidad": c.cantidad,
             "precio": c.precio_unitario, "costo": c.precio_costo, "descripcion": c.descripcion}
            for c in self.consumos
        ]
        salidas += [
            {"fecha": i.venta.fecha, "ot": i.venta.ot, "venta": i.venta, "cantidad": i.cantidad,
             "precio": i.precio_unitario, "costo": i.costo_unitario, "descripcion": i.descripcion}
            for i in self.ventas if i.venta is not None and i.venta.ot_id is None
        ]
        return sorted(salidas, key=lambda s: s["fecha"] or date.min, reverse=True)

    @property
    def codigo(self):
        """El número que ve el usuario: el del código principal, también para sus otras marcas."""
        return self.principal.id

    @property
    def principal(self):
        """El código del que cuelga esta marca (o él mismo, si es el principal)."""
        return self.grupo or self

    @property
    def familia(self):
        """Todas las marcas del código: la principal primero."""
        cabeza = self.principal
        return [cabeza, *cabeza.variantes]

    @property
    def multimarca(self):
        return bool(self.grupo_id) or bool(self.variantes)

    @property
    def stock_codigo(self):
        """El stock del código: el de todas sus marcas sumado."""
        return sum(m.stock_actual or 0 for m in self.familia)

    @property
    def bajo_stock_codigo(self):
        return self.controla_stock and self.stock_codigo <= (self.principal.stock_minimo or 0)

    @property
    def etiqueta_marca(self):
        """Cómo se nombra esta marca dentro de su código: la marca, y si otra del mismo código
        es de la misma marca (MAHLE de RSF y MAHLE de Goma2000), también el proveedor."""
        marca = self.marca or "sin marca"
        if self.multimarca:
            igual = [m for m in self.familia if m.id != self.id and (m.marca or "").lower() == (self.marca or "").lower()]
            if igual:
                return f"{marca} · {self.proveedor or 'sin proveedor'}"
        return marca

    @property
    def nombre_interno(self):
        """El nombre con la marca y, si hace falta para distinguirla, el proveedor (pantallas internas)."""
        if self.multimarca:
            return f"{self.nombre} · {self.etiqueta_marca}" if self.etiqueta_marca != self.marca or \
                (self.marca and self.marca.lower() not in (self.nombre or "").lower()) else self.nombre
        return self.nombre

    @property
    def nombre_con_marca(self):
        """El nombre, con la marca al final si el código tiene varias y el nombre no la dice."""
        if self.multimarca and self.marca and self.marca.lower() not in (self.nombre or "").lower():
            return f"{self.nombre} · {self.marca}"
        return self.nombre

    @property
    def ubicacion(self):
        partes = [p for p in (self.estanteria, self.estante) if p]
        return " · ".join(partes)

    @property
    def controla_stock(self):
        return self.id != self.ID_VARIOS

    @property
    def bajo_stock(self):
        return self.controla_stock and self.stock_actual <= (self.stock_minimo or 0)


class RepuestoMarca(db.Model):
    """Otro código con el que se conoce el mismo repuesto (un número equivalente): solo para buscarlo.

    Las marcas que se compran y se guardan aparte, con su stock y su precio, no van
    acá: son repuestos propios que cuelgan del principal (Repuesto.grupo_id).
    """

    __tablename__ = "repuesto_marca"

    id = db.Column(db.Integer, primary_key=True)
    repuesto_id = db.Column(db.Integer, db.ForeignKey("repuesto.id"), nullable=False, index=True)
    marca = db.Column(db.String(60))
    nro_parte = db.Column(db.String(60), index=True)
    proveedor = db.Column(db.String(60))
    cod_proveedor = db.Column(db.String(60))
    marca_proveedor = db.Column(db.String(60))  # clave de markup, por si pasa a ser la principal
    costo = db.Column(db.Float)                 # lo último que se pagó o se anotó de este proveedor
    fecha_costo = db.Column(db.Date)
    nota = db.Column(db.String(200))

    repuesto = db.relationship("Repuesto", back_populates="otras_marcas")


# ────────────────────────────── Administración ──────────────────────────────

TIPOS_MOVIMIENTO_CONTABLE = ["Ingreso", "Egreso", "Colchón"]
# Las mismas de la app contable, en el mismo orden. Se puede escribir otra.
CLASIFICACIONES = ["Gasto Corriente", "Inversión de Capital", "Ventas", "Repuestos y Proveedores",
                   "Gasto Operativo", "Gasto menor", "Bien de uso", "Sueldos"]
COMPROBANTES = ["S/C", "Factura A", "Factura B", "Factura C", "Ticket", "Liquidación", "Recibo"]
TIPOS_CAPITAL = ["Aporte de Capital", "Devolución de Capital"]

# Qué se puede anotar en la caja chica. Son dos para que sea fácil de usar:
# un gasto siempre resta y va a los egresos del mes; un ajuste no es un gasto
# (plata que se depositó, que se llevó un socio, la apertura) y toma el signo
# que se escriba. Los nombres viejos quedan para las filas ya cargadas.
MOVIMIENTOS_CAJA = {
    "Gasto": {"signo": -1, "gasto": True},
    "Ajuste": {"signo": 1, "gasto": False},
    "Pasa al banco": {"signo": -1, "gasto": False},
    "Retiro de socio": {"signo": -1, "gasto": False},
    "Entra plata": {"signo": 1, "gasto": False},
    "Apertura": {"signo": 1, "gasto": False},
}
TIPOS_CAJA = ["Gasto", "Ajuste"]  # los que se ofrecen al anotar


class Socio(db.Model):
    """Los dueños del taller: sueldo de referencia y cuánto le toca a cada uno."""

    id = db.Column(db.Integer, primary_key=True)
    nombre = db.Column(db.String(60), unique=True, nullable=False)
    rol = db.Column(db.String(60))
    sueldo_base = db.Column(db.Float, default=0)
    participacion = db.Column(db.Float, default=0.5)  # 0,5 = mitad y mitad
    alias = db.Column(db.String(60))
    orden = db.Column(db.Integer, default=0)  # en el reparto de sueldos, el primero cobra primero
    nota = db.Column(db.String(300))  # aclaración al pie en la circular (ej.: la escala de SMATA)

    aportes = db.relationship("AporteCapital", back_populates="socio")

    @property
    def capital_pesos(self):
        return sum(a.pesos_con_signo for a in self.aportes)

    @property
    def capital_usd(self):
        return sum(a.usd_con_signo for a in self.aportes)


class MovimientoContable(db.Model):
    """Lo que entra y sale de la caja del taller (ex Movimientos de la app contable).

    Los que salen de una venta o de una compra de repuestos se generan solos y
    quedan atados a su origen, para no cargar dos veces lo mismo.
    """

    id = db.Column(db.Integer, primary_key=True)
    fecha = db.Column(db.Date, nullable=False, index=True)
    tipo = db.Column(db.String(20), nullable=False)  # Ingreso | Egreso | Colchón | Ahorro (lo genera el cierre)
    mes_imputacion = db.Column(db.String(7), nullable=False, index=True)  # "2026-08"
    clasificacion = db.Column(db.String(40))
    comprobante = db.Column(db.String(20), default="S/C")
    nro_comprobante = db.Column(db.String(40))
    quien = db.Column(db.String(120))  # proveedor o cliente
    cuit = db.Column(db.String(15))
    concepto = db.Column(db.String(300))
    neto = db.Column(db.Float, default=0)
    iva = db.Column(db.Float, default=0)
    percepciones = db.Column(db.Float, default=0)
    no_gravado = db.Column(db.Float, default=0)
    total = db.Column(db.Float, default=0, nullable=False)
    cobrado = db.Column(db.Boolean, default=True, nullable=False)  # los ingresos suman al cierre si están cobrados
    venta_id = db.Column(db.Integer, db.ForeignKey("venta.id"))
    ingreso_id = db.Column(db.Integer, db.ForeignKey("ingreso_stock.id"))
    cierre_id = db.Column(db.Integer, db.ForeignKey("cierre_mensual.id"))  # lo generó un cierre
    origen = db.Column(db.String(40), index=True)  # id que tenía en la app contable de AppSheet
    # Ingreso cargado a mano que uno emparejó con su venta: el importe puede no
    # coincidir (así vinieron las dos apps de AppSheet) y está bien que no coincida
    venta_conciliada_id = db.Column(db.Integer, db.ForeignKey("venta.id"))

    venta = db.relationship("Venta", foreign_keys=[venta_id])
    venta_conciliada = db.relationship("Venta", foreign_keys=[venta_conciliada_id])
    ingreso = db.relationship("IngresoStock")
    cierre = db.relationship("CierreMensual", back_populates="movimientos")

    @property
    def automatico(self):
        """Lo generó Ferro (una venta, una compra o un cierre): no se edita a mano."""
        return bool(self.venta_id or self.ingreso_id or self.cierre_id)

    @property
    def signo(self):
        return -1 if self.tipo in ("Egreso", "Ahorro") else 1

    @staticmethod
    def mes_de(fecha):
        return f"{fecha:%Y-%m}"


class AporteCapital(db.Model):
    """Plata que un socio pone (o saca) del taller, en pesos y en dólares del día."""

    id = db.Column(db.Integer, primary_key=True)
    fecha = db.Column(db.Date, nullable=False, index=True)
    socio_id = db.Column(db.Integer, db.ForeignKey("socio.id"), nullable=False)
    tipo = db.Column(db.String(30), default="Aporte de Capital", nullable=False)
    pesos = db.Column(db.Float, default=0, nullable=False)
    cotizacion = db.Column(db.Float)  # cuánto valía el dólar ese día
    notas = db.Column(db.String(300))
    cierre_id = db.Column(db.Integer, db.ForeignKey("cierre_mensual.id"))  # devolución hecha en un cierre
    origen = db.Column(db.String(40), index=True)  # id que tenía en la app contable de AppSheet

    socio = db.relationship("Socio", back_populates="aportes")
    cierre = db.relationship("CierreMensual", back_populates="devoluciones")

    @property
    def usd(self):
        return round(self.pesos / self.cotizacion, 2) if self.cotizacion else 0

    @property
    def devuelve(self):
        return self.tipo == "Devolución de Capital"

    @property
    def pesos_con_signo(self):
        return -self.pesos if self.devuelve else self.pesos

    @property
    def usd_con_signo(self):
        return -self.usd if self.devuelve else self.usd


class CierreMensual(db.Model):
    """El cierre de un mes: qué entró, qué salió y cómo se reparte.

    Al cerrar se guardan los números tal como quedaron (después los movimientos
    pueden cambiar, pero el cierre es el cierre) y se generan las liquidaciones
    de sueldo, la devolución de capital y el colchón del mes siguiente.
    """

    id = db.Column(db.Integer, primary_key=True)
    mes = db.Column(db.String(7), unique=True, nullable=False)  # "2026-08"
    fecha_cierre = db.Column(db.Date)
    cotizacion = db.Column(db.Float)
    estado = db.Column(db.String(20), default="Abierto")  # Abierto | Cerrado
    modo = db.Column(db.String(12), default="Automático")  # Automático | Manual
    notas = db.Column(db.Text)

    # Para la circular que se comparte con el equipo
    numero = db.Column(db.Integer)  # "Circular contable N° 6"
    caja_chica = db.Column(db.Float)
    banco = db.Column(db.Float)
    observaciones = db.Column(db.Text)
    link_circular = db.Column(db.String(300))

    # Cómo quedó (se completa al cerrar)
    ingresos = db.Column(db.Float, default=0)
    egresos = db.Column(db.Float, default=0)
    colchon_entrante = db.Column(db.Float, default=0)
    repago = db.Column(db.Float, default=0)
    ganancia = db.Column(db.Float, default=0)
    colchon = db.Column(db.Float, default=0)  # lo que se guarda para el mes que viene
    # Lo que se aparta para ahorrar: sale antes que los sueldos y no vuelve al mes siguiente
    ahorro = db.Column(db.Float, default=0)
    # Cómo se parte lo que sobra después de los sueldos (se puede cambiar mes a mes)
    pct_repago = db.Column(db.Float)
    pct_ganancia = db.Column(db.Float)

    socios = db.relationship("CierreSocio", back_populates="cierre", cascade="all, delete-orphan")
    compromisos = db.relationship("CompromisoCierre", back_populates="cierre", cascade="all, delete-orphan",
                                  order_by="CompromisoCierre.id")
    movimientos = db.relationship("MovimientoContable", back_populates="cierre")
    devoluciones = db.relationship("AporteCapital", back_populates="cierre")
    ahorros = db.relationship("MovimientoAhorro", back_populates="cierre")

    @property
    def resultado(self):
        return (self.ingresos or 0) - (self.egresos or 0) + (self.colchon_entrante or 0)

    @property
    def sueldos(self):
        return sum(s.sueldo or 0 for s in self.socios)

    @property
    def cerrado(self):
        return self.estado == "Cerrado"

    @property
    def disponible_real(self):
        """Lo que hay contado: la caja chica de Iván más el banco."""
        return (self.caja_chica or 0) + (self.banco or 0)

    @property
    def compromisos_total(self):
        return sum(c.total or 0 for c in self.compromisos)

    @property
    def compromisos_a_dejar(self):
        return sum(c.a_dejar or 0 for c in self.compromisos)


class MovimientoAhorro(db.Model):
    """El ahorro del taller: lo que se aparta en cada cierre y, si algún día se usa, lo que se saca.

    No es colchón: el colchón vuelve al mes siguiente y se gasta; el ahorro queda
    afuera. Cada aporte sale en pesos del cierre y puede pasarse a dólares
    (cuántos y a qué cotización) o quedar en pesos en una billetera aparte.
    """

    id = db.Column(db.Integer, primary_key=True)
    fecha = db.Column(db.Date, nullable=False, index=True)
    # Aporte: lo que se aparta en un cierre. Compra: pesos ahorrados que se pasan a dólares.
    # Retiro: lo que se saca para usar (en pesos, o dólares vendidos).
    tipo = db.Column(db.String(10), default="Aporte", nullable=False)  # Aporte | Compra | Retiro
    pesos = db.Column(db.Float, default=0, nullable=False)   # lo que salió, se usó o volvió, en pesos
    usd = db.Column(db.Float)                                 # dólares comprados (o vendidos en un retiro)
    cotizacion = db.Column(db.Float)                          # a cuánto se compraron (o vendieron)
    destino = db.Column(db.String(60))                        # dónde quedó: banco, billetera…
    notas = db.Column(db.String(300))
    cierre_id = db.Column(db.Integer, db.ForeignKey("cierre_mensual.id"))       # aporte de un cierre
    movimiento_id = db.Column(db.Integer, db.ForeignKey("movimiento_contable.id"))  # el retiro, en el mes

    cierre = db.relationship("CierreMensual", back_populates="ahorros")
    movimiento = db.relationship("MovimientoContable")

    @property
    def retiro(self):
        return self.tipo == "Retiro"

    @property
    def compra(self):
        return self.tipo == "Compra"

    @property
    def en_dolares(self):
        return bool(self.usd)

    @property
    def pesos_con_signo(self):
        """Cuánto suma o resta a lo ahorrado (medido en pesos). Una compra no cambia lo ahorrado: lo cambia de moneda."""
        if self.compra:
            return 0
        return -(self.pesos or 0) if self.retiro else (self.pesos or 0)

    @property
    def efecto_pesos(self):
        """Cuánto suma o resta a lo que sigue en pesos."""
        if self.compra:
            return -(self.pesos or 0)
        if self.usd:   # aporte que ya entró en dólares, o retiro de dólares vendidos
            return 0
        return -(self.pesos or 0) if self.retiro else (self.pesos or 0)

    @property
    def usd_con_signo(self):
        return -(self.usd or 0) if self.retiro else (self.usd or 0)


class CompromisoCierre(db.Model):
    """Lo que hay que pagar el mes que viene y justifica cuánto colchón dejar."""

    id = db.Column(db.Integer, primary_key=True)
    cierre_id = db.Column(db.Integer, db.ForeignKey("cierre_mensual.id"), nullable=False)
    concepto = db.Column(db.String(120), nullable=False)
    total = db.Column(db.Float, default=0)     # cuánto es en total
    a_dejar = db.Column(db.Float, default=0)   # cuánto se aparta este mes

    cierre = db.relationship("CierreMensual", back_populates="compromisos")


class CierreSocio(db.Model):
    """Lo que le tocó a cada socio en un cierre."""

    id = db.Column(db.Integer, primary_key=True)
    cierre_id = db.Column(db.Integer, db.ForeignKey("cierre_mensual.id"), nullable=False)
    socio_id = db.Column(db.Integer, db.ForeignKey("socio.id"), nullable=False)
    sueldo = db.Column(db.Float, default=0)
    repago = db.Column(db.Float, default=0)
    ganancia = db.Column(db.Float, default=0)

    cierre = db.relationship("CierreMensual", back_populates="socios")
    socio = db.relationship("Socio")

    @property
    def total(self):
        return (self.sueldo or 0) + (self.repago or 0) + (self.ganancia or 0)


class MovimientoStock(db.Model):
    """Libro de stock. Cantidad con signo: + entra, − sale. Nunca se borra, se revierte."""

    id = db.Column(db.Integer, primary_key=True)
    fecha = db.Column(db.DateTime, default=datetime.now, nullable=False, index=True)
    repuesto_id = db.Column(db.Integer, db.ForeignKey("repuesto.id"), nullable=False)
    cantidad = db.Column(db.Float, nullable=False)
    tipo = db.Column(db.String(20), nullable=False)  # Ingreso | Consumo | Venta | Reversion | Ajuste
    ot_id = db.Column(db.Integer, db.ForeignKey("orden_trabajo.id"))
    venta_id = db.Column(db.Integer, db.ForeignKey("venta.id"))
    ingreso_id = db.Column(db.Integer, db.ForeignKey("ingreso_stock.id"))
    detalle = db.Column(db.String(300))
    usuario_id = db.Column(db.Integer, db.ForeignKey("usuario.id"))
    stock_resultante = db.Column(db.Float)  # cómo quedó el stock después del movimiento

    repuesto = db.relationship("Repuesto", back_populates="movimientos")
    usuario = db.relationship("Usuario")

    @property
    def stock_anterior(self):
        if self.stock_resultante is None:
            return None
        return self.stock_resultante - (self.cantidad or 0)


class IngresoStock(TimestampMixin, db.Model):
    """Compra a proveedor (ex Ingresos_Cabecera). Al confirmar suma stock."""

    __tablename__ = "ingreso_stock"

    id = db.Column(db.Integer, primary_key=True)
    fecha = db.Column(db.Date, default=date.today, nullable=False)
    proveedor = db.Column(db.String(120), nullable=False)
    nro_factura = db.Column(db.String(40))
    notas = db.Column(db.Text)
    estado = db.Column(db.String(20), default="Borrador")  # Borrador | Confirmado | Anulado

    items = db.relationship("IngresoStockItem", back_populates="ingreso", cascade="all, delete-orphan",
                            order_by="IngresoStockItem.id")

    @property
    def total(self):
        return sum(i.subtotal for i in self.items)

    @property
    def editable(self):
        return self.estado == "Borrador"


class IngresoStockItem(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    ingreso_id = db.Column(db.Integer, db.ForeignKey("ingreso_stock.id"), nullable=False)
    repuesto_id = db.Column(db.Integer, db.ForeignKey("repuesto.id"), nullable=False)
    cantidad = db.Column(db.Float, nullable=False)
    costo_unitario = db.Column(db.Float)

    ingreso = db.relationship("IngresoStock", back_populates="items")
    repuesto = db.relationship("Repuesto")

    @property
    def subtotal(self):
        return (self.cantidad or 0) * (self.costo_unitario or 0)


class AComprar(TimestampMixin, db.Model):
    """La libretita de lo que hay que comprar.

    Se anota al pasar, cuando uno se acuerda: puede ser un repuesto del stock
    (y ahí sabemos qué es y cuánto había) o un texto escrito a mano, para lo
    que todavía no está catalogado o no es un repuesto. La nota es para
    acordarse de por qué se anotó, y puede quedar vacía.

    Cuando se compra se tilda: no se borra, queda archivado con la fecha. Si se
    compró menos de lo anotado (había que comprar 4 y el proveedor tenía 2), lo
    comprado se archiva aparte y el resto sigue pendiente.
    """

    __tablename__ = "a_comprar"

    id = db.Column(db.Integer, primary_key=True)
    repuesto_id = db.Column(db.Integer, db.ForeignKey("repuesto.id"))  # vacío si es a mano
    texto = db.Column(db.String(200))                                  # lo que se escribió a mano
    nota = db.Column(db.String(300))
    cantidad = db.Column(db.Float, default=1, nullable=False)
    comprado = db.Column(db.Boolean, default=False, nullable=False, index=True)
    fecha_comprado = db.Column(db.Date)
    anotado_por = db.Column(db.String(120))

    repuesto = db.relationship("Repuesto")

    @property
    def que_es(self):
        """Cómo se lee en el listado, sea del stock o escrito a mano."""
        return self.repuesto.nombre if self.repuesto else (self.texto or "")

    @property
    def costo(self):
        """Lo que costaría comprarlo, al último costo cargado del repuesto.

        Solo de los del stock: de lo escrito a mano no sabemos el precio, y
        ponerle cero haría parecer que no cuesta nada.
        """
        if self.repuesto and self.repuesto.precio_costo:
            return (self.cantidad or 0) * self.repuesto.precio_costo
        return None


# ──────────────────────────────── Presupuestos ──────────────────────────────


ESTADOS_PRESUPUESTO = ["Borrador", "Enviado", "Aprobado", "Rechazado"]


def monto_descuento(subtotal, tipo, valor):
    """Cuánto se descuenta de `subtotal`: un porcentaje o un monto fijo.

    Lo usan el presupuesto y el cotizador. Nunca descuenta más que el subtotal.
    """
    if not valor or subtotal <= 0:
        return 0
    monto = subtotal * valor / 100 if tipo == "%" else valor
    return min(max(monto, 0), subtotal)


class Presupuesto(TimestampMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)  # número (40000…)
    fecha = db.Column(db.Date, default=date.today, nullable=False)
    cliente_id = db.Column(db.Integer, db.ForeignKey("cliente.id"), nullable=False)
    vehiculo_id = db.Column(db.Integer, db.ForeignKey("vehiculo.id"))
    estado = db.Column(db.String(20), default="Borrador")  # Borrador | Enviado | Aprobado | Rechazado | Finalizado
    modo_mano_obra = db.Column(db.String(20), default="Por horas")  # Por horas | Por monto
    horas_mano_obra = db.Column(db.Float)
    valor_hora = db.Column(db.Float)  # congelado al crear el presupuesto
    monto_fijo_mo = db.Column(db.Float)
    mostrar_precios_detalle = db.Column(db.Boolean, default=True)
    archivado = db.Column(db.Boolean, default=False, nullable=False)  # fuera del listado, sin borrarlo
    archivo_pdf = db.Column(db.String(300))
    # Descuento sobre todo el trabajo (repuestos y mano de obra): "%" o "$"
    descuento_tipo = db.Column(db.String(1), default="%", nullable=False, server_default="%")
    descuento_valor = db.Column(db.Float)

    cliente = db.relationship("Cliente")
    vehiculo = db.relationship("Vehiculo")
    trabajos = db.relationship("PresupuestoTrabajo", back_populates="presupuesto", cascade="all, delete-orphan")
    items = db.relationship("PresupuestoItem", back_populates="presupuesto", cascade="all, delete-orphan")

    @property
    def costo_mano_obra(self):
        if self.modo_mano_obra == "Por monto":
            return self.monto_fijo_mo or 0
        return (self.horas_mano_obra or 0) * (self.valor_hora or 0)

    @property
    def total_repuestos(self):
        return sum(i.subtotal for i in self.items)

    @property
    def subtotal(self):
        """Repuestos (ya con el descuento de cada renglón) más mano de obra."""
        return self.costo_mano_obra + self.total_repuestos

    @property
    def monto_descuento(self):
        return monto_descuento(self.subtotal, self.descuento_tipo, self.descuento_valor)

    @property
    def total(self):
        return self.subtotal - self.monto_descuento

    @property
    def hay_descuento_por_renglon(self):
        return any(i.descuento for i in self.items)

    @property
    def costo_materiales(self):
        return sum(i.subtotal_costo for i in self.items)

    @property
    def ganancia(self):
        return self.total - self.costo_materiales

    @property
    def editable(self):
        return self.estado in ("Borrador", "Enviado")

    @classmethod
    def proximo_numero(cls):
        ultimo = db.session.query(db.func.max(cls.id)).scalar()
        return max((ultimo or 0) + 1, 40000)


class PresupuestoTrabajo(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    presupuesto_id = db.Column(db.Integer, db.ForeignKey("presupuesto.id"), nullable=False)
    descripcion = db.Column(db.String(300), nullable=False)

    presupuesto = db.relationship("Presupuesto", back_populates="trabajos")


class PresupuestoItem(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    presupuesto_id = db.Column(db.Integer, db.ForeignKey("presupuesto.id"), nullable=False)
    repuesto_id = db.Column(db.Integer, db.ForeignKey("repuesto.id"))
    costo_unitario = db.Column(db.Float, default=0)  # para calcular la ganancia
    descripcion = db.Column(db.String(300))
    cantidad = db.Column(db.Float, default=1, nullable=False)
    precio_unitario = db.Column(db.Float, default=0, nullable=False)
    descuento = db.Column(db.Float)  # en porcentaje: 20 = 20 %

    presupuesto = db.relationship("Presupuesto", back_populates="items")
    repuesto = db.relationship("Repuesto")

    @property
    def subtotal_lista(self):
        return (self.cantidad or 0) * (self.precio_unitario or 0)

    @property
    def subtotal(self):
        """Lo que se cobra del renglón, con su descuento."""
        return self.subtotal_lista * (1 - (self.descuento or 0) / 100)

    @property
    def subtotal_costo(self):
        return (self.cantidad or 0) * (self.costo_unitario or 0)


# ─────────────────────────────────── Ventas ─────────────────────────────────

METODOS_PAGO = ["Efectivo", "Transferencia", "Débito", "Crédito", "Mercado Pago"]

# Dónde queda la plata que entra
CAJA, BANCO = "Caja", "Banco"
DESTINOS_PLATA = [CAJA, BANCO]

# Lo que cobra Getnet y cuándo deposita (getnet.net/ar/aranceles, plazo estándar).
# nombre, días hábiles, arancel %, tasa de financiación %, dónde cae
CONDICIONES_PAGO = [
    ("Efectivo", 0, 0, 0, CAJA),
    ("Transferencia", 0, 0, 0, BANCO),
    ("Débito", 1, 1.00, 0, BANCO),
    ("Crédito 1 pago", 8, 2.00, 0, BANCO),
    ("Crédito 3 cuotas", 2, 2.00, 7.41, BANCO),
    ("Crédito 6 cuotas", 2, 2.00, 12.64, BANCO),
    ("Mercado Pago", 0, 0, 0, BANCO),
]


class CondicionPago(db.Model):
    """Cómo cobra el taller, con lo que descuenta la tarjeta y cuándo acredita.

    Los porcentajes se editan en Configuración porque Getnet los cambia.
    """

    id = db.Column(db.Integer, primary_key=True)
    nombre = db.Column(db.String(40), nullable=False, unique=True)
    dias_habiles = db.Column(db.Integer, default=0, nullable=False)  # hasta que la plata está en el banco
    arancel = db.Column(db.Float, default=0, nullable=False)          # % sobre lo cobrado
    tasa_financiera = db.Column(db.Float, default=0, nullable=False)  # % del plan de cuotas
    iva = db.Column(db.Float, default=21, nullable=False)             # % sobre los costos de arriba
    recargo = db.Column(db.Float)      # % que se le suma al cliente; si está vacío, el justo
    activa = db.Column(db.Boolean, default=True, nullable=False)
    orden = db.Column(db.Integer, default=0)
    # Dónde cae la plata: el efectivo va a la caja chica que maneja Iván y el
    # resto al banco. De acá sale el saldo de la caja
    destino = db.Column(db.String(10), default=BANCO, nullable=False)

    ventas = db.relationship("Venta", back_populates="condicion")

    @property
    def descuento(self):
        """Qué porcentaje se queda la tarjeta, con IVA incluido."""
        return (self.arancel + self.tasa_financiera) * (1 + self.iva / 100)

    @property
    def queda(self):
        """Qué porcentaje del bruto termina en el banco."""
        return 100 - self.descuento

    @property
    def recargo_justo(self):
        """Cuánto hay que recargarle al cliente para cobrar lo facturado."""
        return (100 / self.queda - 1) * 100 if self.queda else 0

    @property
    def recargo_usado(self):
        return self.recargo if self.recargo is not None else self.recargo_justo

    @property
    def con_costo(self):
        return self.descuento > 0

    def bruto(self, facturado):
        """Lo que hay que pasarle a la tarjeta para cobrar `facturado`."""
        return round(facturado * (1 + self.recargo_usado / 100), 2)

    def neto(self, bruto):
        """Lo que deposita la tarjeta sobre ese bruto."""
        return round(bruto * self.queda / 100, 2)

    def acredita(self, desde):
        """Sumar días hábiles (no mira feriados: es una estimación)."""
        dia, faltan = desde, self.dias_habiles
        while faltan > 0:
            dia += timedelta(days=1)
            if dia.weekday() < 5:
                faltan -= 1
        return dia


class Venta(TimestampMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    fecha = db.Column(db.Date, default=date.today, nullable=False, index=True)
    cliente_id = db.Column(db.Integer, db.ForeignKey("cliente.id"))
    ot_id = db.Column(db.Integer, db.ForeignKey("orden_trabajo.id"))
    metodo_pago = db.Column(db.String(30))
    tipo_comprobante = db.Column(db.String(10), default="X")
    link_comprobante = db.Column(db.String(300))
    condicion_id = db.Column(db.Integer, db.ForeignKey("condicion_pago.id"))
    bruto_cobrado = db.Column(db.Float)       # lo que pagó el cliente, con el recargo
    neto_acreditado = db.Column(db.Float)     # lo que deposita la tarjeta
    fecha_acreditacion = db.Column(db.Date)   # cuándo cae en el banco
    # "ya lo miré y está bien así": el control del mes deja de reclamarla
    revisada = db.Column(db.Boolean, default=False, nullable=False)

    condicion = db.relationship("CondicionPago", back_populates="ventas")
    cliente = db.relationship("Cliente")
    ot = db.relationship("OrdenTrabajo", back_populates="ventas")
    items = db.relationship("VentaItem", back_populates="venta", cascade="all, delete-orphan")
    # Las partes del cobro. Las ventas viejas no tienen: su cobro está en las
    # tres columnas de acá arriba, que igual se siguen llenando con el resumen
    pagos = db.relationship("PagoVenta", back_populates="venta", cascade="all, delete-orphan",
                            order_by="PagoVenta.orden")

    @property
    def total(self):
        return sum(i.subtotal for i in self.items)

    @property
    def costo_total(self):
        return sum(i.subtotal_costo for i in self.items)

    @property
    def ganancia(self):
        """Lo que queda: lo que percibimos menos lo que costó.

        Con tarjeta, la comisión es un costo más de la venta.
        """
        return self.cobrado - self.costo_total

    @property
    def cobrado(self):
        """Lo que entra a la caja: el neto de la tarjeta, o el total si fue en mano."""
        return self.neto_acreditado if self.neto_acreditado is not None else self.total

    @property
    def costo_tarjeta(self):
        return (self.bruto_cobrado or self.total) - self.cobrado

    @property
    def acredita_otro_mes(self):
        """Las fechas en que entra plata de esta venta en un mes distinto al de la venta (tarjeta)."""
        from .services.cobros import partes_de
        return sorted({p["fecha"] for p in partes_de(self)
                       if p["fecha"] and f"{p['fecha']:%Y-%m}" != f"{self.fecha:%Y-%m}"})

    @property
    def detalle(self):
        """Qué se vendió: lo que decía la OT, o los renglones del mostrador."""
        if self.ot is not None and self.ot.detalle:
            return self.ot.detalle.strip()
        renglones = [i.descripcion or (i.repuesto.nombre if i.repuesto else "") for i in self.items]
        return " · ".join(r for r in renglones if r)


class MovimientoCaja(TimestampMixin, db.Model):
    """Lo que sale (y a veces entra) de la caja chica que maneja Iván.

    Lo que entra por ventas no se anota acá: sale solo de las partes de cobro
    que van a la caja, así que no hay que cargar dos veces lo mismo ni se puede
    olvidar. Acá van los gastos que Iván paga con esa plata, lo que se deposita
    en el banco, lo que se lleva un socio y la apertura del primer día.

    Esto no genera nada en Movimientos: un gasto del taller pide comprobante,
    CUIT, clasificación, neto e IVA, y eso se carga a mano. Son dos registros
    separados a propósito.
    """

    id = db.Column(db.Integer, primary_key=True)
    fecha = db.Column(db.Date, default=date.today, nullable=False, index=True)
    tipo = db.Column(db.String(20), nullable=False)
    monto = db.Column(db.Float, default=0, nullable=False)  # en los ajustes puede ser negativo
    concepto = db.Column(db.String(300))
    quien = db.Column(db.String(120))

    @property
    def signo(self):
        return MOVIMIENTOS_CAJA.get(self.tipo, {}).get("signo", -1)

    @property
    def contra_la_caja(self):
        """Cuánto le suma (o le resta) al saldo."""
        return (self.monto or 0) * self.signo

    @property
    def es_gasto(self):
        return MOVIMIENTOS_CAJA.get(self.tipo, {}).get("gasto", False)


class PagoVenta(db.Model):
    """Una parte del cobro de una venta.

    Muchos clientes pagan una parte en efectivo y otra con tarjeta. Cada parte
    tiene su forma de pago, así que su propia comisión y su propia fecha de
    acreditación: el efectivo está hoy y la tarjeta cae unos días después. Por
    eso cada parte deja su propio ingreso en la administración.
    """

    id = db.Column(db.Integer, primary_key=True)
    venta_id = db.Column(db.Integer, db.ForeignKey("venta.id"), nullable=False, index=True)
    condicion_id = db.Column(db.Integer, db.ForeignKey("condicion_pago.id"))
    orden = db.Column(db.Integer, default=0, nullable=False)
    bruto = db.Column(db.Float, default=0, nullable=False)   # lo que pagó el cliente en esta parte
    neto = db.Column(db.Float, default=0, nullable=False)    # lo que nos queda de esa parte
    fecha_acreditacion = db.Column(db.Date)
    # Se copia de la condición al cobrar: si mañana se cambia la configuración,
    # la plata que ya entró a la caja no se puede mudar al banco
    destino = db.Column(db.String(10), default=BANCO, nullable=False)

    venta = db.relationship("Venta", back_populates="pagos")
    condicion = db.relationship("CondicionPago")

    @property
    def costo_tarjeta(self):
        return (self.bruto or 0) - (self.neto or 0)

    @property
    def nombre(self):
        return self.condicion.nombre if self.condicion else "Sin forma de pago"


class VentaItem(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    venta_id = db.Column(db.Integer, db.ForeignKey("venta.id"), nullable=False)
    repuesto_id = db.Column(db.Integer, db.ForeignKey("repuesto.id"))
    descripcion = db.Column(db.String(300))
    cantidad = db.Column(db.Float, default=1, nullable=False)
    precio_unitario = db.Column(db.Float, default=0, nullable=False)
    costo_unitario = db.Column(db.Float, default=0)

    venta = db.relationship("Venta", back_populates="items")
    repuesto = db.relationship("Repuesto", back_populates="ventas")

    @property
    def subtotal(self):
        return (self.cantidad or 0) * (self.precio_unitario or 0)

    @property
    def subtotal_costo(self):
        return (self.cantidad or 0) * (self.costo_unitario or 0)
