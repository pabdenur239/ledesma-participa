"""Separación entre periodismo, comercio propio y comunicación partidaria
(plan editorial 28/12/2026, `config/separacion_editorial.json`).

- Comercio propio (DOSIS): una nota que lo nombra no sale por ningún circuito
  periodístico automático (franjas, urgentes, inmediatas, series, reintentos).
  La publicidad rotulada vive en `publicidad.py` y no pasa por acá.
- Comunicación partidaria (el concejal propietario del medio): solo sale si
  una persona la aprobó en el panel; nunca por aprobación automática.
"""
import json
import re
import unicodedata
from functools import lru_cache
from pathlib import Path
from typing import Optional

from .models import RevisionEstado

CONFIG_PATH = Path(__file__).resolve().parent.parent / "config" / "separacion_editorial.json"
CAMPOS = ("titulo_original", "titulo_preparado", "texto_original", "texto_preparado")


@lru_cache(maxsize=1)
def _config() -> dict:
    try:
        with open(CONFIG_PATH, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return {"comercio_propio": ["dosis jeans", "dosis.jeans", "dosisjeans"], "comunicacion_partidaria": ["abdenur"]}


def _plano(texto: str) -> str:
    sin = unicodedata.normalize("NFKD", texto or "")
    return "".join(c for c in sin if not unicodedata.combining(c)).lower()


def _menciona(texto: str, terminos) -> bool:
    return any(re.search(rf"(?<![\w@.]){re.escape(_plano(t))}(?!\w)", texto) for t in terminos)


def aprobada_por_persona(noticia: dict) -> bool:
    return noticia.get("revision_estado") == RevisionEstado.APROBADA.value and not noticia.get("revision_automatica")


def motivo_separacion(noticia: dict) -> Optional[str]:
    """'comercio_propio' | 'comunicacion_partidaria' | None."""
    texto = _plano(" ".join(noticia.get(c) or "" for c in CAMPOS))
    config = _config()
    if _menciona(texto, config.get("comercio_propio", ())):
        return "comercio_propio"
    if _menciona(texto, config.get("comunicacion_partidaria", ())) and not aprobada_por_persona(noticia):
        return "comunicacion_partidaria"
    return None
