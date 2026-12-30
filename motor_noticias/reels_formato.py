"""Puente entre el ciclo de Reels (motor_noticias/reels.py) y el formato de
noticiero aprobado por el propietario el 30/12/2026 (reels_noticiero.py).

La voz (Chatterbox, MIT) y la alineación (Whisper, MIT) necesitan torch, que
vive en un entorno aparte (.venv-voz) para no tocar el entorno principal de la
app. Este módulo usa solo la biblioteca estándar: arma el pedido, corre la
producción con prioridad baja (NEXORA tiene prioridad en el servidor) y lee el
informe. No publica nada.
"""
from __future__ import annotations

import json
import logging
import os
import subprocess
import tempfile
from pathlib import Path
from typing import Optional

RAIZ = Path(__file__).resolve().parent.parent
CONFIG_PATH = RAIZ / "config" / "reels_noticiero.json"
SCRIPT = RAIZ / "scripts" / "videos" / "producir_reel.py"

logger = logging.getLogger("motor_noticias.reels_formato")


class ReelNoAprobado(RuntimeError):
    """El Reel no pasó el control de calidad o no se pudo producir."""


def _entorno(cfg_path: Path = CONFIG_PATH) -> dict:
    try:
        cfg = json.loads(Path(cfg_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        cfg = {}
    e = cfg.get("entorno", {})
    python = Path(e.get("python", ".venv-voz/bin/python"))
    return {"python": python if python.is_absolute() else RAIZ / python,
            "limite_s": int(e.get("limite_s", 2700)), "nice": int(e.get("nice", 19)),
            "hilos": int(cfg.get("voz", {}).get("hilos", 2))}


def disponible(cfg_path: Path = CONFIG_PATH) -> bool:
    return _entorno(cfg_path)["python"].is_file()


def producir(historias: list, tipo: str, salida: Path, fecha_legible: str,
             cfg_path: Path = CONFIG_PATH, ejecutar=None) -> dict:
    """historias: dicts con id, titulo, oraciones, fuente, lugar, territorio,
    categoria, urgente, foto (ruta o None) y fecha (dd/mm/aaaa). Devuelve el
    informe del Reel aprobado; lanza ReelNoAprobado si no pasa el control."""
    entorno = _entorno(cfg_path)
    if ejecutar is None and not entorno["python"].is_file():
        raise ReelNoAprobado(f"Falta el entorno de voz ({entorno['python']}).")
    salida = Path(salida)
    salida.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="reel_") as tmp:
        pedido = Path(tmp) / "pedido.json"
        informe_path = Path(tmp) / "informe.json"
        pedido.write_text(json.dumps({"tipo": tipo, "salida": str(salida), "fecha_legible": fecha_legible,
                                      "historias": historias}, ensure_ascii=False, default=str), encoding="utf-8")
        cmd = ["nice", "-n", str(entorno["nice"]), str(entorno["python"]), str(SCRIPT), str(pedido), str(informe_path)]
        hilos = str(entorno["hilos"])
        env = {**os.environ, "OMP_NUM_THREADS": hilos, "MKL_NUM_THREADS": hilos, "TOKENIZERS_PARALLELISM": "false",
               "HF_HUB_OFFLINE": "1"}  # modelos ya bajados en el servidor: nunca descargar en un ciclo
        try:
            if ejecutar is not None:
                codigo = ejecutar(cmd, pedido, informe_path)
            else:
                r = subprocess.run(cmd, cwd=str(RAIZ), env=env, capture_output=True, text=True,
                                   timeout=entorno["limite_s"])
                codigo = r.returncode
                if codigo not in (0, 3):
                    logger.warning("Producción de Reel terminó con %s: %s", codigo, (r.stderr or "")[-800:])
        except subprocess.TimeoutExpired:
            salida.unlink(missing_ok=True)
            raise ReelNoAprobado(f"La producción superó {entorno['limite_s']} s.")
        try:
            informe = json.loads(informe_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            informe = {"aprobado": False, "motivo": f"la producción terminó sin informe (código {codigo})"}
    if codigo != 0 or not informe.get("aprobado") or not salida.is_file():
        salida.unlink(missing_ok=True)
        raise ReelNoAprobado(informe.get("motivo") or "control de calidad")
    return informe


def prelocutar(guiones: list, limite_s: int, carga_maxima: float, cfg_path: Path = CONFIG_PATH,
               ejecutar=None) -> dict:
    """Prepara por adelantado la voz de guiones candidatos (sin video ni publicación).
    guiones: [{"tipo", "historias": [dicts como en producir]}]. Nunca lanza: devuelve el informe."""
    entorno = _entorno(cfg_path)
    if ejecutar is None and not entorno["python"].is_file():
        return {"aprobado": False, "motivo": "falta el entorno de voz"}
    with tempfile.TemporaryDirectory(prefix="reel_voz_") as tmp:
        pedido = Path(tmp) / "pedido.json"
        informe_path = Path(tmp) / "informe.json"
        pedido.write_text(json.dumps({"modo": "prelocutar", "guiones": guiones, "limite_s": limite_s,
                                      "carga_maxima": carga_maxima}, ensure_ascii=False, default=str),
                          encoding="utf-8")
        cmd = ["nice", "-n", str(entorno["nice"]), "ionice", "-c3", str(entorno["python"]), str(SCRIPT),
               str(pedido), str(informe_path)]
        hilos = str(entorno["hilos"])
        env = {**os.environ, "OMP_NUM_THREADS": hilos, "MKL_NUM_THREADS": hilos, "TOKENIZERS_PARALLELISM": "false",
               "HF_HUB_OFFLINE": "1"}
        try:
            if ejecutar is not None:
                ejecutar(cmd, pedido, informe_path)
            else:
                subprocess.run(cmd, cwd=str(RAIZ), env=env, capture_output=True, text=True,
                               timeout=int(limite_s) + 240)
        except (subprocess.TimeoutExpired, OSError) as error:
            return {"aprobado": False, "motivo": f"{type(error).__name__}"}
        try:
            return json.loads(informe_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"aprobado": False, "motivo": "sin informe"}


def credito_musica(informe: Optional[dict]) -> str:
    return ((informe or {}).get("tratamiento") or {}).get("credito_musica") or ""
