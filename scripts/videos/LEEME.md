# Videos con presentadores virtuales (Valentina Vega / Mateo Ferrer)

Unido desde la rama `piloto-audiovisual` (antes en `produccion_audiovisual/piloto_periodistas/`).

- Video vertical 1080x1920 (Reel), 30 a 60 s si la nota tiene contenido suficiente (no se rellena).
- Rótulo fijo "PRESENTADOR/A VIRTUAL", subtítulos y la foto real de la nota. Nunca imágenes generadas de hechos.
- Ventanas: ~10:00, ~19:00, urgentes, y noticiero diario ~20:30 (2 o 3 noticias, máximo 90 s).
- Voz: ElevenLabs (Melanie / Ignacio). Sin `ELEVENLABS_API_KEY` el programador no produce ni publica.
- Publicación: `config_publicacion.json` está en `false`. Una prueba `--sin-voz` nunca se publica.
- Sitio: cada Reel publicado queda en `data/videos_propios.json` y aparece en la sección Videos.

## VPS

Entorno propio (no usa `requirements.txt` del motor):

    python3 -m venv .venv-videos && .venv-videos/bin/pip install -r scripts/videos/requirements-videos.txt

Prueba sin voz ni publicación:

    LEDESMA_VIDEOS_DIR=/opt/ledesma-participa/data/videos_salida \
      .venv-videos/bin/python scripts/videos/producir_automatico.py --sin-voz

## Activación (pendiente: falta la voz en el servidor)

1. El propietario carga `ELEVENLABS_API_KEY` en el `.env` del servidor (nunca por chat ni en el repo).
2. Desactivar en la PC la tarea `LedesmaParticipa-Videos` (si no, se publica dos veces).
3. Copiar `scripts/videos/systemd/ledesma-videos.{service,timer}` a `/etc/systemd/system/`.
4. Poner `"publicacion_automatica": true` por GitHub y `systemctl enable --now ledesma-videos.timer`.
