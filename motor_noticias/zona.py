"""Zona de cobertura (14/12/2026): a redes y portada solo va lo de Libertador,
el Departamento Ledesma y el resto de Jujuy.

Se activa con `config/agenda.json` → "solo_zona_jujuy". El problema no era de
clasificación (la nota de Neuquén quedaba bien marcada como nacional) sino de
política: la cascada, los urgentes y la portada admitían lo de afuera.

No se cortan: lo que una persona cargó a mano, las piezas institucionales,
el informe diario ni el resumen del día. Las secciones Nacionales e
Internacionales del sitio conservan lo que ya tienen."""
import json
import re
import unicodedata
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


# Búsquedas de personas de otras localidades (24/12/2026): el informe del
# 21/12 mostró que llenaban las franjas de Facebook sin vínculo con
# Libertador ni Ledesma. Siguen en la web; a redes solo van las de la zona.
_RE_BUSQUEDA_PERSONA = re.compile(
    r"\b(se busca a|buscan a|busqueda de paradero|paradero de|desaparecid[oa]s?|averiguacion de paradero)\b"
)
_ZONA_PROPIA = (
    "libertador", "ledesma", "calilegua", "fraile pintado", "caimancito", "yuto", "el talar",
    "vinalito", "el piquete", "ramal", "chalican", "aguas negras",
)


def _normalizar(texto: str) -> str:
    normalizado = unicodedata.normalize("NFKD", (texto or "").lower())
    return "".join(c for c in normalizado if not unicodedata.combining(c))


def busqueda_sin_vinculo_local(noticia: dict, territorio: Optional[str] = None) -> bool:
    """True para una búsqueda de persona provincial que no nombra la zona
    propia: no compite por las redes. Lo cargado a mano nunca se corta."""
    if noticia.get("origen_ingreso") in ORIGENES_EXENTOS:
        return False
    if (territorio or noticia.get("territorio")) not in ("provincial", "nacional"):
        return False
    titulo = _normalizar(" ".join(noticia.get(c) or "" for c in ("titulo_original", "titulo_preparado")))
    if not _RE_BUSQUEDA_PERSONA.search(titulo):
        return False
    completo = titulo + " " + _normalizar(" ".join(noticia.get(c) or "" for c in ("texto_original", "texto_preparado")))
    return not any(re.search(rf"\b{re.escape(z)}\b", completo) for z in _ZONA_PROPIA)
