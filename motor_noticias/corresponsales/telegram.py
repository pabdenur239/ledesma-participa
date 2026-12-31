"""Corresponsales por Telegram (bot con chats privados, API gratuita).

Reutiliza todo el núcleo de corresponsales: acá solo está la conexión con
Telegram, la vinculación de cada persona con su número registrado mediante un
enlace de un solo uso y la lectura de los mensajes (consulta saliente
`getUpdates`: no expone ningún puerto). El token nunca se registra."""
import hashlib
import json
import logging
import secrets
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Optional

from .nucleo import ROL_ADMIN, Corresponsales
from .numeros import enmascarado
from .whatsapp import ErrorWhatsApp, MensajeEntrante

logger = logging.getLogger("motor_noticias.corresponsales.telegram")

HOST = "https://api.telegram.org"
TIMEOUT_SEGUNDOS = 20
# La API pública no deja que un bot descargue archivos más grandes.
MAX_DESCARGA = 20_000_000
HORAS_INVITACION = 48


class ErrorTelegram(ErrorWhatsApp):
    """Hereda el tipo de error que ya maneja el núcleo."""

    @property
    def ventana_cerrada(self) -> bool:
        return False

    @property
    def limite(self) -> bool:
        return self.codigo == 429


class ClienteTelegram:
    def __init__(self, *, token: Optional[str], modo: str = "simulacion", abrir=urllib.request.urlopen,
                 dormir=time.sleep):
        self._token = token
        self.modo = modo
        self._abrir = abrir
        self._dormir = dormir
        self.enviados_simulados = []

    @property
    def real(self) -> bool:
        return self.modo == "real" and bool(self._token)

    def llamar(self, metodo: str, datos: Optional[dict] = None, timeout: int = TIMEOUT_SEGUNDOS, reintentar=True):
        pedido = urllib.request.Request(f"{HOST}/bot{self._token}/{metodo}",
                                        data=json.dumps(datos or {}).encode("utf-8"), method="POST")
        pedido.add_header("Content-Type", "application/json")
        try:
            with self._abrir(pedido, timeout=timeout) as respuesta:
                cuerpo = json.loads(respuesta.read().decode("utf-8"))
        except urllib.error.HTTPError as error:
            try:
                detalle = json.loads(error.read().decode("utf-8"))
            except (ValueError, OSError):
                detalle = {}
            espera = (detalle.get("parameters") or {}).get("retry_after")
            if error.code == 429 and reintentar and espera and espera <= 30:
                self._dormir(espera)
                return self.llamar(metodo, datos, timeout, reintentar=False)
            raise ErrorTelegram(f"Telegram {error.code}: {detalle.get('description') or 'error'}",
                                codigo=error.code) from None
        except (urllib.error.URLError, OSError, ValueError) as error:
            raise ErrorTelegram(f"sin conexión con Telegram ({type(error).__name__})") from None
        if not cuerpo.get("ok"):
            raise ErrorTelegram("Telegram rechazó el pedido")
        return cuerpo.get("result")

    def enviar_texto(self, chat_id: str, texto: str) -> str:
        if not self.real:
            self.enviados_simulados.append({"a": str(chat_id), "texto": texto})
            return f"simulado-{len(self.enviados_simulados)}"
        r = self.llamar("sendMessage", {"chat_id": chat_id, "text": texto[:4096]})
        return str((r or {}).get("message_id") or "")

    def copiar(self, chat_destino: str, chat_origen: str, mensaje_id: int, leyenda: str) -> None:
        self.llamar("copyMessage", {"chat_id": chat_destino, "from_chat_id": chat_origen,
                                    "message_id": mensaje_id, "caption": leyenda})

    def descargar_media(self, file_id: str, max_bytes: int) -> tuple:
        if not self.real:
            raise ErrorTelegram("descarga no disponible fuera del modo real")
        tope = min(max_bytes, MAX_DESCARGA)
        info = self.llamar("getFile", {"file_id": file_id}) or {}
        ruta = info.get("file_path")
        if not ruta or int(info.get("file_size") or 0) > tope:
            raise ErrorTelegram("archivo demasiado grande")
        try:
            with self._abrir(urllib.request.Request(f"{HOST}/file/bot{self._token}/{ruta}"),
                             timeout=TIMEOUT_SEGUNDOS * 3) as respuesta:
                contenido = respuesta.read(tope + 1)
        except (urllib.error.URLError, OSError) as error:
            raise ErrorTelegram(f"no se pudo descargar ({type(error).__name__})") from None
        if len(contenido) > tope:
            raise ErrorTelegram("archivo demasiado grande")
        return contenido, None  # el tipo ya viene en el mensaje


def leer_mensaje(mensaje: dict, chat_id: str) -> Optional[MensajeEntrante]:
    """Traduce un mensaje de Telegram al formato común. None si no interesa."""
    comun = dict(wamid=f"tg-{chat_id}-{mensaje.get('message_id')}", wa_id=chat_id,
                 momento=datetime.fromtimestamp(int(mensaje.get("date") or 0), tz=timezone.utc),
                 reenviado=bool(mensaje.get("forward_origin") or mensaje.get("forward_date")))
    leyenda = mensaje.get("caption")
    if mensaje.get("text"):
        return MensajeEntrante(tipo="text", texto=mensaje["text"], **comun)
    if mensaje.get("photo"):
        foto = max(mensaje["photo"], key=lambda f: f.get("file_size") or 0)
        return MensajeEntrante(tipo="image", media_id=foto.get("file_id"), mime="image/jpeg", texto=leyenda, **comun)
    for clave, tipo, mime_defecto in (("voice", "audio", "audio/ogg"), ("audio", "audio", "audio/mpeg"),
                                      ("video", "video", "video/mp4"), ("video_note", "video", "video/mp4"),
                                      ("document", "document", None)):
        adjunto = mensaje.get(clave)
        if not adjunto:
            continue
        mime = adjunto.get("mime_type") or mime_defecto
        if tipo == "document":  # foto, audio o video enviados "como archivo"
            familia = (mime or "").split("/")[0]
            tipo = familia if familia in ("image", "audio", "video") else "document"
        return MensajeEntrante(tipo=tipo, media_id=adjunto.get("file_id"), mime=mime, texto=leyenda, **comun)
    return None


def _huella(codigo: str) -> str:
    return hashlib.sha256(codigo.encode("utf-8")).hexdigest()


def crear_enlace(almacen, bot_usuario: str, numero: str, rol: str, ahora: datetime) -> str:
    """Enlace individual, de un solo uso, que vence. Solo se guarda su huella."""
    codigo = secrets.token_urlsafe(24)
    almacen.crear_invitacion(_huella(codigo), numero, rol, ahora, ahora + timedelta(hours=HORAS_INVITACION))
    return f"https://t.me/{bot_usuario}?start={codigo}"


class CanalTelegram:
    """Une el bot con el núcleo de corresponsales."""

    def __init__(self, nucleo: Corresponsales, cliente: ClienteTelegram, bot_usuario: str):
        self.nucleo = nucleo
        self.cliente = cliente
        self.bot_usuario = bot_usuario
        almacen = nucleo.almacen
        nucleo.canal = "Telegram"
        nucleo.invitar = lambda numero, rol: crear_enlace(almacen, bot_usuario, numero, rol, nucleo.reloj())
        nucleo.desvincular = almacen.desvincular
        nucleo.mostrar_adjuntos = self._mostrar_adjuntos
        # Telegram no tiene ventana de 24 h ni cupo mensual.
        nucleo.config = {**nucleo.config, "horas_ventana_servicio": 24 * 365 * 100,
                         "max_mensajes_salientes_mes": 10 ** 9}
        guardado = almacen.ajuste("publicacion_automatica")
        if guardado is not None:
            nucleo.publicacion_automatica = guardado == "si"

    def procesar_update(self, update: dict) -> None:
        mensaje = update.get("message") or {}
        chat, autor = mensaje.get("chat") or {}, mensaje.get("from") or {}
        if chat.get("type") != "private" or autor.get("is_bot") or not autor.get("id"):
            return
        chat_id, usuario_id = str(chat["id"]), str(autor["id"])
        texto = (mensaje.get("text") or "").strip()
        if texto == "/start" or texto.startswith("/start "):
            self._vincular(chat_id, usuario_id, texto[6:].strip())
            return
        entrante = leer_mensaje(mensaje, chat_id)
        if entrante is None:
            return
        numero = self.nucleo.almacen.numero_vinculado(usuario_id)
        if numero is None:  # desconocido: no se guarda nada ni se responde
            self.nucleo.almacen.contar_desconocido(entrante.momento.date().isoformat())
            return
        # Las órdenes pueden escribirse como comando: /ayuda, /estado…
        if entrante.tipo == "text" and numero == self.nucleo.admin and entrante.texto.startswith("/"):
            entrante.texto = entrante.texto[1:]
        self.nucleo.recibir_mensaje(numero, chat_id, entrante)

    def _vincular(self, chat_id: str, usuario_id: str, codigo: str) -> None:
        almacen, ahora = self.nucleo.almacen, self.nucleo.reloj()
        actual = almacen.numero_vinculado(usuario_id)
        invitacion = almacen.invitacion_vigente(_huella(codigo), ahora) if codigo else None
        if invitacion is None:
            if actual and self.nucleo.rol_de(actual):
                self._responder(chat_id, "Ya estás conectado con Ledesma Participa. Mandá tu información cuando quieras.")
            elif codigo:
                self._responder(chat_id, "Ese enlace ya se usó o venció. Pedile uno nuevo a la redacción.")
            return
        numero, rol = invitacion["numero"], invitacion["rol"]
        if actual and actual != numero and actual == self.nucleo.admin:
            # La dirección abrió por error el enlace de otra persona: no se gasta.
            self._responder(chat_id, "Ese enlace es para un corresponsal. Reenviáselo sin abrirlo.")
            return
        if rol != ROL_ADMIN:
            fila = almacen.corresponsal(numero)
            if not fila or fila["estado"] != "activo":
                return
        elif numero != self.nucleo.admin:
            return
        almacen.vincular(_huella(codigo), usuario_id, numero, ahora)
        almacen.registrar_entrante(numero, chat_id, ahora)
        almacen.registrar("vinculado", None, f"{rol} {enmascarado(numero)}", ahora)
        if rol == ROL_ADMIN:
            self.nucleo._avisar_admin("Listo: este Telegram quedó como administrador de Ledesma Participa. "
                                      "Mandá AYUDA para ver las órdenes.")
            return
        self.nucleo._avisar(numero, "Listo: ya estás registrado como corresponsal de Ledesma Participa. Mandá el texto "
                            "(qué pasó, dónde y cuándo) y, si tenés, fotos, audios o videos.")
        self.nucleo._avisar_admin(f"{self.nucleo._nombre(numero)} ({enmascarado(numero)}) ya entró al bot.")

    def _responder(self, chat_id: str, texto: str) -> None:
        try:
            self.cliente.enviar_texto(chat_id, texto)
        except ErrorWhatsApp as error:
            logger.warning("No se pudo responder: %s", error)

    def _mostrar_adjuntos(self, envio: dict, mensajes: list) -> None:
        """La dirección ve las fotos, audios y videos antes de autorizar."""
        admin = self.nucleo.almacen.contacto(self.nucleo.admin)
        if not admin or not self.cliente.real or envio["numero"] == self.nucleo.admin:
            return
        for m in [m for m in mensajes if m.get("media_id")][:10]:
            chat_origen, _, mensaje_id = m["wamid"][len("tg-"):].rpartition("-")
            try:
                self.cliente.copiar(admin["wa_id"], chat_origen, int(mensaje_id), f"Adjunto de N{envio['id']}")
            except (ErrorWhatsApp, ValueError) as error:
                logger.warning("No se pudo mostrar un adjunto: %s", error)

    def atender(self, espera: int = 10) -> None:
        """Una vuelta: trae lo nuevo, lo guarda y confirma."""
        almacen = self.nucleo.almacen
        desde = int(almacen.ajuste("telegram_offset") or 0)
        updates = self.cliente.llamar("getUpdates", {"offset": desde, "timeout": espera,
                                                     "allowed_updates": ["message"]}, timeout=espera + 15) or []
        for update in updates:
            try:
                self.procesar_update(update)
            except Exception:  # un mensaje roto no frena a los demás
                logger.exception("Error guardando un mensaje de Telegram")
            almacen.guardar_ajuste("telegram_offset", str(int(update["update_id"]) + 1))
