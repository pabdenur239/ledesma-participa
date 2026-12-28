"""Series editoriales adicionales (ampliación 27/10/2026), en franjas fijas
propias que NO alteran HORARIOS_DEFAULT ni el resto de la agenda:

- Historia humana/inspiradora, una por día (13:30): se elige entre noticias
  REALES ya recolectadas y aptas (mismos filtros que la cascada: riesgo
  editorial, duplicados, vigencia, calidad, scoring) cuyo texto muestre una
  historia de superación, solidaridad, rescate, prevención o bullying. Si no
  hay ninguna con puntaje suficiente, la franja queda vacía (no hay relleno).
  Se agrega una pregunta editorial de la config al final del texto preparado.
- Argentinos que dejaron huella, cada `cada_dias` días (17:30): solo figuras
  con frase `verificada` y `fuente_url` real en `config/series_editoriales.json`.
  Sin retrato con licencia verificada, la imagen es la placa de la marca.

Ambas siguen el mismo patrón que `institucional.py` (franja reservada,
idempotente, una por día)."""
import hashlib
import json
import re
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

from .db import Database
from .dedupe import normalizar_url
from .eventos import ventana_desde
from .meta.imagen import generar_placa
from .models import Estado, Noticia, OrigenIngreso, RevisionEstado
from .motor_editorial import (
    EntradaAgenda,
    REVISIONES_PROTEGIDAS,
    ZONA_JUJUY,
    _apta_para_circuito_automatico,
    _es_franja_pasada,
    _fecha_limite_antiguedad,
)
from .scoring_editorial import evaluar_noticia

CONFIG_PATH_DEFAULT = Path(__file__).resolve().parent.parent / "config" / "series_editoriales.json"
NOMBRE_FUENTE = "Ledesma Participa"
MARCA_PREGUNTA = "\n\n💬 "
# Hechos de accidente, delito o muerte nunca son "historia inspiradora", aunque
# mencionen un rescate o a alguien que sobrevivió.
EXCLUIR_HISTORIA = (
    "accidente", "choque", "choc", "cayó", "cayo", "volcó", "volco", "incendio", "murió", "murio", "falleci",
    "herido", "heridos", "detenid", "robo", "homicid", "asesin", "balear", "baleado", "policía", "policia",
    "denuncia", "imputad", "sin vida", "muert",
)
PROHIBIDO_SIEMPRE = ("se quitó la vida", "se quito la vida", "ahorc", "método", "metodo", "se arrojó", "se arrojo")


def _cargar_config(path: Optional[Path] = None) -> dict:
    with open(path or CONFIG_PATH_DEFAULT, encoding="utf-8") as f:
        return json.load(f)


def _plano(texto: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", (texto or "").lower()) if unicodedata.category(c) != "Mn")


def _pregunta_para(texto: str, cfg: dict) -> str:
    plano = _plano(texto)
    preguntas = cfg["preguntas"]
    for clave, pregunta in preguntas.items():
        if clave != "default" and clave in plano:
            return pregunta
    return preguntas["default"]


def _es_historia(noticia: dict, cfg: dict) -> bool:
    bruto = (
        f"{noticia.get('titulo_preparado') or noticia.get('titulo_original') or ''} "
        f"{noticia.get('texto_preparado') or noticia.get('texto_original') or ''}"
    ).lower()
    if any(p in bruto for p in PROHIBIDO_SIEMPRE):
        return False
    plano = _plano(bruto)
    if any(_plano(p) in plano for p in EXCLUIR_HISTORIA):
        return False
    if "suicid" in plano and not re.search(r"prevenci|ayuda|linea 135|acompan", plano):
        return False
    return any(p in bruto or _plano(p) in plano for p in cfg["palabras"])


def _entrada_previa(db, fecha, hora, ahora) -> Optional[EntradaAgenda]:
    """None si hay que (re)evaluar la franja; si no, la entrada tal como está."""
    existente = db.obtener_agenda_item(fecha, hora)
    if existente is None:
        return None
    noticia = db.obtener(existente["noticia_id"]) if existente.get("noticia_id") else None
    protegido = noticia is not None and (
        noticia["revision_estado"] in REVISIONES_PROTEGIDAS or noticia["estado"] == Estado.PUBLICADA.value
    )
    if protegido or _es_franja_pasada(fecha, hora, ahora):
        estado = "existente" if noticia is not None else "sin_candidato"
        return EntradaAgenda(fecha, hora, "normal", existente.get("territorio"), existente.get("noticia_id"), estado)
    return None


def _reservar(db, fecha, hora, territorio, noticia_id) -> EntradaAgenda:
    existente = db.obtener_agenda_item(fecha, hora)
    if existente is not None and existente.get("noticia_id") == noticia_id:
        return EntradaAgenda(fecha, hora, "normal", territorio, noticia_id, "existente")
    db.guardar_agenda_item(
        fecha, hora, "normal", territorio, noticia_id, datetime.now(timezone.utc).isoformat(),
        id_existente=existente["id"] if existente else None,
    )
    return EntradaAgenda(fecha, hora, "normal", territorio, noticia_id, "actualizado" if existente else "creado")


# --------------------------------------------------------- Historia humana

def reservar_franja_historia_humana(
    db: Database, fecha: Optional[str] = None, ahora: Optional[datetime] = None, config: Optional[dict] = None
) -> EntradaAgenda:
    cfg = (config or _cargar_config())["historia_humana"]
    ahora = (ahora or datetime.now(ZONA_JUJUY)).astimezone(ZONA_JUJUY)
    fecha = fecha or ahora.strftime("%Y-%m-%d")
    hora = cfg["hora"]
    if not cfg.get("habilitada"):
        return EntradaAgenda(fecha, hora, "normal", None, None, "deshabilitado")
    previa = _entrada_previa(db, fecha, hora, ahora)
    if previa is not None:
        return previa

    ahora_utc = ahora.astimezone(timezone.utc)
    usados = db.noticias_ids_usadas_en_agenda() | db.ids_fuente_reelaborados()
    fecha_limite = max(
        (ahora_utc - timedelta(hours=cfg["ventana_horas"])).isoformat(), _fecha_limite_antiguedad(ahora_utc)
    )
    comprometidas = db.noticias_comprometidas_desde(ventana_desde(ahora_utc))
    mejor, mejor_total = None, None
    for noticia in db.candidatos_editoriales(usados, fecha_limite):
        if not _es_historia(noticia, cfg):
            continue
        ev = evaluar_noticia(noticia, ahora_utc)
        if ev["base"] < cfg["puntaje_minimo"] or ev.get("clima_rutinario"):
            continue
        if mejor_total is not None and ev["total"] <= mejor_total:
            continue
        if not _apta_para_circuito_automatico(db, noticia, comprometidas, {}, ahora_utc):
            continue
        mejor, mejor_total = noticia, ev["total"]
    if mejor is None:
        return EntradaAgenda(fecha, hora, "normal", None, None, "sin_candidato")

    texto = mejor.get("texto_preparado") or ""
    if MARCA_PREGUNTA not in texto:
        pregunta = _pregunta_para(f"{mejor.get('titulo_original', '')} {texto}", cfg)
        db.conn.execute(
            "UPDATE noticias SET texto_preparado = ? WHERE id = ?", (texto + MARCA_PREGUNTA + pregunta, mejor["id"])
        )
        db.conn.commit()
    return _reservar(db, fecha, hora, mejor.get("territorio"), mejor["id"])


# ------------------------------------------------ Argentinos que dejaron huella

def figura_del_dia(fecha_iso: str, cfg: dict) -> Optional[dict]:
    """La figura que corresponde a `fecha_iso`, o None si no es día de serie.
    Solo rotan figuras verificadas; la rotación recorre todas antes de repetir."""
    inicio = datetime.strptime(cfg["fecha_inicio"], "%Y-%m-%d").date()
    dias = (datetime.strptime(fecha_iso, "%Y-%m-%d").date() - inicio).days
    if dias < 0 or dias % cfg["cada_dias"] != 0:
        return None
    validas = [
        f for f in cfg["figuras"]
        if f.get("verificada") and f.get("frase") and (f.get("fuente_url") or "").startswith("https://")
    ]
    if not validas:
        return None
    return validas[(dias // cfg["cada_dias"]) % len(validas)]


DIAS_SIN_REPETIR_FRASE = 120


def _frase_usada_hace_poco(db, figura: dict, fecha: str, dias: int) -> bool:
    desde = (datetime.strptime(fecha, "%Y-%m-%d") - timedelta(days=dias)).strftime("%Y-%m-%d")
    fila = db.conn.execute(
        "SELECT 1 FROM noticias WHERE url_normalizada LIKE ? AND url_normalizada != ? "
        "AND texto_original LIKE ? AND fecha_recoleccion >= ? LIMIT 1",
        ("%ledesma-participa.local/huella/%", _url_huella(fecha), f"%{figura['frase']}%", desde),
    ).fetchone()
    return fila is not None


def _url_huella(fecha: str) -> str:
    return normalizar_url(f"https://ledesma-participa.local/huella/{fecha}")


def _crear_noticia_huella(db, fecha, ahora_local, f) -> int:
    texto = (
        f"“{f['frase']}”\n\n{f['contexto']}\n\nFrase: {f['frase_fuente']}."
        f"{MARCA_PREGUNTA}{f['pregunta']}"
    )
    titulo = f"Argentinos que dejaron huella: {f['nombre']}"
    if f.get("imagen_licencia") and f.get("imagen_ruta"):
        imagen = f["imagen_ruta"]
    else:
        imagen = str(generar_placa(f["nombre"], f"“{f['frase']}”", fuente="Argentinos que dejaron huella", localidad=""))
    noticia = Noticia(
        id=None,
        titulo_original=titulo,
        texto_original=texto,
        url_fuente=f["fuente_url"],
        url_normalizada=_url_huella(fecha),
        nombre_fuente=NOMBRE_FUENTE,
        fecha_fuente=ahora_local.isoformat(),
        fecha_recoleccion=ahora_local.astimezone(timezone.utc).isoformat(),
        estado=Estado.PREPARADA.value,
        hash_contenido=hashlib.sha256(f"huella|{fecha}|{f['id']}".encode("utf-8")).hexdigest(),
        titulo_preparado=titulo,
        texto_preparado=texto,
        revision_estado=RevisionEstado.APROBADA.value,
        revision_automatica=True,
        requiere_revision_especial=False,
        territorio="institucional",
        motivo_territorio="Serie editorial fija con frase verificada: no se clasifica territorialmente.",
        tiene_imagen_original=True,
        imagen_publicacion_ruta=imagen,
        imagen_generada_automaticamente=False,
        origen_ingreso=OrigenIngreso.INSTITUCIONAL.value,
    )
    db.guardar(noticia)
    return noticia.id


def reservar_franja_huella(
    db: Database, fecha: Optional[str] = None, ahora: Optional[datetime] = None, config: Optional[dict] = None
) -> EntradaAgenda:
    cfg = (config or _cargar_config())["argentinos_huella"]
    ahora_local = (ahora or datetime.now(ZONA_JUJUY)).astimezone(ZONA_JUJUY)
    fecha = fecha or ahora_local.strftime("%Y-%m-%d")
    hora = cfg["hora"]
    figura = figura_del_dia(fecha, cfg) if cfg.get("habilitada") else None
    if figura is None:
        return EntradaAgenda(fecha, hora, "normal", None, None, "sin_candidato")
    existente = db.obtener_por_url(_url_huella(fecha))
    if existente is None and _frase_usada_hace_poco(db, figura, fecha, int(cfg.get("dias_sin_repetir", DIAS_SIN_REPETIR_FRASE))):
        # Plan editorial 28/12/2026: la misma frase no vuelve a salir (caso
        # real: la de Borges repetida, con alcance de 12 y 31 personas).
        return EntradaAgenda(fecha, hora, "normal", None, None, "sin_candidato")
    noticia_id = existente["id"] if existente else _crear_noticia_huella(db, fecha, ahora_local, figura)
    return _reservar(db, fecha, hora, "institucional", noticia_id)
