"""Voz propia local y gratuita (Piper, codigo abierto) para Valentina y Mateo: alternativa a ElevenLabs sin gasto.

Voces (modelos ONNX, NO van al repo: carpeta LEDESMA_PIPER_DIR, por defecto /opt/ledesma-participa/modelos_voz/piper):
  valentina -> es_AR-daniela-high   (voz femenina rioplatense)
  mateo     -> es_MX-claude-high    (voz masculina)
Misma interfaz que voz_elevenlabs.sintetizar: escribe el audio y devuelve [(palabra, ini, fin)] para los subtitulos.
Se sintetiza frase por frase (limites exactos) y dentro de cada frase los tiempos se reparten por largo de palabra.
Requiere el paquete piper-tts en el entorno (.venv-videos). Sin modelos o sin paquete: SinVozLocal.
"""
import os
import re
import wave
from pathlib import Path

import numpy as np

VOCES = {"valentina": "es_AR-daniela-high", "mateo": "es_MX-claude-high"}
PAUSA_FRASE = 0.28
_CACHE = {}


class SinVozLocal(RuntimeError):
    pass


def carpeta_modelos():
    return Path(os.environ.get("LEDESMA_PIPER_DIR") or "/opt/ledesma-participa/modelos_voz/piper")


def disponible(presentador):
    try:
        import piper  # noqa: F401
    except Exception:
        return False
    return (carpeta_modelos() / f"{VOCES[presentador]}.onnx").exists()


def _voz(presentador):
    if presentador not in _CACHE:
        if not disponible(presentador):
            raise SinVozLocal(f"falta el paquete piper-tts o el modelo {VOCES[presentador]}.onnx en {carpeta_modelos()}")
        try:
            from piper import PiperVoice
        except Exception:
            from piper_tts import PiperVoice  # noqa: F401  (piper >= 2.0)
        _CACHE[presentador] = PiperVoice.load(str(carpeta_modelos() / f"{VOCES[presentador]}.onnx"))
    return _CACHE[presentador]


def _frases(texto):
    return [f.strip() for f in re.findall(r"[^.!?]+[.!?]*", texto) if f.strip()]


def sintetizar(texto, presentador, salida_wav):
    voz = _voz(presentador)
    pcm, sr, t, palabras = [], None, 0.0, []
    for frase in _frases(texto):
        trozos = []
        for ch in voz.synthesize(frase):
            trozos.append(np.frombuffer(ch.audio_int16_bytes, dtype=np.int16))
            sr = ch.sample_rate
        datos = np.concatenate(trozos) if trozos else np.zeros(0, dtype=np.int16)
        dur = len(datos) / sr
        ws = frase.split()
        pesos = np.array([len(w) + 2 for w in ws], dtype=float)
        lim = np.concatenate([[0.0], np.cumsum(pesos / pesos.sum()) * dur])
        for w, a, b in zip(ws, lim[:-1], lim[1:]):
            palabras.append((w, round(t + a, 3), round(t + b, 3)))
        pcm += [datos, np.zeros(int(PAUSA_FRASE * sr), dtype=np.int16)]
        t += dur + PAUSA_FRASE
    if not pcm:
        raise SinVozLocal("texto vacio")
    with wave.open(str(salida_wav), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(np.concatenate(pcm).tobytes())
    return palabras
