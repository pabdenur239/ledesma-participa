# Recursos de los Reels formato noticiero (29/12/2026)

## Música (`musica/km_*.mp3`, desde el 30/12/2026)
Pistas de Kevin MacLeod (incompetech.com) bajo licencia Creative Commons Attribution 4.0
(https://creativecommons.org/licenses/by/4.0/): uso comercial y en redes permitido, sin
pago, con crédito. El crédito de cada pista está en `musica/creditos.json`; el generador
lo pone en pantalla al cierre y tiene que ir también en la descripción de cada
publicación. Se usan fragmentos de 110 s normalizados a -20 LUFS.

| Tema | Pistas |
|---|---|
| Resumen diario | Movement Proposition, Rising Game |
| Locales generales | Wallpaper, Easy Lemon |
| Urgentes | Hidden Agenda, Cipher |
| Policiales (no graves) | Investigations, Lightless Dawn |
| Clima y servicios | Local Forecast, Airport Lounge |
| Cultura y fiestas | Arroz Con Pollo, Pamgaea |
| Reclamos vecinales | Inspired, Laid Back Guitars |
| Accidentes, tragedias y policiales graves | sin música (solo voz) |

`scripts/videos/reels_musica/componer.py` (música generada por código del 29/12) queda
solo como herramienta; sus pistas ya no se usan.

## Fotos y videos reales
Solo material del mismo hecho y con permiso: `data/material_reels/<id>/material.json`
(archivo, tipo foto|video, permiso, crédito, fecha). Sin permiso, sin archivo o con otra
fecha se descarta. Nunca material de otro acontecimiento ni generado por IA.

## Voz
Motor elegido el 30/12/2026: Chatterbox Multilingual (Resemble AI; código y pesos con
licencia MIT, uso comercial permitido; agrega una marca de agua inaudible). Corre en el
propio servidor, sin APIs pagas. Toma el timbre y el acento de una grabación de
referencia:

- `voces/referencia_femenina_ar.wav` (hablante arf 01523) y
  `voces/referencia_masculina_ar.wav` (hablante arm 06136): fragmentos del corpus
  OpenSLR 61 «Crowdsourced high-quality Argentinian Spanish speech data set»
  (Google, CC BY-SA 4.0), grabado por voluntarios para tecnologías de voz.
  Atribución: Guevara-Rukoz et al., LREC 2020, https://www.openslr.org/61/

Para una voz propia o con tonada del norte, reemplazar la referencia por ~10 s de una
persona que dé su consentimiento por escrito.

Las marcas de tiempo por palabra (subtítulos) salen de alinear con Whisper (faster-whisper,
MIT) local. Alternativa más liviana: Kokoro-82M (Apache-2.0), sección `voz.kokoro`.
Evaluación de voces (naturalidad UTMOS e inteligibilidad): `scripts/videos/voces/evaluar_voces.py`.

## Tipografía
Montserrat (OFL), ya incluida en `motor_noticias/meta/fuentes/`.
