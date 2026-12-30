"""Búsqueda «inteligente» en las listas: como uno escribe, no como está guardado.

- sin importar mayúsculas ni acentos: «distribucion» encuentra «Distribución»;
- cada palabra puede estar en cualquier lado y en cualquier orden: «gol frenos»;
- las palabras largas buscan su raíz, así «service» y «servicio» se encuentran entre sí,
  y «pastilla» encuentra «pastillas»;
- los números sin puntos ni espacios: «10000» encuentra «10.000 km» y «10000Km».
"""
import re

from ..extensions import sin_acentos


def normalizar(texto):
    t = sin_acentos(str(texto or "")).lower()
    t = re.sub(r"(?<=\d)[.,](?=\d{3}\b)", "", t)   # 10.000 → 10000
    t = re.sub(r"(?<=\d)(?=[a-z])|(?<=[a-z])(?=\d)", " ", t)  # 10000km → 10000 km
    return re.sub(r"[^a-z0-9ñ#]+", " ", t).strip()


def _raiz(palabra):
    """Las palabras largas se recortan: «servicio» y «service» quedan en «servi»."""
    if len(palabra) < 6 or palabra.isdigit():
        return palabra
    return palabra[:max(5, len(palabra) - 2)]


def palabras(consulta):
    return [_raiz(p) for p in normalizar(consulta).split()]


def coincide(buscadas, texto):
    """True si todas las palabras buscadas (ya pasadas por palabras()) aparecen en el texto."""
    t = normalizar(texto)
    return all(p in t for p in buscadas)
