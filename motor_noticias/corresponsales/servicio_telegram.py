"""Servicio `ledesma-telegram`: bot de corresponsales. Solo conexiones
salientes (consulta a Telegram), sin puertos abiertos.

Variables (/etc/ledesma-telegram.env, root 600; nunca se registran):
  CORRESPONSALES_MODO                    apagado | real   (por defecto: apagado)
  TELEGRAM_TOKEN                         token que entrega @BotFather
  CORRESPONSALES_ADMIN                   número personal de la dirección
  CORRESPONSALES_PUBLICACION_AUTOMATICA  si | no (por defecto no; la orden AUTOMATICA la cambia)

  python run_telegram.py servir | configurar | enlace-admin | estado
"""
import getpass
import logging
import os
import time
from datetime import datetime, timezone
from pathlib import Path

from ..db import Database
from .almacen import Almacen
from .configurar import escribir_env, leer_env
from .nucleo import ROL_ADMIN, Corresponsales, cargar_config
from .numeros import canonico, enmascarado, es_valido
from .telegram import CanalTelegram, ClienteTelegram, ErrorTelegram, crear_enlace
from .transcripcion import crear_transcriptor

logger = logging.getLogger("motor_noticias.corresponsales.servicio_telegram")

RAIZ = Path(__file__).resolve().parent.parent.parent
DATA = RAIZ / "data"
RUTA_ALMACEN = DATA / "corresponsales_telegram.db"
RUTA_ENV = Path("/etc/ledesma-telegram.env")
CLAVES = ("CORRESPONSALES_MODO", "TELEGRAM_TOKEN", "CORRESPONSALES_ADMIN", "CORRESPONSALES_PUBLICACION_AUTOMATICA")


def _activo(entorno) -> bool:
    return (entorno.get("CORRESPONSALES_MODO", "").strip().lower() == "real"
            and bool(entorno.get("TELEGRAM_TOKEN")) and es_valido(entorno.get("CORRESPONSALES_ADMIN")))


def construir(entorno, cliente: ClienteTelegram, bot_usuario: str, redactor=None) -> CanalTelegram:
    from ..redaccion import crear_redactor

    nucleo = Corresponsales(
        almacen=Almacen(RUTA_ALMACEN), db=Database(DATA / "ledesma_participa.db"),
        redactor=redactor or crear_redactor(), cliente=cliente, admin_numero=entorno.get("CORRESPONSALES_ADMIN"),
        media_dir=DATA / "corresponsales" / "telegram", config=cargar_config(),
        publicacion_automatica=(entorno.get("CORRESPONSALES_PUBLICACION_AUTOMATICA") or "no").strip().lower() == "si",
        transcriptor=crear_transcriptor(),
    )
    return CanalTelegram(nucleo, cliente, bot_usuario)


def servir(entorno=os.environ) -> None:
    if not _activo(entorno):
        logger.info("Corresponsales Telegram APAGADO (falta configurar)")
        while True:
            time.sleep(3600)
    cliente = ClienteTelegram(token=entorno["TELEGRAM_TOKEN"], modo="real")
    bot = cliente.llamar("getMe")
    canal = construir(entorno, cliente, bot["username"])
    logger.info("Corresponsales Telegram activo (publicación automática: %s)",
                "sí" if canal.nucleo.publicacion_automatica else "no")
    while True:
        try:
            canal.atender(espera=10)
            canal.nucleo.ciclo()
        except ErrorTelegram as error:
            logger.warning("%s", error)
            time.sleep(15)
        except Exception:
            logger.exception("Error en el ciclo de Telegram")
            time.sleep(15)


def _como_dueno_de_datos() -> None:
    """Si se corre como root, la base sigue siendo del usuario del servicio."""
    if not hasattr(os, "chown") or os.geteuid() != 0:
        return
    dueno = DATA.stat()
    for archivo in DATA.glob(RUTA_ALMACEN.name + "*"):
        os.chown(archivo, dueno.st_uid, dueno.st_gid)


def enlace_admin(entorno: dict, bot_usuario: str) -> str:
    """Enlace de un solo uso para vincular el Telegram de la dirección."""
    almacen = Almacen(RUTA_ALMACEN)
    try:
        return crear_enlace(almacen, bot_usuario, canonico(entorno["CORRESPONSALES_ADMIN"]), ROL_ADMIN,
                            datetime.now(timezone.utc))
    finally:
        _como_dueno_de_datos()
        almacen.close()


def configurar(ruta: Path = RUTA_ENV, pedir=input, pedir_secreto=getpass.getpass, crear_cliente=None) -> None:
    valores = leer_env(ruta)
    token = pedir_secreto("Token de @BotFather (no se ve al escribir; Enter deja el actual): ").strip() \
        or valores.get("TELEGRAM_TOKEN")
    if not token:
        raise SystemExit("Falta el token; no se guardó nada.")
    cliente = (crear_cliente or (lambda t: ClienteTelegram(token=t, modo="real")))(token)
    try:
        bot = cliente.llamar("getMe")
    except ErrorTelegram as error:
        raise SystemExit(f"Telegram no aceptó el token ({error}); no se guardó nada.")
    admin = valores.get("CORRESPONSALES_ADMIN") or pedir("Número personal de la dirección: ").strip()
    if not es_valido(admin):
        raise SystemExit("Número de la dirección no válido; no se guardó nada.")
    valores.update({"TELEGRAM_TOKEN": token, "CORRESPONSALES_ADMIN": canonico(admin), "CORRESPONSALES_MODO": "real"})
    valores.setdefault("CORRESPONSALES_PUBLICACION_AUTOMATICA", "no")
    escribir_env(ruta, valores, CLAVES)
    print(f"Bot @{bot['username']} verificado. Administrador: {enmascarado(admin)}.")
    print("\nAbrí este enlace en TU celular y tocá INICIAR (un solo uso, vence en 48 h):\n")
    print("   " + enlace_admin(valores, bot["username"]))


def main(argv=None) -> None:
    import argparse

    parser = argparse.ArgumentParser(description="Corresponsales de Ledesma Participa por Telegram")
    parser.add_argument("accion", choices=("servir", "configurar", "enlace-admin", "estado"))
    accion = parser.parse_args(argv).accion
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if accion == "servir":
        servir()
    elif accion == "configurar":
        configurar()
    elif accion == "enlace-admin":
        valores = leer_env(RUTA_ENV)
        bot = ClienteTelegram(token=valores.get("TELEGRAM_TOKEN"), modo="real").llamar("getMe")
        print(enlace_admin(valores, bot["username"]))
    else:
        almacen = Almacen(RUTA_ALMACEN)
        print("Envíos por estado:", almacen.resumen_estados())
        print("Corresponsales registrados:", len(almacen.listar_corresponsales()))
        print("Avisos en cola:", len(almacen.salida_pendiente()))
        _como_dueno_de_datos()
