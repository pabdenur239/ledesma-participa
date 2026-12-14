"""Zona de cobertura (14/12/2026): a redes y portada solo va lo de Libertador,
el Departamento Ledesma y el resto de Jujuy.

Se activa con `config/agenda.json` → "solo_zona_jujuy". El problema no era de
clasificación (la nota de Neuquén quedaba bien marcada como nacional) sino de
política: la cascada, los urgentes y la portada admitían lo de afuera.

No se cortan: lo que una persona cargó a mano, las piezas institucionales,
el informe diario ni el resumen del día. Las secciones Nacionales e
Internacionales del sitio conservan lo que ya tienen."""
import json
from pathlib import Path
from typing import Optional

from .categorias import territorio_vigente
from .models import OrigenIngreso

CONFIG_PATH_DEFAULT = Path(__file__).resolve().parent.parent / "config" / "agenda.json"
TERRITORIOS_DE_ZONA = ("local", "departamental", "provincial", "institucional")
ORIGENES_EXENTOS = (
    OrigenIngreso.MANUAL.value,
    OrigenIngreso.INSTITUCIONAL.value,
    OrigenIngreso.RESUMEN_DIARIO.value,
)
PREFIJO_INFORME_DIARIO = "https://ledesma-participa.local/informe-diario/"


def filtro_de_zona_activo(path: Optional[Path] = None) -> bool:
    try:
        with open(path or CONFIG_PATH_DEFAULT, encoding="utf-8") as f:
            return bool(json.load(f).get("solo_zona_jujuy", False))
    except (OSError, ValueError):
        return False


def fuera_de_zona(noticia: dict, territorio: Optional[str] = None) -> bool:
    """True si el filtro está activo y la nota no es de la zona. `territorio`
    evita volver a clasificar cuando quien llama ya lo calculó."""
    if not filtro_de_zona_activo():
        return False
    if noticia.get("origen_ingreso") in ORIGENES_EXENTOS:
        return False
    if (noticia.get("url_normalizada") or noticia.get("url_fuente") or "").startswith(PREFIJO_INFORME_DIARIO):
        return False
    return (territorio or territorio_vigente(noticia)) not in TERRITORIOS_DE_ZONA
