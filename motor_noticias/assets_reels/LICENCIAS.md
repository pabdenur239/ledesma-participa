# Recursos de los Reels formato noticiero (29/12/2026)

## Música (`musica/*.mp3`)
Composiciones originales de Ledesma Participa, escritas por código en
`scripts/videos/reels_musica/componer.py` (MIDI) y renderizadas con la soundfont
FluidR3 GM de Frank Wen, publicada bajo licencia MIT (paquete Ubuntu
`fluid-soundfont-gm`). No contienen pistas ni samples de bibliotecas de terceros:
se pueden publicar en Facebook e Instagram sin licencias pagas.

| Tema | Pistas | Cortina |
|---|---|---|
| Resumen diario | informativo_a, informativo_b | cortina_informativa |
| Urgentes | tension_a, tension_b | cortina_urgente |
| Policiales | policial_a, policial_b | cortina_sobria |
| Clima y servicios | suave_a, suave_b | cortina_informativa |
| Fiestas y cultura | festivo_a, festivo_b | cortina_festiva |
| Reclamos / general | neutral_a, neutral_b | cortina_informativa |
| Tragedias y accidentes graves | sin música (solo voz) | cortina_sobria |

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
