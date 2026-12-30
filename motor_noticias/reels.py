"""Reels de Ledesma Participa (orden del 28/12/2026, `config/reels_modalidades.json`).

Tres modalidades, en este orden de prioridad:
  urgente    en cualquier horario, solo URGENTE confirmada y reciente;
  destacada  una evaluación diaria a las 12:30, solo si hay una noticia local importante;
  resumen    a las 19:30, de 1 a 5 noticias del día (locales primero).

Solo usa noticias que el sistema YA publicó en Facebook (pasaron los controles
editoriales vigentes), con su mismo texto: no redacta ni inventa nada. Las
fotos siguen la regla de imágenes existente; en hechos sensibles no se usa
foto. Formato de noticiero aprobado por el propietario el 30/12/2026
(motor_noticias/reels_formato.py y reels_noticiero.py): locución argentina,
cortina institucional, subtítulos sincronizados y fotos o videos reales con
permiso; sin material, gráficos informativos. El generador anterior sin audio
se eliminó. Nada se declara publicado hasta que Meta lo confirma."""
import json
import logging
import re
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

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
ULTIMO_INFORME: dict = {}  # informe del último Reel producido con el formato aprobado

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

def _pedido(db: Database, tipo: str, noticias: list, fecha_legible: str, con_foto: bool = True) -> tuple:
    """Datos de cada nota para el formato aprobado (los mismos al preparar la voz y al producir)."""
    pedido, candidatas = [], []
    for n in noticias:
        try:
            h = datos_historia(n)
            foto = None if (h["sin_foto"] or not con_foto) else foto_de(n, db)
        except Exception as error:
            logger.warning("Reel %s: nota #%s fuera (%s).", tipo, n["id"], error)
            continue
        momento = momento_vigencia(n)
        fecha = momento.astimezone(ZONA_JUJUY).strftime("%d/%m/%Y") if momento else fecha_legible
        pedido.append({"id": n["id"], "titulo": h["titulo"], "oraciones": h["oraciones"],
                       "fuente": (n.get("nombre_fuente") or "").strip() or "Ledesma Participa",
                       "lugar": h["lugar"], "territorio": n.get("territorio") or "local",
                       "categoria": _categoria(n), "urgente": tipo == "urgente",
                       "foto": str(foto) if foto else None, "fecha": fecha})
        candidatas.append(n)
    return pedido, candidatas


def armar(db: Database, tipo: str, noticias: list, salida: Path, fecha_legible: str) -> list:
    """Genera y verifica el Reel con el formato de noticiero aprobado por el propietario
    el 30/12/2026 (locución argentina, cortina institucional, subtítulos sincronizados,
    fotos y videos reales con permiso; gráficos cuando no hay material). Reemplaza al
    generador anterior sin audio. Devuelve las noticias incluidas (las que no pasan el
    control quedan fuera)."""
    from . import reels_formato

    pedido, candidatas = _pedido(db, tipo, noticias, fecha_legible)
    if not pedido:
        raise ValueError("Ninguna noticia pasó el control de texto.")
    informe = reels_formato.producir(pedido, tipo, salida, fecha_legible)
    ULTIMO_INFORME.clear()
    ULTIMO_INFORME.update(informe)
    ids = set(informe.get("noticias") or [])
    return [n for n in candidatas if n["id"] in ids] or candidatas


def descripcion(tipo: str, noticias: list, fecha_legible: str, credito: str = "") -> str:
    from .sitio.urls import base_url, url_relativa_noticia

    encabezado = {"urgente": "🔴 URGENTE", "destacada": "📌 Noticia destacada",
                  "resumen": f"📰 El día en Ledesma Participa ({fecha_legible})"}[tipo]
    lineas = [encabezado, ""]
    for n in noticias:
        lineas.append(f"• {datos_historia(n)['titulo']}")
    enlace = base_url() + (url_relativa_noticia(noticias[0]) if len(noticias) == 1 else "")
    pie = ["", f"Más información: {enlace}", "Seguí a Ledesma Participa."]
    if credito:  # licencia CC BY 4.0 de la cortina: el crédito es obligatorio
        pie.append(credito + ".")
    return "\n".join(lineas + pie + ["#LedesmaParticipa #Jujuy"])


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


def candidatas_a_reel(db: Database, ahora: datetime, registro: list, config: dict) -> list:
    """[(tipo, [notas])] que probablemente salgan como Reel hoy: la destacada del mediodía
    (antes de esa franja) y el resumen de las 19:30 tal como se armaría ahora. Solo notas
    locales o importantes que ya pasaron los controles; nada sensible."""
    noticias = publicadas(db, ahora)
    hoy, hora = ahora.strftime("%Y-%m-%d"), ahora.strftime("%H:%M")
    hechos = {r["tipo"] for r in registro if r.get("fecha") == hoy}
    salida = []
    u = config["urgente"]
    if u["habilitado"]:
        # urgentes que esperan una segunda fuente: si se confirman, la voz ya está lista
        en_espera = [n for n in sorted(noticias, key=lambda n: _orden(n, ahora))
                     if not ya_en_reel(n, registro, ahora)
                     and evaluar_urgente(db, n, ahora, config).startswith("revision: policial")][:2]
        salida += [("urgente", [n]) for n in en_espera]
    d, r = config["destacada"], config["resumen"]
    if d["habilitado"] and hora <= d["hasta"] and "destacada" not in hechos:
        n = elegir_destacada(noticias, registro, ahora)
        if n:
            salida.append(("destacada", [n]))
    if r["habilitado"] and hora <= r["hasta"] and "resumen" not in hechos:
        lista = elegir_resumen(noticias, registro, ahora, r["maximo_noticias"])
        if lista:
            salida.append(("resumen", lista))
    return salida


def _frases_fijas(noticias: list) -> list:
    """Frases que lleva cualquier Reel: el cierre y el crédito de cada fuente activa. Con
    ellas listas, un urgente solo genera en el momento su titular y su texto."""
    try:
        g = json.loads((RAIZ / "config" / "reels_noticiero.json").read_text(encoding="utf-8"))["guion"]
    except (OSError, ValueError, KeyError):
        return []
    fuentes = sorted({(n.get("nombre_fuente") or "").strip() or "Ledesma Participa" for n in noticias})
    return [g["cierre"], g["apertura_resumen"]] + [g["credito_fuente"].format(fuente=f) for f in fuentes]


def prelocutar(db: Database, ahora: datetime, registro: list, config: dict, directorio: Path) -> str:
    """En los ratos libres, prepara la voz de los Reels candidatos para que a la hora de
    publicar solo falte armar el video. NEXORA tiene prioridad: corre con nice 19 e
    ionice, de a una frase, con tope de tiempo, y no arranca o se corta si la carga del
    servidor sube. Si una nota se corrige, su texto cambia y la voz se prepara de nuevo."""
    import os

    p = config.get("prelocucion") or {}
    if not p.get("habilitado"):
        return "nada"
    hora = ahora.strftime("%H:%M")
    if not (p.get("desde", "07:00") <= hora <= p.get("hasta", "21:30")):
        return "nada"
    nucleos = os.cpu_count() or 2
    carga = os.getloadavg()[0] if hasattr(os, "getloadavg") else 0.0
    if carga > nucleos * float(p.get("carga_inicio", 0.5)):
        return "nada (carga alta: no se prepara voz)"
    from . import reels_formato

    guiones = []
    fecha_legible = ahora.strftime("%d/%m/%Y")
    fijas = _frases_fijas(publicadas(db, ahora))
    if fijas:
        guiones.append({"tipo": "fijas", "frases": fijas, "historias": []})
    for tipo, notas in candidatas_a_reel(db, ahora, registro, config):
        pedido, _ = _pedido(db, tipo, notas, fecha_legible, con_foto=False)
        if pedido:
            guiones.append({"tipo": tipo, "historias": pedido, "fecha_legible": fecha_legible})
    if not guiones:
        return "nada"
    informe = reels_formato.prelocutar(guiones, int(p.get("limite_s", 300)),
                                       float(p.get("carga_fin", 0.5)) * nucleos + reels_formato._entorno()["hilos"])
    estado = {"cuando": ahora.isoformat(), "guiones": [(g["tipo"], [h["id"] for h in g["historias"]]) for g in guiones],
              **{k: informe.get(k) for k in ("pendientes", "generadas", "faltan", "motivo", "segundos", "aprobado")}}
    try:
        (Path(directorio) / "prelocucion.json").write_text(json.dumps(estado, ensure_ascii=False, indent=1),
                                                          encoding="utf-8")
    except OSError:
        pass
    if informe.get("generadas"):
        logger.info("Voz preparada: %s frases (faltan %s, %s).", informe.get("generadas"), informe.get("faltan"),
                    informe.get("motivo"))
    return f"nada (voz preparada: {informe.get('generadas', 0)} frases, faltan {informe.get('faltan', '?')})"


def ciclo(db: Database, cliente=None, ahora: Optional[datetime] = None, config: Optional[dict] = None,
          directorio: Optional[Path] = None) -> str:
    config = config or cargar_config()
    if not config.get("habilitado"):
        return "deshabilitado"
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
    # Solo el formato aprobado el 30/12/2026 (con locución y cortina) puede publicar:
    # sin el entorno de voz no se produce nada (el generador anterior sin audio ya no existe).
    from . import reels_formato

    if not reels_formato.disponible():
        logger.error("Reels frenados: falta el entorno de voz del formato aprobado.")
        return "sin_entorno_voz"

    hoy = ahora.strftime("%Y-%m-%d")
    for item in registro:  # terminar o confirmar lo de hoy antes de producir otro
        if item["fecha"] == hoy and pendiente(item) and Path(item["ruta_mp4"]).exists():
            publicar(item, cliente, registro, ruta_registro)

    plan = planificar(db, ahora, registro, config, directorio)
    _guardar(ruta_registro, registro)
    if plan is None:
        return prelocutar(db, ahora, registro, config, directorio)
    tipo, noticias = plan
    salida = directorio / f"reel_{tipo}_{hoy}_{noticias[0]['id']}.mp4"
    fecha_legible = ahora.strftime("%d/%m/%Y")
    base = {"fecha": hoy, "tipo": tipo, "creado": ahora.isoformat()}
    try:
        incluidas = armar(db, tipo, noticias, salida, fecha_legible)
        texto = descripcion(tipo, incluidas, fecha_legible, ULTIMO_INFORME.get("tratamiento", {}).get("credito_musica") or "")
    except Exception as error:
        registro.append({**base, "estado": "descartado", "noticia_ids": [n["id"] for n in noticias],
                         "titulos": [], "motivo": str(error)[:200]})
        _guardar(ruta_registro, registro)
        logger.error("Reel %s BLOQUEADO por control de calidad: %s", tipo, str(error)[:200])
        return "bloqueado"
    item = {**base, "noticia_ids": [n["id"] for n in incluidas], "titulos": [_titulo(n) for n in incluidas],
            "ruta_mp4": str(salida), "texto": texto,
            "formato": {"duracion_s": (ULTIMO_INFORME.get("archivo") or {}).get("duracion_s"),
                        "voz": (ULTIMO_INFORME.get("locucion") or {}).get("voz"),
                        "musica": (ULTIMO_INFORME.get("tratamiento") or {}).get("pista"),
                        "tomas_reales": sum(len(v) for v in (ULTIMO_INFORME.get("tomas_reales") or {}).values()),
                        "subtitulos": ULTIMO_INFORME.get("subtitulos")},
            "facebook": {"estado": "pendiente"}, "instagram": {"estado": "pendiente"}}
    registro.append(item)
    _guardar(ruta_registro, registro)
    for viejo in sorted(directorio.glob("reel_*.mp4"), key=lambda p: p.stat().st_mtime, reverse=True)[20:]:
        viejo.unlink(missing_ok=True)
    publicar(item, cliente, registro, ruta_registro)
    return f"{tipo}: facebook={item['facebook']['estado']} instagram={item['instagram']['estado']}"
