"""Cliente mínimo de la API oficial de WhatsApp (Cloud API de Meta).

Solo tres operaciones: mandar un texto (mensaje de servicio, nunca
plantillas), consultar un archivo recibido y descargarlo. Sin librerías que
emulen WhatsApp Web: únicamente HTTPS contra graph.facebook.com con el token
del número del medio.

El token nunca se registra ni se devuelve en errores."""
import hashlib
import hmac
import json
import logging
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import List, Optional

logger = logging.getLogger("motor_noticias.corresponsales.whatsapp")

HOST_GRAPH = "https://graph.facebook.com"
TIMEOUT_SEGUNDOS = 20
# Códigos de Meta que significan "la ventana de 24 h está cerrada" o "hay que
# esperar": el aviso queda en cola, no se reintenta en loop.
CODIGOS_VENTANA_CERRADA = {131047, 131026, 470}
CODIGOS_LIMITE = {4, 80007, 130429, 131048, 131056}
# Meta corta la entrega cuando se agotó el tramo gratis y no hay método de
# pago: se trata como ventana cerrada (nunca se agrega un método de pago).
TIPOS_SOPORTADOS = ("text", "image", "audio", "video", "document")


class ErrorWhatsApp(Exception):
    def __init__(self, mensaje: str, codigo: Optional[int] = None):
        super().__init__(mensaje)
        self.codigo = codigo

    @property
    def ventana_cerrada(self) -> bool:
        return self.codigo in CODIGOS_VENTANA_CERRADA

    @property
    def limite(self) -> bool:
        return self.codigo in CODIGOS_LIMITE


def firma_valida(cuerpo: bytes, encabezado: Optional[str], app_secret: Optional[str]) -> bool:
    """Verifica X-Hub-Signature-256 (HMAC-SHA256 con el App Secret). Sin
    secreto configurado falla cerrado."""
    if not app_secret or not encabezado or not encabezado.startswith("sha256="):
        return False
    esperado = hmac.new(app_secret.encode("utf-8"), cuerpo, hashlib.sha256).hexdigest()
    return hmac.compare_digest(esperado, encabezado.split("=", 1)[1].strip())


@dataclass
class MensajeEntrante:
    wamid: str
    wa_id: str
    tipo: str
    momento: datetime
    texto: Optional[str] = None
    media_id: Optional[str] = None
    mime: Optional[str] = None
    reenviado: bool = False


@dataclass
class Notificacion:
    mensajes: List[MensajeEntrante] = field(default_factory=list)
    numero_receptor_id: Optional[str] = None


def leer_notificacion(datos: dict, phone_number_id: Optional[str] = None) -> Notificacion:
    """Extrae los mensajes del webhook `messages`. Ignora estados de entrega
    y lo que llegue a otro número de la misma cuenta."""
    resultado = Notificacion()
    if not isinstance(datos, dict) or datos.get("object") != "whatsapp_business_account":
        return resultado
    for entrada in datos.get("entry") or []:
        for cambio in entrada.get("changes") or []:
            if cambio.get("field") != "messages":
                continue
            valor = cambio.get("value") or {}
            receptor = (valor.get("metadata") or {}).get("phone_number_id")
            resultado.numero_receptor_id = receptor
            if phone_number_id and receptor and receptor != phone_number_id:
                continue
            for m in valor.get("messages") or []:
                tipo = m.get("type") or "desconocido"
                try:
                    momento = datetime.fromtimestamp(int(m.get("timestamp")), tz=timezone.utc)
                except (TypeError, ValueError):
                    momento = datetime.now(timezone.utc)
                entrante = MensajeEntrante(
                    wamid=str(m.get("id") or ""), wa_id=str(m.get("from") or ""), tipo=tipo, momento=momento,
                    reenviado=bool((m.get("context") or {}).get("forwarded")
                                   or (m.get("context") or {}).get("frequently_forwarded")),
                )
                if tipo == "text":
                    entrante.texto = (m.get("text") or {}).get("body")
                elif tipo in ("image", "audio", "video", "document"):
                    media = m.get(tipo) or {}
                    entrante.media_id = media.get("id")
                    entrante.mime = media.get("mime_type")
                    entrante.texto = media.get("caption")
                if entrante.wamid and entrante.wa_id:
                    resultado.mensajes.append(entrante)
    return resultado


class ClienteWhatsApp:
    """Modo `real` hace las llamadas; cualquier otro modo no toca la red."""

    def __init__(self, *, token: Optional[str], phone_number_id: Optional[str], graph_version: str = "v23.0",
                 modo: str = "simulacion", abrir=urllib.request.urlopen):
        self._token = token
        self.phone_number_id = phone_number_id
        self.graph_version = graph_version
        self.modo = modo
        self._abrir = abrir
        self.enviados_simulados: List[dict] = []

    @property
    def real(self) -> bool:
        return self.modo == "real" and bool(self._token) and bool(self.phone_number_id)

    def _pedido(self, url: str, datos: Optional[dict] = None) -> urllib.request.Request:
        cuerpo = json.dumps(datos).encode("utf-8") if datos is not None else None
        pedido = urllib.request.Request(url, data=cuerpo, method="POST" if cuerpo else "GET")
        pedido.add_header("Authorization", f"Bearer {self._token}")
        if cuerpo:
            pedido.add_header("Content-Type", "application/json")
        return pedido

    def _json(self, pedido: urllib.request.Request) -> dict:
        try:
            with self._abrir(pedido, timeout=TIMEOUT_SEGUNDOS) as respuesta:
                return json.loads(respuesta.read().decode("utf-8") or "{}")
        except urllib.error.HTTPError as error:
            try:
                detalle = json.loads(error.read().decode("utf-8") or "{}").get("error") or {}
            except (ValueError, OSError):
                detalle = {}
            codigo = detalle.get("code")
            raise ErrorWhatsApp(f"HTTP {error.code}: {detalle.get('message') or 'error de Meta'}",
                                codigo=int(codigo) if isinstance(codigo, int) else None) from None
        except (urllib.error.URLError, OSError, ValueError) as error:
            raise ErrorWhatsApp(f"sin conexión con Meta ({type(error).__name__})") from None

    def enviar_texto(self, wa_id: str, texto: str) -> str:
        if not self.real:
            self.enviados_simulados.append({"a": wa_id, "texto": texto})
            logger.info("[simulación] aviso a …%s (%d caracteres)", wa_id[-4:], len(texto))
            return f"simulado-{len(self.enviados_simulados)}"
        url = f"{HOST_GRAPH}/{self.graph_version}/{self.phone_number_id}/messages"
        datos = {
            "messaging_product": "whatsapp", "recipient_type": "individual", "to": wa_id,
            "type": "text", "text": {"body": texto[:4096], "preview_url": True},
        }
        respuesta = self._json(self._pedido(url, datos))
        mensajes = respuesta.get("messages") or [{}]
        return str(mensajes[0].get("id") or "")

    def descargar_media(self, media_id: str, max_bytes: int) -> tuple:
        """(contenido, mime). Nunca descarga más de `max_bytes`."""
        if not self.real:
            raise ErrorWhatsApp("descarga no disponible fuera del modo real")
        info = self._json(self._pedido(f"{HOST_GRAPH}/{self.graph_version}/{media_id}"))
        url, mime, tamano = info.get("url"), info.get("mime_type"), int(info.get("file_size") or 0)
        if not url or not str(url).startswith("https://"):
            raise ErrorWhatsApp("Meta no devolvió una URL de descarga válida")
        if tamano and tamano > max_bytes:
            raise ErrorWhatsApp(f"archivo demasiado grande ({tamano // 1_000_000} MB)")
        try:
            with self._abrir(self._pedido(url), timeout=TIMEOUT_SEGUNDOS * 3) as respuesta:
                contenido = respuesta.read(max_bytes + 1)
        except (urllib.error.URLError, OSError) as error:
            raise ErrorWhatsApp(f"no se pudo descargar el archivo ({type(error).__name__})") from None
        if len(contenido) > max_bytes:
            raise ErrorWhatsApp("archivo demasiado grande")
        return contenido, mime
