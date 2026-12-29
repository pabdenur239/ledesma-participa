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
Kokoro-82M (modelo y voces Apache-2.0, uso comercial permitido), en ONNX, corrida
en el propio servidor. Fonemas con espeak-ng (incluido en `piper-tts`). No se
envía texto a servicios externos ni hay costo por uso. El modelo NO va en el
repositorio: se instala en `data/modelos/voz/kokoro-multi-lang-v1_0/`
(model.onnx, voices.bin, tokens.txt) desde la release `tts-models` de
k2-fsa/sherpa-onnx en GitHub.

## Tipografía
Montserrat (OFL), ya incluida en `motor_noticias/meta/fuentes/`.
