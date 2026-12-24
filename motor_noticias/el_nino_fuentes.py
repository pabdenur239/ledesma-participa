"""Actualización automática de la sección EL NIÑO (24/12/2026).

Antes la sección /el-nino/ dependía solo de `config/el_nino.json`, editado
a mano: quedó congelada en el boletín de NOAA del 8/10/2026. Este módulo
consulta periódicamente las fuentes oficiales y guarda lo que encuentra en
`data/el_nino_estado.json` (no versionado):

- NOAA – Centro de Predicción del Clima (CPC): discusión diagnóstica ENSO
  mensual (estado del Sistema de Alerta ENSO, sinopsis, fecha del boletín y
  fecha de la próxima discusión). Página en inglés (la oficial) y su
  traducción oficial al español, que se usa solo si es del mismo boletín.
- SMN: alertas vigentes del feed CAP oficial registrado ante la OMM
  (https://ssl.smn.gob.ar/CAP/AR.php), filtradas a la provincia de Jujuy.

Reglas: nunca se inventa ni se completa un dato. Si una consulta falla o la
página cambió de formato, se conserva el último boletín confirmado y se
registra el error con la hora de la consulta (la página lo muestra). La
fecha del boletín es la del organismo, no la de la consulta: si NOAA no
publicó nada nuevo, la sección sigue mostrando la fecha real del último.

Se llama desde la generación del sitio (cada 15 min), con intervalos
mínimos entre consultas y tiempos de espera cortos: un fallo de red nunca
frena el sitio."""
import html
import json
import logging
import os
import re
import urllib.request
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, List, Optional

logger = logging.getLogger(__name__)

RAIZ = Path(__file__).resolve().parent.parent
ESTADO_PATH_DEFAULT = RAIZ / "data" / "el_nino_estado.json"

URL_NOAA = "https://www.cpc.ncep.noaa.gov/products/analysis_monitoring/enso_advisory/ensodisc.shtml"
URL_NOAA_ES = "https://www.cpc.ncep.noaa.gov/products/analysis_monitoring/enso_advisory/ensodisc_Sp.shtml"
URL_SMN_CAP = "https://ssl.smn.gob.ar/CAP/AR.php"
URL_SMN_ALERTAS = "https://www.smn.gob.ar/alertas"

HORAS_ENTRE_CONSULTAS_NOAA = 6
MINUTOS_ENTRE_CONSULTAS_SMN = 30
TIMEOUT_SEGUNDOS = 12
MAX_CAP_DETALLE = 6
HORAS_MAXIMAS_ALERTA_SIN_VENCIMIENTO = 36
# NOAA publica la discusión una vez por mes (segundo jueves). Si el último
# boletín confirmado tiene más de esto, la sección avisa que está vieja.
DIAS_BOLETIN_VIEJO = 40

HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; LedesmaParticipa/1.0; +https://ledesmaparticipa.com.ar)",
    "Accept": "text/html, application/xml, text/xml;q=0.9, */*;q=0.8",
}

MESES_EN = {m: i for i, m in enumerate(
    ("january", "february", "march", "april", "may", "june", "july", "august",
     "september", "october", "november", "december"), start=1)}
MESES_ES = {m: i for i, m in enumerate(
    ("enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto",
     "septiembre", "octubre", "noviembre", "diciembre"), start=1)}

# Estados del Sistema de Alerta ENSO de NOAA y su lectura en castellano.
# (clave en minúsculas → (rótulo oficial en español, fase para el público))
ESTADOS_ENSO = {
    "el nino advisory": ("Advertencia de El Niño", "El Niño en curso"),
    "la nina advisory": ("Advertencia de La Niña", "La Niña en curso"),
    "final el nino advisory": ("Advertencia final de El Niño", "El Niño terminó: condiciones neutrales"),
    "final la nina advisory": ("Advertencia final de La Niña", "La Niña terminó: condiciones neutrales"),
    "el nino watch": ("Vigilancia de El Niño", "Neutral, con vigilancia de El Niño"),
    "la nina watch": ("Vigilancia de La Niña", "Neutral, con vigilancia de La Niña"),
    "not active": ("No activo", "Neutral"),
}


def _sin_acentos(texto: str) -> str:
    import unicodedata

    normalizado = unicodedata.normalize("NFKD", texto or "")
    return "".join(c for c in normalizado if not unicodedata.combining(c))


def _texto_plano(contenido: str) -> str:
    sin_scripts = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", contenido or "")
    sin_tags = re.sub(r"(?s)<[^>]+>", " ", sin_scripts)
    return re.sub(r"\s+", " ", html.unescape(sin_tags)).strip()


def _descargar(url: str, abrir: Optional[Callable] = None) -> str:
    abrir = abrir or urllib.request.urlopen
    pedido = urllib.request.Request(url, headers=HEADERS)
    with abrir(pedido, timeout=TIMEOUT_SEGUNDOS) as respuesta:
        crudo = respuesta.read(2_000_000)
        charset = respuesta.headers.get_content_charset() if hasattr(respuesta, "headers") else None
    for codificacion in (charset, "utf-8", "latin-1"):
        if not codificacion:
            continue
        try:
            return crudo.decode(codificacion)
        except (LookupError, UnicodeDecodeError):
            continue
    return crudo.decode("utf-8", errors="replace")


def _fecha_en(texto: str) -> Optional[str]:
    m = re.search(r"\b(\d{1,2})\s+(" + "|".join(MESES_EN) + r")\s+(\d{4})\b", texto, re.IGNORECASE)
    if not m:
        return None
    try:
        return date(int(m.group(3)), MESES_EN[m.group(2).lower()], int(m.group(1))).isoformat()
    except ValueError:
        return None


def _fecha_es(texto: str) -> Optional[str]:
    m = re.search(r"\b(\d{1,2})\s+de\s+(" + "|".join(MESES_ES) + r")\s+(?:de|del)\s+(\d{4})\b",
                  _sin_acentos(texto), re.IGNORECASE)
    if not m:
        return None
    try:
        return date(int(m.group(3)), MESES_ES[m.group(2).lower()], int(m.group(1))).isoformat()
    except ValueError:
        return None


def _primeras_oraciones(texto: str, maximo: int = 2, largo_maximo: int = 600) -> str:
    oraciones = re.split(r"(?<=[.])\s+(?=[A-ZÁÉÍÓÚÑ¿¡])", texto.strip())
    salida = []
    for o in oraciones[:maximo]:
        if len(" ".join(salida + [o])) > largo_maximo and salida:
            break
        salida.append(o)
    return " ".join(salida).strip()


def parsear_noaa(contenido: str) -> Optional[dict]:
    """Discusión diagnóstica ENSO (página en inglés). Devuelve None si no
    encuentra lo mínimo (fecha del boletín y estado de alerta)."""
    texto = _texto_plano(contenido)
    emitido = re.search(r"issued by\s+CLIMATE PREDICTION CENTER.{0,250}", texto, re.IGNORECASE)
    fecha = _fecha_en(emitido.group(0)) if emitido else None
    estado = re.search(r"ENSO Alert System Status:\s*(.+?)\s*(?:Synopsis:|$)", texto, re.IGNORECASE)
    if not fecha or not estado:
        return None
    estado_txt = estado.group(1).strip(" .")[:80]
    clave = _sin_acentos(estado_txt).lower().strip()
    rotulo_es, fase = ESTADOS_ENSO.get(clave, (None, None))
    sinopsis = re.search(r"Synopsis:\s*(.{10,800})", texto)
    proxima = re.search(r"next ENSO Diagnostics? Discussion is scheduled for\s+(.{0,40})", texto, re.IGNORECASE)
    return {
        "fecha": fecha,
        "estado_oficial": estado_txt,
        "estado_es": rotulo_es,
        "fase": fase,
        "sinopsis_en": _primeras_oraciones(sinopsis.group(1), 1) if sinopsis else None,
        "proxima": _fecha_en(proxima.group(1)) if proxima else None,
        "fuente": "NOAA – Centro de Predicción del Clima (CPC), Discusión diagnóstica ENSO",
        "url": URL_NOAA,
    }


def parsear_noaa_es(contenido: str) -> Optional[dict]:
    """Traducción oficial al español de la misma discusión (la publica el
    CPC, a veces con unos días de demora)."""
    texto = _texto_plano(contenido)
    fecha = _fecha_es(texto)
    sinopsis = re.search(r"Sin[oó]psis:\s*(.{10,800})", texto)
    if not fecha or not sinopsis:
        return None
    return {"fecha": fecha, "sinopsis_es": _primeras_oraciones(sinopsis.group(1), 1), "url": URL_NOAA_ES}


_RE_PROVINCIA = re.compile(r"([A-ZÁÉÍÓÚÑ][A-ZÁÉÍÓÚÑ .]{2,40}):")


def zonas_de_provincia(descripcion: str, provincia: str = "JUJUY") -> List[str]:
    """Departamentos de una provincia en la descripción de una alerta del
    SMN ("…Departamentos: SALTA: Orán - San Martín JUJUY: Ledesma - …")."""
    texto = _texto_plano(descripcion)
    marcas = [(m.start(), m.end(), _sin_acentos(m.group(1)).strip().upper()) for m in _RE_PROVINCIA.finditer(texto)]
    for i, (_inicio, fin, nombre) in enumerate(marcas):
        if nombre.endswith(provincia):
            hasta = marcas[i + 1][0] if i + 1 < len(marcas) else len(texto)
            bloque = texto[fin:hasta]
            return [z.strip(" .;,") for z in bloque.split(" - ") if z.strip(" .;,")]
    return []


def _emision_desde_url(url: str) -> Optional[str]:
    m = re.search(r"(\d{4})_(\d{2})_(\d{2})_(\d{2})(\d{2})", url or "")
    if not m:
        return None
    try:
        # Hora oficial argentina en el nombre del archivo del SMN.
        momento = datetime(*map(int, m.groups()), tzinfo=timezone(timedelta(hours=-3)))
    except ValueError:
        return None
    return momento.isoformat()


def _local(etiqueta: str) -> str:
    return etiqueta.rsplit("}", 1)[-1]


def detalle_cap(contenido: str) -> dict:
    """Campos estándar CAP 1.2 (sin depender del espacio de nombres)."""
    try:
        raiz = ET.fromstring(contenido)
    except ET.ParseError:
        return {}
    datos = {}
    for elem in raiz.iter():
        nombre = _local(elem.tag)
        if nombre in ("event", "severity", "urgency", "onset", "expires", "effective", "headline", "sent") and nombre not in datos:
            if (elem.text or "").strip():
                datos[nombre] = elem.text.strip()
    return datos


def parsear_alertas_smn(contenido: str, ahora: datetime, leer_cap: Optional[Callable] = None) -> List[dict]:
    """Alertas del feed CAP del SMN que nombran a Jujuy. Una alerta ya
    vencida (CAP `expires`) o sin vencimiento y con más de 36 h no se
    muestra."""
    try:
        raiz = ET.fromstring(contenido)
    except ET.ParseError as exc:
        raise ValueError(f"feed del SMN ilegible: {exc}") from exc
    alertas = []
    for item in raiz.iter("item"):
        descripcion = item.findtext("description") or ""
        if "JUJUY" not in _sin_acentos(_texto_plano(descripcion)).upper():
            continue
        zonas = zonas_de_provincia(descripcion)
        if not zonas:
            continue
        enlace = (item.findtext("link") or "").strip()
        alerta = {
            "titulo": re.sub(r"\s+", " ", (item.findtext("title") or "").strip()).capitalize(),
            "zonas_jujuy": zonas,
            "afecta_ledesma": any(_sin_acentos(z).lower().startswith("ledesma") for z in zonas),
            "emitida": _emision_desde_url(enlace),
            "url": enlace if enlace.startswith("https://ssl.smn.gob.ar/") else None,
        }
        alertas.append(alerta)

    for alerta in alertas[:MAX_CAP_DETALLE]:
        if not leer_cap or not alerta["url"]:
            continue
        try:
            cap = detalle_cap(leer_cap(alerta["url"]))
        except Exception as exc:  # noqa: BLE001 - un CAP ilegible no frena el resto
            logger.info("CAP del SMN no disponible (%s): %s", alerta["url"], exc)
            continue
        alerta["vence"] = cap.get("expires")
        alerta["desde"] = cap.get("onset") or cap.get("effective")
        alerta["severidad"] = cap.get("severity")

    vigentes = []
    for alerta in alertas:
        vence = _parsear_iso(alerta.get("vence"))
        emitida = _parsear_iso(alerta.get("emitida"))
        if vence is not None and vence < ahora:
            continue
        if vence is None and emitida is not None and ahora - emitida > timedelta(hours=HORAS_MAXIMAS_ALERTA_SIN_VENCIMIENTO):
            continue
        vigentes.append(alerta)
    # Primero las que alcanzan a Ledesma.
    vigentes.sort(key=lambda a: (not a["afecta_ledesma"], a.get("emitida") or ""), reverse=False)
    return vigentes


def _parsear_iso(valor: Optional[str]) -> Optional[datetime]:
    if not valor:
        return None
    try:
        momento = datetime.fromisoformat(valor.replace("Z", "+00:00"))
    except ValueError:
        return None
    return momento if momento.tzinfo else momento.replace(tzinfo=timezone.utc)


def leer_estado(path: Optional[Path] = None) -> dict:
    try:
        with open(path or ESTADO_PATH_DEFAULT, encoding="utf-8") as f:
            datos = json.load(f)
        return datos if isinstance(datos, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _guardar(estado: dict, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporal = path.with_suffix(".tmp")
    with open(temporal, "w", encoding="utf-8") as f:
        json.dump(estado, f, ensure_ascii=False, indent=2)
    os.replace(temporal, path)


def _toca(bloque: Optional[dict], ahora: datetime, intervalo: timedelta) -> bool:
    ultima = _parsear_iso((bloque or {}).get("consultado_en"))
    return ultima is None or ahora - ultima >= intervalo


def actualizar_si_corresponde(
    ahora: Optional[datetime] = None,
    path: Optional[Path] = None,
    descargar: Optional[Callable[[str], str]] = None,
    forzar: bool = False,
) -> dict:
    """Consulta NOAA (cada 6 h) y el SMN (cada 30 min) si corresponde y
    devuelve el estado guardado. Nunca lanza excepciones."""
    if os.environ.get("LEDESMA_EL_NINO_SIN_RED") == "1" and descargar is None:
        return leer_estado(path)
    ahora = (ahora or datetime.now(timezone.utc)).astimezone(timezone.utc)
    path = Path(path or ESTADO_PATH_DEFAULT)
    descargar = descargar or _descargar
    estado = leer_estado(path)
    cambio = False

    noaa = dict(estado.get("noaa") or {})
    if forzar or _toca(noaa, ahora, timedelta(hours=HORAS_ENTRE_CONSULTAS_NOAA)):
        noaa["consultado_en"] = ahora.isoformat()
        try:
            boletin = parsear_noaa(descargar(URL_NOAA))
            if boletin is None:
                raise ValueError("la página de NOAA no trae fecha y estado de alerta reconocibles")
            try:
                es = parsear_noaa_es(descargar(URL_NOAA_ES))
            except Exception as exc:  # noqa: BLE001
                logger.info("Traducción de NOAA no disponible: %s", exc)
                es = None
            if es and es["fecha"] == boletin["fecha"]:
                boletin["sinopsis_es"] = es["sinopsis_es"]
                boletin["url_es"] = es["url"]
            anterior = noaa.get("boletin") or {}
            if anterior.get("fecha") != boletin["fecha"]:
                noaa["boletin_nuevo_detectado_en"] = ahora.isoformat()
            noaa["boletin"] = boletin
            noaa["ok"] = True
            noaa["error"] = None
        except Exception as exc:  # noqa: BLE001 - se conserva el último boletín
            logger.warning("El Niño: no se pudo actualizar NOAA: %s", exc)
            noaa["ok"] = False
            noaa["error"] = str(exc)[:200]
        estado["noaa"] = noaa
        cambio = True

    smn = dict(estado.get("smn") or {})
    if forzar or _toca(smn, ahora, timedelta(minutes=MINUTOS_ENTRE_CONSULTAS_SMN)):
        smn["consultado_en"] = ahora.isoformat()
        try:
            smn["alertas"] = parsear_alertas_smn(descargar(URL_SMN_CAP), ahora, leer_cap=descargar)
            smn["ok"] = True
            smn["error"] = None
        except Exception as exc:  # noqa: BLE001 - sin dato nuevo no se muestran alertas viejas
            logger.warning("El Niño: no se pudieron leer las alertas del SMN: %s", exc)
            smn["ok"] = False
            smn["error"] = str(exc)[:200]
            smn["alertas"] = []
        estado["smn"] = smn
        cambio = True

    if cambio:
        try:
            _guardar(estado, path)
        except OSError as exc:
            logger.warning("El Niño: no se pudo guardar el estado: %s", exc)
    return estado


def resumen_estado(estado: dict, hoy: date) -> dict:
    """Lo que necesitan la página, la API y los informes internos: estado
    del ENSO confirmado, fechas reales y si la sección quedó vieja."""
    noaa = estado.get("noaa") or {}
    boletin = noaa.get("boletin") or None
    dias = None
    if boletin and boletin.get("fecha"):
        try:
            dias = (hoy - date.fromisoformat(boletin["fecha"])).days
        except ValueError:
            dias = None
    proxima = boletin.get("proxima") if boletin else None
    atrasado = bool(proxima and hoy.isoformat() > proxima)
    return {
        "boletin": boletin,
        "verificado_en": noaa.get("consultado_en"),
        "ultima_consulta_ok": noaa.get("ok"),
        "error": noaa.get("error"),
        "dias_desde_boletin": dias,
        "desactualizado": boletin is None or (dias is not None and dias > DIAS_BOLETIN_VIEJO) or noaa.get("ok") is False,
        "proxima_vencida": atrasado,
        "alertas": (estado.get("smn") or {}).get("alertas") or [],
        "alertas_verificadas_en": (estado.get("smn") or {}).get("consultado_en"),
        "alertas_ok": (estado.get("smn") or {}).get("ok"),
    }
