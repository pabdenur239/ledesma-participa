"""Normalización de números de WhatsApp (foco en Argentina).

WhatsApp identifica a cada contacto por su `wa_id` (solo dígitos, con código
de país). En Argentina el celular va como 54 9 + área + número; algunos
lugares lo escriben sin el 9 o con el 15 local. Se compara siempre por la
forma canónica 549XXXXXXXXXX."""
import re
from typing import Optional

_RE_NO_DIGITO = re.compile(r"\D+")


def canonico(numero: Optional[str]) -> Optional[str]:
    digitos = _RE_NO_DIGITO.sub("", numero or "")
    if digitos.startswith("00"):
        digitos = digitos[2:]
    if not digitos:
        return None
    if digitos.startswith("54"):
        resto = digitos[2:]
        if resto.startswith("9") and len(resto) == 11:
            return "54" + resto
        if len(resto) == 10:
            return "549" + resto
        # 54 + área + 15 + número (12 dígitos después del 54): se quita el 15.
        if len(resto) == 12:
            for largo_area in (2, 3, 4):
                if resto[largo_area:largo_area + 2] == "15":
                    return "549" + resto[:largo_area] + resto[largo_area + 2:]
        return digitos
    # Número argentino escrito sin código de país (10 dígitos: área + número).
    if len(digitos) == 10:
        return "549" + digitos
    if len(digitos) == 11 and digitos.startswith("0"):
        return "549" + digitos[1:]
    return digitos


def es_valido(numero: Optional[str]) -> bool:
    c = canonico(numero)
    return bool(c) and 10 <= len(c) <= 15


def enmascarado(numero: Optional[str]) -> str:
    """Para mostrar o registrar sin exponer el número completo."""
    c = canonico(numero) or ""
    return f"…{c[-4:]}" if len(c) >= 4 else "…"
