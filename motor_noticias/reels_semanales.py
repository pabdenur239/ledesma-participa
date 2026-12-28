"""Reels semanales automáticos (plan editorial 28/12/2026, `config/reels.json`).

Una vez por día, desde `hora_minima`, y hasta `por_semana` por semana (lunes
a domingo, hora de Jujuy): toma una noticia ya PUBLICADA hoy en Facebook, con
prioridad Libertador/departamento Ledesma (y, si no hay, una alerta o
servicio de Jujuy), y la convierte en un Reel de ~18 s con la placa vertical
de su Story (mismo texto ya controlado, identidad propia, zoom lento, cierre
de marca, sin audio). Nunca inventa imágenes ni presenta nada como registro
del hecho. Publica en Facebook y, después, en Instagram, sin repetir una red
ya publicada; si el proceso se corta durante una llamada a Meta, esa red no
se reintenta sola (queda «incierto» para verificar a mano).

Registro: `data/reels_noticias/registro.json`. Los MP4 viejos se borran
(solo quedan los últimos `conservar_archivos`)."""
import json
import logging
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

from .db import Database
from .fechas import referencia_temporal_vencida
from .models import Estado, OrigenIngreso
from .motor_editorial import TERRITORIOS_CUOTA_LOCAL, ZONA_JUJUY
from .separacion_editorial import motivo_separacion

logger = logging.getLogger("motor_noticias.reels_semanales")

RAIZ = Path(__file__).resolve().parent.parent
CONFIG_PATH = RAIZ / "config" / "reels.json"
DIRECTORIO_DEFAULT = RAIZ / "data" / "reels_noticias"
PREFIJO_INFORME = "https://ledesma-participa.local/informe-diario/"


def cargar_config(path: Optional[Path] = None) -> dict:
    try:
        with open(path or CONFIG_PATH, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return {"habilitado": False}


def _leer_registro(directorio: Path) -> list:
    try:
        return json.loads((directorio / "registro.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []


def _guardar_registro(directorio: Path, registro: list) -> None:
    directorio.mkdir(parents=True, exist_ok=True)
    tmp = directorio / "registro.json.tmp"
    tmp.write_text(json.dumps(registro, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(directorio / "registro.json")


def _inicio_semana(fecha: str) -> str:
    d = datetime.strptime(fecha, "%Y-%m-%d").date()
    return (d - timedelta(days=d.weekday())).isoformat()


def reels_de_la_semana(registro: list, fecha: str) -> int:
    inicio = _inicio_semana(fecha)
    return sum(1 for r in registro if inicio <= r["fecha"] <= fecha and r.get("facebook", {}).get("estado") == "publicado")


def _categoria(noticia: dict) -> Optional[str]:
    try:
        from .categorias import clasificar_categoria

        return clasificar_categoria(noticia).get("valor")
    except Exception:
        return None


def apta_para_reel(noticia: dict, config: dict, ahora_utc: datetime) -> Optional[int]:
    """Prioridad (0 local/departamental, 1 alerta o servicio de Jujuy) o None."""
    if noticia.get("origen_ingreso") in (OrigenIngreso.INSTITUCIONAL.value, OrigenIngreso.RESUMEN_DIARIO.value):
        return None
    if (noticia.get("url_normalizada") or "").startswith(PREFIJO_INFORME):
        return None
    if noticia.get("requiere_revision_especial") or motivo_separacion(noticia):
        return None
    if referencia_temporal_vencida(noticia, ahora_utc):
        return None
    categoria = _categoria(noticia)
    if categoria in config.get("categorias_excluidas", ()):
        return None
    if noticia.get("territorio") in TERRITORIOS_CUOTA_LOCAL:
        return 0
    if noticia.get("territorio") == "provincial" and categoria == "servicios":
        return 1
    return None


def elegir_noticia(db: Database, fecha: str, registro: list, config: dict, ahora_utc: datetime) -> Optional[dict]:
    usadas = {r["noticia_id"] for r in registro}
    filas = db.conn.execute(
        "SELECT DISTINCT n.* FROM programacion_meta pm JOIN noticias n ON n.id = pm.noticia_id "
        "WHERE pm.red_social = 'facebook' AND pm.estado = 'publicado' AND pm.fecha = ? AND n.estado = ?",
        (fecha, Estado.PUBLICADA.value),
    ).fetchall()
    candidatas = []
    for fila in filas:
        noticia = dict(fila)
        if noticia["id"] in usadas:
            continue
        prioridad = apta_para_reel(noticia, config, ahora_utc)
        if prioridad is None:
            continue
        try:
            from .scoring_editorial import evaluar_noticia

            puntaje = evaluar_noticia(noticia, ahora_utc)["total"]
        except Exception:
            puntaje = 0
        candidatas.append((prioridad, -puntaje, noticia["id"], noticia))
    candidatas.sort(key=lambda c: c[:3])
    return candidatas[0][3] if candidatas else None


def _textos(noticia: dict, config: dict) -> tuple:
    from .meta.contenido import generar_caption_instagram, generar_contenido_facebook

    rotulo = config.get("rotulo", "")
    facebook = generar_contenido_facebook(noticia).post_principal
    instagram = generar_caption_instagram(noticia)
    return (f"{facebook}\n\n{rotulo}".strip(), f"{instagram}\n\n{rotulo}".strip())


def _reel_instagram_resumable(cliente, ruta: Path, caption: str, espera_s: int = 240) -> str:
    """Reel de Instagram subiendo el archivo directo: sin URL pública."""
    from .meta import cliente as mc

    caption = mc._texto_publicable(caption)
    base = mc.GRAPH_API_BASE
    cuerpo, tipo = mc._multipart({"media_type": "REELS", "upload_type": "resumable", "caption": caption,
                                  "access_token": cliente._access_token})
    contenedor = cliente._peticion_json(f"{base}/{cliente.ig_user_id}/media", cuerpo, tipo)
    cid, uri = contenedor.get("id"), contenedor.get("uri")
    if not cid or not uri:
        raise mc.ErrorClienteMeta("Instagram no devolvió contenedor de subida para el Reel.")
    subida = cliente._peticion_binaria_json(uri, ruta.read_bytes(), {
        "Authorization": f"OAuth {cliente._access_token}", "offset": "0", "file_size": str(ruta.stat().st_size),
        "Content-Type": "application/octet-stream"})
    if not subida.get("success"):
        raise mc.ErrorClienteMeta("Instagram no confirmó la subida del Reel.")
    inicio = time.time()
    while True:
        estado = cliente._peticion_get_json(f"{base}/{cid}", {"fields": "status_code", "access_token": cliente._access_token})
        if estado.get("status_code") == "FINISHED":
            break
        if estado.get("status_code") == "ERROR" or time.time() - inicio > espera_s:
            raise mc.ErrorClienteMeta("Instagram no pudo procesar el video del Reel.")
        time.sleep(5)
    cuerpo, tipo = mc._multipart({"creation_id": cid, "access_token": cliente._access_token})
    publicado = cliente._peticion_json(f"{base}/{cliente.ig_user_id}/media_publish", cuerpo, tipo)
    if not publicado.get("id"):
        raise mc.ErrorClienteMeta("Meta no devolvió el ID del Reel de Instagram.")
    return publicado["id"]


def _limpiar_archivos(directorio: Path, conservar: int) -> None:
    videos = sorted(directorio.glob("reel_*.mp4"), key=lambda p: p.stat().st_mtime, reverse=True)
    for viejo in videos[max(conservar, 1):]:
        viejo.unlink(missing_ok=True)


def publicar_reel_del_dia(
    db: Database,
    cliente=None,
    ahora: Optional[datetime] = None,
    config: Optional[dict] = None,
    directorio: Optional[Path] = None,
    generar_video=None,
) -> str:
    """Devuelve un estado legible: deshabilitado | temprano | cupo_semanal |
    ya_hecho_hoy | sin_candidata | publicado | parcial | error | incierto."""
    config = config or cargar_config()
    if not config.get("habilitado"):
        return "deshabilitado"
    ahora_local = (ahora or datetime.now(ZONA_JUJUY)).astimezone(ZONA_JUJUY)
    ahora_utc = ahora_local.astimezone(timezone.utc)
    fecha = ahora_local.strftime("%Y-%m-%d")
    if ahora_local.strftime("%H:%M") < config.get("hora_minima", "19:30"):
        return "temprano"
    directorio = Path(directorio or DIRECTORIO_DEFAULT)
    registro = _leer_registro(directorio)
    item = next((r for r in registro if r["fecha"] == fecha and not r.get("descartada")), None)
    if item is None:
        if reels_de_la_semana(registro, fecha) >= int(config.get("por_semana", 7)):
            return "cupo_semanal"
        noticia = elegir_noticia(db, fecha, registro, config, ahora_utc)
        if noticia is None:
            return "sin_candidata"
        from .meta.preparacion import preparar_publicacion_story

        ruta_mp4 = directorio / f"reel_{fecha}_{noticia['id']}.mp4"
        if generar_video is None:
            from .meta.video import generar_video_reel as generar_video
        try:
            ruta_placa = Path(preparar_publicacion_story(noticia, db=db))
            generar_video(ruta_placa.read_bytes(), ruta_mp4, float(config.get("duracion_segundos", 18)))
        except Exception as error:
            # Sin placa válida o sin ffmpeg: esta nota queda descartada para
            # Reel (no se reintenta en cada ciclo) y se prueba con otra.
            registro.append({"fecha": fecha, "noticia_id": noticia["id"], "descartada": True,
                             "motivo": type(error).__name__})
            _guardar_registro(directorio, registro)
            logger.warning("Reel del día %s: nota #%s sin video (%s).", fecha, noticia["id"], type(error).__name__)
            return "sin_video"
        item = {
            "fecha": fecha, "noticia_id": noticia["id"], "ruta_mp4": str(ruta_mp4),
            "facebook": {"estado": "pendiente"}, "instagram": {"estado": "pendiente"},
        }
        registro.append(item)
        _guardar_registro(directorio, registro)
        _limpiar_archivos(directorio, int(config.get("conservar_archivos", 10)))
    noticia = db.obtener(item["noticia_id"])
    if noticia is None or not Path(item["ruta_mp4"]).exists():
        return "error"
    if cliente is None:
        from .meta.cliente import ClienteMetaGraphAPI

        cliente = ClienteMetaGraphAPI()
    texto_fb, texto_ig = _textos(noticia, config)
    resultado = "publicado"
    for red in ("facebook", "instagram"):
        estado = item[red]
        if estado["estado"] in ("publicado", "incierto"):
            resultado = "incierto" if estado["estado"] == "incierto" else resultado
            continue
        if estado["estado"] == "en_curso":
            estado.update(estado="incierto", error="corte durante la publicación: verificar a mano")
            _guardar_registro(directorio, registro)
            resultado = "incierto"
            continue
        if red == "instagram" and item["facebook"]["estado"] != "publicado":
            continue
        if int(estado.get("intentos", 0)) >= 3:
            resultado = "parcial" if red == "instagram" else "error"
            continue
        estado.update(estado="en_curso", intentos=int(estado.get("intentos", 0)) + 1)
        _guardar_registro(directorio, registro)
        try:
            if red == "facebook":
                meta_id = cliente.publicar_reel_facebook(Path(item["ruta_mp4"]), texto_fb, dry_run=False)
            else:
                meta_id = _reel_instagram_resumable(cliente, Path(item["ruta_mp4"]), texto_ig)
            estado.update(estado="publicado", meta_id=meta_id, publicado_en=datetime.now(timezone.utc).isoformat())
        except Exception as error:  # nunca frena el ciclo continuo
            estado.update(estado="error", error=type(error).__name__)
            logger.warning("Reel del día %s (%s): no se pudo publicar: %s", fecha, red, type(error).__name__)
            resultado = "parcial" if red == "instagram" else "error"
        _guardar_registro(directorio, registro)
    return resultado
