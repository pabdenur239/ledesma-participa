"""Noticiero diario: hasta 3 noticias de Libertador / Ledesma / Jujuy, cada una producida con el flujo aprobado
(producir_automatico.py, con foto real de la nota, subtitulos y rotulo de presentador virtual) y unidas en un solo
Reel de 90 segundos como maximo. No publica: devuelve el MP4 para la cola."""
import re
import subprocess
from datetime import datetime, timedelta
from pathlib import Path

import cola_publicacion as cp
import generar_piloto as gp

MIN_NOTICIAS, MAX_NOTICIAS, MAX_SEGUNDOS, HORAS = 2, 3, 90.0, 30


def elegir(noticias, puntaje, riesgo, prioridad, excluir, ahora_=None):
    ahora_ = ahora_ or cp.ahora()
    lim = ahora_ - timedelta(hours=HORAS)
    cands = []
    for n in noticias:
        if not n.get("imagen") or not n.get("bajada") or n["fuente_nombre"].lower().startswith("ledesma participa"):
            continue
        if datetime.fromisoformat(n["fecha_iso"]) < lim or prioridad(n) > 3:
            continue
        if re.search(excluir, (n["titulo"] + " " + n["bajada"]).lower()) or riesgo(n):
            continue
        cands.append((prioridad(n), -puntaje(n), n))
    elegidas = []
    for _, _, n in sorted(cands, key=lambda c: c[:2]):
        if not any(cp.similitud(n["titulo"], e["titulo"]) >= 0.5 for e in elegidas):
            elegidas.append(n)
    return elegidas


def duracion(mp4):
    r = subprocess.run([gp.ffmpeg_exe(), "-i", str(mp4)], capture_output=True, text=True, errors="replace")
    m = re.search(r"Duration: (\d+):(\d+):([\d.]+)", r.stderr)
    return int(m[1]) * 3600 + int(m[2]) * 60 + float(m[3]) if m else 0.0


def unir(partes, salida):
    lista = Path(salida).with_suffix(".txt")
    lista.write_text("".join(f"file '{Path(p).resolve().as_posix()}'\n" for p in partes), encoding="utf-8")
    r = subprocess.run([gp.ffmpeg_exe(), "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(lista),
                        "-c:v", "copy", "-c:a", "aac", "-ar", "44100", "-movflags", "+faststart", str(salida)],
                       capture_output=True, text=True, errors="replace")
    if r.returncode != 0:
        raise RuntimeError("no se pudo unir el noticiero: " + r.stderr[-300:])
    return Path(salida)


def armar(candidatas, generar, salida, sin_voz=False, log=print, medir=duracion, juntar=unir):
    """(mp4, noticias usadas) o (None, []) si no se logran al menos 2 segmentos que entren en 90 s."""
    partes, usadas, total = [], [], 0.0
    for n in candidatas:
        if len(partes) == MAX_NOTICIAS:
            break
        try:
            mp4 = generar(n, "noticiero", sin_voz)
        except Exception as e:  # una nota que no pasa la validacion no frena el noticiero
            log(f"  noticiero: omitida {n['id']}: {str(e)[:200]}")
            continue
        seg = medir(mp4)
        if total + seg > MAX_SEGUNDOS:
            continue
        partes.append(mp4)
        usadas.append(n)
        total += seg
    if len(partes) < MIN_NOTICIAS:
        return None, []
    return juntar(partes, salida), usadas
