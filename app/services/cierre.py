"""El cierre mensual: la cuenta de cómo se reparte la plata del mes.

  resultado  = ingresos cobrados − egresos (sin sueldos ni capital) + colchón que entra

De ahí sale primero el ahorro (lo que se aparta y no vuelve: si el mes viene
flojo, se cobra un poco menos), después el colchón que se quiere dejar para el
mes siguiente (los dos los fija quien cierra), y lo que queda se reparte en sueldos: los dos socios cobran **el mismo porcentaje de su
sueldo base**, con tope en el base. (Así salieron los seis cierres reales: 70,5 %
en agosto, 100 % en junio, 10,8 % en abril.)

Si después de pagar los sueldos completos todavía sobra, ese remanente va a
repago de capital y ganancia de socios: de entrada 40 % y 30 % con deuda de
capital (0 % y 50 % sin deuda), y quien cierra los ajusta. Lo que no va a
ninguno de los dos queda **sin repartir**: para cerrar el mes tiene que quedar
en cero (se pasa al ahorro, al colchón o se suben los porcentajes). El repago va proporcional a lo que puso
cada socio (medido en dólares) y la ganancia según su participación.
"""
from ..extensions import db
from ..models import CierreMensual, MovimientoContable, Socio

PORCENTAJES = {
    "con_deuda": {"repago": 0.40, "ganancia": 0.30},
    "sin_deuda": {"repago": 0.00, "ganancia": 0.50},
}


def numeros_del_mes(mes):
    """Ingresos cobrados, egresos y colchón entrante de un mes."""
    movs = MovimientoContable.query.filter_by(mes_imputacion=mes).all()
    return {
        "ingresos": sum(m.total for m in movs if m.tipo == "Ingreso" and m.cobrado),
        "sin_cobrar": sum(m.total for m in movs if m.tipo == "Ingreso" and not m.cobrado),
        "egresos": sum(m.total for m in movs if m.tipo == "Egreso"
                       and m.comprobante != "Liquidación" and m.clasificacion != "Inversión de Capital"),
        "colchon_entrante": sum(m.total for m in movs if m.tipo == "Colchón"),
    }


def calcular(mes, socios=None, colchon_objetivo=None, pct_repago=None, pct_ganancia=None, ahorro=None):
    """La propuesta de cierre del mes, socio por socio. No toca nada.

    colchon_objetivo: cuánto se quiere dejar guardado para el mes siguiente. Si no
    se dice nada, se pagan los sueldos hasta donde alcance y el resto se reparte.
    pct_repago / pct_ganancia: cómo partir lo que sobra (0 a 1). Si no se dicen,
    salen de la regla de siempre según haya o no deuda de capital.
    ahorro: cuánto se aparta para ahorrar. Va antes que el colchón y los sueldos.
    """
    socios = socios or Socio.query.order_by(Socio.orden, Socio.nombre).all()
    n = numeros_del_mes(mes)
    resultado = n["ingresos"] - n["egresos"] + n["colchon_entrante"]
    disponible = max(resultado, 0)

    # El ahorro y el colchón quedan como se escribieron; si se pasan de lo que hay,
    # lo dice el «sin repartir» en negativo
    ahorro = round(max(ahorro or 0, 0), 2)
    apartado = round(max(colchon_objetivo or 0, 0), 2)
    para_sueldos = max(disponible - ahorro - apartado, 0)

    # Los dos cobran el mismo porcentaje de su sueldo base, hasta el tope
    bases = sum(s.sueldo_base or 0 for s in socios)
    proporcion = min(1.0, para_sueldos / bases) if bases else 0.0
    reparto = [{"socio": s, "sueldo": round((s.sueldo_base or 0) * proporcion, 2),
                "repago": 0.0, "ganancia": 0.0} for s in socios]
    sueldos = sum(f["sueldo"] for f in reparto)

    remanente = max(para_sueldos - sueldos, 0)
    deuda_usd = sum(s.capital_usd for s in socios)
    p = dict(PORCENTAJES["con_deuda" if deuda_usd > 0 else "sin_deuda"])
    if pct_repago is not None:
        p["repago"] = pct_repago
    if pct_ganancia is not None:
        p["ganancia"] = pct_ganancia
    repago = round(remanente * p["repago"], 2) if remanente > 0 else 0.0
    ganancia = round(remanente * p["ganancia"], 2) if remanente > 0 else 0.0
    colchon = apartado
    sin_repartir = round(disponible - ahorro - apartado - sueldos - repago - ganancia, 2)

    # El repago sigue a lo que puso cada uno; la ganancia, a la participación
    for fila in reparto:
        parte = (fila["socio"].capital_usd / deuda_usd) if deuda_usd > 0 else 0
        fila["repago"] = round(repago * parte, 2)
        fila["ganancia"] = round(ganancia * (fila["socio"].participacion or 0), 2)

    return dict(n, mes=mes, resultado=resultado, disponible=disponible, sueldos=sueldos,
                proporcion=proporcion, ahorro=ahorro, apartado=apartado, remanente=remanente, deuda_usd=deuda_usd,
                repago=repago, ganancia=ganancia, colchon=colchon, sin_repartir=sin_repartir,
                reparto=reparto, porcentajes=p)


def sin_repartir(cierre):
    """Lo que queda sin asignar en un cierre guardado (positivo: sobra; negativo: se pasó)."""
    disponible = max(cierre.resultado, 0)
    return round(disponible - (cierre.ahorro or 0) - (cierre.colchon or 0) - cierre.sueldos
                 - (cierre.repago or 0) - (cierre.ganancia or 0), 2)


def limpiar_generado(cierre):
    """Borra lo que había generado un cierre anterior (sueldos, devoluciones, colchón, ahorro)."""
    for mov in list(cierre.movimientos):
        db.session.delete(mov)
    for devolucion in list(cierre.devoluciones):
        db.session.delete(devolucion)
    for aporte in list(cierre.ahorros):
        db.session.delete(aporte)
    cierre.movimientos, cierre.devoluciones, cierre.ahorros = [], [], []


def generar_movimientos(cierre, mes_siguiente):
    """Después de cerrar: liquidaciones de sueldo, devoluciones de capital y el colchón."""
    from datetime import date

    from ..models import AporteCapital

    fecha = cierre.fecha_cierre or date.today()
    for fila in cierre.socios:
        if fila.sueldo:
            db.session.add(MovimientoContable(
                fecha=fecha, tipo="Egreso", mes_imputacion=cierre.mes, clasificacion="Sueldos",
                comprobante="Liquidación", quien=fila.socio.nombre,
                concepto=f"Sueldo de {fila.socio.nombre}", total=fila.sueldo, cierre=cierre))
        if fila.repago:
            db.session.add(AporteCapital(
                fecha=fecha, socio=fila.socio, tipo="Devolución de Capital", pesos=fila.repago,
                cotizacion=cierre.cotizacion, notas=f"Repago del cierre de {cierre.mes}", cierre=cierre))
            db.session.add(MovimientoContable(
                fecha=fecha, tipo="Egreso", mes_imputacion=cierre.mes, clasificacion="Inversión de Capital",
                comprobante="S/C", quien=fila.socio.nombre,
                concepto=f"Repago de capital a {fila.socio.nombre}", total=fila.repago, cierre=cierre))
        if fila.ganancia:
            db.session.add(MovimientoContable(
                fecha=fecha, tipo="Egreso", mes_imputacion=cierre.mes, clasificacion="Sueldos",
                comprobante="Liquidación", quien=fila.socio.nombre,
                concepto=f"Ganancia de {fila.socio.nombre}", total=fila.ganancia, cierre=cierre))
    if cierre.colchon:
        db.session.add(MovimientoContable(
            fecha=fecha, tipo="Colchón", mes_imputacion=mes_siguiente, clasificacion=None,
            comprobante="S/C", concepto=f"Colchón que viene de {cierre.mes}",
            total=cierre.colchon, cierre=cierre))
    if cierre.ahorro:
        from ..models import MovimientoAhorro
        db.session.add(MovimientoContable(
            fecha=fecha, tipo="Ahorro", mes_imputacion=cierre.mes, clasificacion="Ahorro",
            comprobante="S/C", concepto=f"Ahorro del cierre de {cierre.mes}",
            total=cierre.ahorro, cierre=cierre))
        db.session.add(MovimientoAhorro(fecha=fecha, tipo="Aporte", pesos=cierre.ahorro, cierre=cierre,
                                        notas=f"Ahorro del cierre de {cierre.mes}"))


def mes_siguiente(mes):
    anio, numero = (int(x) for x in mes.split("-"))
    return f"{anio + 1}-01" if numero == 12 else f"{anio}-{numero + 1:02d}"
