"""Bot de Telegram de alertas de viento. Pensado para correr cada 30 min (GitHub Actions).

En cada corrida:
  1. Lee los mensajes nuevos del bot (/start, /spot, /deporte, /pronostico, /pausa) y guarda
     la configuración de cada usuario en estado.json.
  2. Para cada usuario, busca ventanas buenas hoy (y mañana a la noche) y manda el aviso
     una sola vez por ventana.

Variable de entorno necesaria: TELEGRAM_TOKEN (la da @BotFather).
"""
from __future__ import annotations

import json
import os
import sys
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import calibracion
import modelos
import norden
import viento

CARPETA = Path(os.environ.get("DATOS_PATH", Path(__file__).parent))
ESTADO = CARPETA / "estado.json"
HISTORIAL = CARPETA / "historial.json"   # pronósticos vs. lo que midió el pilote
CACHE_WRF = CARPETA / "wrf_cache.json"
API = f"https://api.telegram.org/bot{os.environ.get('TELEGRAM_TOKEN', '')}/"
AR = ZoneInfo(viento.TZ)

HORA_AVISO_MANANA = 20  # desde esta hora avisa lo de mañana
HORA_ORGANIZATE = (7, 11)  # aviso de la mañana: "organizate el día que hoy sopla"
ANTES_DE_LA_VENTANA = timedelta(minutes=90)  # el "dejá todo" llega 1 h y media antes
HORA_SILENCIO = (23, 7)  # no molesta de 23 a 7

AYUDA = (
    "Buenas! Te aviso solo cuando está bueno para navegar en el río 🪁\n\n"
    "/spot – elegir dónde navegás\n"
    "/deporte – kite, kite foil o wing\n"
    "/pronostico – ver cómo viene hoy y mañana\n"
    "/modelos – qué modelo le viene pegando más en Norden\n"
    "/pausa – dejar de recibir avisos (y /seguir para volver)\n"
    "/prueba – ver cómo llegan los avisos"
)


EJEMPLOS = [
    "Cheee, organizate el día que hoy sopla! 🪁\n"
    "Arranca a eso de las 15 y sopla hasta que cae el sol.\n"
    "El prono marca que va a estar fuerte!! 18-20 nudos del ESE con ráfagas de 27.",
    "Cheee, dejá todo a partir de las 15, que sopla hasta que cae el sol 🪁\n"
    "El prono marca que va a estar fuerte!! 18-20 nudos del ESE con ráfagas de 27.\n"
    "En este momento el pilote marca 16 nudos del ESE.\nHay playa!",
    "Subió! El pilote marca 21 nudos del ESE (antes 16), está fuerte!!",
    "Se está cortando 😕 El pilote marca 13 nudos del ESE (antes 21).",
]


# ---------- Telegram ----------

def tg(metodo: str, **params) -> dict:
    data = urllib.parse.urlencode(
        {k: json.dumps(v) if isinstance(v, (dict, list)) else v for k, v in params.items()}
    ).encode()
    espera = int(params.get("timeout", 0)) if metodo == "getUpdates" else 0
    with urllib.request.urlopen(API + metodo, data=data, timeout=30 + espera) as r:
        return json.load(r)


def enviar(chat_id: int, texto: str, botones: list[list[dict]] | None = None) -> None:
    params = {"chat_id": chat_id, "text": texto}
    if botones:
        params["reply_markup"] = {"inline_keyboard": botones}
    try:
        tg("sendMessage", **params)
    except Exception as e:  # p.ej. alguien bloqueó el bot: que no frene a los demás
        print(f"No se pudo mandar a {chat_id}: {e}")


def botones_spot() -> list[list[dict]]:
    return [[{"text": s["nombre"], "callback_data": f"spot:{k}"}] for k, s in viento.SPOTS.items()]


def botones_deporte() -> list[list[dict]]:
    return [[{"text": d["nombre"], "callback_data": f"dep:{k}"}] for k, d in viento.DEPORTES.items()]


# ---------- Estado ----------

def cargar() -> dict:
    if ESTADO.exists():
        return json.loads(ESTADO.read_text())
    return {"offset": 0, "usuarios": {}}


def guardar(estado: dict) -> None:
    ESTADO.write_text(json.dumps(estado, indent=2, ensure_ascii=False))


def usuario(estado: dict, chat_id: int) -> dict:
    return estado["usuarios"].setdefault(
        str(chat_id), {"spot": "punta_lara", "deportes": [], "pausa": False, "avisados": []}
    )


# ---------- Comandos ----------

def procesar_mensajes(estado: dict, espera: int = 0) -> int:
    """Procesa los mensajes nuevos. espera: segundos de long polling. Devuelve cuántos procesó."""
    resp = tg("getUpdates", offset=estado["offset"], timeout=espera)
    for upd in resp.get("result", []):
        estado["offset"] = upd["update_id"] + 1
        if "callback_query" in upd:
            cq = upd["callback_query"]
            chat_id = cq["message"]["chat"]["id"]
            u = usuario(estado, chat_id)
            tipo, valor = cq["data"].split(":", 1)
            if tipo == "spot" and valor in viento.SPOTS:
                u["spot"] = valor
                enviar(chat_id, f"Listo, spot: {viento.SPOTS[valor]['nombre']} ✅")
                if not u["deportes"]:
                    enviar(chat_id, "¿Qué hacés? (tocá uno, podés elegir más de uno)", botones_deporte())
            elif tipo == "dep" and valor in viento.DEPORTES:
                if valor in u["deportes"]:
                    u["deportes"].remove(valor)
                else:
                    u["deportes"].append(valor)
                nombres = ", ".join(viento.DEPORTES[d]["nombre"] for d in u["deportes"]) or "ninguno"
                enviar(chat_id, f"Deportes: {nombres} ✅")
            try:  # si el botón es viejo Telegram ya no deja contestarlo; no pasa nada
                tg("answerCallbackQuery", callback_query_id=cq["id"], text="✅ Guardado")
            except Exception:
                pass
            continue

        msg = upd.get("message") or {}
        texto = (msg.get("text") or "").strip().split("@")[0].lower()
        if not msg:
            continue
        chat_id = msg["chat"]["id"]
        u = usuario(estado, chat_id)
        if texto == "/start":
            enviar(chat_id, AYUDA)
            enviar(chat_id, "¿Dónde navegás?", botones_spot())
        elif texto == "/spot":
            enviar(chat_id, "¿Dónde navegás?", botones_spot())
        elif texto == "/deporte":
            enviar(chat_id, "Tocá para sumar o sacar:", botones_deporte())
        elif texto == "/pausa":
            u["pausa"] = True
            enviar(chat_id, "Ok, no te aviso más hasta que pongas /seguir")
        elif texto == "/seguir":
            u["pausa"] = False
            enviar(chat_id, "De nuevo en guardia 🪁")
        elif texto == "/pronostico":
            enviar(chat_id, resumen(u))
        elif texto == "/prueba":
            for ejemplo in EJEMPLOS:
                enviar(chat_id, "🧪 PRUEBA\n" + ejemplo)
        elif texto == "/modelos":
            enviar(chat_id, calibracion.texto_balance(historial()))
        else:
            enviar(chat_id, AYUDA)
    return len(resp.get("result", []))


# ---------- Alertas ----------

_cache: dict[str, tuple] = {}
_norden: list = []
_hist: list = []
_modelos: list = []


def historial() -> dict:
    if not _hist:
        _hist.append(json.loads(HISTORIAL.read_text()) if HISTORIAL.exists() else {})
    return _hist[0]


def todos_los_modelos() -> dict:
    if not _modelos:
        _modelos.append(modelos.bajar_todos(CACHE_WRF))
    return _modelos[0]


def aprender() -> None:
    """Guarda lo que dice cada modelo y lo que midió el pilote, para ir calibrando."""
    calibracion.registrar(historial(), todos_los_modelos(), datetime.now(AR), lectura_norden())
    HISTORIAL.write_text(json.dumps(historial(), separators=(",", ":")))


def lectura_norden():
    if not _norden:
        _norden.append(norden.leer())
    return _norden[0]


def extra_hoy() -> str | None:
    """Viento real en Pilote Norden y si hay playa, para los avisos del día."""
    lectura = lectura_norden()
    if not lectura:
        return None
    return (f"En este momento el pilote marca {norden.describir_viento(lectura)}.\n"
            f"{texto_playa(lectura)}")


def texto_playa(lectura) -> str:
    return "Hay playa!" if norden.hay_playa(lectura.altura_m) == "Hay playa" else "No hay playa."


def soplando_ahora(u: dict, ahora: datetime) -> str | None:
    """Si el pilote ya mide viento bueno (y no llueve ni es de noche), arma el aviso."""
    lectura = lectura_norden()
    if not lectura or ahora - lectura.cuando > timedelta(minutes=90):
        return None
    if not viento.direccion_valida(lectura.dir):
        return None
    horas, sol = pronostico(u["spot"])
    hora = next((h for h in horas if h.t.replace(tzinfo=AR) <= ahora < h.t.replace(tzinfo=AR) + timedelta(hours=1)), None)
    salida, puesta = sol[ahora.date().isoformat()]
    if hora is None or viento.llueve(hora) or not (salida.replace(tzinfo=AR) <= ahora < puesta.replace(tzinfo=AR) - timedelta(hours=1)):
        return None
    que_entra = [d for d in u["deportes"] if lectura.viento_kn >= viento.DEPORTES[d]["min"]]
    if not que_entra:
        return None
    dep = max(que_entra, key=lambda d: viento.DEPORTES[d]["min"])
    return (f"Cheee, ya está soplando! 🪁\n"
            f"En este momento el pilote marca {norden.describir_viento(lectura)}, "
            f"está {viento.intensidad(lectura.viento_kn, dep)}\n{texto_playa(lectura)}")


CAMBIO_MIN = 0.15   # 15 % de diferencia con lo último que le contamos
CAMBIO_MIN_NUDOS = 2


def seguimiento(u: dict, ahora: datetime) -> str | None:
    """Si el viento real del pilote cambió ~15 % desde el último aviso de hoy, contarlo."""
    lectura = lectura_norden()
    ultimo = u.get("ultimo_pilote")
    if not lectura or not ultimo or ultimo["fecha"] != ahora.date().isoformat():
        return None
    if ahora - lectura.cuando > timedelta(minutes=90) or lectura.cuando.isoformat() <= ultimo["cuando"]:
        return None
    # Recién desde una hora antes de que arranque la ventana (antes no tiene sentido).
    if ahora < datetime.fromisoformat(ultimo["desde"]) - timedelta(hours=1):
        return None
    _, puesta = pronostico(u["spot"])[1][ahora.date().isoformat()]
    if ahora >= puesta.replace(tzinfo=AR):
        return None
    antes, ahora_kn = ultimo["kn"], lectura.viento_kn
    minimo = min(viento.DEPORTES[d]["min"] for d in u["deportes"])
    dep = max(u["deportes"], key=lambda d: viento.DEPORTES[d]["min"])
    viento_txt = norden.describir_viento(lectura)
    if viento.direccion_valida(ultimo.get("dir", 90)) and not viento.direccion_valida(lectura.dir):
        return f"Ojo, rotó el viento 😕 El pilote marca {viento_txt}."
    if abs(ahora_kn - antes) < max(CAMBIO_MIN_NUDOS, CAMBIO_MIN * max(antes, 1)):
        return None
    if ahora_kn < minimo:
        if ahora_kn > antes:
            return f"Está arrancando: el pilote marca {viento_txt} (antes {round(antes)})."
        return f"Se está cortando 😕 El pilote marca {viento_txt} (antes {round(antes)})."
    if antes < minimo:
        return f"Ya entró el viento! 🪁 El pilote marca {viento_txt}."
    if ahora_kn > antes:
        return (f"Subió! El pilote marca {viento_txt} (antes {round(antes)}), "
                f"está {viento.intensidad(ahora_kn, dep)}")
    return f"Bajó un poco: el pilote marca {viento_txt} (antes {round(antes)})."


def recordar_pilote(u: dict, ahora: datetime, desde: datetime | None = None) -> None:
    """Guarda la última lectura que le contamos. desde: cuándo arranca la ventana de hoy."""
    lectura = lectura_norden()
    anterior = u.get("ultimo_pilote") or {}
    if desde is None:
        desde = (datetime.fromisoformat(anterior["desde"])
                 if anterior.get("fecha") == ahora.date().isoformat() else ahora)
    if lectura:
        u["ultimo_pilote"] = {"fecha": ahora.date().isoformat(), "kn": lectura.viento_kn,
                              "dir": lectura.dir,
                              "cuando": lectura.cuando.isoformat(),
                              "desde": desde.replace(tzinfo=AR).isoformat()}


def pronostico(spot: str):
    if spot not in _cache:
        ms = todos_los_modelos()
        combinado = calibracion.combinar(ms, historial())
        lluvia_wrf = {t: x["pp"] for t, x in ms.get("wrf", {}).items()}
        _cache[spot] = viento.parsear(viento.bajar_pronostico(spot), combinado, lluvia_wrf)
    return _cache[spot]


def ventanas_para(u: dict, dia: str):
    horas, sol = pronostico(u["spot"])
    for dep in u["deportes"]:
        for v in viento.buscar_ventanas(horas, sol, dep, dia):
            yield dep, v


def resumen(u: dict) -> str:
    if not u["deportes"]:
        return "Primero elegí deporte con /deporte"
    ahora = datetime.now(AR)
    lineas = []
    for etiqueta, dia in (("hoy", ahora.date()), ("manana", ahora.date() + timedelta(days=1))):
        encontrados = list(ventanas_para(u, dia.isoformat()))
        if not encontrados:
            lineas.append(f"{'Hoy' if etiqueta == 'hoy' else 'Mañana'}: nada, quedate tranqui.")
        for dep, v in encontrados:
            lineas.append(viento.armar_mensaje(
                v, dep, u["spot"], etiqueta, extra_hoy() if etiqueta == "hoy" else None))
    return "\n\n".join(lineas)


def mandar_alertas(estado: dict) -> None:
    ahora = datetime.now(AR)
    if ahora.hour >= HORA_SILENCIO[0] or ahora.hour < HORA_SILENCIO[1]:
        return
    hoy = ahora.date()
    dias = [("hoy", hoy)]
    if ahora.hour >= HORA_AVISO_MANANA:
        dias.append(("manana", hoy + timedelta(days=1)))

    for chat_id, u in estado["usuarios"].items():
        if u["pausa"] or not u["deportes"]:
            continue
        # Avisos por pronóstico, cada uno una sola vez por día:
        #  - "manana": la noche anterior, desde las 20
        #  - "organizate": a la mañana (7 a 11) si la ventana arranca más tarde
        #  - "hoy" ("dejá todo"): 1 h y media antes de que arranque
        for etiqueta, dia in dias:
            candidatas = [
                (dep, v) for dep, v in ventanas_para(u, dia.isoformat())
                if not (etiqueta == "hoy"
                        and v.hasta.replace(tzinfo=AR) <= ahora + timedelta(hours=1))
            ]
            if not candidatas:
                continue
            # La mejor: el deporte más exigente que entra y, entre esas, la ventana más larga.
            dep, v = max(candidatas,
                         key=lambda x: (viento.DEPORTES[x[0]]["min"], len(x[1].horas)))
            desde = v.desde.replace(tzinfo=AR)
            if etiqueta == "manana":
                tipos = ["manana"]
            elif ahora >= desde - ANTES_DE_LA_VENTANA:
                tipos = ["hoy"]
            elif HORA_ORGANIZATE[0] <= ahora.hour < HORA_ORGANIZATE[1]:
                tipos = ["organizate"]
            else:
                tipos = []
            for tipo in tipos:
                clave = f"{dia}|{tipo}"
                if clave in u["avisados"]:
                    continue
                enviar(int(chat_id), viento.armar_mensaje(
                    v, dep, u["spot"], tipo, extra_hoy() if tipo == "hoy" else None))
                u["avisados"].append(clave)
                if tipo == "hoy":
                    recordar_pilote(u, ahora, v.desde)
        # Viento real: si el pilote ya marca bueno y todavía no mandamos el "dejá todo", avisamos ahora.
        if f"{hoy}|hoy" not in u["avisados"] and f"{hoy}|ahora" not in u["avisados"]:
            texto = soplando_ahora(u, ahora)
            if texto:
                enviar(int(chat_id), texto)
                u["avisados"].append(f"{hoy}|ahora")
                recordar_pilote(u, ahora, ahora)
        # Seguimiento: si hoy ya avisamos y el pilote cambió ~15 %, contarlo.
        texto = seguimiento(u, ahora)
        if texto:
            enviar(int(chat_id), texto)
            recordar_pilote(u, ahora)
        # Limpiar avisos viejos
        corte = (hoy - timedelta(days=3)).isoformat()
        u["avisados"] = [c for c in u["avisados"] if c.split("|")[0] >= corte]


def escuchar(estado: dict, minutos: float) -> None:
    """Queda atento a Telegram un rato para contestar los botones al toque.
    En un repo público los minutos de GitHub Actions son gratis e ilimitados."""
    import time
    hasta = time.time() + minutos * 60
    while time.time() < hasta - 5:
        try:
            espera = int(min(50, max(1, hasta - time.time() - 5)))
            if procesar_mensajes(estado, espera):
                guardar(estado)
        except Exception as e:
            print(f"Error escuchando Telegram: {e}")
            time.sleep(10)


def main() -> None:
    if not os.environ.get("TELEGRAM_TOKEN"):
        sys.exit("Falta TELEGRAM_TOKEN: cargalo en Settings → Secrets and variables → Actions")
    estado = cargar()
    procesar_mensajes(estado)
    guardar(estado)
    try:
        aprender()
    except Exception as e:  # que una falla de datos no frene los avisos
        print(f"No se pudo guardar el historial: {e}")
    mandar_alertas(estado)
    guardar(estado)
    escuchar(estado, float(os.environ.get("ESCUCHAR_MINUTOS", "0")))
    guardar(estado)


if __name__ == "__main__":
    main()
