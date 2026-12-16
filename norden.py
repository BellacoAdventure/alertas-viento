"""Datos en vivo de Pilote Norden (viento real y si hay playa).

Fuente: molol.com ("Altura del río"), que publica la última lectura del pilote.
La web de la CARP tiene el widget oficial roto (dic 2026), por eso usamos esta.
"""
from __future__ import annotations

import re
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

URL = "https://www.molol.com/rio/viento-norden.html"
AR = ZoneInfo("America/Argentina/Buenos_Aires")
VIEJO_HORAS = 4  # si la lectura tiene más de esto, no la mostramos


@dataclass
class Lectura:
    cuando: datetime
    altura_m: float
    viento_kn: float
    dir: float


def parsear(html: str) -> Lectura | None:
    m_t = re.search(r"Actualizado\s+(\d{2})-(\d{2})-(\d{4})\s+(\d{1,2}):(\d{2})", html)
    m_a = re.search(r"Altura\s+([\d.]+)\s*cm", html)
    m_v = re.search(r"Viento\s+([\d.]+)\s*nudos", html)
    m_d = re.search(r"Direccion\s+([\d.]+)", html)
    if not (m_t and m_a):
        return None
    d, mes, a, h, mi = map(int, m_t.groups())
    return Lectura(
        cuando=datetime(a, mes, d, h, mi, tzinfo=AR),
        altura_m=float(m_a.group(1)) / 100,
        viento_kn=float(m_v.group(1)) if m_v else 0.0,
        dir=float(m_d.group(1)) if m_d else 0.0,
    )


def leer() -> Lectura | None:
    try:
        req = urllib.request.Request(URL, headers={"User-Agent": "alertas-viento/1.0"})
        with urllib.request.urlopen(req, timeout=20) as r:
            lectura = parsear(r.read().decode("utf-8", "replace"))
    except Exception:
        return None
    if lectura and datetime.now(AR) - lectura.cuando > timedelta(hours=VIEJO_HORAS):
        return None
    return lectura


def hay_playa(m: float) -> str:
    """Escala de Gian: desde 0,8 m en Norden para arriba no hay playa en Punta Lara."""
    return "Hay playa" if m < 0.8 else "No hay playa"


def describir_viento(lectura: Lectura) -> str:
    from viento import cardinal
    return f"{round(lectura.viento_kn)} nudos del {cardinal(lectura.dir)}"
