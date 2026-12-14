"""Qué puede hacer un usuario con rol MEC (el mecánico del taller).

Está todo cerrado salvo lo de esta lista. Así, una pantalla nueva nace cerrada
para él aunque nos olvidemos de pensarlo, y escribir la dirección a mano no
sirve de nada.

Ojo al agregar algo: lo que se habilite no puede mostrar costos, precios ni
totales. tests/test_mecanico.py recorre todo esto y busca signos pesos.
"""
from flask import abort, flash, redirect, request, url_for
from flask_login import current_user

PERMITIDO_MEC = {
    "static", "service_worker", "auth.login", "auth.logout",
    # la vista del celular, que no muestra plata en ningún lado
    "movil.inicio", "movil.ot", "movil.repuesto_agregar", "movil.stock", "movil.turnos",
    "movil.vehiculos", "movil.vehiculo", "movil.clientes", "movil.cliente", "movil.comprar", "movil.comprar_nuevo",
    # lo que carga en una OT (borrar y corregir queda para Iván y Lucio)
    "ot.tarea_agregar", "ot.horas_agregar", "ot.foto_subir", "ot.foto_editar",
}


def limitar_mecanico():
    """Corre antes de cada pedido: frena al MEC en lo que no tiene habilitado."""
    if not current_user.is_authenticated or not current_user.es_mec:
        return None
    if request.endpoint is None or request.endpoint in PERMITIDO_MEC:
        return None  # sin endpoint es una dirección que no existe: sigue y da 404
    if request.method not in ("GET", "HEAD"):
        abort(403)
    if request.endpoint != "dashboard.index":  # el Tablero es donde cae al ingresar: ahí no se avisa
        flash("Esa pantalla no está habilitada para tu usuario.", "info")
    return redirect(url_for("movil.inicio"))
