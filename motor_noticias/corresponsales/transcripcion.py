"""Transcripción local y gratuita de audios (faster-whisper, el mismo modelo
que ya usan los Reels). Corre en un proceso aparte con el entorno `.venv-voz`
y prioridad baja. Lo transcripto nunca se publica sin la dirección."""
import logging
import os
import subprocess
import sys
from pathlib import Path
from typing import Callable, Optional

logger = logging.getLogger("motor_noticias.corresponsales.transcripcion")

RAIZ = Path(__file__).resolve().parent.parent.parent
TIMEOUT_SEGUNDOS = 900


def crear_transcriptor(python: Optional[Path] = None) -> Optional[Callable[[str], Optional[str]]]:
    """None si no está el entorno de voz: los audios quedan para la dirección."""
    python = python or RAIZ / ".venv-voz" / "bin" / "python"
    if not Path(python).exists():
        return None

    def transcribir(archivo: str) -> Optional[str]:
        orden = [str(python), "-m", "motor_noticias.corresponsales.transcripcion", str(archivo)]
        if os.name == "posix":
            orden = ["nice", "-n", "19"] + orden
        try:
            r = subprocess.run(orden, cwd=str(RAIZ), capture_output=True, timeout=TIMEOUT_SEGUNDOS, check=True,
                               env={**os.environ, "PYTHONIOENCODING": "utf-8"})
        except (subprocess.SubprocessError, OSError) as error:
            logger.warning("No se pudo transcribir un audio (%s)", type(error).__name__)
            return None
        return r.stdout.decode("utf-8", "replace").strip() or None

    return transcribir


def _cargar_audio(archivo: str):
    """Decodifica con ffmpeg a 16 kHz mono: el lector propio de faster-whisper
    no es compatible con la versión de `av` instalada en el servidor."""
    import numpy as np

    pcm = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", archivo, "-f", "f32le", "-ac", "1",
                          "-ar", "16000", "-"], capture_output=True, check=True, timeout=120).stdout
    return np.frombuffer(pcm, dtype=np.float32)


def main() -> None:
    from faster_whisper import WhisperModel

    modelo = WhisperModel("small", device="cpu", compute_type="int8", cpu_threads=2)
    segmentos, _ = modelo.transcribe(_cargar_audio(sys.argv[1]), language="es", beam_size=5, vad_filter=True)
    sys.stdout.write(" ".join(s.text.strip() for s in segmentos).strip())


if __name__ == "__main__":
    main()
