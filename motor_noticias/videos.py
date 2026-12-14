"""Sección VIDEOS (Etapa 1, 9/10/2026): videos de YouTube con el
reproductor oficial embebido. Nunca se descargan ni se republican como
propios; un video sin ID de YouTube válido no se muestra. Estructura
preparada para Multimedia (`tipo`); entrevistas, podcast y radios no están
implementados (radios en vivo = Etapa 2)."""
import json
import re
from pathlib import Path
from typing import List, Optional
from urllib.parse import parse_qs, quote, urlparse

CONFIG_PATH_DEFAULT = Path(__file__).resolve().parent.parent / "config" / "videos.json"
# Reels propios publicados (los escribe scripts/videos en el servidor; no se versiona)
PROPIOS_PATH_DEFAULT = Path(__file__).resolve().parent.parent / "data" / "videos_propios.json"
TIPOS_SOPORTADOS = ("video",)
_RE_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")
_HOSTS = ("youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be", "www.youtube-nocookie.com", "youtube-nocookie.com")


def id_youtube(url: Optional[str]) -> Optional[str]:
    """ID de 11 caracteres de una URL de YouTube (watch, youtu.be, shorts,
    embed, live) o None si la URL no es de YouTube o no es válida."""
    try:
        partes = urlparse((url or "").strip())
    except ValueError:
        return None
    if partes.scheme not in ("http", "https") or partes.netloc.lower() not in _HOSTS:
        return None
    if partes.netloc.lower() == "youtu.be":
        candidato = partes.path.strip("/").split("/")[0]
    elif partes.path == "/watch":
        candidato = (parse_qs(partes.query).get("v") or [""])[0]
    else:
        segmentos = [s for s in partes.path.split("/") if s]
        candidato = segmentos[1] if len(segmentos) >= 2 and segmentos[0] in ("shorts", "embed", "live") else ""
    return candidato if _RE_ID.match(candidato or "") else None


def url_embed(video_id: str) -> str:
    return f"https://www.youtube-nocookie.com/embed/{video_id}"


def registrar_video_propio(video_id: str, titulo: str, imagen: Optional[str], fecha: str, path: Optional[Path] = None) -> None:
    """Agrega un Reel propio de la Página (presentador virtual) a la sección Videos. Idempotente."""
    ruta = Path(path or PROPIOS_PATH_DEFAULT)
    if not str(video_id).isdigit() or not imagen:
        return
    actuales = [v for v in _leer_propios(ruta) if v.get("video_id") != str(video_id)]
    actuales.append({"video_id": str(video_id), "titulo": titulo, "imagen": imagen, "fecha": fecha})
    ruta.parent.mkdir(parents=True, exist_ok=True)
    temporal = ruta.with_suffix(".tmp")
    temporal.write_text(json.dumps(actuales[-60:], ensure_ascii=False), encoding="utf-8")
    temporal.replace(ruta)


def _leer_propios(ruta: Path) -> List[dict]:
    try:
        datos = json.loads(ruta.read_text(encoding="utf-8"))
        return datos if isinstance(datos, list) else []
    except (OSError, json.JSONDecodeError):
        return []


def _propio(crudo: dict) -> dict:
    url = f"https://www.facebook.com/reel/{crudo['video_id']}"
    return {
        "id": f"reel-{crudo['video_id']}",
        "titulo": crudo["titulo"],
        "fuente": "Ledesma Participa · presentador virtual",
        "fecha": crudo.get("fecha"),
        "descripcion": "Video con presentador virtual e imágenes reales de la noticia.",
        "tipo": "video",
        "plataforma": "facebook",
        "embed_url": "https://www.facebook.com/plugins/video.php?show_text=false&href=" + quote(url, safe=""),
        "miniatura": crudo["imagen"],
        "url_youtube": url,  # nombre histórico del campo en la API: es el enlace externo del video
    }


def cargar_videos(path: Optional[Path] = None, propios: Optional[Path] = None) -> List[dict]:
    try:
        with open(path or CONFIG_PATH_DEFAULT, encoding="utf-8") as f:
            crudos = json.load(f).get("videos", [])
    except (OSError, json.JSONDecodeError):
        crudos = []
    validos = []
    for crudo in crudos:
        video_id = id_youtube(crudo.get("url"))
        if not video_id or not (crudo.get("titulo") or "").strip() or (crudo.get("tipo") or "video") not in TIPOS_SOPORTADOS:
            continue
        validos.append({
            "id": video_id,
            "titulo": crudo["titulo"].strip(),
            "fuente": (crudo.get("fuente") or "").strip() or None,
            "fecha": crudo.get("fecha"),
            "descripcion": (crudo.get("descripcion") or "").strip() or None,
            "tipo": "video",
            "embed_url": url_embed(video_id),
            "miniatura": f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg",
            "url_youtube": f"https://www.youtube.com/watch?v={video_id}",
        })
    if path is None or propios is not None:
        validos += [_propio(v) for v in _leer_propios(Path(propios or PROPIOS_PATH_DEFAULT))
                    if str(v.get("video_id", "")).isdigit() and v.get("titulo") and v.get("imagen")]
    validos.sort(key=lambda v: v.get("fecha") or "", reverse=True)
    return validos
