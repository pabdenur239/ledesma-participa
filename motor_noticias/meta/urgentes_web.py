"""Urgentes sin esperar el ciclo del sitio: antes de publicar una urgente,
si su nota propia todavía no responde en ledesmaparticipa.com.ar, se
regenera y despliega el sitio en el momento y se espera a que la página esté
pública. Así el enlace del post nunca es un 404 y la urgente no queda
esperando la próxima corrida de 15 minutos. Si el despliegue falla, la urgente
sigue por los reintentos existentes (el publicador no difunde enlaces rotos)."""
import logging
import time
from typing import Optional

from ..models import Estado

logger = logging.getLogger("motor_noticias.meta.urgentes_web")

ESPERA_PUBLICACION_SEGUNDOS = 150
INTERVALO_VERIFICACION_SEGUNDOS = 10
# Evita regenerar el sitio en cada corrida por una urgente que no llega a
# tener página (p. ej. no entra al portal): como mucho una vez por ventana.
MIN_SEGUNDOS_ENTRE_DESPLIEGUES = 240
_ultimo_intento: dict = {"t": None}


def _urgentes_sin_pagina(db, fecha: str) -> list:
    from .publicador import _falta_enlace_propio_publico, _urgente_sin_trabajo_pendiente

    pendientes = []
    for item in db.listar_agenda(fecha):
        if item["tipo"] not in ("urgente", "inmediata") or not item.get("noticia_id"):
            continue
        clave = f"{item['tipo']}-{item['id']}"
        if _urgente_sin_trabajo_pendiente(db, fecha, clave):
            continue
        noticia = db.obtener(item["noticia_id"])
        if not noticia or noticia["estado"] == Estado.PUBLICADA.value:
            continue
        if _falta_enlace_propio_publico(noticia):
            pendientes.append(noticia)
    return pendientes


def asegurar_paginas_urgentes(
    db, fecha: str, generar=None, desplegar=None, ahora=time.monotonic, dormir=time.sleep,
    espera_maxima: int = ESPERA_PUBLICACION_SEGUNDOS,
) -> Optional[bool]:
    """None si no había nada que preparar; True si todas las páginas pendientes
    quedaron públicas; False si no (la publicación se difiere a reintentos)."""
    from ..sitio.bloqueo import bloqueo_sitio
    from ..sitio.deploy import desplegar_sitio
    from ..sitio.generador import SALIDA_DEFAULT, deploy_automatico_habilitado, generar_sitio
    from ..sitio.urls import url_nota_propia_publica

    pendientes = _urgentes_sin_pagina(db, fecha)
    if not pendientes:
        return None
    ultimo = _ultimo_intento["t"]
    if ultimo is not None and ahora() - ultimo < MIN_SEGUNDOS_ENTRE_DESPLIEGUES:
        return False
    _ultimo_intento["t"] = ahora()

    generar = generar or (lambda: generar_sitio(db.path, SALIDA_DEFAULT))
    desplegar = desplegar or (desplegar_sitio if deploy_automatico_habilitado() else None)
    try:
        with bloqueo_sitio() as obtenido:
            if not obtenido:
                logger.warning("Urgentes: otro proceso mantiene bloqueado el sitio; se reintenta luego.")
                return False
            generar()
            resultado = desplegar() if desplegar else None
            if resultado is not None and resultado.resultado == "error":
                logger.error("Urgentes: fallo real de despliegue (%s); quedan para reintentos.", resultado.detalle)
                return False
    except Exception:
        logger.exception("Urgentes: no se pudo preparar el sitio; quedan para reintentos.")
        return False

    limite = ahora() + espera_maxima
    while True:
        pendientes = [n for n in pendientes if url_nota_propia_publica(n) is None]
        if not pendientes:
            return True
        if ahora() >= limite:
            logger.warning("Urgentes: %d página(s) aún no públicas tras esperar; reintentos.", len(pendientes))
            return False
        dormir(INTERVALO_VERIFICACION_SEGUNDOS)
