"""Publicación real por franja horaria en Facebook e Instagram, con estados
separados por red social, idempotencia (nunca vuelve a publicar una fila ya
'publicado') y reintentos acotados. Nunca publica una noticia que no sea
apta según `elegibilidad_automatica` (queda pendiente de revisión humana en
el panel, igual que hoy) ni una noticia sin imagen segura.

Instagram nunca se intenta si Facebook no publicó primero: la imagen se
sube una única vez, a Facebook, y la URL pública (CDN) que Meta le asigna
ahí mismo es la que se reutiliza como `image_url` del contenedor de
Instagram — sin necesitar hosting, túnel ni URL pública propia. Esa URL se
reobtiene, no se recalcula: si Facebook ya publicó en un intento anterior,
el `photo_id` queda persistido (`referencia_extra`) para no volver a subir
la imagen en un reintento."""
import json
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import NamedTuple, Optional

from .. import registro_publicaciones
from ..zona import busqueda_sin_vinculo_local, fuera_de_zona
from ..db import Database
from ..dedupe import es_mismo_contenido, normalizar_url, palabras_clave, refieren_a_hecho_distinto
from ..eventos import buscar_relacion, ventana_desde
from ..informe_diario_datos import PREFIJO_URL as PREFIJO_URL_INFORME
from ..fechas import referencia_temporal_vencida
from ..models import Estado, OrigenIngreso, RevisionEstado
from ..separacion_editorial import motivo_separacion
from ..motor_editorial import HORA_INFORME_DIARIO, ZONA_JUJUY, informe_diario_en_meta_habilitado
from .cliente import ClienteMetaGraphAPI, ErrorClienteMeta
from .contenido import cuerpo_suficiente, generar_caption_instagram
from .preparacion import ErrorControlEditorial, ErrorPreparacionFacebook, preparar_publicacion, preparar_publicacion_story
from .programacion import aprobar_si_elegible

logger = logging.getLogger("motor_noticias.meta.publicador")

MAX_INTENTOS_DEFAULT = 3

CONFIG_META_PATH_DEFAULT = Path(__file__).resolve().parent.parent.parent / "config" / "meta.json"


def _historias_instagram_habilitadas(path: Optional[Path] = None) -> bool:
    """Lee `config/meta.json` → "historias_instagram_habilitadas" (default
    `true` si el archivo falta o es inválido). Se relee en cada llamada,
    así se puede desactivar sin reiniciar ningún proceso — mismo criterio
    que `agenda_automatica_habilitada` en ciclo_continuo."""
    try:
        with open(path or CONFIG_META_PATH_DEFAULT, encoding="utf-8") as f:
            config = json.load(f)
        return bool(config.get("historias_instagram_habilitadas", True))
    except (OSError, json.JSONDecodeError):
        return True


# Ventana hacia atrás en la que se busca una publicación ya salida que sea
# la misma nota (mismo gate de deduplicación para franja fija, urgente y
# reintento, ver `_publicar_noticia_en_clave`). Coincide con
# `ANTIGUEDAD_MAXIMA_HORAS` de motor_editorial: más atrás de eso una noticia
# ya ni siquiera es candidata de la cascada, así que tampoco hace falta
# compararla.
VENTANA_DEDUPLICACION_HORAS = 48


def _es_url_remota(valor: str) -> bool:
    return valor.startswith("http://") or valor.startswith("https://")


class ResultadoRed(NamedTuple):
    red_social: str
    estado: str  # "publicado" | "error" | "omitido"
    meta_id: Optional[str] = None
    detalle: Optional[str] = None


class ResultadoFranja(NamedTuple):
    fecha: str
    hora: str
    noticia_id: Optional[int]
    resultado: str  # "sin_contenido" | "pendiente_revision_humana" | "bloqueada_sin_imagen" | "enlace_propio_pendiente" | "duplicado_bloqueado" | "procesada"
    redes: tuple = ()


def _publicar_en_facebook(db, prog_id, fila, cliente_fb, contenido):
    ahora_iso = datetime.now(timezone.utc).isoformat()

    if fila.get("meta_id"):
        # Ya se había publicado en un intento anterior, pero la
        # verificación por GET había fallado antes de llegar a "publicado":
        # nunca se vuelve a publicar solo porque la verificación falló,
        # eso duplicaría el post real. Se reintenta únicamente la
        # verificación sobre el mismo post_id ya confirmado por Meta.
        post_id = fila["meta_id"]
        photo_id = fila.get("referencia_extra")
    else:
        try:
            if _es_url_remota(contenido.imagen_url):
                resultado_fb = cliente_fb.publicar_foto_facebook_por_url(contenido, contenido.imagen_url, dry_run=False)
            else:
                resultado_fb = cliente_fb.publicar_foto_facebook(contenido, Path(contenido.imagen_url), dry_run=False)
        except ErrorClienteMeta as error:
            logger.error("Error publicando en facebook (franja %s): %s", prog_id, error)
            db.actualizar_programacion_meta(
                prog_id, "error", ultimo_error=str(error), intentos=fila["intentos"] + 1, actualizada_en=ahora_iso
            )
            return ResultadoRed("facebook", "error", detalle=str(error)), None

        post_id, photo_id = resultado_fb.post_id, resultado_fb.photo_id
        # Persistir de inmediato el ID que Meta ya confirmó, antes de
        # verificar: si la verificación falla, el próximo reintento debe
        # encontrar este meta_id y no volver a publicar.
        db.actualizar_programacion_meta(
            prog_id, "error", meta_id=post_id, referencia_extra=photo_id,
            ultimo_error="Publicado; pendiente de confirmar con GET.",
            intentos=fila["intentos"] + 1, actualizada_en=ahora_iso,
        )

    # Nunca se marca "publicado" solo por la respuesta del POST: se
    # confirma con un GET aparte contra la propia Graph API.
    try:
        if not cliente_fb.verificar_publicacion(post_id):
            raise ErrorClienteMeta("Meta no confirmó la publicación de Facebook al verificarla con GET.")
    except ErrorClienteMeta as error:
        logger.error("Facebook publicó pero la verificación por GET falló (franja %s): %s", prog_id, error)
        db.actualizar_programacion_meta(
            prog_id, "error", meta_id=post_id, referencia_extra=photo_id, ultimo_error=str(error),
            intentos=fila["intentos"] + 1, actualizada_en=ahora_iso,
        )
        return ResultadoRed("facebook", "error", detalle=str(error)), None

    # El post principal ya es autosuficiente (incluye fuente y enlace): no
    # se usa ni se promete un primer comentario en la publicación real (el
    # token tampoco tiene permiso pages_manage_engagement, ver historial).
    db.actualizar_programacion_meta(
        prog_id, "publicado", meta_id=post_id, referencia_extra=photo_id,
        intentos=fila["intentos"] + 1, actualizada_en=ahora_iso, publicada_en=ahora_iso,
    )
    return ResultadoRed("facebook", "publicado", post_id), photo_id


def _publicar_en_instagram(db, prog_id, fila, cliente_fb, cliente_ig, noticia, photo_id, urgente=False):
    ahora_iso = datetime.now(timezone.utc).isoformat()

    if fila.get("meta_id"):
        # Mismo criterio que Facebook: si ya se publicó en un intento
        # anterior y solo falló la verificación, nunca se vuelve a publicar.
        media_id = fila["meta_id"]
    else:
        try:
            imagen_url_publica = cliente_fb.obtener_url_publica_foto(photo_id)
            caption = generar_caption_instagram(noticia, urgente=urgente)
            media_id = cliente_ig.publicar_instagram(caption, imagen_url_publica, dry_run=False)
        except ErrorClienteMeta as error:
            # Cubre tanto un fallo de publicar_instagram como el caso pedido
            # explícitamente: si Meta no entrega una URL de Facebook apta
            # para Instagram (obtener_url_publica_foto), se detiene acá y
            # queda reportado el bloqueo — nunca se intenta un hosting
            # alternativo.
            logger.error("Error publicando en instagram (franja %s): %s", prog_id, error)
            db.actualizar_programacion_meta(
                prog_id, "error", ultimo_error=str(error), intentos=fila["intentos"] + 1, actualizada_en=ahora_iso
            )
            return ResultadoRed("instagram", "error", detalle=str(error))

        db.actualizar_programacion_meta(
            prog_id, "error", meta_id=media_id,
            ultimo_error="Publicado; pendiente de confirmar con GET.",
            intentos=fila["intentos"] + 1, actualizada_en=ahora_iso,
        )

    # Nunca se marca "publicado" solo por la respuesta del paso de
    # publicación: se confirma con un GET aparte contra la Graph API.
    try:
        if not cliente_ig.verificar_publicacion(media_id):
            raise ErrorClienteMeta("Meta no confirmó la publicación de Instagram al verificarla con GET.")
    except ErrorClienteMeta as error:
        logger.error("Instagram publicó pero la verificación por GET falló (franja %s): %s", prog_id, error)
        db.actualizar_programacion_meta(
            prog_id, "error", meta_id=media_id, ultimo_error=str(error),
            intentos=fila["intentos"] + 1, actualizada_en=ahora_iso,
        )
        return ResultadoRed("instagram", "error", detalle=str(error))

    db.actualizar_programacion_meta(
        prog_id, "publicado", meta_id=media_id, intentos=fila["intentos"] + 1,
        actualizada_en=ahora_iso, publicada_en=ahora_iso,
    )
    return ResultadoRed("instagram", "publicado", media_id)


def _publicar_story_instagram(db, prog_id, fila, cliente_fb, cliente_ig, noticia):
    """Publica la Instagram Story de esta noticia: es un `red_social` más de
    `programacion_meta` (`"instagram_story"`), con exactamente la misma
    idempotencia/reintentos/verificación por GET que Facebook e Instagram
    feed — nunca se marca 'publicado' solo por la respuesta del POST, y un
    media_id ya confirmado en un intento anterior nunca se vuelve a
    publicar. No depende de que el feed de Facebook/Instagram haya
    publicado: reutiliza la misma noticia ya seleccionada para la franja,
    pero no genera ningún post de feed nuevo (la placa 9:16 se aloja en
    Facebook como foto no publicada, invisible en la Página, solo para
    obtener la URL de CDN que exige la Graph API de Instagram)."""
    ahora_iso = datetime.now(timezone.utc).isoformat()

    if fila.get("meta_id"):
        media_id = fila["meta_id"]
    else:
        try:
            ruta_imagen = preparar_publicacion_story(noticia, db=db)
        except ErrorPreparacionFacebook as error:
            logger.error("Story de Instagram bloqueada para noticia %s: %s", noticia["id"], error)
            db.actualizar_programacion_meta(
                prog_id, "error", ultimo_error=str(error), intentos=fila["intentos"] + 1, actualizada_en=ahora_iso
            )
            return ResultadoRed("instagram_story", "error", detalle=str(error))

        try:
            photo_id = cliente_fb.alojar_imagen_para_story(Path(ruta_imagen), dry_run=False)
            imagen_url_publica = cliente_fb.obtener_url_publica_foto(photo_id)
            media_id = cliente_ig.publicar_instagram_story(imagen_url_publica, dry_run=False)
        except ErrorClienteMeta as error:
            logger.error("Error publicando la Story de Instagram (franja %s): %s", prog_id, error)
            db.actualizar_programacion_meta(
                prog_id, "error", ultimo_error=str(error), intentos=fila["intentos"] + 1, actualizada_en=ahora_iso
            )
            return ResultadoRed("instagram_story", "error", detalle=str(error))

        db.actualizar_programacion_meta(
            prog_id, "error", meta_id=media_id,
            ultimo_error="Publicado; pendiente de confirmar con GET.",
            intentos=fila["intentos"] + 1, actualizada_en=ahora_iso,
        )

    try:
        if not cliente_ig.verificar_publicacion(media_id):
            raise ErrorClienteMeta("Meta no confirmó la publicación de la Story de Instagram al verificarla con GET.")
    except ErrorClienteMeta as error:
        logger.error("Story de Instagram publicada pero la verificación por GET falló (franja %s): %s", prog_id, error)
        db.actualizar_programacion_meta(
            prog_id, "error", meta_id=media_id, ultimo_error=str(error),
            intentos=fila["intentos"] + 1, actualizada_en=ahora_iso,
        )
        return ResultadoRed("instagram_story", "error", detalle=str(error))

    db.actualizar_programacion_meta(
        prog_id, "publicado", meta_id=media_id, intentos=fila["intentos"] + 1,
        actualizada_en=ahora_iso, publicada_en=ahora_iso,
    )
    return ResultadoRed("instagram_story", "publicado", media_id)


def _tope_reintentos_alcanzado(fila: dict, max_intentos: int = MAX_INTENTOS_DEFAULT) -> bool:
    """True si esta fila ya agotó el tope de reintentos y sigue en 'error'.
    Bug real corregido 21/8: `publicar_urgentes` llama a
    `_publicar_noticia_en_clave` en cada corrida de MetaUrgentes (cada 15
    minutos, indefinidamente mientras la urgente exista en la agenda), sin
    ningún tope — a diferencia de `reintentar_publicaciones`, que sí lo
    respeta vía `listar_programacion_meta_para_reintentar`. Una fila que
    nunca llegó a confirmar `meta_id` (falla antes de que Meta responda,
    ej. rate limit) se reintentaba sin límite: se detectó una fila real con
    68 intentos en 15 horas. Cada reintento repite el POST completo a la
    Graph API desde cero (no hay nada que deduplicar todavía si el intento
    anterior nunca devolvió un id), así que cada uno es indistinguible de
    una publicación nueva para Meta — machacar sin límite además agrava el
    rate-limit que causa la propia falla. Puesto acá, en el único punto que
    comparten las tres vías (franja fija, urgente, reintento), protege a
    las tres por igual: pasado el tope la fila queda en 'error' tal cual
    (no se toca ni se borra), disponible para revisión manual."""
    return fila["estado"] == "error" and fila["intentos"] >= max_intentos


ESTADOS_TERMINALES_SIN_MAS_ACCION = ("publicado", "duplicado")


def _urgente_sin_trabajo_pendiente(db: Database, fecha: str, clave: str) -> bool:
    """True si esta franja urgente ya no necesita (ni puede) ninguna acción
    automática más: cada red que se llegó a intentar terminó en un estado
    definitivo — 'publicado', 'duplicado' (bloqueada a propósito por el gate
    de deduplicación, nunca se reintenta) o agotó el tope de reintentos
    (`_tope_reintentos_alcanzado`) — no queda ningún POST pendiente por
    hacer. Si todavía no se intentó ninguna red (sin filas en
    `programacion_meta` para esta clave, o bloqueada antes de reservarlas
    — "pendiente_revision_humana"/"bloqueada_sin_imagen" en
    `_publicar_noticia_en_clave` —), sigue necesitando su cupo: solo se
    libera algo que YA quedó resuelto, para bien o para mal.

    Bug real corregido 22/8/2026: `publicar_urgentes` usaba
    `_programacion_ya_publicada` (exige éxito en las dos redes) para decidir
    si una franja seguía ocupando el cupo de `max_pendientes` en cada
    corrida. Una urgente cuyo Instagram quedó agotado por un error externo
    persistente (rate-limit real de Meta, tope de reintentos ya alcanzado y
    respetado) nunca llegaba a 'publicado' en las dos redes, así que
    ocupaba el único cupo (`max_pendientes=1`) para siempre — bloqueando
    cualquier urgente posterior en la cola, sin importar cuántas corridas
    pasaran (caso real: urgente-351). Verificado en producción que
    'duplicado' tiene exactamente el mismo problema (caso real:
    urgente-352, bloqueada porque la misma noticia ya había salido por otro
    circuito) — también es un estado definitivo, nunca se reintenta."""
    filas = [fila for fila in db.listar_programacion_meta(fecha) if fila["hora"] == clave]
    if not filas:
        return False
    return all(
        fila["estado"] in ESTADOS_TERMINALES_SIN_MAS_ACCION or _tope_reintentos_alcanzado(fila) for fila in filas
    )


def _buscar_duplicado_ya_publicado(db: Database, noticia: dict, ahora_utc: datetime) -> Optional[dict]:
    """Gate único de deduplicación de publicación (franja fija, urgente,
    reintento → Facebook, Instagram y Story): misma nota por URL/huella de
    contenido, o mismo acontecimiento ya publicado."""
    # Informe diario de Clima + Dólar: desde la Etapa 1 su título es fijo
    # ("Clima + Dólar | Informe de la mañana", sin fecha), así que la huella
    # de título lo emparejaba con el de ayer y lo bloqueaba (producción
    # 9/10/2026). Su URL interna lleva la fecha: un informe por día, y solo
    # se bloquea si ese mismo día ya salió publicado.
    if (noticia.get("url_normalizada") or "").startswith(PREFIJO_URL_INFORME):
        fecha_limite = (ahora_utc - timedelta(hours=VENTANA_DEDUPLICACION_HORAS)).isoformat()
        for candidata in db.noticias_publicadas_recientes(fecha_limite, excluir_id=noticia["id"]):
            if candidata.get("url_normalizada") == noticia["url_normalizada"]:
                return candidata
        return None
    duplicado = _duplicado_por_contenido(db, noticia, ahora_utc)
    if duplicado is not None:
        return duplicado
    # Mismo ACONTECIMIENTO contado por otro medio o en otra etapa sin
    # novedad sustancial (motor_noticias.eventos): bloqueado. Una
    # actualización real (apareció la persona, hubo una detención) pasa,
    # marcada como tal para rotularla "ACTUALIZACIÓN".
    anteriores = db.noticias_publicadas_recientes(ventana_desde(ahora_utc), excluir_id=noticia["id"])
    relacion = buscar_relacion(noticia, anteriores)
    if relacion is not None:
        if not relacion.es_actualizacion:
            return relacion.relacionada
        if noticia.get("actualizacion_de") != relacion.relacionada["id"]:
            db.marcar_actualizacion(noticia["id"], relacion.relacionada["id"])
            noticia["actualizacion_de"] = relacion.relacionada["id"]
    return None


def _duplicado_por_contenido(db: Database, noticia: dict, ahora_utc: datetime) -> Optional[dict]:
    """Gate de deduplicación único y común a los tres circuitos de
    publicación (franja fija, urgente y reintento — los tres pasan por
    `_publicar_noticia_en_clave`). Busca, entre las noticias que ya
    salieron publicadas recientemente, alguna que sea la misma nota que
    `noticia`: primero por URL normalizada (o id de fuente, cuando
    coincide exactamente — la señal más fuerte), y si no alcanza, por
    fingerprint de contenido normalizado (palabras clave del título) para
    cubrir el caso de dos registros internos distintos (otra fuente, un
    título apenas distinto) que en realidad son la misma noticia.

    Un match por fingerprint se descarta si `refieren_a_hecho_distinto`
    detecta que los dos títulos nombran localidades o fechas de calendario
    distintas: los boletines recurrentes que comparten plantilla (informe
    diario de clima/dólar, avisos de "cortes de energía en <localidad>",
    programación de partidos por jornada) tienen fingerprints casi
    idénticos pero son notas nuevas y distintas cada vez — se estaban
    bloqueando como falsos duplicados y no llegaban a publicarse por
    ninguna red (verificado en producción 28/8/2026)."""
    fecha_limite = (ahora_utc - timedelta(hours=VENTANA_DEDUPLICACION_HORAS)).isoformat()
    candidatas = db.noticias_publicadas_recientes(fecha_limite, excluir_id=noticia["id"])
    if not candidatas:
        return None

    url_propia = noticia.get("url_normalizada")
    for candidata in candidatas:
        if url_propia and candidata.get("url_normalizada") == url_propia:
            return candidata

    palabras_propias_titulo = palabras_clave(noticia.get("titulo_original") or "")
    palabras_propias_completas = palabras_clave(
        f"{noticia.get('titulo_original') or ''} {noticia.get('texto_original') or ''}"
    )
    if not palabras_propias_titulo:
        return None
    titulo_propio = noticia.get("titulo_original") or ""
    for candidata in candidatas:
        titulo_candidata = candidata.get("titulo_original") or ""
        if es_mismo_contenido(palabras_propias_titulo, palabras_clave(titulo_candidata)):
            if refieren_a_hecho_distinto(titulo_propio, titulo_candidata):
                continue
            return candidata
        # Corroboración cruzada entre fuentes distintas: dos medios que cubren
        # el mismo hecho real suelen titularlo con palabras muy distintas
        # (nombres de jugadores vs. equipos, ángulo distinto de la misma
        # nota) que el fingerprint de título por sí solo no alcanza a
        # emparejar (caso real detectado 20/8: Infobae y La Nación sobre el
        # mismo partido Flamengo-Cruzeiro, títulos sin ninguna palabra en
        # común salvo "Flamengo"). Ampliar la comparación al cuerpo de la
        # nota solo cuando la fuente es distinta: dentro de la misma fuente
        # (ej. dos anuncios oficiales consecutivos del mismo organismo) el
        # texto comparte tanto lenguaje de trámite que compararlo completo
        # genera falsos positivos entre noticias reales y distintas
        # (verificado con datos de producción: dos anuncios de Jujuy al día
        # sobre programas sociales distintos comparten "Ministerio de
        # Desarrollo Humano... a través de la Secretaría... jueves 20 de
        # agosto" casi palabra por palabra).
        fuente_candidata = candidata.get("nombre_fuente")
        if fuente_candidata and fuente_candidata != noticia.get("nombre_fuente"):
            palabras_candidata_completas = palabras_clave(
                f"{candidata.get('titulo_original') or ''} {candidata.get('texto_original') or ''}"
            )
            if es_mismo_contenido(palabras_propias_completas, palabras_candidata_completas):
                if refieren_a_hecho_distinto(titulo_propio, titulo_candidata):
                    continue
                return candidata

    return None


def _falta_enlace_propio_publico(noticia: dict) -> bool:
    """True si la publicación enlazaría la nota original externa (hay URL
    de fuente que no es del sitio propio) pero la nota propia todavía no
    responde públicamente."""
    from ..atribucion import atribucion
    from ..sitio.urls import base_url, url_nota_propia_publica

    url = atribucion(noticia).url
    if not url or url.startswith(base_url()):
        return False
    return url_nota_propia_publica(noticia) is None


def _registrar_contenido(db: Database, noticia: dict, fecha: str, clave: str, contenido) -> None:
    """Etapa 3 (medición): content_id + formato visual real de la pieza.
    Telemetría interna: un fallo acá nunca afecta la publicación."""
    try:
        from ..contenido_registro import registrar_publicacion
        from ..sitio.urls import base_url, url_relativa_noticia

        registrar_publicacion(
            db, noticia, fecha=fecha, clave=clave,
            imagen_generada=bool(contenido.imagen_generada_automaticamente),
            texto_publicado=contenido.post_principal,
            url_web=base_url() + url_relativa_noticia(noticia),
            publicada_en=datetime.now(timezone.utc).isoformat(),
        )
    except Exception:
        logger.exception("No se pudo registrar el content_id de la noticia #%s (no afecta la publicación).", noticia.get("id"))


def _duplicado_en_reels(db: Database, noticia) -> Optional[dict]:
    """Registro único compartido con los videos: lo que ya salió como Reel no sale además como imagen."""
    try:
        ev = registro_publicaciones.evaluar(
            noticia["id"], noticia.get("url_normalizada"), noticia.get("titulo_original"),
            noticia.get("texto_original"), formato_propio="imagen", base=db.path.parent,
        )
        if ev["duplicado"] is None or ev["duplicado"].get("formato") != "reel":
            return None
        for red in ("facebook", "instagram"):
            registro_publicaciones.registrar(
                noticia["id"], noticia.get("url_normalizada"), noticia.get("titulo_original"),
                noticia.get("texto_original"), "imagen", red, "omitida_por_duplicado", motivo=ev["motivo"], base=db.path.parent,
            )
        return {"id": ev["duplicado"]["noticia_id"]}
    except Exception:  # un fallo del registro nunca debe frenar la publicacion normal
        logger.exception("Registro unico de publicaciones no disponible; se sigue con el control propio.")
        return None


def _anotar_en_registro_unico(db: Database, noticia, resultados_red) -> None:
    for r in resultados_red:
        if r.estado == "publicado" and r.red_social in ("facebook", "instagram"):
            try:
                registro_publicaciones.registrar(
                    noticia["id"], noticia.get("url_normalizada"), noticia.get("titulo_original"),
                    noticia.get("texto_original"), "imagen", r.red_social, "publicado", base=db.path.parent,
                )
            except Exception:
                logger.exception("No se pudo anotar la publicacion en el registro unico.")


def _publicar_noticia_en_clave(
    db: Database,
    fecha: str,
    clave: str,
    noticia_id: int,
    cliente_fb: ClienteMetaGraphAPI,
    cliente_ig: ClienteMetaGraphAPI,
    ahora_utc: datetime,
) -> ResultadoFranja:
    """Lógica de publicación real compartida por franja fija y por urgente:
    `clave` es la franja horaria (`"HH:MM"`) para una franja fija, o una
    clave sintética (`"urgente-<agenda_item_id>"`) para una propuesta
    urgente — en ambos casos identifica de forma única la fila de
    `programacion_meta` para esa noticia, así la idempotencia y los
    reintentos por red social funcionan igual en los dos casos."""
    noticia = db.obtener(noticia_id)
    if noticia is None:
        return ResultadoFranja(fecha, clave, noticia_id, "sin_contenido")
    # Último control: una franja agendada antes del filtro tampoco sale.
    if fuera_de_zona(noticia) or busqueda_sin_vinculo_local(noticia):
        logger.info("Franja %s %s: noticia #%s fuera de la zona de cobertura, no se publica.", fecha, clave, noticia_id)
        return ResultadoFranja(fecha, clave, noticia_id, "sin_contenido")

    # Una publicación que sería solo un titular (sin una oración que
    # explique qué pasó, o sin fuente atribuida) no sale (24/12/2026). No
    # aplica a las piezas propias fijas: institucional, resumen e informe.
    if (
        noticia.get("origen_ingreso") not in (OrigenIngreso.INSTITUCIONAL.value, OrigenIngreso.RESUMEN_DIARIO.value)
        and not (noticia.get("url_normalizada") or "").startswith(PREFIJO_URL_INFORME)
        and not cuerpo_suficiente(noticia)
    ):
        logger.info("Franja %s %s: noticia #%s sin cuerpo explicativo o sin fuente, no se publica.", fecha, clave, noticia_id)
        return ResultadoFranja(fecha, clave, noticia_id, "sin_contenido")

    # Plan editorial 28/12/2026: una nota cuyo «este martes» / «hoy» ya pasó
    # al momento de publicar no sale (agendada antes, vencida ahora).
    es_pieza_fija = noticia.get("origen_ingreso") in (
        OrigenIngreso.INSTITUCIONAL.value, OrigenIngreso.RESUMEN_DIARIO.value
    ) or (noticia.get("url_normalizada") or "").startswith(PREFIJO_URL_INFORME)
    if not es_pieza_fija and referencia_temporal_vencida(noticia, ahora_utc):
        logger.info("Franja %s %s: noticia #%s con fecha ya vencida, no se publica.", fecha, clave, noticia_id)
        return ResultadoFranja(fecha, clave, noticia_id, "sin_contenido")

    noticia = aprobar_si_elegible(db, noticia, ahora=ahora_utc)
    if noticia["revision_estado"] != RevisionEstado.APROBADA.value:
        return ResultadoFranja(fecha, clave, noticia["id"], "pendiente_revision_humana")

    # Periodismo separado del comercio propio (nunca) y de la comunicación
    # partidaria (solo con aprobación de una persona).
    separacion = None if es_pieza_fija else motivo_separacion(noticia)
    if separacion == "comercio_propio":
        logger.info("Franja %s %s: noticia #%s nombra el comercio propio, no se publica.", fecha, clave, noticia_id)
        return ResultadoFranja(fecha, clave, noticia["id"], "sin_contenido")
    if separacion == "comunicacion_partidaria":
        return ResultadoFranja(fecha, clave, noticia["id"], "pendiente_revision_humana")

    # La publicación institucional diaria (motor_noticias.institucional) es
    # intencionalmente idéntica día a día — mismo texto, misma imagen — y
    # por eso queda marcada aparte (origen_ingreso="institucional"): el
    # gate de duplicados por fingerprint de contenido, más abajo, existe
    # justamente para bloquear texto repetido entre noticias reales
    # distintas, así que aplicado tal cual bloquearía la institucional de
    # hoy contra la de ayer. No afecta al primer gate (mismo noticia_id
    # publicado por otra clave): ese sigue protegiendo también a la
    # institucional, que tiene una fila de noticia nueva y propia cada día.
    #
    # El Resumen del Día (motor_noticias.resumen_dia, agregado 20/8/2026)
    # tiene el mismo problema por una razón distinta: su texto necesariamente
    # menciona títulos de noticias reales ya publicadas hoy, así que
    # comparado por fingerprint contra esas mismas noticias quedaría
    # bloqueado como "duplicado" de algo que en realidad solo está
    # resumiendo, no republicando.
    es_institucional = noticia.get("origen_ingreso") in (
        OrigenIngreso.INSTITUCIONAL.value,
        OrigenIngreso.RESUMEN_DIARIO.value,
    )

    creada_en = datetime.now(timezone.utc).isoformat()
    prog_id_fb = db.reservar_programacion_meta(fecha, clave, noticia["id"], "facebook", creada_en)
    prog_id_ig = db.reservar_programacion_meta(fecha, clave, noticia["id"], "instagram", creada_en)
    fila_fb = db.obtener_programacion_meta(fecha, clave, "facebook")
    fila_ig = db.obtener_programacion_meta(fecha, clave, "instagram")

    # Nota: no hay un atajo separado para "facebook e instagram ya
    # publicados" — cada red (incluida la Story) resuelve su propio estado
    # "omitido (ya publicado)" más abajo, así ninguna red queda fuera del
    # reporte cuando se reingresa a una franja ya completa (idempotente en
    # las tres, no solo en feed).
    #
    # Gate de deduplicación en dos capas. Primera capa — identificador más
    # estable posible: el propio noticia_id. Si esta noticia ya está
    # `publicada` mientras que ESTA fila (esta clave: esta franja/urgente/
    # reintento en particular) nunca llegó a publicar nada ella misma, es
    # que otra franja/circuito distinto ya la publicó primero — sin importar
    # cómo haya terminado esa misma noticia asignada a dos claves (una
    # regeneración de agenda concurrente, un selector alternativo, una
    # carga manual). Bug real corregido: antes esta condición se leía al
    # revés («si NO está publicada, revisar duplicados») y por eso una
    # segunda clave sobre la misma noticia ya publicada se colaba derecho
    # hacia el POST real, sin pasar por ningún chequeo — el propio
    # `noticia["estado"]` ya alcanzaba para bloquearla y no se usaba.
    ya_publicada_por_esta_fila = fila_fb["estado"] == "publicado" or fila_ig["estado"] == "publicado"
    if noticia["estado"] == Estado.PUBLICADA.value and not ya_publicada_por_esta_fila:
        detalle = f"la noticia #{noticia['id']} ya fue publicada por otra franja/circuito"
        logger.info(
            "Franja %s %s bloqueada: noticia #%s ya publicada por otra franja/circuito (mismo noticia_id).",
            fecha, clave, noticia["id"],
        )
        ahora_iso = datetime.now(timezone.utc).isoformat()
        db.actualizar_programacion_meta(
            prog_id_fb, "duplicado", ultimo_error=detalle,
            intentos=fila_fb["intentos"] + 1, actualizada_en=ahora_iso,
        )
        db.actualizar_programacion_meta(
            prog_id_ig, "duplicado", ultimo_error=detalle,
            intentos=fila_ig["intentos"] + 1, actualizada_en=ahora_iso,
        )
        return ResultadoFranja(
            fecha, clave, noticia["id"], "duplicado_bloqueado",
            (
                ResultadoRed("facebook", "omitido", detalle=detalle),
                ResultadoRed("instagram", "omitido", detalle=detalle),
            ),
        )

    # Segunda capa — solo si esta noticia todavía no se publicó por ningún
    # lado: compara por fingerprint de contenido (URL normalizada o
    # palabras clave del título) contra OTRAS noticias (id distinto) que
    # puedan ser la misma nota real bajo un registro interno separado.
    # Nunca se aplica a la institucional (ver `es_institucional` arriba).
    if noticia["estado"] != Estado.PUBLICADA.value and not es_institucional:
        duplicado = _buscar_duplicado_ya_publicado(db, noticia, ahora_utc)
        if duplicado is None:
            duplicado = _duplicado_en_reels(db, noticia)
        if duplicado is not None:
            detalle = f"misma noticia ya publicada como noticia #{duplicado['id']}"
            logger.info(
                "Franja %s %s bloqueada por duplicado: noticia #%s ~ noticia #%s ya publicada.",
                fecha, clave, noticia["id"], duplicado["id"],
            )
            ahora_iso = datetime.now(timezone.utc).isoformat()
            db.actualizar_programacion_meta(
                prog_id_fb, "duplicado", ultimo_error=detalle,
                intentos=fila_fb["intentos"] + 1, actualizada_en=ahora_iso,
            )
            db.actualizar_programacion_meta(
                prog_id_ig, "duplicado", ultimo_error=detalle,
                intentos=fila_ig["intentos"] + 1, actualizada_en=ahora_iso,
            )
            return ResultadoFranja(
                fecha, clave, noticia["id"], "duplicado_bloqueado",
                (
                    ResultadoRed("facebook", "omitido", detalle=detalle),
                    ResultadoRed("instagram", "omitido", detalle=detalle),
                ),
            )

    if not es_institucional and _falta_enlace_propio_publico(noticia):
        # La nota propia aún no está servida en ledesmaparticipa.com.ar
        # (sitio cada 15 min): no se difunde un enlace roto ni se lo
        # sustituye por el medio externo. Queda en 'error' para el
        # mecanismo de reintentos existente (acotado por intentos).
        detalle = "enlace propio no disponible públicamente todavía (se reintenta)"
        logger.warning("Franja %s %s demorada: noticia #%s, %s", fecha, clave, noticia["id"], detalle)
        ahora_iso = datetime.now(timezone.utc).isoformat()
        for prog_id, fila in ((prog_id_fb, fila_fb), (prog_id_ig, fila_ig)):
            if fila["estado"] != "publicado":
                db.actualizar_programacion_meta(
                    prog_id, "error", ultimo_error=detalle,
                    intentos=fila["intentos"] + 1, actualizada_en=ahora_iso,
                )
        return ResultadoFranja(fecha, clave, noticia["id"], "enlace_propio_pendiente")

    try:
        contenido = preparar_publicacion(
            noticia, dry_run=True, db=db, urgente=clave.startswith("urgente-")
        )
    except ErrorControlEditorial as error:
        logger.error("Franja %s %s bloqueada: %s", fecha, clave, error)
        return ResultadoFranja(fecha, clave, noticia["id"], "bloqueada_control_editorial")
    except ErrorPreparacionFacebook as error:
        logger.error("Franja %s %s bloqueada: %s", fecha, clave, error)
        return ResultadoFranja(fecha, clave, noticia["id"], "bloqueada_sin_imagen")

    if not contenido.imagen_url:
        logger.error("Franja %s %s bloqueada: sin imagen segura para publicar.", fecha, clave)
        return ResultadoFranja(fecha, clave, noticia["id"], "bloqueada_sin_imagen")

    resultados_red = []

    # -- Facebook: siempre primero. Instagram depende de su resultado. -----
    if fila_fb["estado"] == "publicado":
        resultados_red.append(ResultadoRed("facebook", "omitido", fila_fb["meta_id"], "ya publicado (idempotente)"))
        photo_id = fila_fb["referencia_extra"]
        facebook_ok = bool(photo_id)
    elif _tope_reintentos_alcanzado(fila_fb):
        resultados_red.append(
            ResultadoRed("facebook", "omitido", detalle=f"tope de {MAX_INTENTOS_DEFAULT} reintentos alcanzado")
        )
        photo_id = fila_fb["referencia_extra"]
        facebook_ok = bool(photo_id)
    else:
        resultado_fb, photo_id = _publicar_en_facebook(db, prog_id_fb, fila_fb, cliente_fb, contenido)
        resultados_red.append(resultado_fb)
        facebook_ok = resultado_fb.estado == "publicado"

    # -- Instagram: nunca se intenta si Facebook no publicó (ahora o antes) -
    if fila_ig["estado"] == "publicado":
        resultados_red.append(ResultadoRed("instagram", "omitido", fila_ig["meta_id"], "ya publicado (idempotente)"))
    elif _tope_reintentos_alcanzado(fila_ig):
        resultados_red.append(
            ResultadoRed("instagram", "omitido", detalle=f"tope de {MAX_INTENTOS_DEFAULT} reintentos alcanzado")
        )
    elif not facebook_ok:
        resultados_red.append(
            ResultadoRed("instagram", "omitido", detalle="no intentado: depende de que Facebook publique primero")
        )
    else:
        resultados_red.append(
            _publicar_en_instagram(
                db, prog_id_ig, fila_ig, cliente_fb, cliente_ig, noticia, photo_id, urgente=clave.startswith("urgente-")
            )
        )

    if any(r.estado == "publicado" for r in resultados_red):
        db.actualizar_estado_noticia(noticia["id"], Estado.PUBLICADA.value)
        _registrar_contenido(db, noticia, fecha, clave, contenido)
        _anotar_en_registro_unico(db, noticia, resultados_red)

    # -- Instagram Story: independiente del feed (no depende de que Facebook
    # o Instagram feed hayan publicado), pero reutiliza la misma noticia ya
    # seleccionada para esta franja/urgente/reintento — nunca genera otro
    # feed. No hay equivalente de Facebook Story: la Graph API pública de
    # Meta no ofrece ningún endpoint para publicar Stories en una Página de
    # Facebook desde una app de terceros (bloqueo real de la plataforma, no
    # de este código). La institucional nunca genera Story (regla propia
    # de esa publicación, no un cambio de comportamiento de Stories).
    if _historias_instagram_habilitadas() and not es_institucional:
        prog_id_story = db.reservar_programacion_meta(fecha, clave, noticia["id"], "instagram_story", creada_en)
        fila_story = db.obtener_programacion_meta(fecha, clave, "instagram_story")
        if fila_story["estado"] == "publicado":
            resultados_red.append(
                ResultadoRed("instagram_story", "omitido", fila_story["meta_id"], "ya publicado (idempotente)")
            )
        elif _tope_reintentos_alcanzado(fila_story):
            resultados_red.append(
                ResultadoRed(
                    "instagram_story", "omitido", detalle=f"tope de {MAX_INTENTOS_DEFAULT} reintentos alcanzado"
                )
            )
        else:
            resultados_red.append(
                _publicar_story_instagram(db, prog_id_story, fila_story, cliente_fb, cliente_ig, noticia)
            )

    return ResultadoFranja(fecha, clave, noticia["id"], "procesada", tuple(resultados_red))


def publicar_franja(
    db: Database,
    fecha: str,
    hora: str,
    cliente_fb: Optional[ClienteMetaGraphAPI] = None,
    cliente_ig: Optional[ClienteMetaGraphAPI] = None,
    ahora: Optional[datetime] = None,
) -> ResultadoFranja:
    ahora_utc = (ahora or datetime.now(timezone.utc)).astimezone(timezone.utc)
    cliente_fb = cliente_fb or ClienteMetaGraphAPI()
    cliente_ig = cliente_ig or ClienteMetaGraphAPI()

    if hora == HORA_INFORME_DIARIO and informe_diario_en_meta_habilitado():
        asegurar_informe_diario_en_franja(db, fecha, ahora_utc)

    item = db.obtener_agenda_item(fecha, hora)
    if not item or not item.get("noticia_id"):
        return ResultadoFranja(fecha, hora, None, "sin_contenido")

    return _publicar_noticia_en_clave(db, fecha, hora, item["noticia_id"], cliente_fb, cliente_ig, ahora_utc)


def asegurar_informe_diario_en_franja(db: Database, fecha: str, ahora_utc: datetime) -> Optional[int]:
    """Bug real: la franja 07:30 se reservaba antes de que existiera el
    informe del día (la agenda corre más temprano y el informe se genera a
    las 07:30), así que quedaba vacía y el informe terminaba saliendo por el
    circuito urgente (solo porque toda noticia local se marcaba urgente).
    Al publicar la franja 07:30: si el informe de hoy no existe se genera
    (idempotente, con reintentos) y, si la franja está vacía, se le asigna.
    Nunca pisa una franja que ya tiene contenido."""
    from ..informe_diario import generar_informe_diario, url_informe_del_dia

    url = normalizar_url(url_informe_del_dia(fecha))
    informe = db.obtener_por_url(url)
    hoy = ahora_utc.astimezone(ZONA_JUJUY).strftime("%Y-%m-%d")
    if informe is None and fecha == hoy:
        generar_informe_diario(db, ahora=ahora_utc)
        informe = db.obtener_por_url(url)
    if informe is None or informe["estado"] not in (Estado.PREPARADA.value, Estado.PUBLICADA.value):
        logger.warning("Franja %s %s: no hay informe diario apto para publicar.", fecha, HORA_INFORME_DIARIO)
        return None
    if informe["revision_estado"] == RevisionEstado.RECHAZADA.value:
        return None
    item = db.obtener_agenda_item(fecha, HORA_INFORME_DIARIO)
    if item and item.get("noticia_id"):
        return item["noticia_id"]
    db.guardar_agenda_item(
        fecha, HORA_INFORME_DIARIO, "normal", informe.get("territorio"), informe["id"],
        datetime.now(timezone.utc).isoformat(), id_existente=item["id"] if item else None,
    )
    logger.info("Franja %s %s: informe diario #%s asignado.", fecha, HORA_INFORME_DIARIO, informe["id"])
    return informe["id"]


def publicar_urgentes(
    db: Database,
    fecha: str,
    cliente_fb: Optional[ClienteMetaGraphAPI] = None,
    cliente_ig: Optional[ClienteMetaGraphAPI] = None,
    ahora: Optional[datetime] = None,
    max_pendientes: Optional[int] = None,
) -> list:
    """Publica de inmediato las propuestas urgentes (último momento local o
    departamental, ver `Database.candidatos_urgentes`) del día que ya tengan
    noticia asignada, sin esperar a la franja fija más cercana. Reutiliza
    exactamente el mismo gate de aptitud automática y el mismo flujo de
    publicación por red social que una franja fija — la única diferencia es
    la clave de `programacion_meta` (`"urgente-<agenda_item_id>"` en vez de
    una hora fija), para poder tener varias urgentes el mismo día sin que
    colisionen entre sí.

    `max_pendientes` (None = sin límite) acota cuántas propuestas *nuevas*
    se publican en esta llamada, en el orden en que aparecen en la agenda
    (la más vieja primero): evita que una cola acumulada (por ejemplo, tras
    un corte de la tarea programada) se vacíe entera de una sola vez — el
    resto queda igual de pendiente para la próxima corrida, no se pierde.
    Una urgente que ya quedó resuelta (publicada por completo, o con todas
    sus redes agotadas por el tope de reintentos, sin ninguna acción
    automática posible) no consume cupo: solo se limita el trabajo nuevo,
    nunca el reporte idempotente de lo ya hecho o lo ya agotado."""
    ahora_utc = (ahora or datetime.now(timezone.utc)).astimezone(timezone.utc)
    cliente_fb = cliente_fb or ClienteMetaGraphAPI()
    cliente_ig = cliente_ig or ClienteMetaGraphAPI()

    resultados = []
    publicadas_nuevas = 0
    for item in db.listar_agenda(fecha):
        if item["tipo"] not in ("urgente", "inmediata") or not item.get("noticia_id"):
            continue
        # "urgente-<id>" = identidad roja; "inmediata-<id>" = salida sin esperar
        # franja con la identidad visual normal.
        clave = f"{item['tipo']}-{item['id']}"
        ya_resuelta = _urgente_sin_trabajo_pendiente(db, fecha, clave)
        if not ya_resuelta and max_pendientes is not None and publicadas_nuevas >= max_pendientes:
            continue  # deja esta pendiente para la próxima corrida
        resultados.append(
            _publicar_noticia_en_clave(db, fecha, clave, item["noticia_id"], cliente_fb, cliente_ig, ahora_utc)
        )
        if not ya_resuelta:
            publicadas_nuevas += 1
    return resultados


def reintentar_publicaciones(
    db: Database,
    cliente_fb: Optional[ClienteMetaGraphAPI] = None,
    cliente_ig: Optional[ClienteMetaGraphAPI] = None,
    max_intentos: int = MAX_INTENTOS_DEFAULT,
    ahora: Optional[datetime] = None,
    max_pendientes: Optional[int] = None,
) -> list:
    """Reintenta, de forma acotada (`max_intentos`), las filas de
    programacion_meta que quedaron en estado 'error'. Cada red social se
    reintenta de forma independiente: si Facebook ya está 'publicado' y solo
    Instagram falló, únicamente se reintenta Instagram (reutilizando el
    photo_id ya persistido, sin volver a subir la imagen); si Facebook
    todavía no publicó, Instagram sigue sin intentarse.

    Una clave de franja urgente (`"urgente-<agenda_item_id>"`, ver
    `publicar_urgentes`) se reintenta contra ese mismo agenda_item en vez de
    `obtener_agenda_item` (que solo indexa franjas fijas, `tipo='normal'`).

    `max_pendientes` (None = sin límite) acota cuántas franjas distintas se
    reintentan en esta llamada, empezando por la más vieja (`claves` ya
    viene ordenada por fecha/hora): el resto sigue en 'error' tal cual,
    disponible para la próxima corrida — no se pierde ni se descarta."""
    pendientes = db.listar_programacion_meta_para_reintentar(max_intentos)
    claves = sorted({(fila["fecha"], fila["hora"]) for fila in pendientes})
    if max_pendientes is not None:
        claves = claves[:max_pendientes]

    ahora_utc = (ahora or datetime.now(timezone.utc)).astimezone(timezone.utc)
    cliente_fb = cliente_fb or ClienteMetaGraphAPI()
    cliente_ig = cliente_ig or ClienteMetaGraphAPI()

    resultados = []
    for fecha, clave in claves:
        if clave.startswith(("urgente-", "inmediata-")):
            item = db.obtener_agenda_item_por_id(int(clave.split("-", 1)[1]))
            if not item or not item.get("noticia_id"):
                resultados.append(ResultadoFranja(fecha, clave, None, "sin_contenido"))
                continue
            resultados.append(
                _publicar_noticia_en_clave(db, fecha, clave, item["noticia_id"], cliente_fb, cliente_ig, ahora_utc)
            )
        else:
            resultados.append(
                publicar_franja(db, fecha, clave, cliente_fb=cliente_fb, cliente_ig=cliente_ig, ahora=ahora)
            )
    return resultados
