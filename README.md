# Alertas de viento – Río de la Plata 🪁

Bot de Telegram que te avisa **solo** cuando está bueno para kite, kite foil o wing.

## Reglas
| Deporte | Mínimo | Ideal |
|---|---|---|
| Kite foil | 10 nudos | 15 nudos |
| Kite | 15 nudos | 18 nudos |
| Wing | 15 nudos | 18 nudos |

Intensidad en el mensaje: 18+ "fuerte", 25+ "fuertísimo, pero hermoso".

- Dirección válida: del **SE al NO pasando por E y N**. Mejor: **E y SE**. S, SO y O se descartan.
- Solo de día (desde media hora después de que sale el sol hasta que cae).
- Ventana de al menos 2 horas seguidas.
- **No avisa si llueve** (probabilidad ≥ 40 %, ≥ 0,2 mm o código de lluvia) en la ventana o 2 horas antes/después, ni si hay tormenta en el día.
- Avisos por pronóstico: la noche anterior (desde las 20), "Cheee, organizate el día que hoy sopla!" a la mañana (7 a 11) y "Cheee, dejá todo…" 1 h y media antes de que arranque. Silencio de 23 a 7.
- Seguimiento: desde 1 h antes de la ventana hasta que cae el sol, si el pilote cambia ~15 % (y al menos 2 nudos) respecto de lo último que avisó, manda otro mensaje ("Ya entró el viento!", "Subió!", "Bajó un poco", "Se está cortando"). También avisa si rota a S/SO/O.

Pronóstico: [Open-Meteo](https://open-meteo.com) (gratis, sin clave).

Pilote Norden (vía molol.com): en los avisos del día se suma el viento real que mide el pilote y si hay playa (menos de 0,8 m = hay playa).
Si el pronóstico no anticipó nada pero el pilote ya marca viento bueno (lectura de menos de 90 min, dirección válida, sin lluvia, de día), manda "Cheee, ya está soplando!".

## Modelos y aprendizaje
El pronóstico combina 4 modelos en el punto de Pilote Norden:
- **WRF 4 km del SMN** (bucket público `smn-ar-wrf` en AWS, 4 corridas por día). Es lo más parecido al WRF de Windguru, y más fino.
- **GFS, ICON y ECMWF** vía Open-Meteo.

Cada 30 min se guarda en `historial.json` lo que decía cada modelo (con 3 a 36 h de anticipación) y lo que midió el pilote.
Con las horas con viento (8+ nudos) de los últimos 45 días, para cada modelo se calcula si se queda corto o se pasa (y se corrige)
y cuánto erra; el que menos erra pesa más. Hasta tener 15 horas comparadas, el WRF pesa el doble que los demás.
`/modelos` muestra el balance.

Windguru no tiene API pública para bots (solo widgets), y WG y Zephr HD son modelos propios de Windguru, así que no se pueden usar.

## Comandos del bot
`/start`, `/spot`, `/deporte`, `/pronostico`, `/modelos`, `/pausa`, `/seguir`

Cada corrida chequea el viento y después se queda unos 27 minutos escuchando Telegram, así que los botones y comandos se contestan al toque (repo público: minutos de Actions gratis e ilimitados). Si justo hay un hueco entre corridas, la respuesta llega en la siguiente.

## Cómo se instala
1. En Telegram, hablale a **@BotFather**, mandá `/newbot` y copiá el token.
2. En este repo: Settings → Secrets and variables → Actions → New repository secret → nombre `TELEGRAM_TOKEN`, valor el token.
3. Pestaña Actions → "Alertas de viento" → Run workflow.
4. Abrí tu bot en Telegram y mandá `/start`.

## Archivos
- `viento.py`: reglas y mensajes (cambiá umbrales, spots o textos acá).
- `norden.py`: lectura en vivo de Pilote Norden (viento real y playa).
- `modelos.py`: baja WRF-SMN, GFS, ICON y ECMWF.
- `calibracion.py`: compara con el pilote y combina los modelos.
- `bot.py`: comandos de Telegram y envío de avisos.
- `estado.json`, `historial.json`, `wrf_cache.json`: los crea el bot (usuarios, avisos, historia para aprender).
