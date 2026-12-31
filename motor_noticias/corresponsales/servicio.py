"""Servicio `ledesma-corresponsales`: webhook de WhatsApp en 127.0.0.1 y un
hilo de trabajo que procesa lo recibido cada pocos segundos.

La exposición pública (HTTPS) la da el túnel de Cloudflare existente, que
solo debe dejar pasar la ruta del webhook. Variables (archivo de entorno
fuera del repo, permisos 600; nunca se registran):

  CORRESPONSALES_MODO            apagado | simulacion | real   (por defecto: apagado)
  WHATSAPP_TOKEN                 token de usuario del sistema con whatsapp_business_messaging
  WHATSAPP_PHONE_NUMBER_ID       id del número del medio en la API
  WHATSAPP_APP_SECRET            App Secret (verifica la firma de cada webhook)
  WHATSAPP_VERIFY_TOKEN          texto propio para la verificación del webhook
  CORRESPONSALES_ADMIN           número personal de la dirección (con código de país)
  CORRESPONSALES_PUBLICACION_AUTOMATICA  si | no   (por defecto: no → todo pasa por la dirección)

En `simulacion` no se llama a Meta y las noticias van a una base de PRUEBA
(data/corresponsales_prueba.db), nunca a la web ni a las redes."""
import hmac
import json
import logging
import os
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Optional

from ..db import Database
from .almacen import Almacen
from .nucleo import Corresponsales, cargar_config
from .transcripcion import crear_transcriptor
from .whatsapp import ClienteWhatsApp, firma_valida

logger = logging.getLogger("motor_noticias.corresponsales.servicio")

RAIZ = Path(__file__).resolve().parent.parent.parent
DATA = RAIZ / "data"
RUTA_WEBHOOK = "/whatsapp/webhook"
RUTA_SALUD = "/whatsapp/salud"
MAX_CUERPO = 1_000_000
MODOS = ("apagado", "simulacion", "real")
SEGUNDOS_CICLO = 10


class Contexto:
    def __init__(self, entorno=os.environ):
        self.modo = entorno.get("CORRESPONSALES_MODO", "apagado").strip().lower()
        if self.modo not in MODOS:
            self.modo = "apagado"
        self.token = entorno.get("WHATSAPP_TOKEN") or None
        self.phone_number_id = entorno.get("WHATSAPP_PHONE_NUMBER_ID") or None
        self.app_secret = entorno.get("WHATSAPP_APP_SECRET") or None
        self.verify_token = entorno.get("WHATSAPP_VERIFY_TOKEN") or None
        self.admin = entorno.get("CORRESPONSALES_ADMIN") or None
        self.publicacion_automatica = (entorno.get("CORRESPONSALES_PUBLICACION_AUTOMATICA") or "no").strip().lower() == "si"
        self.config = cargar_config()
        if self.modo == "real" and not all((self.token, self.phone_number_id, self.app_secret, self.verify_token, self.admin)):
            logger.error("Modo real sin todas las variables: queda apagado")
            self.modo = "apagado"

    def problemas(self) -> list:
        faltan = [n for n, v in (("WHATSAPP_TOKEN", self.token), ("WHATSAPP_PHONE_NUMBER_ID", self.phone_number_id),
                                 ("WHATSAPP_APP_SECRET", self.app_secret), ("WHATSAPP_VERIFY_TOKEN", self.verify_token),
                                 ("CORRESPONSALES_ADMIN", self.admin)) if not v]
        return faltan


def construir(contexto: Contexto, redactor=None) -> Corresponsales:
    from ..redaccion import crear_redactor

    real = contexto.modo == "real"
    almacen = Almacen(DATA / ("corresponsales.db" if real else "corresponsales_simulacion.db"))
    db = Database(DATA / ("ledesma_participa.db" if real else "corresponsales_prueba.db"))
    cliente = ClienteWhatsApp(token=contexto.token, phone_number_id=contexto.phone_number_id,
                              graph_version=contexto.config.get("graph_version", "v23.0"), modo=contexto.modo)
    return Corresponsales(
        almacen=almacen, db=db, redactor=redactor or crear_redactor(), cliente=cliente,
        admin_numero=contexto.admin, media_dir=DATA / "corresponsales" / "media",
        config=contexto.config, publicar_en_portal=real, publicacion_automatica=contexto.publicacion_automatica,
        transcriptor=crear_transcriptor() if real else None,
    )


def crear_handler(contexto: Contexto, corresponsales: Optional[Corresponsales], despertar: threading.Event):
    class Handler(BaseHTTPRequestHandler):
        server_version = "LP"
        sys_version = ""

        def log_message(self, *args):  # sin access log: no registrar números ni IPs
            return

        def _responder(self, estado: int, cuerpo: bytes = b"", tipo: str = "text/plain; charset=utf-8"):
            self.send_response(estado)
            self.send_header("Content-Type", tipo)
            self.send_header("Content-Length", str(len(cuerpo)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            if cuerpo:
                self.wfile.write(cuerpo)

        def do_GET(self):
            partes = urllib.parse.urlsplit(self.path)
            if partes.path == RUTA_SALUD:
                self._responder(200, json.dumps({"ok": True, "modo": contexto.modo}).encode(), "application/json")
                return
            if partes.path != RUTA_WEBHOOK or contexto.modo == "apagado":
                self._responder(404)
                return
            q = urllib.parse.parse_qs(partes.query)
            modo, token, reto = (q.get(k, [""])[0] for k in ("hub.mode", "hub.verify_token", "hub.challenge"))
            if (modo == "subscribe" and contexto.verify_token and reto
                    and hmac.compare_digest(token.encode(), contexto.verify_token.encode())):
                self._responder(200, reto[:200].encode())
            else:
                self._responder(403)

        def do_POST(self):
            if urllib.parse.urlsplit(self.path).path != RUTA_WEBHOOK or contexto.modo == "apagado" or corresponsales is None:
                self._responder(404)
                return
            try:
                largo = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                largo = 0
            if largo <= 0 or largo > MAX_CUERPO:
                self._responder(413)
                return
            cuerpo = self.rfile.read(largo)
            if not firma_valida(cuerpo, self.headers.get("X-Hub-Signature-256"), contexto.app_secret):
                self._responder(401)
                return
            try:
                datos = json.loads(cuerpo.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                self._responder(400)
                return
            try:
                if corresponsales.recibir(datos, contexto.phone_number_id):
                    despertar.set()
            except Exception:
                logger.exception("Error guardando un webhook")
                self._responder(500)
                return
            self._responder(200, b"ok")

    return Handler


def _trabajar(corresponsales: Corresponsales, despertar: threading.Event, parar: threading.Event) -> None:
    while not parar.is_set():
        try:
            corresponsales.ciclo()
        except Exception:
            logger.exception("Error en el ciclo de corresponsales")
        despertar.wait(SEGUNDOS_CICLO)
        despertar.clear()


def servir(puerto: int = 8030, contexto: Optional[Contexto] = None) -> None:
    contexto = contexto or Contexto()
    corresponsales = construir(contexto) if contexto.modo != "apagado" else None
    despertar, parar = threading.Event(), threading.Event()
    if corresponsales is not None:
        threading.Thread(target=_trabajar, args=(corresponsales, despertar, parar), daemon=True).start()
    if contexto.modo == "apagado":
        faltan = contexto.problemas()
        logger.info("Corresponsales WhatsApp APAGADO%s", f" (faltan: {', '.join(faltan)})" if faltan else "")
    else:
        logger.info("Corresponsales WhatsApp en modo %s (publicación automática: %s)", contexto.modo,
                    "sí" if contexto.publicacion_automatica else "no")
    servidor = ThreadingHTTPServer(("127.0.0.1", puerto), crear_handler(contexto, corresponsales, despertar))
    try:
        servidor.serve_forever()
    finally:
        parar.set()
        servidor.server_close()


def main(argv=None) -> None:
    import argparse

    parser = argparse.ArgumentParser(description="Corresponsales de Ledesma Participa por WhatsApp")
    sub = parser.add_subparsers(dest="accion", required=True)
    p_servir = sub.add_parser("servir")
    p_servir.add_argument("--puerto", type=int, default=8030)
    sub.add_parser("estado", help="resumen sin datos privados")
    sub.add_parser("configurar", help="cargar credenciales (en tu terminal, como root)")
    sub.add_parser("comprobar", help="consultar en Meta el número configurado")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if args.accion == "servir":
        servir(args.puerto)
        return
    if args.accion in ("configurar", "comprobar"):
        from .configurar import comprobar, configurar

        if args.accion == "configurar":
            configurar()
        elif not comprobar():
            raise SystemExit(1)
        return
    contexto = Contexto()
    print(f"Modo: {contexto.modo} | publicación automática: {'sí' if contexto.publicacion_automatica else 'no'}")
    faltan = contexto.problemas()
    print("Variables faltantes: " + (", ".join(faltan) if faltan else "ninguna"))
    ruta = DATA / "corresponsales.db"
    if ruta.exists():
        almacen = Almacen(ruta)
        print("Envíos por estado:", almacen.resumen_estados())
        print("Corresponsales registrados:", len(almacen.listar_corresponsales()))
        print("Avisos en cola:", len(almacen.salida_pendiente()))


if __name__ == "__main__":
    main()
