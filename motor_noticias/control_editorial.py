"""Control editorial obligatorio antes de publicar (27/12/2026).

Todo texto que sale de Ledesma Participa (copy de Facebook e Instagram,
placas de feed, urgentes y Stories, web/app y notificaciones push) pasa por
acá. El control es determinístico y local: no usa servicios pagos ni
modelos externos, y nunca agrega información.

Qué revisa y corrige solo:
- Espacios y puntuación: espacios dobles, espacio antes de coma/punto,
  falta de espacio después de coma/punto y coma/dos puntos, signos
  repetidos, signos de apertura ¿ ¡ que faltan, punto final en titulares.
- Acentuación: palabras de acentuación inequívoca (-ción, -sión y una lista
  de palabras frecuentes en noticias: «día», «árbol», «eléctrico»…).
- Artículos, preposiciones y conjunciones: «de el» → «del», «a el» → «al»,
  «y» → «e» ante i-/hi-, «o» → «u» ante o-/ho-, palabras repetidas
  («de de»).
- Concordancia de género y número entre artículo y sustantivo, y entre
  sustantivo y adjetivo inmediato, para un léxico controlado (se amplía en
  `config/control_editorial.json`).
- Mayúscula inicial de cada oración y del titular.

Qué detecta y NO puede corregir sin inventar (el texto no se publica así):
- Titular vacío o cortado (termina en artículo, preposición o conjunción,
  o en coma/dos puntos).
- Signos sin cerrar: paréntesis, comillas.

Después de corregir, se vuelve a validar (`revisar` aplica las reglas hasta
que una pasada no cambia nada) y se informa lo que quedó sin resolver.
"""
import json
import logging
import re
import unicodedata
from functools import lru_cache
from pathlib import Path
from typing import Dict, List, NamedTuple, Optional, Tuple

logger = logging.getLogger(__name__)

CONFIG_PATH_DEFAULT = Path(__file__).resolve().parent.parent / "config" / "control_editorial.json"
MAXIMO_PASADAS = 4

# ---------------------------------------------------------------------------
# Léxico base (ampliable por config sin tocar código)
# ---------------------------------------------------------------------------

# Palabras sin tilde -> forma correcta, solo cuando la forma sin tilde no es
# otra palabra válida de uso frecuente en noticias (se evitan «esta/está»,
# «el/él», «si/sí», «solo», «aun», «publico/publicó», «transito/tránsito»…).
ACENTOS_BASE: Dict[str, str] = {
    "dia": "día", "dias": "días", "tambien": "también", "ademas": "además", "despues": "después",
    "mas": "más", "jamas": "jamás", "atras": "atrás", "detras": "detrás", "traves": "través",
    "asi": "así", "alli": "allí", "ahi": "ahí", "aqui": "aquí", "quizas": "quizás", "segun": "según",
    "pais": "país", "paises": "países", "policia": "policía", "policias": "policías",
    "energia": "energía", "economia": "economía", "via": "vía", "vias": "vías",
    "electrico": "eléctrico", "electrica": "eléctrica", "electricos": "eléctricos", "electricas": "eléctricas",
    "arbol": "árbol", "arboles": "árboles", "caida": "caída", "caidas": "caídas",
    "rapido": "rápido", "rapida": "rápida", "rapidos": "rápidos", "rapidas": "rápidas",
    "ultimo": "último", "ultimos": "últimos", "ultimas": "últimas",
    "proximo": "próximo", "proxima": "próxima", "proximos": "próximos", "proximas": "próximas",
    "telefono": "teléfono", "telefonos": "teléfonos", "numero": "número", "numeros": "números",
    "kilometros": "kilómetros", "kilometro": "kilómetro",
    "economico": "económico", "economica": "económica", "economicos": "económicos", "economicas": "económicas",
    "politico": "político", "politica": "política", "politicos": "políticos", "politicas": "políticas",
    "tecnico": "técnico", "tecnica": "técnica", "tecnicos": "técnicos", "tecnicas": "técnicas",
    "jovenes": "jóvenes", "miercoles": "miércoles", "sabado": "sábado", "sabados": "sábados",
    "linea": "línea", "lineas": "líneas", "area": "área", "areas": "áreas",
    "estan": "están", "transito": "tránsito", "transitos": "tránsitos",
    "fiscalia": "fiscalía", "gendarmeria": "gendarmería",
    "alcaldia": "alcaldía", "jefatura": "jefatura", "intendencia": "intendencia",
    "region": "región", "regiones": "regiones", "carcel": "cárcel", "transito_": "tránsito",
    "victima": "víctima", "victimas": "víctimas", "vehiculo": "vehículo", "vehiculos": "vehículos",
    "metros": "metros", "camion": "camión", "avion": "avión", "razon": "razón", "corazon": "corazón",
    "accion": "acción", "algun": "algún", "ningun": "ningún", "comun": "común", "aun_": "aún",
    "climatico": "climático", "climatica": "climática", "meteorologico": "meteorológico",
    "meteorologica": "meteorológica", "pronostico": "pronóstico", "pronosticos": "pronósticos",
    "rafagas": "ráfagas", "rafaga": "ráfaga", "granizo": "granizo", "transitable": "transitable",
    "basico": "básico", "basica": "básica", "medica": "médica", "medicos": "médicos", "medicas": "médicas",
    "hospital": "hospital", "publica_": "pública",
    "municipio": "municipio", "obras": "obras", "dolar": "dólar", "dolares": "dólares",
    "historico": "histórico", "historica": "histórica", "util": "útil",
    "utiles": "útiles", "facil": "fácil", "dificil": "difícil", "debil": "débil", "debiles": "débiles",
    "maximo": "máximo", "maxima": "máxima", "minimo": "mínimo", "minima": "mínima",
    "maximas": "máximas", "minimas": "mínimas", "termico": "térmico", "termica": "térmica",
    "hidrico": "hídrico", "hidrica": "hídrica", "credito": "crédito", "creditos": "créditos",
    "exito": "éxito", "musica": "música", "musico": "músico", "tecnologia": "tecnología",
    "categoria": "categoría", "categorias": "categorías", "guia": "guía", "guias": "guías",
    "volumen": "volumen", "examenes": "exámenes", "imagenes": "imágenes", "ordenes": "órdenes",
    "origenes": "orígenes", "regimen": "régimen", "lider": "líder", "lideres": "líderes",
    "util_": "útil", "despues_": "después",
}
# Claves con "_" final son marcadores sin uso (palabras ambiguas descartadas).
ACENTOS_BASE = {k: v for k, v in ACENTOS_BASE.items() if not k.endswith("_") and k != v}

# Sustantivos con género y número conocidos (forma -> (género, número)).
SUSTANTIVOS_BASE: Dict[str, Tuple[str, str]] = {}
for _m in (
    "servicio árbol temporal viento municipio hospital barrio camino puente accidente choque "
    "incendio operativo vecino gobierno ministerio concejo hecho evento acto festival "
    "partido torneo club equipo rescate móvil vehículo camión colectivo pago aumento precio sector "
    "tramo kilómetro río arroyo cerro pronóstico informe anuncio proyecto programa plan trabajo reclamo "
    "suministro tendido poste cable transformador departamento ingenio"
).split():
    if _m.endswith("_"):
        continue
    SUSTANTIVOS_BASE[_m] = ("m", "s")
for _f in (
    "caída interrupción lluvia tormenta ruta calle avenida ciudad localidad provincia municipalidad "
    "energía luz red zona escuela familia vecina obra tarea emergencia víctima persona "
    "ambulancia comisaría fiscalía secretaría reunión sesión ordenanza medida feria fiesta "
    "inundación crecida casa vivienda ráfaga granizada noticia nota información empresa cooperativa "
    "planta subestación línea agua"
).split():
    SUSTANTIVOS_BASE[_f] = ("f", "s")

# Femeninos que llevan «el»/«un» en singular por empezar con a tónica.
A_TONICA = {"agua", "área", "alma", "águila", "hambre", "arma", "aula", "ala", "hacha", "habla", "alza"}

# Adjetivos regulares en -o/-a/-os/-as (se flexionan para concordar con el
# sustantivo inmediatamente anterior del léxico).
ADJETIVOS_BASE = set(
    "eléctrico público nuevo afectado afectados herido ubicado cortado dañado caído intenso fuerte_ "
    "municipal_ provincial_ vecinal_ peligroso preventivo programado habilitado inhabilitado restringido "
    "interrumpido normalizado anegado inundado destruido colapsado demorado suspendido".split()
)
ADJETIVOS_BASE = {a for a in ADJETIVOS_BASE if not a.endswith("_")}

DETERMINANTES = {
    "el": ("m", "s"), "la": ("f", "s"), "los": ("m", "p"), "las": ("f", "p"),
    "un": ("m", "s"), "una": ("f", "s"), "unos": ("m", "p"), "unas": ("f", "p"),
    "del": ("m", "s"), "al": ("m", "s"),
}
_FORMAS_DET = {
    ("el", "m", "s"): "el", ("el", "f", "s"): "la", ("el", "m", "p"): "los", ("el", "f", "p"): "las",
    ("un", "m", "s"): "un", ("un", "f", "s"): "una", ("un", "m", "p"): "unos", ("un", "f", "p"): "unas",
    ("del", "m", "s"): "del", ("del", "f", "s"): "de la", ("del", "m", "p"): "de los", ("del", "f", "p"): "de las",
    ("al", "m", "s"): "al", ("al", "f", "s"): "a la", ("al", "m", "p"): "a los", ("al", "f", "p"): "a las",
}
_FAMILIA_DET = {"el": "el", "la": "el", "los": "el", "las": "el", "un": "un", "una": "un", "unos": "un",
                "unas": "un", "del": "del", "al": "al"}

# Un titular completo no termina en estas palabras.
PALABRAS_DE_CORTE = {
    "de", "del", "la", "el", "los", "las", "un", "una", "unos", "unas", "y", "e", "o", "u", "a", "al",
    "en", "con", "por", "para", "que", "su", "sus", "sin", "entre", "tras", "desde", "hasta", "sobre",
    "ante", "contra", "hacia", "según", "segun", "pero", "ni",
    "lo", "le", "les", "se", "mi", "tu", "muy",
}

ABREVIATURAS = {"aprox", "etc", "av", "avda", "dr", "dra", "sr", "sra", "srta", "ing", "lic", "prof", "gral",
                "ej", "pág", "pag", "tel", "km", "nº", "n", "s", "sa", "srl", "dto", "depto", "bº", "b", "cnel",
                "tte", "cap", "sto", "sta", "mts", "hs", "min", "vs", "p", "pto"}

# ---------------------------------------------------------------------------

_RE_PROTEGIDO = re.compile(
    r"(https?://\S+|www\.\S+|\b[\w.+-]+@[\w-]+\.[\w.-]+|[#@][\wÁÉÍÓÚÜÑáéíóúüñ]+"
    r"|\b[\w-]+(?:\.[\w-]+)*\.(?:com|ar|org|gob|gov|net|info|io|es|edu|tv|app|online|news|co|uy|bo|cl|py)\b\S*)"
)
_RE_PALABRA = re.compile(r"[A-Za-zÁÉÍÓÚÜÑáéíóúüñ]+")
_LETRAS = "A-Za-zÁÉÍÓÚÜÑáéíóúüñ"


class Revision(NamedTuple):
    texto: str
    correcciones: List[str]
    problemas: List[str]

    @property
    def apto(self) -> bool:
        return not self.problemas


def _sin_acentos(texto: str) -> str:
    normalizado = unicodedata.normalize("NFKD", (texto or "").lower())
    return "".join(c for c in normalizado if not unicodedata.combining(c))


@lru_cache(maxsize=2)
def _config(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return {}


@lru_cache(maxsize=2)
def _lexico(path: str):
    config = _config(path)
    acentos = dict(ACENTOS_BASE)
    acentos.update({k.lower(): v for k, v in config.get("acentos", {}).items() if not k.startswith("_")})
    for excluida in config.get("acentos_excluidos", []):
        acentos.pop(excluida.lower(), None)
    sustantivos = dict(SUSTANTIVOS_BASE)
    for genero, clave in (("m", "sustantivos_masculinos"), ("f", "sustantivos_femeninos")):
        for palabra in config.get(clave, []):
            sustantivos[palabra.lower()] = (genero, "s")
    # Plurales regulares del léxico.
    for palabra, (genero, _) in list(sustantivos.items()):
        plural = _plural(palabra)
        if plural and plural not in sustantivos:
            sustantivos[plural] = (genero, "p")
    adjetivos = set(ADJETIVOS_BASE) | {a.lower() for a in config.get("adjetivos", [])}
    erratas = {k.lower(): v for k, v in config.get("erratas", {}).items() if not k.startswith("_")}
    sustantivos_norm = {k.lower(): v for k, v in sustantivos.items()}  # exacto: «anuncio» ≠ «anunció»
    return acentos, sustantivos, sustantivos_norm, adjetivos, erratas


def _plural(palabra: str) -> Optional[str]:
    if palabra.endswith(("ión", "ón")):
        base = palabra[:-2] + palabra[-2:].replace("ó", "o")
        return base + "es"
    if palabra.endswith("z"):
        return palabra[:-1] + "ces"
    if palabra[-1] in "aeiouáéó":
        return palabra + "s"
    if palabra == "árbol":
        return "árboles"
    if palabra.endswith("l") or palabra.endswith("r") or palabra.endswith("n") or palabra.endswith("d"):
        return palabra + "es"
    return None


def _con_mayusculas_de(modelo: str, palabra: str) -> str:
    if modelo.isupper() and len(modelo) > 1:
        return palabra.upper()
    if modelo[:1].isupper():
        return palabra[:1].upper() + palabra[1:]
    return palabra


def _genero_sustantivo(palabra: str, sustantivos_norm: dict) -> Optional[Tuple[str, str]]:
    if palabra.lower() in sustantivos_norm:
        return sustantivos_norm[palabra.lower()]
    clave = _sin_acentos(palabra)
    for sufijo, numero in (("ciones", "p"), ("siones", "p"), ("cion", "s"), ("sion", "s"),
                           ("dades", "p"), ("dad", "s"), ("tudes", "p"), ("tud", "s")):
        if clave.endswith(sufijo) and len(clave) > len(sufijo) + 2:
            return ("f", numero)
    return None


def _flexionar_adjetivo(adjetivo: str, genero: str, numero: str) -> Optional[str]:
    base = adjetivo.lower()
    for sufijo in ("os", "as", "o", "a"):
        if base.endswith(sufijo):
            raiz = base[: -len(sufijo)]
            break
    else:
        return None
    return raiz + {("m", "s"): "o", ("f", "s"): "a", ("m", "p"): "os", ("f", "p"): "as"}[(genero, numero)]


def _es_adjetivo_conocido(palabra: str, adjetivos: set) -> bool:
    base = _sin_acentos(palabra)
    for sufijo in ("os", "as", "a", "o"):
        if base.endswith(sufijo):
            raiz = base[: -len(sufijo)]
            return any(_sin_acentos(a)[:-1] == raiz for a in adjetivos if a.endswith("o"))
    return False


def _adjetivo_con_tilde(raiz_flexionada: str, adjetivos: set) -> str:
    """Devuelve la flexión con la tilde del adjetivo base (eléctrico ->
    eléctrica)."""
    objetivo = _sin_acentos(raiz_flexionada)
    for a in adjetivos:
        if _sin_acentos(a)[:-1] == objetivo[:-1] or _sin_acentos(a)[:-1] == objetivo[:-2]:
            raiz_con_tilde = a[:-1]
            sufijo = objetivo[len(_sin_acentos(raiz_con_tilde)):]
            return raiz_con_tilde + sufijo
    return raiz_flexionada


# ---------------------------------------------------------------------------
# Reglas
# ---------------------------------------------------------------------------

def _proteger(texto: str) -> Tuple[str, List[str]]:
    guardados: List[str] = []

    def guardar(match):
        guardados.append(match.group(0))
        return f"\uE000{len(guardados) - 1}\uE001"

    return _RE_PROTEGIDO.sub(guardar, texto), guardados


def _restaurar(texto: str, guardados: List[str]) -> str:
    return re.sub("\uE000(\\d+)\uE001", lambda m: guardados[int(m.group(1))], texto)


def _regla_espacios_y_signos(texto: str, correcciones: List[str]) -> str:
    original = texto
    texto = re.sub(r"[ \t\u00A0]{2,}", " ", texto)
    texto = re.sub(r"[ \t]+\n", "\n", texto)
    texto = re.sub(r"[ \t]+([,;:.!?)\]»”])", r"\1", texto)
    texto = re.sub(r"([(\[«“¿¡])[ \t]+", r"\1", texto)
    texto = re.sub(r",{2,}", ",", texto)
    texto = re.sub(r";{2,}", ";", texto)
    texto = re.sub(r"(?<!\.)\.\.(?!\.)", ".", texto)
    texto = re.sub(r"([!?¡¿])\1+", r"\1", texto)
    texto = re.sub(rf"([,;])(?=[{_LETRAS}¿¡(«“])", r"\1 ", texto)
    texto = re.sub(rf"(?<=[{_LETRAS}]{{2}}):(?=[{_LETRAS}¿¡«“])", ": ", texto)
    texto = re.sub(
        rf"(?<=[a-záéíóúñ]{{3}})\.(?=[A-ZÁÉÍÓÚÑa-záéíóúñ][a-záéíóúñ]{{2,}}(?![\w/]))", ". ", texto)
    if texto != original:
        correcciones.append("espacios y signos de puntuación")
    return texto


def _regla_apertura(texto: str, correcciones: List[str]) -> str:
    """Agrega ¿ de apertura si una pregunta corta no lo tiene. El ¡ no se
    agrega: «!» aparece en marcas y nombres («Ree Sí!», «Yahoo!»)."""
    for cierre, apertura in (("?", "¿"),):
        partes = []
        inicio = 0
        for match in re.finditer(re.escape(cierre), texto):
            otro = "!" if cierre == "?" else "?"
            segmento_inicio = max(texto.rfind(c, inicio, match.start()) for c in (".", ":", ";", "\n", otro)) + 1
            segmento_inicio = max(segmento_inicio, inicio)
            segmento = texto[segmento_inicio:match.start()]
            if apertura not in segmento and segmento.strip() and len(segmento.split()) <= 14:
                espacios = len(segmento) - len(segmento.lstrip())
                partes.append(texto[inicio:segmento_inicio + espacios] + apertura + segmento.lstrip() + cierre)
                correcciones.append(f"signo de apertura {apertura}")
            else:
                partes.append(texto[inicio:match.end()])
            inicio = match.end()
        partes.append(texto[inicio:])
        texto = "".join(partes)
    return texto


def _regla_contracciones(texto: str, correcciones: List[str]) -> str:
    def contraer(match):
        prep, art = match.group(1), match.group(2)
        nuevo = ("del" if prep.lower() == "de" else "al")
        if prep.isupper() and art.isupper():
            nuevo = nuevo.upper()
        elif prep[:1].isupper():
            nuevo = nuevo.capitalize()
        correcciones.append(f"«{prep} {art}» → «{nuevo}»")
        return nuevo

    # Solo «el» en minúscula (o todo mayúscula en encabezados): «a El Talar»
    # es un nombre propio y se respeta.
    return re.sub(r"\b([Dd]e|[Aa])\s+(el)\b", contraer, texto)


def _regla_y_e_o_u(texto: str, correcciones: List[str]) -> str:
    def y_a_e(match):
        y, siguiente = match.group(1), match.group(2)
        norm = _sin_acentos(siguiente)
        if any(c.isupper() for c in siguiente[1:]) and not siguiente.isupper():
            return match.group(0)  # «y iPhone» se pronuncia /ai/
        if norm.startswith(("hia", "hie", "hio", "hiu", "ya", "ye", "yi", "yo", "yu")):
            return match.group(0)
        if not (norm.startswith("i") or norm.startswith("hi")):
            return match.group(0)
        # «y» delante de diptongo «ia/ie/io/iu» con i átona (iodo, ion...) se
        # deja tal cual solo si empieza con i + vocal.
        if re.match(r"i[aeouáéóú]", norm):
            return match.group(0)
        nuevo = "E" if y == "Y" else "e"
        correcciones.append(f"«{y} {siguiente}» → «{nuevo} {siguiente}»")
        return f"{nuevo} {siguiente}"

    texto = re.sub(r"(?<![\w-])([yY])\s+([A-Za-zÁÉÍÓÚÜÑáéíóúüñ]+)", y_a_e, texto)

    def o_a_u(match):
        o, siguiente = match.group(1), match.group(2)
        norm = _sin_acentos(siguiente)
        if not (norm.startswith("o") or norm.startswith("ho")):
            return match.group(0)
        nuevo = "U" if o == "O" else "u"
        correcciones.append(f"«{o} {siguiente}» → «{nuevo} {siguiente}»")
        return f"{nuevo} {siguiente}"

    return re.sub(r"(?<![\w\d-])([oO])\s+([A-Za-zÁÉÍÓÚÜÑáéíóúüñ]+)", o_a_u, texto)


def _regla_repetidas(texto: str, correcciones: List[str]) -> str:
    def quitar(match):
        correcciones.append(f"palabra repetida «{match.group(1)}»")
        return match.group(1)

    # Solo palabras gramaticales («de de», «y y»): «Xibi Xibi», «bling
    # bling» o «puya puya» son repeticiones legítimas.
    # Misma grafía exacta: «de De Arrascaeta» o «el El Tribuno» se respetan.
    base = PALABRAS_DE_CORTE | {"es", "fue", "son", "más"}
    funcionales = "|".join(sorted(base | {p.upper() for p in base}, key=len, reverse=True))
    return re.sub(rf"\b({funcionales})(\s+\1\b)+", quitar, texto)


def _regla_acentos(texto: str, correcciones: List[str], acentos: dict, erratas: dict) -> str:
    todo_mayusculas = texto.upper() == texto

    def acentuar(match):
        palabra = match.group(0)
        clave = palabra.lower()
        nueva = None
        if not todo_mayusculas and clave not in erratas:
            # «Ernestina Pais», «impuesto PAIS», «LA NACION»: nombres propios,
            # siglas y marcas en medio de la oración no se tocan.
            previo = texto[: match.start()].rstrip()
            inicio_oracion = not previo or previo[-1] in ".!?¿¡:\n\"«“(|"
            if palabra.isupper() and len(palabra) > 1 or (palabra[:1].isupper() and not inicio_oracion):
                return palabra
        if clave in erratas:
            nueva = erratas[clave]
        elif clave in acentos:
            nueva = acentos[clave]
        elif len(clave) >= 5 and clave.endswith(("cion", "sion")) and clave not in ("sion",):
            nueva = clave[:-2] + "ón"
        if not nueva or nueva == clave:
            return palabra
        nueva = _con_mayusculas_de(palabra, nueva)
        correcciones.append(f"«{palabra}» → «{nueva}»")
        return nueva

    return _RE_PALABRA.sub(acentuar, texto)


def _regla_concordancia(texto: str, correcciones: List[str], sustantivos_norm: dict, adjetivos: set) -> str:
    # Artículo/contracción + sustantivo del léxico.
    def articulo(match):
        det, espacio, sust = match.group(1), match.group(2), match.group(3)
        # Nombre propio («La Agua Potable» = la empresa): no se toca, salvo
        # en un texto todo en mayúsculas.
        if sust[:1].isupper() and not (sust.isupper() and det.isupper()):
            return match.group(0)
        # «uno de los…»: el error está también en «uno»; se deja para no
        # dejar la frase a medio corregir.
        previo = texto_actual[0][max(0, match.start() - 14):match.start()].lower()
        if re.search(r"\b(uno|una|alguno|alguna|ninguno|ninguna|cada uno|cada una)\s+de\s+$", previo):
            return match.group(0)
        datos = _genero_sustantivo(sust, sustantivos_norm)
        if datos is None:
            return match.group(0)
        genero, numero = datos
        det_l = det.lower()
        if _sin_acentos(sust) in {_sin_acentos(a) for a in A_TONICA} and numero == "s":
            genero = "m"  # «el agua», «un área»
        actual = DETERMINANTES[det_l]
        if actual == (genero, numero):
            return match.group(0)
        # Un adjetivo puede ir entre medio; acá solo determinante + sustantivo.
        nuevo = _FORMAS_DET[(_FAMILIA_DET[det_l], genero, numero)]
        nuevo = _con_mayusculas_de(det, nuevo)
        correcciones.append(f"concordancia «{det} {sust}» → «{nuevo} {sust}»")
        return f"{nuevo}{espacio}{sust}"

    texto_actual = [texto]
    texto = re.sub(
        r"\b(el|la|los|las|un|una|unos|unas|del|al|El|La|Los|Las|Un|Una|Unos|Unas|Del|Al|EL|LA|LOS|LAS|UN|UNA|UNOS|UNAS|DEL|AL)(\s+)([A-Za-zÁÉÍÓÚÜÑáéíóúüñ]+)\b",
        articulo,
        texto,
    )

    # Sustantivo del léxico + adjetivo regular inmediato.
    def adjetivo(match):
        sust, espacio, adj = match.group(1), match.group(2), match.group(3)
        if _genero_sustantivo(sust, sustantivos_norm) is None:
            return match.group(0)
        if not _es_adjetivo_conocido(adj, adjetivos):
            return match.group(0)
        genero, numero = _genero_sustantivo(sust, sustantivos_norm)
        flex = _flexionar_adjetivo(_sin_acentos(adj), genero, numero)
        if flex is None or flex == _sin_acentos(adj):
            return match.group(0)
        nuevo = _con_mayusculas_de(adj, _adjetivo_con_tilde(flex, adjetivos))
        correcciones.append(f"concordancia «{sust} {adj}» → «{sust} {nuevo}»")
        return f"{sust}{espacio}{nuevo}"

    # «corte de luz programado»: el adjetivo concuerda con «corte», no con
    # el complemento «de luz»; tras «de» no se toca.
    return re.sub(
        r"(?<!\bde )(?<!\bDe )(?<!\bDE )(?<!\bdel )(?<!\bDEL )\b([A-Za-zÁÉÍÓÚÜÑáéíóúüñ]{3,})(\s+)([A-Za-zÁÉÍÓÚÜÑáéíóúüñ]{4,})\b",
        adjetivo, texto)


def _regla_mayusculas(texto: str, correcciones: List[str]) -> str:
    def mayuscula(match):
        previo, letra = match.group(1), match.group(2)
        palabra_previa = re.findall(r"([A-Za-zÁÉÍÓÚÜÑáéíóúüñºª]+)\.\s+$", texto[: match.start(2)][-40:])
        if palabra_previa and (palabra_previa[0].lower() in ABREVIATURAS or len(palabra_previa[0]) <= 2):
            return match.group(0)
        correcciones.append("mayúscula al inicio de oración")
        return previo + letra.upper()

    texto = re.sub(r"((?:^|\n|[.?]\s+)[\"«“¿¡(]?)([a-záéíóúñ])", mayuscula, texto)
    return texto


def _aplicar_reglas(texto: str, acentos, sustantivos_norm, adjetivos, erratas) -> Tuple[str, List[str]]:
    correcciones: List[str] = []
    protegido, guardados = _proteger(texto)
    protegido = _regla_espacios_y_signos(protegido, correcciones)
    protegido = _regla_repetidas(protegido, correcciones)
    protegido = _regla_acentos(protegido, correcciones, acentos, erratas)
    protegido = _regla_contracciones(protegido, correcciones)
    protegido = _regla_concordancia(protegido, correcciones, sustantivos_norm, adjetivos)
    protegido = _regla_contracciones(protegido, correcciones)
    protegido = _regla_y_e_o_u(protegido, correcciones)
    protegido = _regla_apertura(protegido, correcciones)
    protegido = _regla_mayusculas(protegido, correcciones)
    return _restaurar(protegido, guardados), correcciones


def _cerrar_signos_titular(titulo: str, correcciones: List[str]) -> str:
    """Arreglos seguros de comillas y paréntesis en un titular:
    - ″ o “ usados como cierre («…de 2027″», «…malo!“») → ”;
    - “…" mezcladas → “…”;
    - una comilla o paréntesis abierto que llega hasta el final se cierra
      al final («en "La Tablada» → «en "La Tablada"»)."""
    original = titulo
    titulo = titulo.replace("″", "”")
    if titulo.count("“") > titulo.count("”"):
        titulo = re.sub(r"(?<=\S)“(?=\s|$|[.,;:!?])", "”", titulo)
    if titulo.count("“") > titulo.count("”") and titulo.count('"') % 2:
        apertura = titulo.rfind("“")
        cierre = titulo.find('"', apertura)
        if cierre > apertura:
            titulo = titulo[:cierre] + "”" + titulo[cierre + 1:]
    for abre, cierra in (("“", "”"), ("«", "»"), ("(", ")")):
        if titulo.count(abre) == titulo.count(cierra) + 1 and cierra not in titulo[titulo.rfind(abre):]:
            titulo = _antes_de_signo_final(titulo, cierra)
    if titulo.count('"') % 2 and re.search(r'(^|\s)"[^"]+$', titulo):
        titulo = _antes_de_signo_final(titulo, '"')
    if titulo != original:
        correcciones.append("comillas o paréntesis del titular")
    return titulo


def _antes_de_signo_final(titulo: str, cierre: str) -> str:
    match = re.search(r"[?!]+$", titulo)
    if match:
        return titulo[: match.start()] + cierre + titulo[match.start():]
    return titulo + cierre


def _problemas_signos(texto: str) -> List[str]:
    protegido, _ = _proteger(texto)
    problemas = []
    if protegido.count("(") != protegido.count(")"):
        problemas.append("paréntesis sin cerrar")
    if protegido.count("«") != protegido.count("»"):
        problemas.append("comillas « » sin cerrar")
    if protegido.count("“") != protegido.count("”"):
        problemas.append("comillas “ ” sin cerrar")
    if protegido.count('"') % 2:
        problemas.append('comillas " sin cerrar')
    return problemas


def _problemas_titular(titulo: str) -> List[str]:
    problemas = []
    limpio = titulo.strip()
    if not _RE_PALABRA.findall(limpio):
        problemas.append("titular vacío o sin información")
        return problemas
    if re.search(r"(\.\.\.|…|[,:;\-–—/])\s*$", limpio):
        problemas.append("titular cortado (termina en signo)")
    else:
        ultimo_token = limpio.split()[-1]
        ultima = ultimo_token.strip("\"'”»)?!.").lower()
        # Una cifra, fecha o porcentaje al final («del 1,6%», «de 2026») o
        # una letra mayúscula suelta («influenza A») cierran el titular.
        letra_suelta = len(ultimo_token) == 1 and ultimo_token.isupper() and not limpio.isupper()
        if ultimo_token[:1].isupper() and not limpio.isupper() and ultima not in {"el", "la", "los", "las", "de", "del", "y"}:
            letra_suelta = True  # parte de un nombre propio
        if ultima in PALABRAS_DE_CORTE and not letra_suelta and not re.search(r"\d", ultimo_token):
            problemas.append(f"titular cortado (termina en «{ultima}»)")
    return problemas


def revisar(texto: str, es_titular: bool = False, config_path: Optional[Path] = None) -> Revision:
    """Corrige y vuelve a validar hasta que una pasada no cambia nada."""
    acentos, _, sustantivos_norm, adjetivos, erratas = _lexico(str(config_path or CONFIG_PATH_DEFAULT))
    actual = (texto or "").strip() if es_titular else (texto or "")
    todas: List[str] = []
    for _ in range(MAXIMO_PASADAS):
        nuevo, correcciones = _aplicar_reglas(actual, acentos, sustantivos_norm, adjetivos, erratas)
        if es_titular:
            sin_punto = re.sub(r"(?<!\.)\.\s*$", "", nuevo.strip())
            sin_corte = re.sub(r"\s*(\.\.\.|…)\s*$", "", sin_punto)
            if sin_corte != nuevo.strip():
                correcciones.append("signo final del titular")
            nuevo = _cerrar_signos_titular(sin_corte, correcciones)
        if nuevo == actual:
            break
        todas.extend(correcciones)
        actual = nuevo
    problemas = _problemas_signos(actual)
    if es_titular:
        problemas = _problemas_titular(actual) + problemas
    return Revision(actual, todas, problemas)


def revisar_titular(titulo: str) -> Revision:
    return revisar(titulo, es_titular=True)


def revisar_texto(texto: str) -> Revision:
    return revisar(texto, es_titular=False)


class ResultadoControl(NamedTuple):
    titulo: str
    texto: str
    correcciones: List[str]
    problemas: List[str]  # bloquean la pieza (titular)
    advertencias: List[str] = []  # se registran, no bloquean (cuerpo)

    @property
    def apto(self) -> bool:
        return not self.problemas


def _completar_desde_texto(titulo: str, texto: str) -> Optional[str]:
    """Un titular cortado que es el comienzo del texto («…trabajos de
    bacheo en las») se completa con el resto de esa misma frase del texto,
    hasta la primera coma o punto: no se inventa nada."""
    base = re.sub(r"\s*(\.\.\.|…)\s*$", "", titulo or "").strip()
    cuerpo = re.sub(r"\s+", " ", texto or "").strip()
    if len(base) < 15 or not _sin_acentos(cuerpo).startswith(_sin_acentos(base)):
        return None
    resto = cuerpo[len(base):]
    corte = re.search(r"[,.;:!?]", resto)
    completo = (base + (resto[: corte.start()] if corte else resto)).strip()
    if len(completo.split()) > 30 or completo == base:
        return None
    return completo


def _sin_palabras_de_corte(titulo: str) -> Optional[str]:
    """Último recurso: quita del final las palabras que dejan el titular
    colgado («…en el»), si lo que queda sigue siendo un titular."""
    palabras = re.sub(r"\s*(\.\.\.|…|[,:;\-–—/])\s*$", "", titulo or "").split()
    while palabras and _sin_acentos(palabras[-1].strip(",.;:")) in {_sin_acentos(p) for p in PALABRAS_DE_CORTE}:
        palabras.pop()
    if len(palabras) < 4:
        return None
    return " ".join(palabras).rstrip(",;:-–—/")


def controlar(titulo: str, texto: str, alternativas_titulo: Tuple[str, ...] = ()) -> ResultadoControl:
    """Control completo de una pieza: corrige título y cuerpo y revalida.
    Si el título quedó cortado, en este orden: lo completa con la misma
    frase del texto, prueba los títulos alternativos (el de la fuente) y,
    como último recurso, le quita las palabras finales que lo dejan colgado.
    Solo un titular sin resolver bloquea; en el cuerpo, un signo sin cerrar
    queda como advertencia (suele venir así de la fuente y bloquearlo
    cambiaría la frecuencia de publicación)."""
    rev_t = revisar_titular(titulo)
    rev_c = revisar_texto(texto)
    if not rev_t.apto:
        candidatos = []
        completo = _completar_desde_texto(titulo, rev_c.texto) or _completar_desde_texto(titulo, texto)
        if completo:
            candidatos.append((completo, "titular completado con la frase del texto"))
        for alternativa in alternativas_titulo:
            if alternativa and alternativa.strip() != (titulo or "").strip():
                candidatos.append((alternativa, "titular reemplazado por el de la fuente"))
        # Cita final en suspenso («…de Nico Occhiato: "Dice pelotudeces y..."»):
        # se publica el titular sin la cita cortada.
        sin_cita = re.sub(r'[:,]?\s*["“«\'][^"“”«»\']*(\.\.\.|…)["”»\']?\s*$', "", rev_t.texto).strip()
        if sin_cita and sin_cita != rev_t.texto:
            candidatos.append((sin_cita, "titular sin la cita cortada"))
        recortado = _sin_palabras_de_corte(rev_t.texto)
        if recortado:
            candidatos.append((recortado, "titular sin palabras finales colgadas"))
        for candidato, motivo in candidatos:
            rev_alt = revisar_titular(candidato)
            if rev_alt.apto:
                rev_t = Revision(rev_alt.texto, rev_t.correcciones + rev_alt.correcciones + [motivo], [])
                break
    return ResultadoControl(rev_t.texto, rev_c.texto, rev_t.correcciones + rev_c.correcciones,
                            rev_t.problemas, [f"cuerpo: {p}" for p in rev_c.problemas])


def controlar_noticia(noticia: dict, titulo: str, texto: str) -> ResultadoControl:
    return controlar(titulo, texto, (noticia.get("titulo_original") or "",))


def registrar(contexto: str, resultado) -> None:
    correcciones = getattr(resultado, "correcciones", [])
    problemas = list(getattr(resultado, "problemas", [])) + list(getattr(resultado, "advertencias", []))
    if correcciones:
        logger.info("Control editorial (%s): corregido -> %s", contexto, "; ".join(correcciones[:12]))
    if problemas:
        logger.warning("Control editorial (%s): sin resolver -> %s", contexto, "; ".join(problemas))
