"""Órdenes que la dirección manda desde su WhatsApp personal.

Solo se toma como orden un mensaje que coincide EXACTO con un formato
conocido; cualquier otro texto es contenido para una noticia. Así un texto
reenviado que empieza con "Cancelaron el corte…" nunca cancela nada."""
import re
import unicodedata
from dataclasses import dataclass
from typing import Optional


@dataclass
class Orden:
    nombre: str
    envio_id: Optional[int] = None
    numero: Optional[str] = None
    nombre_persona: Optional[str] = None
    titulo: Optional[str] = None
    texto: Optional[str] = None


def _plano(texto: str) -> str:
    descompuesto = unicodedata.normalize("NFKD", texto)
    return "".join(c for c in descompuesto if not unicodedata.combining(c)).upper()


_ID = r"(?:N|#)?\s*(\d{1,7})"
_RE_AUTOMATICA = re.compile(r"^\s*AUTOMATICA\s+(SI|NO)\s*[.!]?\s*$")
_RE_SIMPLE = re.compile(r"^\s*(AYUDA|MENU|PENDIENTES|ESTADO|CORRESPONSALES)\s*[.!]?\s*$")
_RE_CON_ID = re.compile(rf"^\s*(PUBLICAR|CANCELAR)(?:\s+{_ID})?\s*[.!]?\s*$")
_RE_CORREGIR_ORIGINAL = re.compile(r"^\s*corregir(?:\s+(?:n|#)?\s*(\d{1,7})(?=\s|$|:))?\s*[:\-]?\s*(.*)$",
                                   re.DOTALL | re.IGNORECASE)
_RE_ALTA = re.compile(r"^\s*ALTA\s+(\+?\d[\d\s\-()]{6,22}\d)\s+([^\d\s+].{1,80})$", re.IGNORECASE)
_RE_NUMERO = re.compile(r"^\s*(BAJA|ELIMINAR|SUSPENDER|REACTIVAR|INVITAR)\s+(\+?[\d\s\-()]{8,22})\s*$")
_RE_CAMPO_TITULO = re.compile(r"(?im)^\s*T[IÍ]TULO\s*:\s*(.+?)\s*$")


def _separar_correccion(resto: str) -> tuple:
    """CORREGIR 12 TÍTULO: … / TEXTO: …  → (titulo, texto). Sin etiquetas,
    todo lo que sigue es el texto nuevo de la nota (el título queda)."""
    resto = (resto or "").strip()
    if not resto:
        return None, None
    titulo = texto = None
    lineas = resto.splitlines()
    m_titulo = _RE_CAMPO_TITULO.search(resto)
    if m_titulo:
        titulo = m_titulo.group(1).strip()
    idx_texto = None
    for i, linea in enumerate(lineas):
        if _plano(linea).strip().startswith("TEXTO:"):
            idx_texto = i
            break
    if idx_texto is not None:
        primera = lineas[idx_texto].split(":", 1)[1]
        texto = "\n".join([primera] + lineas[idx_texto + 1:]).strip() or None
    if not m_titulo and idx_texto is None:
        texto = resto
    return titulo, texto


def interpretar(mensaje: Optional[str]) -> Optional[Orden]:
    if not mensaje or len(mensaje) > 20000:
        return None
    plano = _plano(mensaje)
    m = _RE_SIMPLE.match(plano)
    if m:
        nombre = "AYUDA" if m.group(1) == "MENU" else m.group(1)
        return Orden(nombre)
    m = _RE_AUTOMATICA.match(plano)
    if m:
        return Orden("AUTOMATICA", texto=m.group(1))
    m = _RE_CON_ID.match(plano)
    if m:
        return Orden(m.group(1), envio_id=int(m.group(2)) if m.group(2) else None)
    m = _RE_CORREGIR_ORIGINAL.match(mensaje)
    if m and plano.lstrip().startswith("CORREGIR"):
        titulo, texto = _separar_correccion(m.group(2))
        return Orden("CORREGIR", envio_id=int(m.group(1)) if m.group(1) else None, titulo=titulo, texto=texto)
    m = _RE_ALTA.match(mensaje.strip())
    if m:
        return Orden("ALTA", numero=m.group(1).strip(), nombre_persona=m.group(2).strip())
    m = _RE_NUMERO.match(plano)
    if m:
        nombre = "BAJA" if m.group(1) == "ELIMINAR" else m.group(1)
        return Orden(nombre, numero=m.group(2).strip())
    return None


AYUDA = (
    "Órdenes de Ledesma Participa por WhatsApp:\n"
    "• PUBLICAR 12 — publica la noticia N12\n"
    "• CORREGIR 12 TÍTULO: … TEXTO: … — cambia título y/o texto (sin etiquetas, cambia el texto)\n"
    "• CANCELAR 12 — no se publica (si ya estaba en la web, sale en la próxima actualización)\n"
    "• PENDIENTES — lo que espera tu autorización\n"
    "• ESTADO — resumen y avisos en cola\n"
    "• ALTA 3886123456 Nombre Apellido — registra un corresponsal\n"
    "• SUSPENDER / REACTIVAR / BAJA 3886123456\n"
    "• CORRESPONSALES — lista de registrados\n"
    "Si hay una sola pendiente, alcanza con PUBLICAR, CORREGIR o CANCELAR sin número.\n"
    "Cualquier otro mensaje o reenvío que mandes se prepara como noticia y te llega la vista previa."
)
