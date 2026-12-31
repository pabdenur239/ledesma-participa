"""Lógica de los corresponsales por WhatsApp: recepción, armado de la
noticia, decisión de publicación, órdenes de la dirección y avisos.

Reglas que no se relajan:
- La noticia entra por `ingreso_manual.cargar_noticia_manual`: mismo
  circuito editorial (deduplicación, territorio, elegibilidad, redacción
  propia, riesgo editorial) que cualquier otra fuente.
- Mientras espera autorización queda RETENIDA (revisión `rechazada`), así
  ninguna franja, urgente ni el portal la toman por su cuenta. PUBLICAR la
  aprueba y la manda a la web/app; en redes sale si la elige la grilla
  editorial, como el resto.
- Solo se publica sola la de un corresponsal activo, con texto propio,
  sin riesgo editorial, sin palabras sensibles, sin posible duplicado, sin
  audios (la transcripción puede fallar) y sin reenvíos. Todo lo demás espera a la dirección.
- Lo que manda la dirección nunca se publica sin su PUBLICAR.
- Nunca se inventa: título y texto salen del redactor del proyecto sobre lo
  que mandó la persona, o de lo que escribe la dirección con CORREGIR."""
import hashlib
import json
import logging
import re
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, List, Optional

from ..db import CATEGORIAS_RIESGO_REVISABLES_PORTAL, Database
from ..ingreso_manual import ErrorIngresoManual, _titulo_o_recorte_literal, buscar_mismo_hecho, cargar_noticia_manual
from ..models import Estado, RevisionEstado
from ..motor_editorial import ZONA_JUJUY, generar_agenda
from ..pipeline import CATEGORIA_SIN_REDACCION_PROPIA
from ..portal import fecha_local
from . import almacen as A
from .almacen import Almacen, ahora_iso, desde_iso
from .comandos import AYUDA, Orden, interpretar
from .numeros import canonico, enmascarado, es_valido
from .whatsapp import ClienteWhatsApp, ErrorWhatsApp, leer_notificacion

logger = logging.getLogger("motor_noticias.corresponsales")

CONFIG_PATH_DEFAULT = Path(__file__).resolve().parent.parent.parent / "config" / "corresponsales.json"
ROL_ADMIN = "administrador"
ROL_CORRESPONSAL = "corresponsal"
EXTENSIONES = {
    "image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp",
    "audio/ogg": ".ogg", "audio/mpeg": ".mp3", "audio/mp4": ".m4a", "audio/aac": ".aac", "audio/amr": ".amr",
    "video/mp4": ".mp4", "video/3gpp": ".3gp", "video/quicktime": ".mov", "audio/x-m4a": ".m4a",
}
TERRITORIOS_AUTOMATICOS = ("local", "departamental", "provincial")
MAX_INTENTOS_AVISO = 5


def cargar_config(path: Optional[Path] = None) -> dict:
    with open(path or CONFIG_PATH_DEFAULT, encoding="utf-8") as archivo:
        return json.load(archivo)


def _plano(texto: str) -> str:
    descompuesto = unicodedata.normalize("NFKD", (texto or "").lower())
    return "".join(c for c in descompuesto if not unicodedata.combining(c))


def palabras_sensibles(texto: str, palabras: List[str]) -> List[str]:
    plano = " " + re.sub(r"[^a-z0-9ñ]+", " ", _plano(texto)) + " "
    return [p for p in palabras if f" {_plano(p)} " in plano]


def _ref(envio_id: int) -> str:
    return f"N{envio_id}"


class Corresponsales:
    def __init__(self, *, almacen: Almacen, db: Database, redactor, cliente: ClienteWhatsApp,
                 admin_numero: Optional[str], media_dir: Path, config: Optional[dict] = None,
                 verificar_enlace: Optional[Callable[[dict], Optional[str]]] = None,
                 publicar_en_portal: bool = True, publicacion_automatica: bool = True,
                 reloj: Optional[Callable[[], datetime]] = None,
                 transcriptor: Optional[Callable[[str], Optional[str]]] = None):
        self.transcriptor = transcriptor
        # Lo que cambia según el canal (WhatsApp por defecto; Telegram los reemplaza).
        self.canal = "WhatsApp"
        self.invitar: Optional[Callable[[str, str], str]] = None
        self.desvincular: Optional[Callable[[str], None]] = None
        self.mostrar_adjuntos: Optional[Callable[[dict, list], None]] = None
        self.almacen = almacen
        self.db = db
        self.redactor = redactor
        self.cliente = cliente
        self.admin = canonico(admin_numero)
        self.media_dir = Path(media_dir)
        self.config = config or cargar_config()
        self.verificar_enlace = verificar_enlace or _verificar_enlace_publico
        self.publicar_en_portal = publicar_en_portal
        self.publicacion_automatica = publicacion_automatica
        self.reloj = reloj or (lambda: datetime.now(timezone.utc))

    # ------------------------------------------------------------------
    # Entrada (hilo del webhook): solo guarda, nunca procesa ni llama a Meta.
    # ------------------------------------------------------------------
    def rol_de(self, numero: str) -> Optional[str]:
        if self.admin and numero == self.admin:
            return ROL_ADMIN
        fila = self.almacen.corresponsal(numero)
        if fila and fila["estado"] == "activo":
            return ROL_CORRESPONSAL
        if fila and fila["estado"] == "suspendido":
            return "suspendido"
        return None

    def recibir(self, datos: dict, phone_number_id: Optional[str] = None) -> int:
        notificacion = leer_notificacion(datos, phone_number_id)
        guardados = 0
        for m in notificacion.mensajes:
            numero = canonico(m.wa_id)
            if not numero:
                continue
            guardados += self.recibir_mensaje(numero, m.wa_id, m)
        return guardados

    def recibir_mensaje(self, numero: str, contacto_id: str, m) -> int:
            """Guarda un mensaje de una persona ya identificada por su número."""
            rol = self.rol_de(numero)
            if rol is None:
                # Privacidad: de un número ajeno no se guarda nada del contenido.
                self.almacen.contar_desconocido(m.momento.astimezone(ZONA_JUJUY).date().isoformat())
                if self.config.get("responder_a_desconocidos"):
                    self.almacen.registrar_entrante(numero, contacto_id, m.momento)
                    if self.almacen.salida_pendiente_de(numero, self.reloj()) == 0:
                        self.almacen.encolar(numero, "Este WhatsApp recibe información de corresponsales registrados "
                                             "de Ledesma Participa.", self.reloj(), 1)
                return 0
            self.almacen.registrar_entrante(numero, contacto_id, m.momento)
            if rol == "suspendido":
                if self.almacen.salida_pendiente_de(numero, self.reloj()) == 0:
                    self.almacen.encolar(numero, "Tu alta como corresponsal de Ledesma Participa está suspendida. "
                                         "Por ahora no podemos recibir tu información.", self.reloj(), 1)
                return 0
            return int(self.almacen.guardar_mensaje(
                wamid=m.wamid, numero=numero, rol=rol, tipo=m.tipo, texto=m.texto, media_id=m.media_id,
                mime=m.mime, reenviado=m.reenviado, recibido_en=m.momento,
            ))

    # ------------------------------------------------------------------
    # Ciclo (hilo de trabajo): todo lo demás.
    # ------------------------------------------------------------------
    def ciclo(self) -> None:
        for mensaje in self.almacen.mensajes_sin_procesar():
            try:
                self._procesar_mensaje(mensaje)
            except Exception as error:  # un mensaje roto no frena a los demás
                logger.exception("Error procesando un mensaje")
                self.almacen.marcar_mensaje(mensaje["wamid"], mensaje.get("envio_id"))
                self._avisar_admin(f"Problema al procesar un mensaje recibido ({type(error).__name__}). "
                                   "Quedó registrado; si era una noticia, pedí que la reenvíen.")
        self._cerrar_envios_listos()
        self._revisar_enlaces()
        self._enviar_cola()

    def _procesar_mensaje(self, mensaje: dict) -> None:
        numero, rol = mensaje["numero"], mensaje["rol"]
        if rol == ROL_ADMIN and mensaje["tipo"] == "text":
            orden = interpretar(mensaje.get("texto"))
            if orden is not None:
                self.almacen.marcar_mensaje(mensaje["wamid"])
                self._ejecutar_orden(orden)
                return
        if mensaje["tipo"] not in ("text", "image", "audio", "video", "document"):
            self.almacen.marcar_mensaje(mensaje["wamid"])
            return
        envio = self.almacen.envio_abierto(numero)
        momento = desde_iso(mensaje["recibido_en"])
        if envio is None:
            if rol == ROL_CORRESPONSAL:
                limite = int(self.config.get("max_envios_por_hora_por_corresponsal", 6))
                if self.almacen.envios_recientes_de(numero, self.reloj() - timedelta(hours=1)) >= limite:
                    self.almacen.marcar_mensaje(mensaje["wamid"])
                    self._avisar_admin(f"Un corresponsal ({self._nombre(numero)}) superó {limite} envíos en una hora; "
                                       "los siguientes mensajes no se procesaron.")
                    return
            envio_id = self.almacen.crear_envio(numero, rol, self._nombre(numero), momento)
            self.almacen.registrar("recibida", envio_id, f"rol={rol}", self.reloj())
            if rol == ROL_CORRESPONSAL:
                self._avisar(numero, f"Recibido ({_ref(envio_id)}). Si tenés más fotos o datos, mandalos ahora. "
                             "Te avisamos cuando se publique.")
        else:
            envio_id = envio["id"]
            if len(self.almacen.mensajes_de_envio(envio_id)) >= int(self.config.get("max_mensajes_por_envio", 30)):
                self.almacen.marcar_mensaje(mensaje["wamid"])
                return
            ultimo = max(desde_iso(envio["ultimo_mensaje_en"]), momento)
            self.almacen.actualizar_envio(envio_id, ultimo_mensaje_en=ahora_iso(ultimo))
        self.almacen.marcar_mensaje(mensaje["wamid"], envio_id)
        if mensaje.get("media_id"):
            self._descargar(mensaje, envio_id)

    def _nombre(self, numero: str) -> str:
        if numero == self.admin:
            return "Dirección"
        fila = self.almacen.corresponsal(numero)
        return fila["nombre"] if fila else enmascarado(numero)

    def _descargar(self, mensaje: dict, envio_id: int) -> None:
        tipo = mensaje["tipo"]
        limite_mb = {"image": "max_mb_imagen", "audio": "max_mb_audio", "video": "max_mb_video"}.get(tipo)
        if limite_mb is None:
            return  # documentos: se cuentan, no se descargan
        if not self.cliente.real:
            return
        try:
            contenido, mime = self.cliente.descargar_media(mensaje["media_id"], int(self.config.get(limite_mb, 8)) * 1_000_000)
        except ErrorWhatsApp as error:
            self.almacen.registrar("media_no_descargada", envio_id, f"{tipo}: {error}", self.reloj())
            self._avisar(mensaje["numero"], f"No pude descargar un archivo de {_ref(envio_id)} ({error}). "
                         "Probá mandarlo más liviano.")
            return
        extension = EXTENSIONES.get((mime or mensaje.get("mime") or "").split(";")[0].strip())
        if extension is None:
            self.almacen.registrar("media_tipo_no_soportado", envio_id, tipo, self.reloj())
            return
        carpeta = self.media_dir / str(envio_id)
        carpeta.mkdir(parents=True, exist_ok=True)
        nombre = hashlib.sha256(mensaje["wamid"].encode()).hexdigest()[:16] + extension
        destino = carpeta / nombre
        destino.write_bytes(contenido)
        self.almacen.guardar_archivo_mensaje(mensaje["wamid"], str(destino))

    # ------------------------------------------------------------------
    # Cierre de un envío: se arma la noticia.
    # ------------------------------------------------------------------
    def _cerrar_envios_listos(self) -> None:
        ahora = self.reloj()
        espera = timedelta(seconds=int(self.config.get("segundos_agrupacion", 120)))
        for envio in self.almacen.envios_en_estado(A.ABIERTO):
            if ahora - desde_iso(envio["ultimo_mensaje_en"]) < espera:
                continue
            try:
                self._cerrar_envio(envio, ahora)
            except Exception as error:
                logger.exception("Error cerrando el envío %s", envio["id"])
                self.almacen.actualizar_envio(envio["id"], estado=A.ERROR, motivo=type(error).__name__)
                self.almacen.registrar("error", envio["id"], type(error).__name__, ahora)
                self._avisar_admin(f"Error al preparar {_ref(envio['id'])} ({type(error).__name__}). "
                                   "La noticia no se publicó.")

    def _partes(self, envio_id: int) -> dict:
        mensajes = self.almacen.mensajes_de_envio(envio_id)
        textos = [m["texto"].strip() for m in mensajes if (m.get("texto") or "").strip()]
        return {
            "texto": "\n\n".join(textos),
            "fotos": [m for m in mensajes if m["tipo"] == "image"],
            "audios": [m for m in mensajes if m["tipo"] == "audio"],
            "videos": [m for m in mensajes if m["tipo"] == "video"],
            "documentos": [m for m in mensajes if m["tipo"] == "document"],
            "reenviado": any(m["reenviado"] for m in mensajes),
        }

    def _cerrar_envio(self, envio: dict, ahora: datetime) -> None:
        partes = self._partes(envio["id"])
        self._transcribir(envio["id"], partes)
        if not partes["texto"]:
            espera = timedelta(hours=float(self.config.get("horas_espera_texto", 2)))
            if not envio["pedido_texto"]:
                self.almacen.actualizar_envio(envio["id"], pedido_texto=1)
                if envio["rol"] == ROL_CORRESPONSAL:
                    self._avisar(envio["numero"], f"Para preparar la noticia ({_ref(envio['id'])}) necesitamos el texto: "
                                 "qué pasó, dónde y cuándo. Mandalo en un mensaje.")
                else:
                    self._avisar_admin(f"{_ref(envio['id'])}: llegaron archivos sin texto. Mandá el texto en un mensaje "
                                       f"o CORREGIR {envio['id']} TEXTO: …")
                return
            if ahora - desde_iso(envio["ultimo_mensaje_en"]) < espera:
                return
            self._pasar_a_pendiente(envio, None, "llegaron archivos sin texto")
            return
        self._crear_noticia(envio, partes)

    def _transcribir(self, envio_id: int, partes: dict) -> None:
        """Suma al texto lo que se entiende de cada audio; siempre va a revisión."""
        dichos = []
        for audio in partes["audios"]:
            archivo = audio.get("archivo")
            if self.transcriptor and archivo and Path(archivo).is_file():
                dicho = (self.transcriptor(archivo) or "").strip()
                if dicho:
                    dichos.append(dicho)
        partes["transcriptos"] = len(dichos)
        if dichos:
            partes["texto"] = "\n\n".join(t for t in [partes["texto"], *dichos] if t)
            self.almacen.registrar("audio_transcripto", envio_id, f"{len(dichos)} audio(s)", self.reloj())

    def _crear_noticia(self, envio: dict, partes: dict, titulo: Optional[str] = None,
                       texto_admin: Optional[str] = None) -> None:
        envio_id = envio["id"]
        texto = texto_admin or partes["texto"]
        es_admin = envio["rol"] == ROL_ADMIN
        fuente = (self.config.get("fuente_administrador") if es_admin
                  else self.config.get("etiqueta_fuente", "{nombre}").format(nombre=envio["nombre"] or "Corresponsal"))[:150]
        motivos = []
        mismo = buscar_mismo_hecho(self.db, _titulo_o_recorte_literal(titulo, texto))
        if mismo:
            motivos.append(f"posible duplicado de «{(mismo.get('titulo') or '')[:80]}»")
        notas = [f"Corresponsales {self.canal} {_ref(envio_id)} ({'dirección' if es_admin else 'corresponsal: ' + (envio['nombre'] or '')})."]
        if partes["fotos"]:
            notas.append(f"{len(partes['fotos'])} foto(s) recibida(s).")
        if partes["audios"]:
            transcriptos = partes.get("transcriptos", 0)
            notas.append(f"{len(partes['audios'])} audio(s), {transcriptos} transcripto(s) automáticamente.")
            motivos.append("texto transcripto de un audio: revisalo" if transcriptos == len(partes["audios"])
                           else "trae audio sin transcribir")
        if partes["videos"]:
            notas.append(f"{len(partes['videos'])} video(s) guardado(s) como referencia interna.")
        if partes["reenviado"]:
            motivos.append("incluye mensajes reenviados")
        try:
            resultado = cargar_noticia_manual(
                self.db, self.redactor, fuente=fuente, texto=texto, titulo=titulo,
                observacion_interna=" ".join(notas), actualizar_agenda=False,
            )
        except ErrorIngresoManual as error:
            self._pasar_a_pendiente(envio, None, f"no se pudo cargar: {error}")
            return
        noticia_id = resultado.noticia_id
        if resultado.resultado_pipeline == "duplicado":
            self.almacen.actualizar_envio(envio_id, estado=A.DUPLICADA, motivo="ya estaba cargada", noticia_id=noticia_id)
            self.almacen.registrar("duplicada", envio_id, None, self.reloj())
            self._avisar_admin(f"{_ref(envio_id)} de {envio['nombre']}: ya estaba cargada (duplicado exacto). No se publica de nuevo.")
            if not es_admin:
                self._avisar(envio["numero"], f"Esa información ({_ref(envio_id)}) ya la teníamos cargada. ¡Gracias!")
            return
        if noticia_id is None or resultado.resultado_pipeline == "descartada":
            self.almacen.actualizar_envio(envio_id, estado=A.DESCARTADA, motivo=resultado.estado, noticia_id=noticia_id)
            self.almacen.registrar("descartada", envio_id, resultado.estado, self.reloj())
            self._avisar_admin(f"{_ref(envio_id)} de {envio['nombre']}: el filtro editorial no la tomó "
                               "(texto insuficiente o fuera de cobertura). No se publica.")
            if not es_admin:
                self._avisar(envio["numero"], f"Revisamos tu información ({_ref(envio_id)}) y por ahora no se publica. "
                             "Si podés, mandá más datos: qué pasó, dónde, cuándo y quién informa.")
            return
        self._retener(noticia_id)
        self._asignar_foto(noticia_id, partes)
        noticia = self.db.obtener(noticia_id) or {}
        self.almacen.actualizar_envio(envio_id, noticia_id=noticia_id)
        envio = self.almacen.envio(envio_id)
        motivos += self._motivos_de_revision(noticia, texto)
        if not self.publicacion_automatica:
            motivos.append("publicación automática desactivada (período de prueba)")
        if es_admin:
            self._pasar_a_pendiente(envio, noticia, "enviada por la dirección")
            return
        if motivos:
            self._pasar_a_pendiente(envio, noticia, "; ".join(motivos))
            self._avisar(envio["numero"], f"Tu información ({_ref(envio_id)}) quedó en revisión de la dirección.")
            return
        titulo_nota = noticia.get("titulo_preparado") or noticia.get("titulo_original") or ""
        motivo = self.publicar(envio, automatica=True)
        if motivo:
            self._pasar_a_pendiente(envio, noticia, motivo)
            self._avisar(envio["numero"], f"Tu información ({_ref(envio_id)}) quedó en revisión de la dirección.")
            return
        self._avisar_admin(f"{_ref(envio_id)} recibida de {envio['nombre']}: «{titulo_nota[:120]}». "
                           "Cumple los criterios y se publica sola; te mando el enlace cuando esté en la web. "
                           f"Para frenarla: CANCELAR {envio_id}")

    def _motivos_de_revision(self, noticia: dict, texto: str) -> List[str]:
        motivos = []
        if noticia.get("requiere_revision_especial") or noticia.get("categoria_riesgo"):
            motivos.append(f"riesgo editorial ({noticia.get('categoria_riesgo') or noticia.get('motivo_revision_especial') or 'revisión especial'})")
        sensibles = palabras_sensibles(f"{noticia.get('titulo_preparado') or ''} {texto}",
                                       self.config.get("palabras_revision_obligatoria", []))
        if sensibles:
            motivos.append("tema sensible (" + ", ".join(sensibles[:4]) + ")")
        if len(texto.strip()) < int(self.config.get("longitud_minima_texto", 60)):
            motivos.append("texto muy corto")
        if noticia.get("territorio") not in TERRITORIOS_AUTOMATICOS:
            motivos.append("fuera de Jujuy o sin ubicar")
        if not (noticia.get("texto_preparado") or "").strip():
            motivos.append("sin redacción propia")
        return motivos

    def _retener(self, noticia_id: int) -> None:
        """Mientras no esté autorizada, ninguna franja, urgente ni el portal la toma."""
        fila = self.db.obtener(noticia_id) or {}
        self.db.actualizar_revision(
            noticia_id, RevisionEstado.RECHAZADA.value,
            titulo_revisado=fila.get("titulo_revisado"), texto_revisado=fila.get("texto_revisado"),
            fecha_revision=fila.get("fecha_revision"), automatica=False,
        )

    def _asignar_foto(self, noticia_id: int, partes: dict) -> None:
        for foto in partes["fotos"]:
            if foto.get("archivo") and Path(foto["archivo"]).is_file():
                self.db.actualizar_imagen_publicacion(noticia_id, foto["archivo"], False)
                return

    def _pasar_a_pendiente(self, envio: dict, noticia: Optional[dict], motivo: str) -> None:
        self.almacen.actualizar_envio(envio["id"], estado=A.PENDIENTE, motivo=motivo[:300])
        self.almacen.registrar("pendiente", envio["id"], motivo[:300], self.reloj())
        if self.mostrar_adjuntos:
            self.mostrar_adjuntos(envio, self.almacen.mensajes_de_envio(envio["id"]))
        self._avisar_admin(self._vista_previa(self.almacen.envio(envio["id"]), noticia, motivo))

    def _vista_previa(self, envio: dict, noticia: Optional[dict], motivo: Optional[str]) -> str:
        n = envio["id"]
        partes = self._partes(n)
        if noticia:
            titulo = noticia.get("titulo_revisado") or noticia.get("titulo_preparado") or noticia.get("titulo_original") or ""
            texto = noticia.get("texto_revisado") or noticia.get("texto_preparado") or noticia.get("texto_original") or ""
            fuente = noticia.get("nombre_fuente") or ""
        else:
            titulo, texto, fuente = "(sin título todavía)", partes["texto"] or "(sin texto)", envio["nombre"] or ""
        extras = []
        for etiqueta, clave in (("fotos", "fotos"), ("audios", "audios"), ("videos", "videos")):
            if partes[clave]:
                extras.append(f"{len(partes[clave])} {etiqueta}")
        lineas = [f"VISTA PREVIA {_ref(n)} — de {envio['nombre']}"]
        if motivo:
            lineas.append(f"Revisión: {motivo}")
        lineas += [f"TÍTULO: {titulo}", f"TEXTO: {texto[:2500]}", f"Fuente: {fuente}"]
        if extras:
            lineas.append("Adjuntos: " + ", ".join(extras))
        lineas.append(f"Respondé: PUBLICAR {n} · CORREGIR {n} TÍTULO: … TEXTO: … · CANCELAR {n}")
        return "\n".join(lineas)

    # ------------------------------------------------------------------
    # Publicar, corregir, cancelar.
    # ------------------------------------------------------------------
    def publicar(self, envio: dict, automatica: bool = False) -> Optional[str]:
        """Devuelve None si quedó autorizada, o el motivo por el que no se pudo."""
        noticia = self.db.obtener(envio["noticia_id"]) if envio.get("noticia_id") else None
        if not noticia:
            return "todavía no tiene texto para publicar: usá CORREGIR con el texto"
        if noticia["estado"] != Estado.PREPARADA.value:
            return f"la noticia está en estado «{noticia['estado']}» y no puede publicarse desde acá"
        riesgo = noticia.get("categoria_riesgo")
        if noticia.get("requiere_revision_especial") or riesgo:
            permitido = (not automatica and noticia.get("territorio") in ("local", "departamental")
                         and riesgo in CATEGORIAS_RIESGO_REVISABLES_PORTAL)
            if not permitido:
                return (f"la regla editorial del medio no deja publicar esta categoría ({riesgo or 'revisión especial'}); "
                        "si la reescribís con CORREGIR y deja de serlo, probá de nuevo")
        ahora = self.reloj()
        if self.publicar_en_portal:
            self.db.actualizar_revision(
                noticia["id"], RevisionEstado.APROBADA.value,
                titulo_revisado=noticia.get("titulo_revisado"), texto_revisado=noticia.get("texto_revisado"),
                fecha_revision=ahora_iso(ahora), automatica=automatica,
            )
            self.db.guardar_portal_seleccion(
                noticia["id"], fecha_local(noticia.get("fecha_recoleccion")) or ahora.astimezone(ZONA_JUJUY).date().isoformat(),
                0, ahora_iso(ahora),
            )
            try:
                generar_agenda(self.db)
            except Exception:  # la web ya la tiene; la grilla de redes se reintenta en su ciclo
                logger.exception("No se pudo actualizar la agenda")
        self.almacen.actualizar_envio(envio["id"], estado=A.AUTORIZADA, autorizado_en=ahora_iso(ahora),
                                      automatica=int(automatica), aviso_demora=0)
        self.almacen.registrar("autorizada", envio["id"], "automática" if automatica else "dirección", ahora)
        return None

    def corregir(self, envio: dict, titulo: Optional[str], texto: Optional[str]) -> str:
        if not titulo and not texto:
            return f"Mandá los cambios así: CORREGIR {envio['id']} TÍTULO: nuevo título TEXTO: nuevo texto"
        if not envio.get("noticia_id"):
            if not texto:
                return f"{_ref(envio['id'])} todavía no tiene texto: mandá CORREGIR {envio['id']} TEXTO: …"
            self.almacen.registrar("corregida", envio["id"], "texto inicial de la dirección", self.reloj())
            self._crear_noticia(envio, self._partes(envio["id"]), titulo=titulo, texto_admin=texto)
            return ""
        noticia = self.db.obtener(envio["noticia_id"]) or {}
        nuevo_titulo = titulo or noticia.get("titulo_revisado") or noticia.get("titulo_preparado")
        nuevo_texto = texto or noticia.get("texto_revisado") or noticia.get("texto_preparado")
        self.db.actualizar_revision(
            noticia["id"], noticia["revision_estado"], titulo_revisado=nuevo_titulo, texto_revisado=nuevo_texto,
            fecha_revision=noticia.get("fecha_revision"), automatica=bool(noticia.get("revision_automatica")),
        )
        if texto and noticia.get("categoria_riesgo") == CATEGORIA_SIN_REDACCION_PROPIA:
            # La dirección escribió el texto: deja de ser una copia de la fuente.
            self.db.conn.execute(
                "UPDATE noticias SET requiere_revision_especial = 0, categoria_riesgo = NULL, "
                "motivo_revision_especial = NULL WHERE id = ?", (noticia["id"],))
            self.db.conn.commit()
        self.almacen.registrar("corregida", envio["id"], ("título " if titulo else "") + ("texto" if texto else ""), self.reloj())
        if envio["estado"] in (A.AUTORIZADA, A.PUBLICADA):
            self.almacen.actualizar_envio(envio["id"], estado=A.AUTORIZADA, aviso_demora=0)
            return (f"Corregida {_ref(envio['id'])}. La web se actualiza en la próxima regeneración; "
                    "si cambió el título, te mando el enlace nuevo.")
        self.almacen.actualizar_envio(envio["id"], estado=A.PENDIENTE)
        return self._vista_previa(self.almacen.envio(envio["id"]), self.db.obtener(noticia["id"]), "corregida, revisá de nuevo")

    def cancelar(self, envio: dict) -> str:
        estado_previo = envio["estado"]
        if envio.get("noticia_id"):
            self._retener(envio["noticia_id"])
        self.almacen.actualizar_envio(envio["id"], estado=A.CANCELADA)
        self.almacen.registrar("cancelada", envio["id"], f"desde {estado_previo}", self.reloj())
        if envio["rol"] == ROL_CORRESPONSAL and estado_previo in (A.PENDIENTE, A.ABIERTO):
            self._avisar(envio["numero"], f"Tu información ({_ref(envio['id'])}) no se va a publicar por ahora. ¡Gracias por mandarla!")
        if estado_previo in (A.AUTORIZADA, A.PUBLICADA):
            return (f"Cancelada {_ref(envio['id'])}: sale de la web y la app en la próxima actualización. "
                    "Si ya había salido en redes, esa publicación no se borra.")
        return f"Cancelada {_ref(envio['id'])}. No se publica."

    # ------------------------------------------------------------------
    # Órdenes de la dirección.
    # ------------------------------------------------------------------
    def _elegir(self, envio_id: Optional[int], estados: tuple) -> tuple:
        if envio_id is not None:
            envio = self.almacen.envio(envio_id)
            if envio is None:
                return None, f"No encuentro la {_ref(envio_id)}."
            return envio, None
        candidatos = self.almacen.envios_en_estado(*estados)
        if len(candidatos) == 1:
            return candidatos[0], None
        if not candidatos:
            return None, "No hay noticias pendientes."
        lista = ", ".join(_ref(e["id"]) for e in candidatos[:10])
        return None, f"Hay {len(candidatos)} pendientes ({lista}). Indicá cuál, por ejemplo: PUBLICAR {candidatos[0]['id']}"

    def _ejecutar_orden(self, orden: Orden) -> None:
        nombre = orden.nombre
        if nombre == "AYUDA":
            ayuda = AYUDA.replace("WhatsApp", self.canal)
            if self.invitar:
                ayuda += ("\n• INVITAR 3886123456 — enlace nuevo para un corresponsal ya registrado"
                          "\n• AUTOMATICA SI / AUTOMATICA NO — publicación automática")
            self._avisar_admin(ayuda)
        elif nombre == "AUTOMATICA":
            self.publicacion_automatica = orden.texto == "SI"
            self.almacen.guardar_ajuste("publicacion_automatica", "si" if self.publicacion_automatica else "no")
            self.almacen.registrar("publicacion_automatica", None, orden.texto, self.reloj())
            self._avisar_admin("Publicación automática activada." if self.publicacion_automatica else
                               "Publicación automática desactivada: todo espera tu PUBLICAR.")
        elif nombre == "INVITAR":
            numero = canonico(orden.numero)
            fila = self.almacen.corresponsal(numero) if numero else None
            if not self.invitar or not fila or fila["estado"] != "activo":
                self._avisar_admin("No hay un corresponsal activo con ese número. Primero: ALTA 3886123456 Nombre Apellido")
                return
            self._enviar_invitacion(numero, fila["nombre"])
        elif nombre == "PENDIENTES":
            self._avisar_admin(self._texto_pendientes())
        elif nombre == "ESTADO":
            self._avisar_admin(self._texto_estado())
        elif nombre == "CORRESPONSALES":
            filas = self.almacen.listar_corresponsales()
            if not filas:
                self._avisar_admin("No hay corresponsales registrados. Para sumar uno: ALTA 3886123456 Nombre Apellido")
            else:
                self._avisar_admin("Corresponsales:\n" + "\n".join(
                    f"• {f['nombre']} ({enmascarado(f['numero'])}) — {f['estado']}" for f in filas))
        elif nombre == "ALTA":
            numero = canonico(orden.numero)
            if not es_valido(numero) or numero == self.admin:
                self._avisar_admin("Ese número no es válido para un corresponsal. Ejemplo: ALTA 3886123456 Nombre Apellido")
                return
            self.almacen.guardar_corresponsal(numero, orden.nombre_persona.strip()[:80], "activo", self.reloj())
            self.almacen.registrar("corresponsal_alta", None, enmascarado(numero), self.reloj())
            self._avisar_admin(f"Listo: {orden.nombre_persona} ({enmascarado(numero)}) quedó como corresponsal activo. "
                               + ("" if self.invitar else "Ya puede mandar noticias a este número."))
            if self.invitar:
                self._enviar_invitacion(numero, orden.nombre_persona.strip()[:80])
        elif nombre in ("BAJA", "SUSPENDER", "REACTIVAR"):
            numero = canonico(orden.numero)
            estado = {"BAJA": "eliminado", "SUSPENDER": "suspendido", "REACTIVAR": "activo"}[nombre]
            if not numero or not self.almacen.cambiar_estado_corresponsal(numero, estado, self.reloj()):
                self._avisar_admin(f"No encuentro un corresponsal con el número {enmascarado(numero)}.")
                return
            self.almacen.registrar(f"corresponsal_{estado}", None, enmascarado(numero), self.reloj())
            if estado == "eliminado" and self.desvincular:
                self.desvincular(numero)
            self._avisar_admin(f"Listo: {self._nombre(numero)} ({enmascarado(numero)}) quedó {estado}.")
        elif nombre == "PUBLICAR":
            envio, error = self._elegir(orden.envio_id, (A.PENDIENTE,))
            if error:
                self._avisar_admin(error)
                return
            if envio["estado"] != A.PENDIENTE:
                self._avisar_admin(f"{_ref(envio['id'])} está {envio['estado']}; no hay nada que publicar.")
                return
            motivo = self.publicar(envio, automatica=False)
            if motivo:
                self._avisar_admin(f"No publiqué {_ref(envio['id'])}: {motivo}.")
            else:
                self._avisar_admin(f"Autorizada {_ref(envio['id'])}. Te mando el enlace cuando la nota esté en la web "
                                   "(la web se actualiza cada 15 minutos).")
        elif nombre == "CORREGIR":
            envio, error = self._elegir(orden.envio_id, (A.PENDIENTE,))
            if error:
                self._avisar_admin(error)
                return
            if envio["estado"] not in (A.PENDIENTE, A.AUTORIZADA, A.PUBLICADA):
                self._avisar_admin(f"{_ref(envio['id'])} está {envio['estado']}; no se puede corregir.")
                return
            respuesta = self.corregir(envio, orden.titulo, orden.texto)
            if respuesta:
                self._avisar_admin(respuesta)
        elif nombre == "CANCELAR":
            envio, error = self._elegir(orden.envio_id, (A.PENDIENTE,))
            if error:
                self._avisar_admin(error)
                return
            if envio["estado"] in (A.CANCELADA, A.DESCARTADA, A.DUPLICADA):
                self._avisar_admin(f"{_ref(envio['id'])} ya estaba {envio['estado']}.")
                return
            self._avisar_admin(self.cancelar(envio))

    def _enviar_invitacion(self, numero: str, nombre: str) -> None:
        enlace = self.invitar(numero, "corresponsal")
        self._avisar_admin(f"Reenviale este mensaje a {nombre}. El enlace sirve una sola vez y vence en 48 h. "
                           "No lo abras vos.")
        self._avisar_admin(f"Hola {nombre}: para mandar noticias a Ledesma Participa abrí este enlace y tocá "
                           f"INICIAR: {enlace}")

    def _texto_pendientes(self) -> str:
        pendientes = self.almacen.envios_en_estado(A.PENDIENTE)
        if not pendientes:
            return "No hay noticias esperando tu autorización."
        lineas = [f"Esperan tu autorización ({len(pendientes)}):"]
        for e in pendientes[:15]:
            noticia = self.db.obtener(e["noticia_id"]) if e.get("noticia_id") else None
            titulo = (noticia or {}).get("titulo_revisado") or (noticia or {}).get("titulo_preparado") or "(sin texto)"
            lineas.append(f"• {_ref(e['id'])} — {titulo[:90]} (de {e['nombre']})")
        lineas.append("Respondé PUBLICAR, CORREGIR o CANCELAR con el número.")
        return "\n".join(lineas)

    def _texto_estado(self) -> str:
        resumen = self.almacen.resumen_estados()
        hoy = self.reloj().astimezone(ZONA_JUJUY).date().isoformat()
        partes = [f"{k}: {v}" for k, v in sorted(resumen.items())] or ["sin envíos todavía"]
        activos = len([c for c in self.almacen.listar_corresponsales() if c["estado"] == "activo"])
        return (f"Estado corresponsales {self.canal}\n"
                f"Envíos — {', '.join(partes)}\n"
                f"Corresponsales activos: {activos}\n"
                f"Mensajes de números no registrados hoy (no se leen): {self.almacen.desconocidos(hoy)}\n"
                f"Modo: {self.cliente.modo} | publicación automática: {'sí' if self.publicacion_automatica else 'no'}")

    # ------------------------------------------------------------------
    # Enlaces y avisos.
    # ------------------------------------------------------------------
    def _revisar_enlaces(self) -> None:
        ahora = self.reloj()
        demora = timedelta(hours=float(self.config.get("horas_aviso_demora_enlace", 3)))
        for envio in self.almacen.envios_en_estado(A.AUTORIZADA):
            noticia = self.db.obtener(envio["noticia_id"]) if envio.get("noticia_id") else None
            if not noticia:
                continue
            enlace = self.verificar_enlace(noticia) if self.publicar_en_portal else None
            if enlace:
                enlace_previo = envio.get("enlace")
                self.almacen.actualizar_envio(envio["id"], estado=A.PUBLICADA, enlace=enlace, publicado_en=ahora_iso(ahora))
                self.almacen.registrar("publicada", envio["id"], enlace, ahora)
                if enlace == enlace_previo:
                    continue
                titulo = noticia.get("titulo_revisado") or noticia.get("titulo_preparado") or noticia.get("titulo_original")
                origen = "publicada automáticamente (corresponsal)" if envio["automatica"] else "publicada"
                self._avisar_admin(f"{_ref(envio['id'])} {origen}\nTítulo: {titulo}\nFuente: {noticia.get('nombre_fuente')}\n{enlace}")
                if envio["rol"] == ROL_CORRESPONSAL and not enlace_previo:
                    self._avisar(envio["numero"], f"¡Se publicó tu información ({_ref(envio['id'])})! {enlace}")
            elif not envio["aviso_demora"] and ahora - desde_iso(envio["autorizado_en"]) > demora:
                self.almacen.actualizar_envio(envio["id"], aviso_demora=1)
                self.almacen.registrar("demora_enlace", envio["id"], None, ahora)
                self._avisar_admin(f"{_ref(envio['id'])} está autorizada hace más de {int(demora.total_seconds() // 3600)} h "
                                   "y la nota todavía no aparece en la web. Puede ser la regeneración del sitio o la regla "
                                   "editorial del portal; conviene revisarlo.")

    def _avisar(self, numero: str, texto: str) -> None:
        self.almacen.encolar(numero, texto, self.reloj(), int(self.config.get("dias_vencimiento_avisos", 7)))

    def _avisar_admin(self, texto: str) -> None:
        if self.admin:
            self._avisar(self.admin, texto)
        else:
            logger.warning("Aviso para la dirección sin número configurado")

    def ventana_abierta(self, numero: str) -> bool:
        contacto = self.almacen.contacto(numero)
        if not contacto:
            return False
        horas = float(self.config.get("horas_ventana_servicio", 23.5))
        return self.reloj() - desde_iso(contacto["ultimo_entrante"]) < timedelta(hours=horas)

    def _enviar_cola(self) -> None:
        # Segunda barrera de costo cero: nunca pasar el tramo gratis de Meta
        # (se cuentan 31 días corridos, más estricto que el mes calendario).
        tope = int(self.config.get("max_mensajes_salientes_mes", 950))
        enviados = self.almacen.enviados_desde(self.reloj() - timedelta(days=31))
        for aviso in self.almacen.salida_pendiente(self.reloj()):
            if enviados >= tope:
                logger.warning("Tope mensual de mensajes alcanzado (%d): los avisos quedan en cola", tope)
                return
            if aviso["intentos"] >= MAX_INTENTOS_AVISO or not self.ventana_abierta(aviso["numero"]):
                continue
            contacto = self.almacen.contacto(aviso["numero"])
            try:
                self.cliente.enviar_texto(contacto["wa_id"], aviso["texto"])
            except ErrorWhatsApp as error:
                if error.ventana_cerrada:
                    continue
                self.almacen.marcar_salida(aviso["id"], enviado=False, error=str(error), ahora=self.reloj())
                if error.limite:
                    return
                continue
            self.almacen.marcar_salida(aviso["id"], enviado=True, ahora=self.reloj())
            enviados += 1


def _verificar_enlace_publico(noticia: dict) -> Optional[str]:
    from ..sitio.urls import url_nota_propia_publica

    return url_nota_propia_publica(noticia)
