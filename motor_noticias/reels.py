"""Reels de Ledesma Participa (orden del 28/12/2026, `config/reels_modalidades.json`).

Tres modalidades, en este orden de prioridad:
  urgente    en cualquier horario, solo URGENTE confirmada y reciente;
  destacada  una evaluación diaria a las 12:30, solo si hay una noticia local importante;
  resumen    a las 19:30, de 1 a 5 noticias del día (locales primero).

Solo usa noticias que el sistema YA publicó en Facebook (pasaron los controles
editoriales vigentes), con su mismo texto: no redacta ni inventa nada. Las
fotos siguen la regla de imágenes existente; en hechos sensibles no se usa
foto. Sin audio (silencio digital): todo lo que se informa va escrito.
Nada se declara publicado hasta que Meta lo confirma."""
import json
import logging
import re
import subprocess
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

from PIL import Image, ImageDraw, ImageFont, ImageOps

from .db import Database
from .dedupe import es_mismo_contenido, palabras_clave
from .fechas import momento_fuente, momento_vigencia, referencia_temporal_vencida
from .models import OrigenIngreso
from .motor_editorial import TERRITORIOS_CUOTA_LOCAL, ZONA_JUJUY
from .reels_semanales import DIRECTORIO_DEFAULT, PREFIJO_INFORME, _categoria, _reel_instagram_resumable
from .separacion_editorial import motivo_separacion

logger = logging.getLogger("motor_noticias.reels")
RAIZ = Path(__file__).resolve().parent.parent
CONFIG_PATH = RAIZ / "config" / "reels_modalidades.json"
ANCHO, ALTO, FPS, FUNDIDO = 1080, 1920, 30, 0.4
NEGRO, DORADO, BLANCO, ROJO, VERDE = (18, 18, 20), (222, 170, 45), (255, 255, 255), (200, 30, 35), (35, 130, 70)
FOTO_Y, FOTO_ALTO = 250, 700

# Hechos que siempre decide una persona (nunca Reel automático).
SENSIBLE = re.compile(r"\b(muert|muri|fallec|victima|cadaver|sin vida|homicid|asesin|femicid|suicid|abus|violacion|"
                      r"violad|menor|nin[oa]s?\b|bebe|adolescente|detenid|imputad|acusad|denunciad|condenad|arma)")
# Policiales y accidentes: en urgentes exigen una segunda fuente.
EXIGE_CORROBORACION = re.compile(r"\b(accidente|choque|chocar|volc|vuelco|atropell|polici|robo|asalt|delincuen|allanam|"
                                 r"incidente|pelea|agresi|tiroteo|herid)")
# Temas con personas identificables o imágenes delicadas: se ilustran sin foto.
SIN_FOTO = re.compile(r"\b(polici|robo|asalt|accidente|choque|volc|vuelco|atropell|herid|incendi|violen|alumn|estudiant|"
                      r"egresad|escuela|colegio|jardin|chic[oa]s|nin[oa]|infan|menor|adolescent|bebe|desaparec|se busca|"
                      r"allanam|secuestr|droga)")


def _plano(texto) -> str:
    t = unicodedata.normalize("NFKD", str(texto or "").lower())
    return "".join(c for c in t if not unicodedata.combining(c))


def _texto_de(n: dict) -> str:
    return _plano(" ".join(n.get(c) or "" for c in ("titulo_original", "titulo_preparado", "titulo_revisado",
                                                    "texto_original", "texto_preparado", "texto_revisado")))


def cargar_config() -> dict:
    try:
        return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"habilitado": False}


def _leer(ruta: Path) -> list:
    """Un registro ilegible frena todo (no se publica a ciegas); si no existe, está vacío."""
    if not ruta.exists():
        return []
    return json.loads(ruta.read_text(encoding="utf-8"))


def _guardar(ruta: Path, datos: list) -> None:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    tmp = ruta.with_suffix(".tmp")
    tmp.write_text(json.dumps(datos, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(ruta)


def mismo_hecho(a: str, b: str) -> bool:
    pa, pb = palabras_clave(a or ""), palabras_clave(b or "")
    if not pa or not pb:
        return False
    return es_mismo_contenido(pa, pb) or len(pa & pb) / min(len(pa), len(pb)) >= 0.6


def _titulo(n: dict) -> str:
    return n.get("titulo_revisado") or n.get("titulo_preparado") or n.get("titulo_original") or ""


def ya_en_reel(n: dict, registro: list, ahora: datetime) -> bool:
    """¿Esta noticia o este mismo hecho ya salió en un Reel (últimas 48 h)? Una actualización real pasa."""
    desde = (ahora - timedelta(hours=48)).strftime("%Y-%m-%d")
    for item in registro:
        if item["fecha"] < desde or item.get("estado") == "descartado":
            continue
        if n["id"] in item.get("noticia_ids", []):
            return True
        if n.get("actualizacion_de") in item.get("noticia_ids", []) and n.get("actualizacion_de"):
            continue
        if any(mismo_hecho(_titulo(n), t) for t in item.get("titulos", [])):
            return True
    return False


def apta(n: dict, ahora: datetime, horas: float) -> bool:
    """Filtro común: controles editoriales vigentes, fecha y tipo de contenido."""
    if n.get("origen_ingreso") in (OrigenIngreso.INSTITUCIONAL.value, OrigenIngreso.RESUMEN_DIARIO.value):
        return False
    if (n.get("url_normalizada") or "").startswith(PREFIJO_INFORME) or n.get("territorio") not in (
            *TERRITORIOS_CUOTA_LOCAL, "provincial"):
        return False
    if n.get("requiere_revision_especial") or motivo_separacion(n):
        return False
    if referencia_temporal_vencida(n, ahora.astimezone(timezone.utc)):
        return False
    momento = momento_vigencia(n)
    if momento is None or (ahora - momento).total_seconds() > horas * 3600:
        return False
    return _categoria(n) not in ("politica", "entretenimiento", "espectaculos")


def publicadas(db: Database, ahora: datetime) -> list:
    """Noticias publicadas en Facebook hoy o ayer."""
    ayer = (ahora - timedelta(days=1)).strftime("%Y-%m-%d")
    filas = db.conn.execute(
        "SELECT DISTINCT n.* FROM programacion_meta pm JOIN noticias n ON n.id = pm.noticia_id "
        "WHERE pm.red_social = 'facebook' AND pm.estado = 'publicado' AND pm.fecha >= ?", (ayer,)).fetchall()
    return [dict(f) for f in filas]


def _evaluacion(n: dict, ahora: datetime) -> dict:
    from .scoring_editorial import evaluar_noticia

    return evaluar_noticia(n, ahora.astimezone(timezone.utc))


def _orden(n: dict, ahora: datetime) -> tuple:
    ev = _evaluacion(n, ahora)
    nivel = {"urgente": 0, "importante": 1}.get(ev["clasificacion"], 2)
    return (0 if n["territorio"] in TERRITORIOS_CUOTA_LOCAL else 1, nivel, -ev.get("total", 0), n["id"])


def corroborada(db: Database, n: dict, ahora: datetime) -> bool:
    """Otra fuente distinta contó el mismo hecho en las últimas 24 h."""
    desde = (ahora.astimezone(timezone.utc) - timedelta(hours=24)).isoformat()
    filas = db.conn.execute(
        "SELECT titulo_original, nombre_fuente FROM noticias WHERE fecha_recoleccion >= ? AND id != ?",
        (desde, n["id"])).fetchall()
    return any(f["nombre_fuente"] != n.get("nombre_fuente") and mismo_hecho(_titulo(n), f["titulo_original"])
               for f in filas)


def evaluar_urgente(db: Database, n: dict, ahora: datetime, config: dict) -> str:
    """'publicar' | 'revision: motivo' | 'no'."""
    from .scoring_editorial import motivo_descarte_urgente, urgente_confirmado

    horas = config["urgente"]["antiguedad_maxima_horas"]
    fuente = momento_fuente(n)
    if fuente is None or (ahora - fuente).total_seconds() > horas * 3600 or not apta(n, ahora, horas):
        return "no"
    if not urgente_confirmado(n) or motivo_descarte_urgente(n):
        return "no"
    texto = _texto_de(n)
    if SENSIBLE.search(texto):
        return "revision: hecho sensible"
    if (_categoria(n) == "policiales" or EXIGE_CORROBORACION.search(texto)) and not corroborada(db, n, ahora):
        return "revision: policial o accidente con una sola fuente"
    return "publicar"


def elegir_destacada(noticias: list, registro: list, ahora: datetime) -> Optional[dict]:
    candidatas = []
    for n in noticias:
        if not apta(n, ahora, 24) or n["territorio"] not in TERRITORIOS_CUOTA_LOCAL or ya_en_reel(n, registro, ahora):
            continue
        ev = _evaluacion(n, ahora)
        if ev.get("rutina") or ev.get("clima_rutinario"):
            continue
        if ev["clasificacion"] not in ("urgente", "importante") and _categoria(n) != "servicios":
            continue
        if SENSIBLE.search(_texto_de(n)):
            continue
        candidatas.append(n)
    return min(candidatas, key=lambda n: _orden(n, ahora)) if candidatas else None


def elegir_resumen(noticias: list, registro: list, ahora: datetime, maximo: int = 5) -> list:
    locales, provinciales = [], []
    hoy = ahora.strftime("%Y-%m-%d")
    for n in sorted(noticias, key=lambda n: _orden(n, ahora)):
        momento = momento_vigencia(n)
        if not apta(n, ahora, 24) or momento is None or momento.astimezone(ZONA_JUJUY).strftime("%Y-%m-%d") != hoy:
            continue
        if ya_en_reel(n, registro, ahora) or SENSIBLE.search(_texto_de(n)):
            continue
        if any(mismo_hecho(_titulo(n), _titulo(o)) for o in locales + provinciales):
            continue
        if n["territorio"] in TERRITORIOS_CUOTA_LOCAL:
            locales.append(n)
        elif _evaluacion(n, ahora)["clasificacion"] in ("urgente", "importante") or _categoria(n) == "servicios":
            provinciales.append(n)
    locales = locales[:maximo]
    # Al menos la mitad del departamento; sin noticias locales, resumen corto (2 como máximo).
    cupo = min(maximo - len(locales), len(locales) if locales else 2)
    return locales + provinciales[:cupo]


# ---------------------------------------------------------------- textos

def datos_historia(n: dict) -> dict:
    """Titular, hasta 2 oraciones completas, lugar y fecha: todo sale de la noticia."""
    from .meta.contenido import _titulo_y_texto_finales
    from .meta.preparacion import exigir_control_editorial

    exigir_control_editorial(n, "reel")
    titulo, texto = _titulo_y_texto_finales(n)
    limpio = re.sub(r"(?im)^\s*fuente:.*$", " ", texto or "")
    limpio = re.sub(r"https?://\S+|#\w+|®", " ", limpio)
    limpio = re.sub(r"\s+", " ", limpio).strip()
    oraciones, largo = [], 0
    for o in re.split(r"(?<=[.!?])\s+(?=[A-ZÁÉÍÓÚÑ¿¡\"“])", limpio):
        o = re.sub(r"^[^–—]{0,40}[–—]\s*", "", o).strip()  # "Medio – "
        if not o.endswith((".", "!", "?")) or mismo_hecho(o, titulo) and len(o) < len(titulo) + 15:
            continue
        if len(o) > 190 or largo + len(o) > 260:
            break
        oraciones.append(o)
        largo += len(o)
        if len(oraciones) == 2:
            break
    territorio = {"local": "Libertador Gral. San Martín", "departamental": "Departamento Ledesma"}.get(n["territorio"], "Jujuy")
    lugar = (n.get("localidad_informada") or n.get("localidad") or "").strip() or territorio
    momento = momento_vigencia(n)
    cuando = momento.astimezone(ZONA_JUJUY).strftime("%d/%m") if momento else ""
    return {"titulo": titulo.strip(), "oraciones": oraciones, "lugar": lugar, "cuando": cuando,
            "sin_foto": bool(SIN_FOTO.search(_texto_de(n))) or _categoria(n) == "policiales"}


def foto_de(n: dict, db: Database) -> Optional[Path]:
    from .meta.imagen import preparar_foto_publicable
    from .meta.preparacion import _foto_apta

    ruta = n.get("imagen_publicacion_ruta") or ""
    if not ruta.startswith(("http://", "https://")) or n.get("imagen_generada_automaticamente"):
        return None
    return preparar_foto_publicable(ruta) if _foto_apta(n, ruta, db) else None


# ---------------------------------------------------------------- video

def _fuente(tam: int, negrita: bool = False):
    ruta = "/usr/share/fonts/truetype/dejavu/DejaVuSans%s.ttf" % ("-Bold" if negrita else "")
    if Path(ruta).is_file():
        return ImageFont.truetype(ruta, tam)
    from .meta.imagen import _cargar_fuente

    return _cargar_fuente(tam)


def _lineas(dibujo, texto, fuente, ancho) -> list:
    lineas, actual = [], ""
    for palabra in texto.split():
        prueba = (actual + " " + palabra).strip()
        if dibujo.textlength(prueba, font=fuente) <= ancho or not actual:
            actual = prueba
        else:
            lineas.append(actual)
            actual = palabra
    return lineas + [actual] if actual else lineas


def _bloque(dibujo, texto, y, tamanos, max_lineas, color, negrita=False, ancho=940) -> int:
    """Escribe el texto entero achicando la letra; si no entra, falla (nunca corta frases)."""
    for tam in tamanos:
        fuente = _fuente(tam, negrita)
        lineas = _lineas(dibujo, texto, fuente, ancho)
        if len(lineas) <= max_lineas and all(dibujo.textlength(l, font=fuente) <= ancho for l in lineas):
            for l in lineas:
                dibujo.text((70, y), l, font=fuente, fill=color)
                y += int(tam * 1.28)
            return y
    raise ValueError("El texto no entra legible en la placa.")


def _capa(etiqueta: str, color) -> tuple:
    capa = Image.new("RGBA", (ANCHO, ALTO), (0, 0, 0, 0))
    d = ImageDraw.Draw(capa)
    d.text((70, 90), "LEDESMA PARTICIPA", font=_fuente(54, True), fill=BLANCO)
    d.rectangle((70, 165, 470, 175), fill=DORADO)
    fuente = _fuente(34, True)
    ancho = d.textlength(etiqueta, font=fuente)
    d.rounded_rectangle((1010 - ancho - 44, 92, 1010, 156), 14, fill=color)
    d.text((1010 - ancho - 22, 104), etiqueta, font=fuente, fill=BLANCO)
    return capa, d


def placa_historia(h: dict, etiqueta: str, color, con_foto: bool, parte: str = "todo") -> Image.Image:
    capa, d = _capa(etiqueta, color)
    y = FOTO_Y + FOTO_ALTO + 40 if con_foto else 480
    d.text((70, y), f"{h['lugar']} · {h['cuando']}".upper(), font=_fuente(32, True), fill=DORADO)
    y += 60
    y = _bloque(d, h["titulo"], y, (58, 52, 46, 40) if con_foto else (76, 68, 60, 50), 4 if con_foto else 7,
                BLANCO, negrita=True) + 24
    if parte != "titular":
        for oracion in h["oraciones"]:
            alto_libre = 1640 - y
            if alto_libre < 120:
                break
            try:
                prueba = _bloque(ImageDraw.Draw(Image.new("RGBA", (ANCHO, 4000))), oracion, y, (38, 34), 6, BLANCO)
                if prueba > 1640:
                    break
                y = _bloque(d, oracion, y, (38, 34), 6, (225, 225, 228)) + 16
            except ValueError:
                break
    return capa


def placa_texto(etiqueta: str, color, grande: str, chico: str) -> Image.Image:
    capa, d = _capa(etiqueta, color)
    y = _bloque(d, grande, 700, (86, 72, 60), 5, BLANCO, negrita=True) + 40
    _bloque(d, chico, y, (44, 38), 5, DORADO)
    return capa


def _ffmpeg(args: list, limite: int = 600) -> None:
    r = subprocess.run(["ffmpeg", "-y", "-v", "error", *args], capture_output=True, text=True, timeout=limite)
    if r.returncode != 0:
        raise RuntimeError("ffmpeg falló: " + r.stderr[-600:])


def componer(segmentos: list, salida: Path) -> float:
    """segmentos: [(capa RGBA, foto o None, segundos)]. Zoom suave sobre la foto, fundidos y texto fijo."""
    salida.parent.mkdir(parents=True, exist_ok=True)
    temporales, partes = [], []
    enc = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-pix_fmt", "yuv420p", "-r", str(FPS)]
    try:
        for i, (capa, foto, seg) in enumerate(segmentos):
            png = salida.parent / f"_{salida.stem}_{i}.png"
            mp4 = salida.parent / f"_{salida.stem}_{i}.mp4"
            temporales += [png, mp4]
            capa.save(png)
            base = f"color=c=0x{NEGRO[0]:02x}{NEGRO[1]:02x}{NEGRO[2]:02x}:s={ANCHO}x{ALTO}:r={FPS}:d={seg}"
            args = ["-f", "lavfi", "-i", base, "-i", str(png)]
            if foto:
                jpg = salida.parent / f"_{salida.stem}_{i}.jpg"
                temporales.append(jpg)
                with Image.open(foto) as im:
                    ImageOps.fit(im.convert("RGB"), (ANCHO * 2, FOTO_ALTO * 2)).save(jpg, quality=92)
                args += ["-i", str(jpg)]
                filtro = (f"[2:v]zoompan=z='1+0.08*on/{int(seg * FPS)}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
                          f":d={int(seg * FPS)}:s={ANCHO}x{FOTO_ALTO}:fps={FPS}[f];[0:v][f]overlay=0:{FOTO_Y}[b];"
                          "[b][1:v]overlay=0:0,format=yuv420p[v]")
            else:
                filtro = "[0:v][1:v]overlay=0:0,format=yuv420p[v]"
            _ffmpeg(args + ["-filter_complex", filtro, "-map", "[v]", "-t", str(seg), *enc, str(mp4)])
            partes.append((mp4, seg))
        args, filtro, etiqueta, largo = [], "", "[0:v]", partes[0][1]
        for mp4, _ in partes:
            args += ["-i", str(mp4)]
        for i in range(1, len(partes)):
            filtro += f"{etiqueta}[{i}:v]xfade=transition=fade:duration={FUNDIDO}:offset={largo - FUNDIDO:.2f}[x{i}];"
            etiqueta = f"[x{i}]"
            largo += partes[i][1] - FUNDIDO
        args += ["-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=44100"]
        _ffmpeg(args + ["-filter_complex", filtro + f"{etiqueta}format=yuv420p[v]", "-map", "[v]",
                        "-map", f"{len(partes)}:a", "-t", f"{largo:.2f}", *enc, "-c:a", "aac", "-b:a", "96k",
                        "-movflags", "+faststart", str(salida)])
    finally:
        for t in temporales:
            t.unlink(missing_ok=True)
    return largo


def verificar_video(ruta: Path, minimo: float, maximo: float) -> None:
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,codec_name,width,height:format=duration",
                        "-of", "json", str(ruta)], capture_output=True, text=True, timeout=60)
    info = json.loads(r.stdout or "{}")
    video = [s for s in info.get("streams", []) if s.get("codec_type") == "video"]
    audio = [s for s in info.get("streams", []) if s.get("codec_type") == "audio"]
    duracion = float(info.get("format", {}).get("duration", 0))
    if not video or (video[0]["width"], video[0]["height"], video[0]["codec_name"]) != (ANCHO, ALTO, "h264"):
        raise ValueError("Formato de video distinto de 1080x1920 H.264.")
    if not audio:
        raise ValueError("Falta la pista de audio.")
    if not minimo <= duracion <= maximo:
        raise ValueError(f"Duración fuera de rango: {duracion:.1f}s.")
    _ffmpeg(["-i", str(ruta), "-f", "null", "-"])


def armar(db: Database, tipo: str, noticias: list, salida: Path, fecha_legible: str) -> list:
    """Genera y verifica el video. Devuelve las noticias incluidas (las que no pasan el control quedan fuera)."""
    etiqueta, color = {"urgente": ("URGENTE", ROJO), "destacada": ("DESTACADA", VERDE),
                       "resumen": ("RESUMEN", DORADO)}[tipo]
    historias = []
    for n in noticias:
        try:
            h = datos_historia(n)
            foto = None if h["sin_foto"] else foto_de(n, db)
            placa_historia(h, etiqueta, color, bool(foto))  # comprueba que entre
            historias.append((n, h, foto))
        except Exception as error:
            logger.warning("Reel %s: nota #%s fuera (%s).", tipo, n["id"], error)
    if not historias:
        raise ValueError("Ninguna noticia pasó el control de texto.")
    cierre = (placa_texto(etiqueta, color, "Seguí a Ledesma Participa",
                          "Más información en ledesmaparticipa.com.ar"), None, 3.5)
    if tipo == "resumen":
        portada = placa_texto(etiqueta, color, "El día en Ledesma Participa", f"Noticias del {fecha_legible}")
        segmentos = [(portada, None, 3.0)]
        segmentos += [(placa_historia(h, f"{i} de {len(historias)}", color, bool(f)), f, 9.5)
                      for i, (_, h, f) in enumerate(historias, 1)]
        rango = (12.0, 60.0)
    else:
        _, h, foto = historias[0]
        segmentos = [(placa_historia(h, etiqueta, color, bool(foto), "titular"), foto, 7.0)]
        if h["oraciones"]:
            segmentos.append((placa_historia(h, etiqueta, color, bool(foto)), foto, 11.0))
        else:
            segmentos = [(segmentos[0][0], foto, 13.0)]
        rango = (15.0, 40.0)
    componer(segmentos + [cierre], salida)
    verificar_video(salida, *rango)
    return [n for n, _, _ in historias]


def descripcion(tipo: str, noticias: list, fecha_legible: str) -> str:
    from .sitio.urls import base_url, url_relativa_noticia

    encabezado = {"urgente": "🔴 URGENTE", "destacada": "📌 Noticia destacada",
                  "resumen": f"📰 El día en Ledesma Participa ({fecha_legible})"}[tipo]
    lineas = [encabezado, ""]
    for n in noticias:
        lineas.append(f"• {datos_historia(n)['titulo']}")
    enlace = base_url() + (url_relativa_noticia(noticias[0]) if len(noticias) == 1 else "")
    return "\n".join(lineas + ["", f"Más información: {enlace}", "Seguí a Ledesma Participa.",
                               "#LedesmaParticipa #Jujuy"])


# ---------------------------------------------------------------- publicación

def _destino_correcto(cliente, config: dict) -> bool:
    return str(cliente.page_id) == config["destino"]["page_id"] and str(cliente.ig_user_id) == config["destino"]["ig_user_id"]


def _confirmado(cliente, red: str, meta_id: str) -> Optional[str]:
    """Enlace si Meta confirma que está publicado; None si todavía no."""
    from .meta import cliente as mc

    campos = "status,permalink_url" if red == "facebook" else "permalink,media_product_type"
    d = cliente._peticion_get_json(f"{mc.GRAPH_API_BASE}/{meta_id}", {"fields": campos, "access_token": cliente._access_token})
    if red == "instagram":
        return d.get("permalink")
    fase = (d.get("status") or {}).get("publishing_phase") or {}
    if fase.get("publish_status") == "published":
        url = d.get("permalink_url") or f"/reel/{meta_id}"
        return url if url.startswith("http") else "https://www.facebook.com" + url
    return None


def publicar(item: dict, cliente, registro: list, ruta_registro: Path) -> None:
    """Sube a Facebook e Instagram sin repetir: lo enviado o incierto nunca se reenvía."""
    for red in ("facebook", "instagram"):
        e = item[red]
        try:
            if e["estado"] == "en_curso":
                e.update(estado="incierto", error="corte durante la publicación: verificar a mano")
            if e["estado"] in ("pendiente", "error") and e.get("intentos", 0) < 2:
                if red == "instagram" and item["facebook"]["estado"] not in ("enviado", "publicado"):
                    continue
                e.update(estado="en_curso", intentos=e.get("intentos", 0) + 1)
                _guardar(ruta_registro, registro)
                if red == "facebook":
                    meta_id = cliente.publicar_reel_facebook(Path(item["ruta_mp4"]), item["texto"], dry_run=False)
                else:
                    meta_id = _reel_instagram_resumable(cliente, Path(item["ruta_mp4"]), item["texto"])
                e.update(estado="enviado", meta_id=meta_id, enviado_en=datetime.now(timezone.utc).isoformat())
                _guardar(ruta_registro, registro)
            if e["estado"] == "enviado":
                url = _confirmado(cliente, red, e["meta_id"])
                if url:
                    e.update(estado="publicado", url=url)
                    logger.info("Reel %s publicado en %s: %s", item["tipo"], red, url)
        except Exception as error:
            if e["estado"] != "enviado":
                e.update(estado="error", error=str(error)[:200])
            logger.warning("Reel %s (%s): %s", item["tipo"], red, str(error)[:200])
        _guardar(ruta_registro, registro)


def pendiente(item: dict) -> bool:
    if item.get("estado") == "descartado":
        return False
    return any(item[r]["estado"] in ("pendiente", "en_curso", "enviado") or
               (item[r]["estado"] == "error" and item[r].get("intentos", 0) < 2) for r in ("facebook", "instagram"))


def _anotar_revision(directorio: Path, n: dict, motivo: str, ahora: datetime) -> None:
    ruta = directorio / "revision.json"
    lista = _leer(ruta)
    if any(x["noticia_id"] == n["id"] for x in lista):
        return
    lista.append({"fecha": ahora.isoformat(), "noticia_id": n["id"], "titulo": _titulo(n), "motivo": motivo})
    _guardar(ruta, lista[-200:])
    logger.warning("Reel urgente para revisión humana: nota #%s (%s).", n["id"], motivo)


def planificar(db: Database, ahora: datetime, registro: list, config: dict, directorio: Path) -> Optional[tuple]:
    """(tipo, noticias) que corresponde producir ahora, o None. Urgencia > destacada > resumen."""
    noticias = publicadas(db, ahora)
    hoy, hora = ahora.strftime("%Y-%m-%d"), ahora.strftime("%H:%M")
    del_dia = lambda tipo: [r for r in registro if r["fecha"] == hoy and r["tipo"] == tipo]

    u = config["urgente"]
    previas = [r for r in del_dia("urgente") if r.get("estado") != "descartado"]
    libre = len(previas) < u["maximo_por_dia"] and all(
        (ahora - datetime.fromisoformat(r["creado"])).total_seconds() >= u["separacion_minutos"] * 60 for r in previas)
    if u["habilitado"] and libre:
        for n in sorted(noticias, key=lambda n: _orden(n, ahora)):
            if ya_en_reel(n, registro, ahora) or any(n["id"] in r.get("noticia_ids", []) for r in registro):
                continue
            decision = evaluar_urgente(db, n, ahora, config)
            if decision == "publicar":
                return "urgente", [n]
            if decision.startswith("revision"):
                _anotar_revision(directorio, n, decision, ahora)

    d = config["destacada"]
    if d["habilitado"] and d["desde"] <= hora <= d["hasta"] and not del_dia("destacada"):
        n = elegir_destacada(noticias, registro, ahora)
        if n:
            return "destacada", [n]
        registro.append({"fecha": hoy, "tipo": "destacada", "estado": "descartado", "motivo": "sin noticia importante",
                         "creado": ahora.isoformat()})
        logger.info("Reel 12:30: sin noticia que lo justifique.")

    r = config["resumen"]
    if r["habilitado"] and r["desde"] <= hora <= r["hasta"] and not del_dia("resumen"):
        lista = elegir_resumen(noticias, registro, ahora, r["maximo_noticias"])
        if lista:
            return "resumen", lista
    return None


def ciclo(db: Database, cliente=None, ahora: Optional[datetime] = None, config: Optional[dict] = None,
          directorio: Optional[Path] = None) -> str:
    config = config or cargar_config()
    if not config.get("habilitado"):
        return "deshabilitado"
    # El formato de este módulo no lleva locución ni música: no está autorizado para publicar (30/12/2026).
    if not config.get("formato_sin_voz_autorizado"):
        return "formato_no_autorizado"
    ahora = (ahora or datetime.now(ZONA_JUJUY)).astimezone(ZONA_JUJUY)
    directorio = Path(directorio or DIRECTORIO_DEFAULT)
    ruta_registro = directorio / "modalidades.json"
    registro = _leer(ruta_registro)
    if cliente is None:
        from .meta.cliente import ClienteMetaGraphAPI

        cliente = ClienteMetaGraphAPI()
    if not _destino_correcto(cliente, config):
        logger.error("Reels bloqueados: el destino configurado no es Ledesma Participa.")
        return "destino_incorrecto"

    hoy = ahora.strftime("%Y-%m-%d")
    for item in registro:  # terminar o confirmar lo de hoy antes de producir otro
        if item["fecha"] == hoy and pendiente(item) and Path(item["ruta_mp4"]).exists():
            publicar(item, cliente, registro, ruta_registro)

    plan = planificar(db, ahora, registro, config, directorio)
    _guardar(ruta_registro, registro)
    if plan is None:
        return "nada"
    tipo, noticias = plan
    salida = directorio / f"reel_{tipo}_{hoy}_{noticias[0]['id']}.mp4"
    fecha_legible = ahora.strftime("%d/%m/%Y")
    base = {"fecha": hoy, "tipo": tipo, "creado": ahora.isoformat()}
    try:
        incluidas = armar(db, tipo, noticias, salida, fecha_legible)
        texto = descripcion(tipo, incluidas, fecha_legible)
    except Exception as error:
        registro.append({**base, "estado": "descartado", "noticia_ids": [n["id"] for n in noticias],
                         "titulos": [], "motivo": str(error)[:200]})
        _guardar(ruta_registro, registro)
        logger.error("Reel %s BLOQUEADO por control de calidad: %s", tipo, str(error)[:200])
        return "bloqueado"
    item = {**base, "noticia_ids": [n["id"] for n in incluidas], "titulos": [_titulo(n) for n in incluidas],
            "ruta_mp4": str(salida), "texto": texto,
            "facebook": {"estado": "pendiente"}, "instagram": {"estado": "pendiente"}}
    registro.append(item)
    _guardar(ruta_registro, registro)
    for viejo in sorted(directorio.glob("reel_*.mp4"), key=lambda p: p.stat().st_mtime, reverse=True)[20:]:
        viejo.unlink(missing_ok=True)
    publicar(item, cliente, registro, ruta_registro)
    return f"{tipo}: facebook={item['facebook']['estado']} instagram={item['instagram']['estado']}"
