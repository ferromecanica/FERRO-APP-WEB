"""Administración: la plata del taller. Gastos, aportes de los socios y cierre del mes.

Los ingresos por ventas y las compras de repuestos no se cargan acá: se toman de
lo que ya está en Ferro, para no anotar dos veces lo mismo.
"""
from datetime import date, datetime

from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import login_required

from ..extensions import db
from ..models import (
    CLASIFICACIONES,
    TIPOS_CAJA,
    CierreMensual,
    MovimientoAhorro,
    CierreSocio,
    CompromisoCierre,
    COMPROBANTES,
    TIPOS_CAPITAL,
    TIPOS_MOVIMIENTO_CONTABLE,
    AporteCapital,
    MovimientoCaja,
    MovimientoContable,
    Socio,
    Venta,
)
from ..services import caja
from ..services import cierre as calculo
from ..services import contable
from ..services import performance
from ..services import reporte
from ..validaciones import formatear_cuit, numero_ar

bp = Blueprint("contable", __name__)

MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio",
         "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre"]


@bp.before_request
@login_required
def _requiere_login():
    pass


def mes_lindo(mes):
    """'2026-08' → 'agosto de 2026'."""
    try:
        anio, numero = mes.split("-")
        return f"{MESES[int(numero) - 1]} de {anio}"
    except (ValueError, IndexError, AttributeError):
        return mes or "—"


SIN_CLASIFICAR = "Sin clasificar"
MESES_DE_HISTORIAL = 3   # cuántos meses anteriores se muestran al lado de los números del mes


def mes_corto(mes):
    """'2026-08' → 'Ago 2026', para los encabezados de una tabla."""
    try:
        anio, numero = mes.split("-")
        return f"{MESES[int(numero) - 1][:3].capitalize()} {anio}"
    except (ValueError, IndexError, AttributeError):
        return mes or "—"


def _historial(mes, socios):
    """Los cierres anteriores a ese mes, con su resultado y lo que cobró cada socio.

    Va en la circular al lado de los números del mes: un resultado suelto no dice
    si fue un buen mes o uno flojo; con los tres anteriores al lado, sí.
    """
    anteriores = (CierreMensual.query.filter(CierreMensual.mes < mes)
                  .order_by(CierreMensual.mes.desc()).limit(MESES_DE_HISTORIAL).all())
    return [{
        "mes": viejo.mes, "etiqueta": mes_corto(viejo.mes), "resultado": viejo.resultado,
        "sueldos": {f.socio_id: f.sueldo or 0 for f in viejo.socios},
    } for viejo in anteriores]


@bp.app_template_filter("mes_imputacion")
def _filtro_mes(valor):
    return mes_lindo(valor)


def _clasificaciones():
    """Las de siempre, más las que se hayan escrito a mano."""
    usadas = {c for (c,) in db.session.query(MovimientoContable.clasificacion).distinct() if c}
    return CLASIFICACIONES + sorted(usadas - set(CLASIFICACIONES))


def _meses_cargados():
    """Los meses que tienen movimientos, del más nuevo al más viejo."""
    meses = [m for (m,) in db.session.query(MovimientoContable.mes_imputacion).distinct().all() if m]
    actual = MovimientoContable.mes_de(date.today())
    return sorted(set(meses) | {actual}, reverse=True)


# ───────────────────────────────── Movimientos ──────────────────────────────


@bp.route("/")
def movimientos():
    mes = request.args.get("mes") or MovimientoContable.mes_de(date.today())
    tipo = request.args.get("tipo", "")
    q = request.args.get("q", "").strip()

    consulta = MovimientoContable.query.filter_by(mes_imputacion=mes)
    if tipo in TIPOS_MOVIMIENTO_CONTABLE:
        consulta = consulta.filter(MovimientoContable.tipo == tipo)
    if q:
        like = f"%{q}%"
        consulta = consulta.filter(db.or_(MovimientoContable.quien.ilike(like),
                                          MovimientoContable.concepto.ilike(like),
                                          MovimientoContable.clasificacion.ilike(like),
                                          MovimientoContable.nro_comprobante.ilike(like)))
    movs = consulta.order_by(MovimientoContable.fecha.desc(), MovimientoContable.id.desc()).all()

    # Los números del mes, con el mismo criterio del cierre: los ingresos cuentan si están cobrados
    del_mes = MovimientoContable.query.filter_by(mes_imputacion=mes).all()
    ingresos = sum(m.total for m in del_mes if m.tipo == "Ingreso" and m.cobrado)
    por_cobrar = sum(m.total for m in del_mes if m.tipo == "Ingreso" and not m.cobrado)
    egresos = sum(m.total for m in del_mes if m.tipo == "Egreso"
                  and m.comprobante != "Liquidación" and m.clasificacion != "Inversión de Capital")
    colchon = sum(m.total for m in del_mes if m.tipo == "Colchón")
    # Las clasificaciones que de verdad aparecen ese mes: no tiene sentido ofrecer
    # un filtro de algo que no está
    clasificaciones = sorted({m.clasificacion for m in del_mes if m.clasificacion}, key=str.lower)
    if any(not m.clasificacion for m in del_mes):
        clasificaciones.append(SIN_CLASIFICAR)
    return render_template(
        "contable/movimientos.html", movimientos=movs, mes=mes, meses=_meses_cargados(), tipo=tipo, q=q,
        tipos=TIPOS_MOVIMIENTO_CONTABLE, control=contable.control_del_mes(mes),
        clasificaciones=clasificaciones, sin_clasificar=SIN_CLASIFICAR,
        totales={"ingresos": ingresos, "por_cobrar": por_cobrar, "egresos": egresos, "colchon": colchon,
                 "resultado": ingresos - egresos + colchon},
    )


def _fecha(campo, defecto=None):
    try:
        return datetime.strptime(request.form.get(campo, ""), "%Y-%m-%d").date()
    except ValueError:
        return defecto


@bp.route("/nuevo", methods=["GET", "POST"])
@bp.route("/<int:id>/editar", methods=["GET", "POST"])
def form(id=None):
    mov = db.get_or_404(MovimientoContable, id) if id else MovimientoContable(
        fecha=date.today(), tipo="Egreso", comprobante="S/C", cobrado=True)
    if id and mov.automatico:
        flash("Este movimiento salió de una venta o de una compra: se edita en su pantalla.", "error")
        return redirect(url_for(".movimientos", mes=mov.mes_imputacion))

    if request.method == "POST":
        mov.fecha = _fecha("fecha", mov.fecha or date.today())
        mov.tipo = request.form.get("tipo") if request.form.get("tipo") in TIPOS_MOVIMIENTO_CONTABLE else "Egreso"
        mov.mes_imputacion = request.form.get("mes_imputacion") or MovimientoContable.mes_de(mov.fecha)
        mov.clasificacion = request.form.get("clasificacion") or None
        mov.comprobante = request.form.get("comprobante") or "S/C"
        mov.nro_comprobante = request.form.get("nro_comprobante", "").strip() or None
        mov.quien = request.form.get("quien", "").strip() or None
        mov.cuit = formatear_cuit(request.form.get("cuit", "")) or None
        mov.concepto = request.form.get("concepto", "").strip() or None
        for campo in ("neto", "iva", "percepciones", "no_gravado"):
            setattr(mov, campo, numero_ar(request.form.get(campo)) or 0)
        total = numero_ar(request.form.get("total"))
        mov.total = total if total is not None else (mov.neto + mov.iva + mov.percepciones + mov.no_gravado)
        mov.cobrado = mov.tipo != "Ingreso" or bool(request.form.get("cobrado"))

        if not mov.total:
            flash("Poné el importe del movimiento.", "error")
        elif not mov.concepto and not mov.quien:
            flash("Escribí al menos el concepto o de quién es.", "error")
        else:
            if not id:
                db.session.add(mov)
            db.session.commit()
            flash("Movimiento guardado." if id else "Movimiento registrado.", "ok")
            return redirect(url_for(".movimientos", mes=mov.mes_imputacion))

    return render_template("contable/form.html", m=mov, tipos=TIPOS_MOVIMIENTO_CONTABLE,
                           clasificaciones=_clasificaciones(), comprobantes=COMPROBANTES,
                           meses=_meses_cargados())


@bp.route("/<int:id>/eliminar", methods=["POST"])
def eliminar(id):
    mov = db.get_or_404(MovimientoContable, id)
    if mov.automatico:
        flash("Este movimiento sale de una venta o de una compra: no se borra desde acá.", "error")
        return redirect(url_for(".movimientos", mes=mov.mes_imputacion))
    mes = mov.mes_imputacion
    db.session.delete(mov)
    db.session.commit()
    flash("Movimiento eliminado.", "ok")
    return redirect(url_for(".movimientos", mes=mes))


@bp.route("/<int:id>/cobrado", methods=["POST"])
def cobrado(id):
    """Marca un ingreso como cobrado (o lo vuelve a dejar pendiente)."""
    mov = db.get_or_404(MovimientoContable, id)
    mov.cobrado = request.form.get("cobrado") == "1"
    db.session.commit()
    return redirect(url_for(".movimientos", mes=mov.mes_imputacion) + f"#mov-{mov.id}")


# ─────────────────────────────────── Capital ────────────────────────────────


@bp.route("/performance")
def performance_():
    """Los números del taller en relojes y tortas."""
    return render_template("contable/performance.html", t=performance.tablero())


@bp.route("/ventas/<int:id>/ingreso", methods=["POST"])
def ingreso_de_venta(id):
    """Carga en la administración una venta del taller que había quedado afuera."""
    venta = db.get_or_404(Venta, id)
    if contable.ingreso_de(venta) is not None:
        flash("Esa venta ya tiene su ingreso cargado.", "info")
    elif not venta.total:
        flash("Esa venta es de $0: no genera ingreso.", "error")
    else:
        mov = contable.registrar_venta(venta)
        db.session.commit()
        flash(f"Ingreso cargado: {mov.quien} · ${mov.total:,.0f}".replace(",", ".") + ".", "ok")
    return redirect(url_for(".movimientos", mes=MovimientoContable.mes_de(venta.fecha)))


def _mes_de_venta(venta):
    return MovimientoContable.mes_de(venta.fecha_acreditacion or venta.fecha)


@bp.route("/ventas/<int:id>/revisada", methods=["POST"])
def revisar_venta(id):
    """Da por revisada (o vuelve a reclamar) una venta que el control marcaba."""
    venta = db.get_or_404(Venta, id)
    venta.revisada = request.form.get("revisada") == "1"
    db.session.commit()
    flash("Listo, no te la reclamo más." if venta.revisada
          else "Vuelve a entrar en el control del mes.", "ok")
    return redirect(url_for(".movimientos", mes=_mes_de_venta(venta)))


@bp.route("/ventas/<int:id>/emparejar", methods=["POST"])
def emparejar_venta(id):
    """Dice que un ingreso cargado a mano es el de esta venta, aunque el importe no coincida."""
    venta = db.get_or_404(Venta, id)
    mov = db.session.get(MovimientoContable, request.form.get("movimiento_id", type=int) or 0)
    if mov is None or mov.tipo != "Ingreso":
        flash("Elegí el ingreso que corresponde a esa venta.", "error")
    elif mov.venta_id or mov.venta_conciliada_id:
        flash("Ese ingreso ya está enganchado a otra venta.", "error")
    else:
        mov.venta_conciliada = venta
        db.session.commit()
        diferencia = venta.cobrado - mov.total
        aviso = f"Emparejado con {mov.concepto or mov.quien}"
        if abs(diferencia) >= 1:
            aviso += f", con ${abs(diferencia):,.0f} de diferencia".replace(",", ".")
        flash(aviso + ".", "ok")
    return redirect(url_for(".movimientos", mes=_mes_de_venta(venta)))


@bp.route("/movimientos/<int:id>/desemparejar", methods=["POST"])
def desemparejar(id):
    """Deshace el emparejado a mano: el ingreso y su venta vuelven al control."""
    mov = db.get_or_404(MovimientoContable, id)
    mov.venta_conciliada = None
    db.session.commit()
    flash("Se deshizo el emparejado.", "ok")
    return redirect(url_for(".movimientos", mes=mov.mes_imputacion))


@bp.route("/caja")
def caja_chica():
    """El extracto de la caja de Iván: lo que entró en efectivo y lo que salió.

    Los meses van uno abajo del otro y se despliegan: así se compara con el de
    antes sin tener que ir y volver eligiéndolos de a uno.
    """
    meses = caja.por_mes()
    cerrados = {c.mes for c in CierreMensual.query.all() if c.cerrado}
    abierto = request.args.get("mes") or MovimientoContable.mes_de(date.today())
    return render_template("contable/caja.html", meses=meses, saldo=caja.saldo(),
                           abierto=abierto, cerrados=cerrados, tipos=TIPOS_CAJA, hoy=date.today())


def _mes_cerrado(mes):
    """Un mes ya cerrado no se toca: los números del cierre salieron de ahí."""
    cierre = CierreMensual.query.filter_by(mes=mes).first()
    return cierre is not None and cierre.cerrado


@bp.route("/caja/nuevo", methods=["POST"])
def caja_nuevo():
    tipo = request.form.get("tipo")
    monto = numero_ar(request.form.get("monto"))
    if tipo not in TIPOS_CAJA:
        flash("Elegí si es un gasto o un ajuste.", "error")
    elif not monto:
        flash("Poné cuánta plata.", "error")
    else:
        m = caja.anotar(tipo, monto, fecha=_fecha("fecha", date.today()),
                        concepto=request.form.get("concepto", "").strip() or None)
        db.session.commit()
        aviso = f"{m.tipo}: ${abs(m.monto):,.0f}".replace(",", ".")
        flash(aviso + ". Acordate de cargarlo también en Movimientos." if m.es_gasto else aviso + ".", "ok")
        mes = MovimientoContable.mes_de(m.fecha)
        return redirect(url_for(".caja_chica", mes=mes) + f"#mes-{mes}")
    return redirect(url_for(".caja_chica"))


@bp.route("/caja/<int:id>/editar", methods=["POST"])
def caja_editar(id):
    m = db.get_or_404(MovimientoCaja, id)
    mes = MovimientoContable.mes_de(m.fecha)
    tipo = request.form.get("tipo")
    monto = numero_ar(request.form.get("monto"))
    fecha = _fecha("fecha", m.fecha)
    destino = MovimientoContable.mes_de(fecha)
    if _mes_cerrado(mes) or _mes_cerrado(destino):
        # Se mira el mes de antes y el nuevo: no se puede sacar de un mes cerrado
        # ni meter una fila nueva adentro de uno
        flash(f"{mes_lindo(mes if _mes_cerrado(mes) else destino)} ya está cerrado: ese movimiento no se toca.", "error")
    elif tipo not in TIPOS_CAJA:
        flash("Elegí si es un gasto o un ajuste.", "error")
    elif not monto:
        flash("Poné cuánta plata.", "error")
    else:
        caja.editar(m, tipo, monto, fecha, concepto=request.form.get("concepto", "").strip() or None)
        db.session.commit()
        flash("Movimiento de caja corregido.", "ok")
        mes = destino
    return redirect(url_for(".caja_chica", mes=mes) + f"#mes-{mes}")


@bp.route("/caja/<int:id>/eliminar", methods=["POST"])
def caja_eliminar(id):
    m = db.get_or_404(MovimientoCaja, id)
    mes = MovimientoContable.mes_de(m.fecha)
    if _mes_cerrado(mes):
        flash(f"{mes_lindo(mes)} ya está cerrado: ese movimiento no se toca.", "error")
    else:
        caja.borrar(m)
        db.session.commit()
        flash("Movimiento de caja eliminado.", "ok")
    return redirect(url_for(".caja_chica", mes=mes) + f"#mes-{mes}")


@bp.route("/capital")
def capital():
    aportes = AporteCapital.query.order_by(AporteCapital.fecha.desc(), AporteCapital.id.desc()).all()
    socios = Socio.query.order_by(Socio.orden, Socio.nombre).all()
    return render_template("contable/capital.html", aportes=aportes, socios=socios, hoy=date.today(),
                           tipos=TIPOS_CAPITAL,
                           total_pesos=sum(a.pesos_con_signo for a in aportes),
                           total_usd=sum(a.usd_con_signo for a in aportes))


@bp.route("/capital/nuevo", methods=["POST"])
def capital_nuevo():
    socio = db.session.get(Socio, request.form.get("socio_id", type=int) or 0)
    pesos = numero_ar(request.form.get("pesos"))
    cotizacion = numero_ar(request.form.get("cotizacion"))
    if socio is None or not pesos:
        flash("Elegí el socio y poné el monto.", "error")
    else:
        db.session.add(AporteCapital(
            fecha=_fecha("fecha", date.today()), socio=socio, pesos=pesos, cotizacion=cotizacion,
            tipo=request.form.get("tipo") if request.form.get("tipo") in TIPOS_CAPITAL else TIPOS_CAPITAL[0],
            notas=request.form.get("notas", "").strip() or None))
        db.session.commit()
        flash("Aporte registrado.", "ok")
    return redirect(url_for(".capital"))


@bp.route("/capital/<int:id>/eliminar", methods=["POST"])
def capital_eliminar(id):
    aporte = db.get_or_404(AporteCapital, id)
    db.session.delete(aporte)
    db.session.commit()
    flash("Aporte eliminado.", "ok")
    return redirect(url_for(".capital"))


# ─────────────────────────────────── Ahorro ─────────────────────────────────


def _saldos_ahorro(movs=None):
    movs = MovimientoAhorro.query.all() if movs is None else movs
    return {"total_pesos": round(sum(m.pesos_con_signo for m in movs), 2),
            "en_dolares": round(sum(m.usd_con_signo for m in movs), 2),
            "en_pesos": round(sum(m.efecto_pesos for m in movs), 2)}


@bp.route("/ahorro")
def ahorro():
    """Lo apartado en los cierres, lo pasado a dólares y lo que se sacó."""
    movs = MovimientoAhorro.query.order_by(MovimientoAhorro.fecha.desc(), MovimientoAhorro.id.desc()).all()
    return render_template("contable/ahorro.html", movs=movs, hoy=date.today(),
                           mes_actual=MovimientoContable.mes_de(date.today()), **_saldos_ahorro(movs))


def _tres_datos(pesos, usd, cotizacion):
    """Con dos de los tres (pesos, dólares, cotización) sale el que falta. Devuelve los tres o None."""
    if pesos and cotizacion and not usd:
        usd = round(pesos / cotizacion, 2)
    elif usd and cotizacion and not pesos:
        pesos = round(usd * cotizacion, 2)
    elif pesos and usd and not cotizacion:
        cotizacion = round(pesos / usd, 2)
    if not (pesos and usd and cotizacion) or min(pesos, usd, cotizacion) <= 0:
        return None
    return pesos, usd, cotizacion


@bp.route("/ahorro/comprar", methods=["POST"])
def ahorro_comprar():
    """Pasar pesos ahorrados a dólares: cuántos pesos y a qué cotización (o cuántos dólares)."""
    datos = _tres_datos(numero_ar(request.form.get("pesos")), numero_ar(request.form.get("usd")),
                        numero_ar(request.form.get("cotizacion")))
    disponible = _saldos_ahorro()["en_pesos"]
    if datos is None:
        flash("Poné dos de estos tres: los pesos que usaste, los dólares que compraste o la cotización.", "error")
    elif datos[0] > disponible + 0.5:
        miles = lambda n: f"{n:,.0f}".replace(",", ".")
        flash(f"No alcanza: en el ahorro hay ${miles(disponible)} en pesos y querés usar ${miles(datos[0])}.", "error")
    else:
        pesos, usd, cotizacion = datos
        db.session.add(MovimientoAhorro(
            fecha=_fecha("fecha", date.today()), tipo="Compra", pesos=pesos, usd=usd, cotizacion=cotizacion,
            destino=request.form.get("destino", "").strip()[:60] or None,
            notas=request.form.get("notas", "").strip()[:300] or None))
        db.session.commit()
        a = lambda n, d=2: f"{n:,.{d}f}".replace(",", "X").replace(".", ",").replace("X", ".")
        flash(f"Compra anotada: USD {a(usd)} a ${a(cotizacion)} (${a(pesos, 0)} en pesos).", "ok")
    return redirect(url_for(".ahorro"))


@bp.route("/ahorro/retiro", methods=["POST"])
def ahorro_retiro():
    """Usar parte del ahorro: entra al mes elegido como plata que no es venta (igual que el colchón)."""
    pesos = numero_ar(request.form.get("pesos"))
    usd = numero_ar(request.form.get("usd"))
    cotizacion = numero_ar(request.form.get("cotizacion"))
    if not pesos and usd and cotizacion:
        pesos = round(usd * cotizacion, 2)
    mes = request.form.get("mes") or MovimientoContable.mes_de(date.today())
    saldos = _saldos_ahorro()
    if not pesos or pesos <= 0:
        flash("Poné cuánto se saca, en pesos (o los dólares y la cotización a la que se vendieron).", "error")
    elif usd and usd > saldos["en_dolares"] + 0.005:
        flash(f"No alcanza: en el ahorro hay USD {saldos['en_dolares']:,.2f}.".replace(",", "X").replace(".", ",").replace("X", "."), "error")
    elif not usd and pesos > saldos["en_pesos"] + 0.5:
        flash(f"No alcanza: en el ahorro hay ${saldos['en_pesos']:,.0f} en pesos.".replace(",", "."), "error")
    elif _mes_cerrado(mes):
        flash(f"{mes_lindo(mes)} ya está cerrado: el retiro tiene que entrar en un mes abierto.", "error")
    else:
        fecha = _fecha("fecha", date.today())
        notas = request.form.get("notas", "").strip()[:300] or None
        entra = MovimientoContable(fecha=fecha, tipo="Colchón", mes_imputacion=mes, clasificacion="Retiro de ahorro",
                                   comprobante="S/C", concepto="Retiro de ahorro" + (f": {notas}" if notas else ""),
                                   total=pesos)
        db.session.add(entra)
        db.session.add(MovimientoAhorro(fecha=fecha, tipo="Retiro", pesos=pesos, usd=usd or None,
                                        cotizacion=cotizacion if usd else None, notas=notas, movimiento=entra,
                                        destino=request.form.get("destino", "").strip()[:60] or None))
        db.session.commit()
        flash(f"Retiro anotado: entra a {mes_lindo(mes)} como plata que no es venta.", "ok")
    return redirect(url_for(".ahorro"))


@bp.route("/ahorro/<int:id>/eliminar", methods=["POST"])
def ahorro_eliminar(id):
    """Retiros y compras de dólares. Un aporte es parte de su cierre (se borra reabriendo ese mes)."""
    mov = db.get_or_404(MovimientoAhorro, id)
    if mov.compra:
        db.session.delete(mov)
        db.session.commit()
        flash("Compra de dólares eliminada.", "ok")
    elif not mov.retiro:
        flash("Ese aporte salió de un cierre: para sacarlo, reabrí ese mes.", "error")
    elif mov.movimiento is not None and _mes_cerrado(mov.movimiento.mes_imputacion):
        flash("El mes al que entró ese retiro ya está cerrado.", "error")
    else:
        if mov.movimiento is not None:
            db.session.delete(mov.movimiento)
        db.session.delete(mov)
        db.session.commit()
        flash("Retiro eliminado.", "ok")
    return redirect(url_for(".ahorro"))


# ───────────────────────────────── Cierre mensual ───────────────────────────


@bp.route("/cierres")
def cierres():
    """Todos los meses: los cerrados, con sus números, y el que está en curso."""
    cerrados = {c.mes: c for c in CierreMensual.query.order_by(CierreMensual.mes.desc()).all()}
    meses = sorted(set(_meses_cargados()) | set(cerrados), reverse=True)
    filas = []
    for mes in meses:
        c = cerrados.get(mes)
        # Un mes abierto (aunque tenga borrador) muestra la cuenta al día: el borrador
        # guarda los números del momento en que se guardó y después entran más ventas
        filas.append({"mes": mes, "cierre": c,
                      "numeros": calculo.numeros_del_mes(mes) if c is None or not c.cerrado else None})
    return render_template("contable/cierres.html", filas=filas)


@bp.route("/cierres/<mes>", methods=["GET", "POST"])
def cierre(mes):
    guardado = CierreMensual.query.filter_by(mes=mes).first()
    socios = Socio.query.order_by(Socio.orden, Socio.nombre).all()
    if request.method == "POST" and not socios:
        flash("Cargá los socios en Configuración antes de cerrar un mes.", "error")
        return redirect(url_for("dashboard.configuracion") + "#socios")

    if request.method == "POST":
        accion = request.form.get("accion")
        if accion == "reabrir" and guardado is not None:
            # Si con el ahorro de este mes ya se compraron dólares, sacar el aporte dejaría pesos en negativo
            aportado = sum(m.efecto_pesos for m in guardado.ahorros)
            if aportado and _saldos_ahorro()["en_pesos"] - aportado < -0.5:
                flash("No se puede reabrir: con el ahorro de este mes ya se compraron dólares. "
                      "Borrá primero esa compra en Administración → Ahorro.", "error")
                return redirect(url_for(".cierre", mes=mes))
            # Se borra lo que generó el cierre, pero el reparto queda como borrador (ahorro,
            # colchón, porcentajes, sueldos…): si no, al volver todo aparecía «sin repartir»
            calculo.limpiar_generado(guardado)
            guardado.estado = "Abierto"
            db.session.commit()
            flash(f"{mes_lindo(mes)} quedó abierto de nuevo: se borraron los sueldos y el colchón que había generado. "
                  "El reparto quedó como borrador, como lo tenías.", "ok")
            return redirect(url_for(".cierre", mes=mes))

        pct_repago = numero_ar(request.form.get("pct_repago"))
        pct_ganancia = numero_ar(request.form.get("pct_ganancia"))
        propuesta = calculo.calcular(mes, socios, numero_ar(request.form.get("colchon_objetivo")),
                                     None if pct_repago is None else pct_repago / 100,
                                     None if pct_ganancia is None else pct_ganancia / 100,
                                     numero_ar(request.form.get("ahorro")))
        c = guardado or CierreMensual(mes=mes)
        # "Recalcular" vuelve a la propuesta; lo demás respeta lo que haya escrito
        recalcula = accion == "recalcular"
        c.modo = "Automático" if recalcula else ("Manual" if request.form.get("modo") == "Manual" else "Automático")
        c.pct_repago = None if pct_repago is None else pct_repago / 100
        c.pct_ganancia = None if pct_ganancia is None else pct_ganancia / 100
        c.cotizacion = numero_ar(request.form.get("cotizacion"))
        c.fecha_cierre = _fecha("fecha_cierre", date.today())
        c.notas = request.form.get("notas", "").strip() or None
        c.observaciones = request.form.get("observaciones", "").strip() or None
        c.caja_chica = numero_ar(request.form.get("caja_chica"))
        c.banco = numero_ar(request.form.get("banco"))
        _guardar_compromisos(c)
        c.ingresos, c.egresos = propuesta["ingresos"], propuesta["egresos"]
        c.colchon_entrante = propuesta["colchon_entrante"]
        c.ahorro = propuesta["ahorro"]
        if guardado is None:
            db.session.add(c)
        else:
            calculo.limpiar_generado(c)
            for fila in list(c.socios):
                db.session.delete(fila)
            c.socios = []
        db.session.flush()

        repago = ganancia = 0
        for fila in propuesta["reparto"]:
            s = fila["socio"]
            if c.modo == "Manual" and not recalcula:
                sueldo = numero_ar(request.form.get(f"sueldo_{s.id}")) or 0
                suyo_repago = numero_ar(request.form.get(f"repago_{s.id}")) or 0
                suya_ganancia = numero_ar(request.form.get(f"ganancia_{s.id}")) or 0
            else:
                sueldo, suyo_repago, suya_ganancia = fila["sueldo"], fila["repago"], fila["ganancia"]
            repago += suyo_repago
            ganancia += suya_ganancia
            db.session.add(CierreSocio(cierre=c, socio=s, sueldo=sueldo, repago=suyo_repago, ganancia=suya_ganancia))
        c.repago, c.ganancia = repago, ganancia
        db.session.flush()

        # El colchón es el que se escribió: queda exacto
        c.colchon = propuesta["colchon"]

        falta = calculo.sin_repartir(c)
        if accion == "cerrar" and abs(falta) >= 1:
            # Para cerrar, todo tiene que estar repartido: se guarda como borrador y se avisa
            c.estado = "Abierto"
            db.session.commit()
            plata = lambda n: f"{n:,.0f}".replace(",", ".")
            que = (f"Quedan ${plata(falta)} sin repartir" if falta > 0
                   else f"Te pasaste ${plata(-falta)} de lo que hay")
            flash(f"{que}. Para cerrar el mes tiene que quedar en $ 0: pasalo al ahorro o al colchón, "
                  "o cambiá los porcentajes de repago y ganancia. Lo demás quedó guardado como borrador.", "error")
            return redirect(url_for(".cierre", mes=mes))

        if accion == "cerrar":
            c.estado = "Cerrado"
            calculo.generar_movimientos(c, calculo.mes_siguiente(mes))
            db.session.commit()
            ahorro = f" Se apartaron {(c.ahorro or 0):,.0f} de ahorro.".replace(",", ".") if c.ahorro else ""
            flash(f"{mes_lindo(mes)} cerrado. Quedaron las liquidaciones de sueldo y el colchón "
                  f"de {(c.colchon or 0):,.0f} para el mes que viene.".replace(",", ".") + ahorro, "ok")
            # Y la circular definitiva: tiene el mismo nombre que la preliminar, así que la reemplaza en Drive
            if reporte.configurado():
                _armar_circular(c, mes)
        else:
            c.estado = "Abierto"
            db.session.commit()
            if accion != "circular":
                flash("Números recalculados." if recalcula else "Borrador guardado.", "ok")
        if accion == "circular":
            # Primero se guarda lo que se escribió y recién después se arma el PDF,
            # así la circular sale con los cambios que se acaban de hacer
            _armar_circular(c, mes)
        return redirect(url_for(".cierre", mes=mes))

    objetivo = numero_ar(request.args.get("colchon_objetivo"))
    if objetivo is None and guardado is not None:
        objetivo = guardado.colchon
    # El ahorro viene propuesto con el del último cierre: se decide mes a mes, pero suele repetirse
    if guardado is not None:
        ahorro = guardado.ahorro
    else:
        anterior = (CierreMensual.query.filter(CierreMensual.mes < mes, CierreMensual.estado == "Cerrado")
                    .order_by(CierreMensual.mes.desc()).first())
        ahorro = anterior.ahorro if anterior else 0
    propuesta = calculo.calcular(mes, socios, objetivo,
                                 guardado.pct_repago if guardado else None,
                                 guardado.pct_ganancia if guardado else None, ahorro)
    # Si hay un borrador guardado, se muestra lo que quedó guardado, no el cálculo
    if guardado is not None and guardado.socios:
        por_socio = {f.socio_id: f for f in guardado.socios}
        filas = [{"socio": s, "sueldo": (por_socio[s.id].sueldo if s.id in por_socio else 0),
                  "repago": (por_socio[s.id].repago if s.id in por_socio else 0),
                  "ganancia": (por_socio[s.id].ganancia if s.id in por_socio else 0)} for s in socios]
    else:
        filas = propuesta["reparto"]
    # La cuenta del panel sale de lo que se muestra en la tabla (un borrador a mano
    # tiene sus propios números, no los de la propuesta)
    cuenta = {k: sum(f[k] or 0 for f in filas) for k in ("sueldo", "repago", "ganancia")}
    cuenta["sin_repartir"] = round(propuesta["disponible"] - propuesta["ahorro"] - propuesta["colchon"]
                                   - cuenta["sueldo"] - cuenta["repago"] - cuenta["ganancia"], 2)
    return render_template("contable/cierre.html", mes=mes, c=guardado, p=propuesta, filas=filas, cuenta=cuenta,
                           socios=socios, hoy=date.today(), siguiente=calculo.mes_siguiente(mes),
                           reportes_configurados=reporte.configurado())


def _guardar_compromisos(c):
    """Los compromisos del mes que viene, que justifican cuánto colchón dejar."""
    for viejo in list(c.compromisos):
        db.session.delete(viejo)
    c.compromisos = []
    conceptos = request.form.getlist("compromiso_concepto")
    totales = request.form.getlist("compromiso_total")
    dejar = request.form.getlist("compromiso_dejar")
    for i, concepto in enumerate(conceptos):
        concepto = concepto.strip()
        if not concepto:
            continue
        db.session.add(CompromisoCierre(
            cierre=c, concepto=concepto[:120],
            total=numero_ar(totales[i] if i < len(totales) else None) or 0,
            a_dejar=numero_ar(dejar[i] if i < len(dejar) else None) or 0))


@bp.route("/cierres/<mes>/circular", methods=["POST"])
def circular(mes):
    """Arma la circular en PDF para compartir con el equipo (sirve con el mes abierto)."""
    c = CierreMensual.query.filter_by(mes=mes).first()
    if c is None:
        flash("Guardá primero el borrador del cierre.", "error")
    else:
        _armar_circular(c, mes)
    return redirect(url_for(".cierre", mes=mes))


def _ahorro_acumulado(c):
    """Lo que hay ahorrado, para la circular. Con el mes abierto, el de este mes todavía no está anotado."""
    saldos = _saldos_ahorro()
    pesos = saldos["en_pesos"] + (0 if c.cerrado else (c.ahorro or 0))
    if not pesos and not saldos["en_dolares"]:
        return None
    return {"pesos": pesos, "dolares": saldos["en_dolares"]}


def _armar_circular(c, mes):
    """Arma la circular del mes y la deja en Drive. Avisa por flash cómo salió.

    Se llama desde el botón del formulario, después de guardar el borrador: si
    generara con lo que había guardado antes, los cambios recién hechos no
    saldrían en el PDF y parecería que el botón no hace nada.
    """
    if not c.cerrado:  # mes abierto: los totales se recalculan, si no la circular miente
        n = calculo.numeros_del_mes(mes)
        c.ingresos, c.egresos, c.colchon_entrante = n["ingresos"], n["egresos"], n["colchon_entrante"]

    movs = MovimientoContable.query.filter_by(mes_imputacion=mes).order_by(
        MovimientoContable.fecha.desc()).all()
    egresos = []
    for m in movs:
        if m.tipo != "Egreso" or m.comprobante == "Liquidación" or m.clasificacion == "Inversión de Capital":
            continue
        grupo = next((g for g in egresos if g["nombre"] == (m.clasificacion or "Sin clasificar")), None)
        if grupo is None:
            grupo = {"nombre": m.clasificacion or "Sin clasificar", "movimientos": [], "total": 0}
            egresos.append(grupo)
        grupo["movimientos"].append(m)
        grupo["total"] += m.total or 0

    socios = Socio.query.order_by(Socio.orden, Socio.nombre).all()
    total_salarios = sum(s.sueldo_base or 0 for s in socios)
    incidencias = " - ".join(
        f"{s.nombre}: {(s.sueldo_base or 0) / total_salarios:.1%}".replace(".", ",") for s in socios
    ) if total_salarios else ""
    porcentajes = {f.socio_id: f"{(f.sueldo or 0) / (f.socio.sueldo_base or 1):.1%}".replace(".", ",")
                   for f in c.socios}

    if c.numero is None:
        c.numero = CierreMensual.query.filter(CierreMensual.mes <= mes).count()
    try:
        reporte.generar_circular(c, {
            "mes_largo": mes_lindo(mes),
            "ingresos": [m for m in movs if m.tipo == "Ingreso"],
            "colchon_entrante": [m for m in movs if m.tipo == "Colchón"],
            "egresos": egresos, "socios": socios, "total_salarios": total_salarios,
            "incidencias": incidencias, "porcentajes": porcentajes,
            "historial": _historial(mes, socios),
            "ahorro_acumulado": _ahorro_acumulado(c),
        })
        db.session.commit()
        flash("Circular generada en Drive." + ("" if c.cerrado else " Dice PRELIMINAR porque el mes está abierto."), "ok")
    except reporte.ErrorReporte as e:
        db.session.rollback()
        flash(str(e), "error")
