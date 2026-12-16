"""Motor de alertas de viento para kite / wing en el Río de la Plata.

Lee el pronóstico horario de Open-Meteo, busca ventanas navegables
(viento + dirección + sin lluvia + de día) y arma el mensaje informal.
Solo usa la librería estándar, así corre en cualquier lado (GitHub Actions, etc).
"""
from __future__ import annotations

import json
import math
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timedelta

TZ = "America/Argentina/Buenos_Aires"

SPOTS = {
    "punta_lara": {"nombre": "Punta Lara", "lat": -34.8154, "lon": -57.9741},
    "puerto_velas": {"nombre": "Puerto Velas", "lat": -34.8154, "lon": -57.9741},
}

# Nudos mínimos para que valga la pena, y desde cuándo ya está "fuerte".
DEPORTES = {
    "kite_foil": {"nombre": "kite foil", "min": 10, "ideal": 15},
    "kite": {"nombre": "kite", "min": 15, "ideal": 18},
    "wing": {"nombre": "wing", "min": 15, "ideal": 18},
}
FUERTISIMO = 25


def intensidad(nudos: float, deporte: str) -> str:
    if nudos >= FUERTISIMO:
        return "fuertísimo, pero hermoso!!"
    if nudos >= 18:
        return "fuerte!!"
    if nudos >= DEPORTES[deporte]["ideal"]:
        return "lindo!"
    return "justo, pero da"

# Dirección válida: arco que va del NO (315°) pasando por N y E hasta el SE (135°).
# Lo mejor: E y SE (67.5° a 157.5°).
DIR_DESDE, DIR_HASTA = 315, 135
DIR_TOLERANCIA = 11  # medio sector de rosa de 16 (SSE / ONO entran justo)
MEJOR_DESDE, MEJOR_HASTA = 67.5, 157.5

LLUVIA_PROB_MAX = 40  # %
LLUVIA_MM_MAX = 0.2   # mm por hora
# Códigos WMO de lluvia / llovizna / chaparrones / tormenta
CODIGOS_LLUVIA = set(range(51, 68)) | set(range(80, 83)) | {95, 96, 99}
CODIGOS_TORMENTA = {95, 96, 99}

VENTANA_MIN_HORAS = 2
MARGEN_LLUVIA_HORAS = 2  # si llueve justo antes o después de la ventana, tampoco avisamos

PUNTOS_CARDINALES = ["N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE",
                     "S", "SSO", "SO", "OSO", "O", "ONO", "NO", "NNO"]


def cardinal(grados: float) -> str:
    return PUNTOS_CARDINALES[int((grados % 360) / 22.5 + 0.5) % 16]


def promedio_direccion(grados: list[float]) -> float:
    """Promedio circular (350° y 10° dan N, no S)."""
    x = sum(math.cos(math.radians(g)) for g in grados)
    y = sum(math.sin(math.radians(g)) for g in grados)
    return math.degrees(math.atan2(y, x)) % 360


def direccion_valida(grados: float) -> bool:
    g = grados % 360
    desde = (DIR_DESDE - DIR_TOLERANCIA) % 360
    hasta = (DIR_HASTA + DIR_TOLERANCIA) % 360
    return g >= desde or g <= hasta  # el arco cruza el 0° (norte)


def direccion_ideal(grados: float) -> bool:
    return MEJOR_DESDE <= grados % 360 <= MEJOR_HASTA


@dataclass
class Hora:
    t: datetime
    viento: float
    rafaga: float
    dir: float
    prob_lluvia: float
    lluvia_mm: float
    codigo: int
    por_modelo: dict = field(default_factory=dict)


def bajar_pronostico(spot: str, dias: int = 2) -> dict:
    s = SPOTS[spot]
    params = {
        "latitude": s["lat"], "longitude": s["lon"],
        "hourly": "wind_speed_10m,wind_gusts_10m,wind_direction_10m,"
                  "precipitation_probability,precipitation,weather_code",
        "daily": "sunrise,sunset",
        "wind_speed_unit": "kn",
        "timezone": TZ,
        "forecast_days": dias,
    }
    url = "https://api.open-meteo.com/v1/forecast?" + urllib.parse.urlencode(params)
    with urllib.request.urlopen(url, timeout=30) as r:
        return json.load(r)


def parsear(data: dict, combinado: dict | None = None, lluvia_wrf: dict | None = None
            ) -> tuple[list[Hora], dict[str, tuple[datetime, datetime]]]:
    """data: Open-Meteo del spot (lluvia, sol). combinado: viento combinado de los modelos
    (calibracion.combinar), que reemplaza al viento de data cuando está."""
    h = data["hourly"]
    combinado = combinado or {}
    lluvia_wrf = lluvia_wrf or {}
    horas = []
    for t, v, g, d, p, mm, c in zip(
            h["time"], h["wind_speed_10m"], h["wind_gusts_10m"], h["wind_direction_10m"],
            h["precipitation_probability"], h["precipitation"], h["weather_code"]):
        comb = combinado.get(t)
        if comb:
            v, g, d = comb["v"], comb["r"], comb["d"]
        mm = max(mm or 0, lluvia_wrf.get(t) or 0)
        horas.append(Hora(datetime.fromisoformat(t), v or 0, g or 0, d or 0, p or 0, mm, c or 0,
                          comb["por_modelo"] if comb else {}))
    d = data["daily"]
    sol = {
        fecha: (datetime.fromisoformat(sr), datetime.fromisoformat(ss))
        for fecha, sr, ss in zip(d["time"], d["sunrise"], d["sunset"])
    }
    return horas, sol


def llueve(h: Hora) -> bool:
    return (h.prob_lluvia >= LLUVIA_PROB_MAX or h.lluvia_mm >= LLUVIA_MM_MAX
            or h.codigo in CODIGOS_LLUVIA)


def hora_buena(h: Hora, deporte: str, sol: dict) -> bool:
    salida, puesta = sol[h.t.date().isoformat()]
    return (salida + timedelta(minutes=30) <= h.t < puesta
            and h.viento >= DEPORTES[deporte]["min"]
            and direccion_valida(h.dir)
            and not llueve(h))


@dataclass
class Ventana:
    horas: list[Hora]
    hasta_el_atardecer: bool

    @property
    def desde(self) -> datetime:
        return self.horas[0].t

    @property
    def hasta(self) -> datetime:
        return self.horas[-1].t + timedelta(hours=1)


def buscar_ventanas(horas: list[Hora], sol: dict, deporte: str, dia: str) -> list[Ventana]:
    del_dia = [h for h in horas if h.t.date().isoformat() == dia]
    # Si hay tormenta en cualquier momento del día, ni avisamos.
    if any(h.codigo in CODIGOS_TORMENTA for h in del_dia):
        return []
    ventanas, actual = [], []
    for h in del_dia:
        if hora_buena(h, deporte, sol):
            actual.append(h)
        else:
            if len(actual) >= VENTANA_MIN_HORAS:
                ventanas.append(actual)
            actual = []
    if len(actual) >= VENTANA_MIN_HORAS:
        ventanas.append(actual)
    puesta = sol[dia][1]
    margen = timedelta(hours=MARGEN_LLUVIA_HORAS)
    sin_lluvia_cerca = [
        v for v in ventanas
        if not any(llueve(h) for h in del_dia
                   if v[0].t - margen <= h.t <= v[-1].t + margen)
    ]
    return [Ventana(v, v[-1].t + timedelta(hours=1) >= puesta) for v in sin_lluvia_cerca]


def armar_mensaje(v: Ventana, deporte: str, spot: str, cuando: str = "hoy",
                  pilote: str | None = None) -> str:
    dep = DEPORTES[deporte]
    vmin = round(min(h.viento for h in v.horas))
    vmax = round(max(h.viento for h in v.horas))
    raf = round(max(h.rafaga for h in v.horas))
    dirs = [h.dir for h in v.horas]
    dir_txt = cardinal(promedio_direccion(dirs))
    ideal = vmax >= dep["ideal"] and any(direccion_ideal(d) for d in dirs)

    desde = f"{v.desde.hour}"
    hasta = "hasta que cae el sol" if v.hasta_el_atardecer else f"hasta las {v.hasta.hour}"

    prono = (f"El prono marca que va a estar {intensidad(vmax, deporte)} "
             f"{vmin}-{vmax} nudos del {dir_txt} con ráfagas de {raf}.")
    if cuando == "organizate":
        lineas = [
            "Cheee, organizate el día que hoy sopla! 🪁",
            f"Arranca a eso de las {desde} y sopla {hasta}.",
            prono,
        ]
    elif cuando == "hoy":
        arranque = "Cheee, dejá todo" if ideal else "Che, prepará las cosas"
        lineas = [f"{arranque} a partir de las {desde}, que sopla {hasta} 🪁", prono]
    else:
        arranque = "Cheee, mañana se pone bueno" if ideal else "Che, mañana hay viento"
        lineas = [f"{arranque} a partir de las {desde}, y sopla {hasta} 🪁", prono]
    if pilote:
        lineas.append(pilote)
    return "\n".join(lineas)
