import json
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional

from ..atribucion import atribucion, titulo_publico
from ..relevancia import cargar_config as cargar_config_localidades

CONFIG_PATH_DEFAULT = Path(__file__).resolve().parent.parent.parent / "config" / "meta.json"


def _cargar_config(path: Optional[Path] = None) -> dict:
    with open(path or CONFIG_PATH_DEFAULT, encoding="utf-8") as f:
        return json.load(f)


def _sin_acentos(texto: str) -> str:
    normalizado = unicodedata.normalize("NFKD", texto.lower())
    return "".join(c for c in normalizado if not unicodedata.combining(c))


def _contiene_alguna(texto_norm: str, terminos: list) -> bool:
    return any(_sin_acentos(termino) in texto_norm for termino in terminos)


@dataclass
class ContenidoFacebook:
    post_principal: str
    primer_comentario: str
    hashtags: List[str]
    imagen_url: Optional[str] = None
    imagen_generada_automaticamente: bool = False
    menciones: List[str] = field(default_factory=list)


def generar_hashtags(localidad: Optional[str], config: Optional[dict] = None) -> List[str]:
    """Genera hashtags de forma simple y determinística (sin IA): la base
    fija más, a lo sumo, un hashtag según la categoría geográfica de la
    localidad, para no producir listas excesivas."""
    config = config or _cargar_config()
    hashtags = [config["hashtag_base"]]
    if not localidad:
        return hashtags

    localidad_norm = _sin_acentos(localidad)
    config_localidades = cargar_config_localidades()
    hashtags_por_categoria = config["hashtags_por_categoria_localidad"]

    for categoria in ("maxima_prioridad", "prioridad_alta", "jujuy"):
        if _contiene_alguna(localidad_norm, config_localidades[categoria]):
            hashtags.append(hashtags_por_categoria[categoria])
            break

    return hashtags




# CTA breve y variable (Etapa 1): nunca siempre el mismo. Se elige de forma
# determinística por id de noticia para que un reintento produzca
# exactamente el mismo texto.
CTAS = (
    "Más información en Ledesma Participa.",
    "Seguimos actualizando esta noticia.",
    "Seguí Ledesma Participa para enterarte de lo que pasa en tu ciudad.",
    "Leé la nota completa en ledesmaparticipa.com.ar.",
)
MAXIMO_PARRAFOS = 4
MAXIMO_CARACTERES_CUERPO = 1100

ETIQUETAS_TERRITORIO_COPY = {
    "libertador": "LIBERTADOR",
    "ledesma": "DEPARTAMENTO LEDESMA",
    "jujuy": "JUJUY",
    "nacional": "NACIONAL",
    "internacional": "INTERNACIONAL",
}

_RE_URL = re.compile(r"https?://\S+")
_RE_LINEA_FUENTE = re.compile(r"(?im)^\s*fuente(?:\s+y\s+nota\s+completa)?\s*:.*$")
_RE_ORACION = re.compile(r"(?<=[.!?])\s+(?=[A-ZÁÉÍÓÚÑ¿¡\"“0-9])")


def _resena_breve(texto: str, longitud_maxima: int) -> str:
    texto = texto.strip()
    if len(texto) <= longitud_maxima:
        return texto
    recorte = texto[:longitud_maxima]
    ultimo_espacio = recorte.rfind(" ")
    if ultimo_espacio > 0:
        recorte = recorte[:ultimo_espacio]
    return recorte.rstrip(",.;: ") + "…"


def control_editorial_de(noticia: dict):
    """Control editorial obligatorio (27/12/2026) sobre el título y el texto
    finales: corrige y revalida antes de armar copy, placa o Story."""
    from ..control_editorial import ResultadoControl, controlar_noticia
    from ..redaccion.repeticiones import quitar_oraciones_repetidas

    titulo = noticia.get("titulo_revisado") or noticia.get("titulo_preparado") or ""
    texto = noticia.get("texto_revisado") or noticia.get("texto_preparado") or ""
    control = controlar_noticia(noticia, titulo, quitar_oraciones_repetidas(texto))
    return ResultadoControl(
        titulo_publico(noticia, control.titulo), control.texto, control.correcciones,
        control.problemas, control.advertencias,
    )


def _titulo_y_texto_finales(noticia: dict):
    control = control_editorial_de(noticia)
    return control.titulo, control.texto


def _revalidar_copy(copy: str) -> str:
    """Segunda validación sobre la pieza ya armada (encabezado, párrafos,
    fuente, CTA): lo que todavía aparezca se corrige antes de publicar."""
    from ..control_editorial import registrar, revisar_texto

    revision = revisar_texto(copy)
    if revision.correcciones:
        registrar("copy armado", revision)
    return revision.texto


def parrafos_copy(texto: str) -> List[str]:
    """Párrafos del cuerpo (1: qué ocurrió y dónde; 2: dato principal o
    consecuencia; 3: estado actual / qué sigue; 4 solo si aporta). Se arman
    con oraciones COMPLETAS del texto ya redactado — nunca se corta una
    oración ni se inventa nada; las líneas "Fuente:" y las URLs del texto
    se quitan (la fuente va aparte, al final)."""
    limpio = _RE_LINEA_FUENTE.sub("", texto or "")
    limpio = _RE_URL.sub("", limpio)
    oraciones = [o.strip() for o in _RE_ORACION.split(re.sub(r"\s+", " ", limpio).strip()) if o.strip()]
    parrafos: List[str] = []
    total = 0
    for oracion in oraciones:
        if total + len(oracion) > MAXIMO_CARACTERES_CUERPO and parrafos:
            break
        if len(parrafos) < MAXIMO_PARRAFOS:
            parrafos.append(oracion)
        else:
            parrafos[-1] = f"{parrafos[-1]} {oracion}"
        total += len(oracion)
    return parrafos


def etiqueta_territorio_copy(noticia: dict) -> Optional[str]:
    from ..clasificacion import clasificar_territorio_publico

    return ETIQUETAS_TERRITORIO_COPY.get(clasificar_territorio_publico(noticia)["valor"] or "")


# Lugar al comienzo del título de la fuente ("Jujuy: se busca a…",
# "Libertador - corte de agua"): repetido con la etiqueta de territorio
# quedaba «JUJUY | JUJUY: SE BUSCA…» (24/12/2026).
_PREFIJOS_TERRITORIO = {
    "JUJUY": ("jujuy",),
    "LIBERTADOR": ("libertador", "libertador general san martin", "lgsm"),
    "DEPARTAMENTO LEDESMA": ("ledesma", "departamento ledesma", "depto. ledesma", "depto ledesma"),
    "NACIONAL": ("argentina", "pais", "nacional"),
}
_SEPARADOR_PREFIJO = r"\s*[:|\-–—]\s*"
# Rótulos de urgencia que trae el título de la fuente: el URGENTE propio
# lo decide solo el scoring (parámetro `urgente`), nunca el medio de origen.
_RE_ROTULO_URGENCIA_FUENTE = re.compile(
    r"(?i)^\s*(urgente|[uú]ltimo momento|[uú]ltima hora|alerta urgente)\s*[:|\-–—!]+\s*"
)


def _quitar_prefijo_territorio(titulo: str, territorio: Optional[str]) -> str:
    if not territorio:
        return titulo
    for lugar in _PREFIJOS_TERRITORIO.get(territorio, ()):
        patron = re.compile(rf"^{re.escape(lugar)}{_SEPARADOR_PREFIJO}")
        normalizado = _sin_acentos(titulo)
        coincide = patron.match(normalizado)
        if coincide:
            resto = titulo[coincide.end():].strip()
            # Solo si lo que queda sigue siendo un titular con información.
            if len(resto.split()) >= 3:
                return resto[:1].upper() + resto[1:]
    return titulo


def titulo_para_copy(titulo: str, territorio: Optional[str]) -> str:
    """Titular final del copy sin el rótulo de urgencia de la fuente ni el
    lugar repetido con la etiqueta de territorio. Solo quita; nunca agrega
    ni reescribe palabras."""
    from ..titulares import limpiar_titular

    limpio = limpiar_titular(titulo)
    sin_rotulo = _RE_ROTULO_URGENCIA_FUENTE.sub("", limpio).strip()
    if len(sin_rotulo.split()) >= 3:
        limpio = sin_rotulo
    return _quitar_prefijo_territorio(limpio, territorio)


def encabezado_copy(noticia: dict, titulo: str, urgente: bool = False) -> str:
    """[TERRITORIO] | TITULAR EN MAYÚSCULAS (URGENTE adelante si corresponde).
    Control de titulares (Etapa 3): solo se limpian espacios y puntos
    suspensivos de un título cortado; nunca se reescribe. Desde el 24/12/2026
    tampoco se repite el lugar del título («JUJUY | JUJUY:») ni se arrastra
    un «URGENTE» puesto por la fuente."""
    partes = []
    if urgente:
        partes.append("URGENTE")
    territorio = etiqueta_territorio_copy(noticia)
    if territorio:
        partes.append(territorio)
    partes.append(titulo_para_copy(titulo, territorio).upper())
    return " | ".join(partes)


MINIMO_CARACTERES_CUERPO = 40


def cuerpo_suficiente(noticia: dict) -> bool:
    """¿La publicación explica algo más que el título? Exige al menos una
    oración completa propia (no repetición del título) de
    MINIMO_CARACTERES_CUERPO o más y una fuente atribuida. Sin eso el post
    sería solo un titular: no se publica (24/12/2026)."""
    titulo, texto = _titulo_y_texto_finales(noticia)
    titulo_norm = _sin_acentos(titulo).strip(" .")
    utiles = [
        p for p in parrafos_copy(texto)
        if _sin_acentos(p).strip(" .") != titulo_norm
    ]
    if sum(len(p) for p in utiles) < MINIMO_CARACTERES_CUERPO:
        return False
    return bool(atribucion(noticia).fuente)


# Plan editorial 28/12/2026 ------------------------------------------------
# Lugares de la zona que, nombrados por la FUENTE en una nota provincial,
# se suman al copy como «En la zona: …» (solo si la fuente los nombra: nunca
# se infiere el impacto local).
LUGARES_ZONA = (
    ("libertador general san martin", "Libertador General San Martín"),
    ("libertador", "Libertador General San Martín"),
    ("calilegua", "Calilegua"),
    ("fraile pintado", "Fraile Pintado"),
    ("caimancito", "Caimancito"),
    ("yuto", "Yuto"),
    ("el talar", "El Talar"),
    ("departamento ledesma", "el departamento Ledesma"),
    ("ledesma", "el departamento Ledesma"),
    ("ramal", "la zona del Ramal"),
)
# Invitación a vecinos a mandar fotos o videos (notas locales y alertas de
# clima o servicios). Nunca en policiales, salud o temas sensibles.
CTAS_COMUNIDAD = (
    "¿Tenés fotos o videos de lo que pasa en tu barrio? Mandalos por mensaje privado: publicamos solo con tu permiso y sin datos personales.",
    "Si estás en la zona, contanos por mensaje privado cómo está tu barrio. Podés mandar fotos o videos; los usamos solo con tu permiso.",
    "¿Lo viste de cerca? Mandanos tu foto o video por mensaje privado. Damos crédito y no mostramos menores, patentes ni domicilios.",
)
CATEGORIAS_SIN_INVITACION = ("policiales", "salud", "politica")
_RE_TIEMPO = re.compile(
    r"(?i)\b(hoy|ayer|ma[nñ]ana|anoche|esta (?:tarde|noche)|lunes|martes|mi[eé]rcoles|jueves|viernes|s[aá]bado|domingo|"
    r"enero|febrero|marzo|abril|mayo|junio|julio|agosto|septiembre|octubre|noviembre|diciembre|\d{1,2}/\d{1,2}|"
    r"\d{1,2}(?::\d{2})?\s*(?:hs|horas|h)\b|madrugada|mediod[ií]a)"
)


def _plano(texto: str) -> str:
    return _sin_acentos(texto or "")


def lugares_zona_en_fuente(noticia: dict) -> List[str]:
    texto = _plano(f"{noticia.get('titulo_original') or ''} {noticia.get('texto_original') or ''}")
    encontrados: List[str] = []
    cubierto = texto
    for clave, nombre in LUGARES_ZONA:
        patron = re.compile(rf"(?<!\w){re.escape(clave)}(?!\w)")
        if patron.search(cubierto):
            if nombre not in encontrados:
                encontrados.append(nombre)
            cubierto = patron.sub(" ", cubierto)
    return encontrados


def linea_impacto_local(noticia: dict, parrafos: List[str]) -> Optional[str]:
    """Para una nota de Jujuy (provincial) cuya fuente nombra lugares de la
    zona que el copy no menciona: «En la zona: la información incluye a …»."""
    if etiqueta_territorio_copy(noticia) != "JUJUY":
        return None
    copy_norm = _plano(" ".join(parrafos))
    faltan = [
        n for n in lugares_zona_en_fuente(noticia)
        if _plano(n.replace("el departamento ", "").replace("la zona del ", "")) not in copy_norm
    ]
    if not faltan:
        return None
    lista = faltan[0] if len(faltan) == 1 else ", ".join(faltan[:-1]) + " y " + faltan[-1]
    return f"En la zona: la información de la fuente incluye a {lista}."


def _categoria_de(noticia: dict) -> Optional[str]:
    try:
        from ..categorias import clasificar_categoria

        return clasificar_categoria(noticia).get("valor")
    except Exception:  # la categoría solo decide el CTA: nunca frena el copy
        return None


def invita_a_comunidad(noticia: dict) -> bool:
    if noticia.get("requiere_revision_especial") or noticia.get("origen_ingreso") in ("institucional", "resumen_diario"):
        return False
    if _categoria_de(noticia) in CATEGORIAS_SIN_INVITACION:
        return False
    territorio = etiqueta_territorio_copy(noticia)
    if territorio in ("LIBERTADOR", "DEPARTAMENTO LEDESMA"):
        return True
    return territorio == "JUJUY" and _categoria_de(noticia) == "servicios"


def linea_cuando(noticia: dict, parrafos: List[str]) -> Optional[str]:
    """Si el texto no dice cuándo pasó, se agrega la fecha en que lo informó
    la fuente (dato real, nunca inferido)."""
    if _RE_TIEMPO.search(" ".join(parrafos)):
        return None
    from ..fechas import ZONA_JUJUY, momento_fuente

    momento = momento_fuente(noticia)
    if momento is None:
        return None
    local = momento.astimezone(ZONA_JUJUY)
    return f"Informado el {local.day:02d}/{local.month:02d}."


def cta_para(noticia: dict, hay_nota_propia: bool = True) -> str:
    """CTA variable; si la nota propia todavía no está publicada en
    ledesmaparticipa.com.ar, nunca uno que remita a ella."""
    opciones = CTAS if hay_nota_propia else tuple(c for c in CTAS if "ledesmaparticipa.com.ar" not in c)
    return opciones[(noticia.get("id") or 0) % len(opciones)]


def _cuerpo_publicacion(noticia: dict, incluir_enlace: bool, urgente: bool = False) -> str:
    from ..sitio.urls import url_nota_propia_publica

    titulo, texto = _titulo_y_texto_finales(noticia)
    partes = [encabezado_copy(noticia, titulo, urgente)]
    parrafos = parrafos_copy(texto)
    partes.extend(parrafos)
    for extra in (linea_impacto_local(noticia, parrafos), linea_cuando(noticia, parrafos)):
        if extra:
            partes.append(extra)
    autoria = atribucion(noticia)
    propia = url_nota_propia_publica(noticia)
    cierre = []
    if autoria.fuente:
        cierre.append(f"Fuente: {autoria.etiqueta}")
    if invita_a_comunidad(noticia):
        cierre.append(CTAS_COMUNIDAD[(noticia.get("id") or 0) % len(CTAS_COMUNIDAD)])
    else:
        cierre.append(cta_para(noticia, hay_nota_propia=propia is not None))
    if incluir_enlace and propia:
        # Destino principal: siempre la nota propia verificada. La fuente
        # queda atribuida arriba ("Fuente: ..."); nunca se sustituye el
        # enlace propio por el del medio (el publicador no difunde sin él).
        cierre.append(propia)
    partes.append("\n".join(cierre))
    return "\n\n".join(p for p in partes if p)


def generar_contenido_facebook(
    noticia: dict,
    incluir_menciones: Optional[bool] = None,
    menciones: Optional[List[str]] = None,
    config: Optional[dict] = None,
    urgente: bool = False,
) -> ContenidoFacebook:
    """Copy de Facebook con el formato de la Etapa 1 (9/10/2026), armado
    solo a partir de información ya validada de la noticia (sin IA):

        [TERRITORIO] | TITULAR EN MAYÚSCULAS
        párrafos 1–3 (4 solo si aporta), con oraciones completas
        Fuente: [fuente]
        CTA breve y variable
        enlace a la nota propia en ledesmaparticipa.com.ar (o, si todavía
        no existe, a la nota original)
        hashtags (a lo sumo dos)

    Autosuficiente: nunca usa ni promete un primer comentario
    (`primer_comentario` queda vacío)."""
    config = config or _cargar_config()
    if incluir_menciones is None:
        incluir_menciones = config["menciones_habilitadas_por_defecto"]
    menciones_activas = list(menciones) if (incluir_menciones and menciones) else []
    hashtags = generar_hashtags(noticia.get("localidad"), config)

    partes = [_revalidar_copy(_cuerpo_publicacion(noticia, incluir_enlace=True, urgente=urgente))]
    if menciones_activas:
        partes.append(" ".join(menciones_activas))
    partes.append(" ".join(hashtags))
    return ContenidoFacebook(
        post_principal="\n\n".join(partes),
        primer_comentario="",
        hashtags=hashtags,
        imagen_url=None,
        menciones=menciones_activas,
    )


def generar_caption_instagram(noticia: dict, config: Optional[dict] = None, urgente: bool = False) -> str:
    """Mismo formato que Facebook. Instagram no hace clickeables los
    enlaces del caption: en vez de la URL va el CTA hacia
    ledesmaparticipa.com.ar."""
    config = config or _cargar_config()
    hashtags = generar_hashtags(noticia.get("localidad"), config)
    return "\n\n".join(
        [_revalidar_copy(_cuerpo_publicacion(noticia, incluir_enlace=False, urgente=urgente)), " ".join(hashtags)]
    )
