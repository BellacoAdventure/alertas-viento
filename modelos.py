"""Pronóstico de varios modelos para el punto de Pilote Norden.

- GFS, ICON y ECMWF: vía Open-Meteo (gratis, sin clave).
- WRF 4 km del Servicio Meteorológico Nacional: archivos NetCDF públicos en AWS
  (bucket smn-ar-wrf). Leemos solo el punto de Norden con lecturas parciales HTTP,
  y solo cuando sale una corrida nueva (4 por día), guardándola en wrf_cache.json.

Devuelve, por modelo, {"YYYY-MM-DDTHH:00" (hora local): {"v": nudos, "d": grados, "r": ráfaga|None, "pp": mm|None}}.
"""
from __future__ import annotations

import json
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

TZ = "America/Argentina/Buenos_Aires"
AR = ZoneInfo(TZ)

# Punto del pronóstico: Pilote Norden (en el agua, y es donde medimos lo real).
NORDEN_LAT, NORDEN_LON = -34.6132, -57.9122

MODELOS_OPENMETEO = {"gfs": "gfs_seamless", "icon": "icon_seamless", "ecmwf": "ecmwf_ifs025"}
NOMBRES = {"wrf": "WRF 4km SMN", "gfs": "GFS", "icon": "ICON", "ecmwf": "ECMWF"}

WRF_BUCKET = "https://smn-ar-wrf.s3.us-west-2.amazonaws.com"
# Celda de la grilla del WRF-SMN más cercana a Pilote Norden (calculada con lat/lon del archivo).
WRF_J, WRF_I = 629, 661
WRF_HORAS = 50  # cuántas horas para adelante leemos
MS_A_NUDOS = 1.943844


def hora_local(dt_utc: datetime) -> str:
    return dt_utc.astimezone(AR).strftime("%Y-%m-%dT%H:00")


# ---------- Open-Meteo ----------

def bajar_openmeteo(dias: int = 3) -> dict[str, dict]:
    params = {
        "latitude": NORDEN_LAT, "longitude": NORDEN_LON,
        "hourly": "wind_speed_10m,wind_direction_10m,wind_gusts_10m",
        "models": ",".join(MODELOS_OPENMETEO.values()),
        "wind_speed_unit": "kn", "timezone": TZ, "forecast_days": dias,
    }
    url = "https://api.open-meteo.com/v1/forecast?" + urllib.parse.urlencode(params)
    with urllib.request.urlopen(url, timeout=30) as r:
        data = json.load(r)
    h = data["hourly"]
    salida: dict[str, dict] = {}
    for corto, largo in MODELOS_OPENMETEO.items():
        vs = h.get(f"wind_speed_10m_{largo}") or []
        ds = h.get(f"wind_direction_10m_{largo}") or []
        rs = h.get(f"wind_gusts_10m_{largo}") or [None] * len(vs)
        salida[corto] = {
            t: {"v": v, "d": d, "r": r, "pp": None}
            for t, v, d, r in zip(h["time"], vs, ds, rs) if v is not None and d is not None
        }
    return salida


# ---------- WRF SMN ----------

def _existe(url: str) -> bool:
    try:
        req = urllib.request.Request(url, method="HEAD")
        with urllib.request.urlopen(req, timeout=15):
            return True
    except Exception:
        return False


def _url_wrf(run: datetime, lead: int) -> str:
    return (f"{WRF_BUCKET}/DATA/WRF/DET/{run:%Y/%m/%d/%H}/"
            f"WRFDETAR_01H_{run:%Y%m%d_%H}_{lead:03d}.nc")


def ultima_corrida_wrf(ahora_utc: datetime) -> datetime | None:
    """La corrida más nueva que ya tiene subidas las horas que necesitamos."""
    base = ahora_utc.replace(minute=0, second=0, microsecond=0)
    base -= timedelta(hours=base.hour % 6)
    for k in range(6):
        run = base - timedelta(hours=6 * k)
        if _existe(_url_wrf(run, WRF_HORAS)):
            return run
    return None


def leer_wrf(run: datetime, desde_utc: datetime) -> dict[str, dict]:
    import fsspec  # dependencias pesadas: solo se cargan si hay corrida nueva
    import h5py

    fs = fsspec.filesystem("https")
    salida = {}
    lead0 = max(0, int((desde_utc - run).total_seconds() // 3600))
    for lead in range(lead0, WRF_HORAS + 1):
        with fs.open(_url_wrf(run, lead), block_size=1 << 20, cache_type="blockcache") as f:
            h = h5py.File(f, "r")
            v = float(h["magViento10"][0, WRF_J, WRF_I]) * MS_A_NUDOS
            d = float(h["dirViento10"][0, WRF_J, WRF_I])
            pp = float(h["PP"][0, WRF_J, WRF_I])
        salida[hora_local(run + timedelta(hours=lead))] = {"v": v, "d": d, "r": None, "pp": pp}
    return salida


def bajar_wrf(cache_path: Path, ahora_utc: datetime) -> dict[str, dict]:
    cache = json.loads(cache_path.read_text()) if cache_path.exists() else {}
    try:
        run = ultima_corrida_wrf(ahora_utc)
        if run and cache.get("run") != f"{run:%Y%m%d%H}":
            horas = leer_wrf(run, ahora_utc - timedelta(hours=3))
            cache = {"run": f"{run:%Y%m%d%H}", "horas": horas}
            cache_path.write_text(json.dumps(cache))
    except Exception as e:  # si el SMN falla, seguimos con lo que haya en cache
        print(f"WRF no disponible: {e}")
    return cache.get("horas", {})


def bajar_todos(cache_wrf: Path, ahora_utc: datetime | None = None) -> dict[str, dict]:
    ahora_utc = ahora_utc or datetime.now(timezone.utc)
    modelos: dict[str, dict] = {}
    try:
        modelos.update(bajar_openmeteo())
    except Exception as e:
        print(f"Open-Meteo no disponible: {e}")
    wrf = bajar_wrf(cache_wrf, ahora_utc)
    if wrf:
        modelos["wrf"] = wrf
    return modelos
