"""Aprende de lo que realmente sopla en Pilote Norden.

En cada corrida:
  - guarda lo que pronosticaba cada modelo para las próximas horas (pronóstico hecho
    con al menos MIN_ANTICIPACION horas, que es como los usamos para avisar),
  - guarda la lectura real del pilote.
Con eso calcula, para cada modelo, cuánto se equivoca y si suele quedarse corto o pasarse,
y arma un pronóstico combinado: corrige cada modelo y le da más peso al que mejor le pega.
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta

DIAS_HISTORIA = 45
MIN_ANTICIPACION = 3      # horas
MAX_ANTICIPACION = 36
MIN_NUDOS_RELEVANTE = 8   # solo comparamos horas con algo de viento (las calmas no importan)
MIN_PARES = 15            # con menos datos que esto, usamos los pesos iniciales
FACTOR_MIN, FACTOR_MAX = 0.7, 1.5

# Antes de tener datos: Gian dice que el WRF suele ser el que acierta.
PESO_INICIAL = {"wrf": 2.0, "gfs": 1.0, "icon": 1.0, "ecmwf": 1.0}


def registrar(hist: dict, modelos: dict[str, dict], ahora: datetime, lectura=None) -> None:
    """ahora: hora local (con tz). lectura: norden.Lectura o None."""
    pron = hist.setdefault("pronosticos", {})
    for modelo, horas in modelos.items():
        for t, x in horas.items():
            target = datetime.fromisoformat(t).replace(tzinfo=ahora.tzinfo)
            anticipacion = (target - ahora).total_seconds() / 3600
            if MIN_ANTICIPACION <= anticipacion <= MAX_ANTICIPACION:
                pron.setdefault(t, {})[modelo] = [round(x["v"], 1), round(x["d"])]
    if lectura:
        t = lectura.cuando.strftime("%Y-%m-%dT%H:00")
        hist.setdefault("reales", {})[t] = [round(lectura.viento_kn, 1), round(lectura.dir)]
    corte = (ahora - timedelta(days=DIAS_HISTORIA)).strftime("%Y-%m-%dT%H:00")
    for clave in ("pronosticos", "reales"):
        hist[clave] = {t: v for t, v in hist.get(clave, {}).items() if t >= corte}


def balance(hist: dict) -> dict[str, dict]:
    """Por modelo: factor de corrección, error medio (nudos), sesgo (%) y cantidad de horas comparadas."""
    reales = hist.get("reales", {})
    salida = {}
    for modelo in PESO_INICIAL:
        pares = [
            (p[modelo][0], reales[t][0])
            for t, p in hist.get("pronosticos", {}).items()
            if modelo in p and t in reales
            and max(p[modelo][0], reales[t][0]) >= MIN_NUDOS_RELEVANTE
        ]
        n = len(pares)
        if n == 0:
            salida[modelo] = {"n": 0, "factor": 1.0, "error": None, "error_crudo": None, "sesgo": None}
            continue
        suma_f = sum(f for f, _ in pares) or 1
        suma_o = sum(o for _, o in pares)
        factor = min(FACTOR_MAX, max(FACTOR_MIN, suma_o / suma_f))
        salida[modelo] = {
            "n": n,
            "factor": factor if n >= MIN_PARES else 1.0,
            "error": sum(abs(o - f * factor) for f, o in pares) / n,
            "error_crudo": sum(abs(o - f) for f, o in pares) / n,
            "sesgo": (suma_o / suma_f - 1) * 100,  # + = el modelo se queda corto
        }
    return salida


def pesos(bal: dict[str, dict], disponibles: list[str]) -> dict[str, float]:
    w = {}
    for m in disponibles:
        b = bal.get(m, {})
        if b.get("n", 0) >= MIN_PARES and b.get("error") is not None:
            w[m] = 1 / (b["error"] ** 2 + 1)
        else:
            w[m] = PESO_INICIAL.get(m, 1.0) / 10  # escala comparable a 1/(error²+1) con error ~3 nudos
    total = sum(w.values()) or 1
    return {m: x / total for m, x in w.items()}


def combinar(modelos: dict[str, dict], hist: dict) -> dict[str, dict]:
    """Pronóstico combinado por hora: {"v", "d", "r", "por_modelo": {modelo: nudos corregidos}}."""
    bal = balance(hist)
    w = pesos(bal, list(modelos))
    horas = sorted(set().union(*[set(h) for h in modelos.values()])) if modelos else []
    salida = {}
    for t in horas:
        presentes = {m: modelos[m][t] for m in modelos if t in modelos[m]}
        if not presentes:
            continue
        wt = sum(w[m] for m in presentes)
        corr = {m: x["v"] * bal[m]["factor"] for m, x in presentes.items()}
        v = sum(corr[m] * w[m] for m in presentes) / wt
        cx = sum(math.cos(math.radians(x["d"])) * w[m] for m, x in presentes.items())
        cy = sum(math.sin(math.radians(x["d"])) * w[m] for m, x in presentes.items())
        d = math.degrees(math.atan2(cy, cx)) % 360
        rafagas = [(x["r"] / x["v"]) for x in presentes.values() if x.get("r") and x["v"] > 1]
        r = v * (sum(rafagas) / len(rafagas)) if rafagas else v * 1.3
        salida[t] = {"v": v, "d": d, "r": r, "por_modelo": {m: round(c) for m, c in corr.items()}}
    return salida


def texto_balance(hist: dict) -> str:
    from modelos import NOMBRES
    bal = balance(hist)
    w = pesos(bal, list(PESO_INICIAL))
    lineas = ["📊 Balance de modelos vs. Pilote Norden (últimos 45 días)"]
    for m in sorted(PESO_INICIAL, key=lambda m: -w[m]):
        b = bal[m]
        if b["n"] == 0:
            lineas.append(f"• {NOMBRES[m]}: todavía sin datos (peso {w[m]:.0%})")
            continue
        sesgo = b["sesgo"]
        tendencia = ("suele quedarse corto" if sesgo > 5 else
                     "suele pasarse" if sesgo < -5 else "le pega bastante")
        lineas.append(
            f"• {NOMBRES[m]}: erra ±{b['error_crudo']:.1f} nudos, {tendencia} "
            f"({sesgo:+.0f}%), {b['n']} horas comparadas → peso {w[m]:.0%}")
    if all(bal[m]["n"] < MIN_PARES for m in PESO_INICIAL):
        lineas.append(f"\nHasta juntar {MIN_PARES} horas con viento, le doy más peso al WRF.")
    return "\n".join(lineas)
