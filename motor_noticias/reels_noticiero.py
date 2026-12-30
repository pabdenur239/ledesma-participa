"""Reels con formato de noticiero (orden del propietario del 29/12/2026).

Produce un Reel vertical 1080x1920 con:
  - apertura breve con la identidad de Ledesma Participa y cortina propia;
  - locución con voz neural local y gratuita: Chatterbox Multilingual (MIT)
    con una voz argentina de referencia (alternativa: Kokoro-82M); no usa
    APIs pagas ni envía textos afuera;
  - música elegida según el tipo de noticia (composiciones propias, ver
    `scripts/videos/reels_musica/`), siempre por debajo de la voz y con
    atenuación automática mientras se habla; en tragedias y accidentes
    graves va solo la voz;
  - titular, datos clave animados y subtítulos sincronizados palabra por
    palabra con la locución (alineación fonética del propio modelo de voz);
  - foto real de la nota con movimiento de cámara suave cuando la regla de
    imágenes la permite; si no, fondo gráfico de marca (nunca imágenes
    generadas de hechos reales);
  - cierre con el logotipo del medio.

Todo el texto sale de la noticia ya controlada (control editorial): no se
redacta ni se inventa nada. El guion usa la bajada/texto publicado y nombra
la fuente. Antes de entregar un archivo se corre un control de calidad
técnico (`verificar`); si algo falla, no se entrega.

Este módulo solo GENERA el video. La publicación sigue a cargo de
`motor_noticias/reels.py` y queda apagada hasta que el propietario apruebe
el formato (config/reels_modalidades.json).
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import subprocess
import tempfile
import unicodedata
import wave
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional, Sequence

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

RAIZ = Path(__file__).resolve().parent.parent
CONFIG_PATH = RAIZ / "config" / "reels_noticiero.json"
DIR_ASSETS = Path(__file__).resolve().parent / "assets_reels"
DIR_FUENTES = Path(__file__).resolve().parent / "meta" / "fuentes"

ANCHO, ALTO, FPS = 1080, 1920, 30
SR = 48000
CARBON = (17, 17, 17)
CARBON_2 = (30, 28, 24)
DORADO = (212, 175, 55)
BLANCO = (255, 255, 255)
GRIS = (205, 200, 190)
ROJO = (200, 16, 46)
VERDE = (30, 142, 62)
MARGEN = 72


class ErrorReel(RuntimeError):
    pass


# ---------------------------------------------------------------- configuración

def cargar_config(path: Optional[Path] = None) -> dict:
    return json.loads(Path(path or CONFIG_PATH).read_text(encoding="utf-8"))


@dataclass
class Historia:
    """Una noticia ya publicada, con el texto final que pasó el control editorial."""
    id: int
    titulo: str
    oraciones: List[str]
    fuente: str
    lugar: str
    territorio: str = "local"          # local | departamental | provincial | nacional
    categoria: Optional[str] = None
    urgente: bool = False
    foto: Optional[Path] = None
    fecha: str = ""                    # dd/mm/aaaa
    material: list = field(default_factory=list)   # [Material] fotos y videos autorizados del hecho


@dataclass
class Material:
    """Foto o video REAL del hecho, con permiso de uso. Nunca material de otro
    acontecimiento ni generado por IA."""
    tipo: str                 # foto | video
    ruta: Path
    credito: str = ""
    permiso: str = ""         # quién autorizó y cómo (obligatorio)
    fecha: str = ""           # aaaa-mm-dd de la grabación o la foto
    sonido_ambiente: bool = False


def cargar_material(noticia_id: int, fecha_noticia: str, cfg: dict, base: Optional[Path] = None) -> list:
    """Lee data/material_reels/<id>/material.json (fotos y videos propios, de vecinos con
    permiso o de fuentes autorizadas) y descarta lo que no tiene permiso, no existe o es
    de otra fecha. fecha_noticia: dd/mm/aaaa."""
    from datetime import date

    carpeta = Path(base or RAIZ / cfg["material"]["carpeta"]) / str(noticia_id)
    try:
        items = json.loads((carpeta / "material.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    try:
        d, m, a = (int(x) for x in fecha_noticia.split("/"))
        ref = date(a, m, d)
    except (ValueError, AttributeError):
        ref = None
    tolerancia = int(cfg["material"].get("dias_tolerancia", 2))
    validos = []
    for it in items:
        ruta = carpeta / str(it.get("archivo", ""))
        if it.get("tipo") not in ("foto", "video") or not ruta.is_file() or not str(it.get("permiso", "")).strip():
            continue
        if ref is not None and it.get("fecha"):
            try:
                if abs((date.fromisoformat(it["fecha"]) - ref).days) > tolerancia:
                    continue
            except ValueError:
                continue
        if it["tipo"] == "video" and _duracion_medio(ruta) < 2.0:
            continue
        validos.append(Material(it["tipo"], ruta, it.get("credito", ""), it["permiso"], it.get("fecha", ""),
                                bool(it.get("sonido_ambiente", False))))
    return validos


def _duracion_medio(ruta: Path) -> float:
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(ruta)],
                       capture_output=True, text=True, timeout=60)
    try:
        return float(r.stdout.strip())
    except ValueError:
        return 0.0


def fragmentos_video(ruta: Path, cantidad: int, largo: float) -> List[float]:
    """Inicios de los mejores fragmentos: con imagen (ni negra ni quemada), con
    movimiento y sin congelarse, repartidos a lo largo del video."""
    dur = _duracion_medio(ruta)
    if dur <= largo + 0.4:
        return [0.0]
    fps = 5
    r = subprocess.run(["ffmpeg", "-v", "error", "-i", str(ruta), "-vf", f"fps={fps},scale=96:96,format=gray",
                        "-f", "rawvideo", "-"], capture_output=True, timeout=300)
    cuadros = np.frombuffer(r.stdout, dtype=np.uint8).reshape(-1, 96 * 96).astype(np.float32)
    if len(cuadros) < 3:
        return [0.0]
    brillo = cuadros.mean(axis=1)
    mov = np.r_[0, np.abs(np.diff(cuadros, axis=0)).mean(axis=1)]
    util = (brillo > 25) & (brillo < 235)
    n = max(1, int(largo * fps))
    puntajes = []
    for i in range(0, len(cuadros) - n):
        if i / fps < 0.3 or not util[i:i + n].all():
            continue
        m = mov[i + 1:i + n]
        congelado = (m < 0.4).mean()
        puntajes.append((float(np.clip(m.mean(), 0, 25)) - 20 * congelado, i / fps))
    if not puntajes:
        return [0.0]
    puntajes.sort(reverse=True)
    elegidos: List[float] = []
    for _, t in puntajes:
        if all(abs(t - e) >= largo + 0.5 for e in elegidos):
            elegidos.append(t)
        if len(elegidos) >= cantidad:
            break
    return sorted(elegidos)


def armar_fondo_medios(material: list, duracion: float, salida: Path, cfg: dict) -> dict:
    """Pre-arma el fondo de una noticia: fragmentos de video real y fotos con
    movimiento suave, en vertical 9:16 sin recortar información (relleno
    desenfocado cuando la toma es horizontal), con fundidos cortos entre tomas.
    Devuelve {'video': ruta, 'ambiente': [(archivo, desde, dur, en)]}."""
    v = cfg["material"]
    trans = v["transicion_s"]
    videos = [m for m in material if m.tipo == "video"]
    fotos = [m for m in material if m.tipo == "foto"]
    plan = []  # (material, desde, dur)
    if videos:
        por_video = max(1, int(math.ceil(duracion / v["fragmento_s"] / len(videos))))
        for mv in videos:
            for desde in fragmentos_video(mv.ruta, por_video, v["fragmento_s"]):
                plan.append((mv, desde, min(v["fragmento_s"], _duracion_medio(mv.ruta) - desde)))
        # se intercalan las fotos entre fragmentos
        if fotos:
            mezclado = []
            for k, item in enumerate(plan):
                mezclado.append(item)
                if k < len(fotos):
                    mezclado.append((fotos[k], 0.0, v["foto_s"]))
            plan = mezclado
    else:
        plan = [(f, 0.0, v["foto_s"]) for f in fotos]
    if not plan:
        raise ErrorReel("Sin material para armar el fondo.")
    # si falta material, primero se alargan las tomas (hasta un máximo) y recién después se repite
    total = sum(d for _, _, d in plan) - trans * (len(plan) - 1)
    if total < duracion:
        factor = (duracion + trans * (len(plan) - 1)) / sum(d for _, _, d in plan)
        nuevo = []
        for m, desde, dur in plan:
            tope = v["foto_max_s"] if m.tipo == "foto" else min(v["fragmento_max_s"], _duracion_medio(m.ruta) - desde)
            nuevo.append((m, desde, max(dur, min(dur * factor, tope))))
        plan = nuevo
        total = sum(d for _, _, d in plan) - trans * (len(plan) - 1)
    k = 0
    base_plan = list(plan)
    while total < duracion:
        plan.append(base_plan[k % len(base_plan)])
        total += plan[-1][2] - trans
        k += 1
    entradas, filtros, ambiente = [], [], []
    for i, (m, desde, dur) in enumerate(plan):
        fr = int(round(dur * FPS))
        if m.tipo == "video":
            entradas += ["-ss", f"{desde:.3f}", "-t", f"{dur:.3f}", "-i", str(m.ruta)]
            filtros.append(
                f"[{i}:v]fps={FPS},setpts=PTS-STARTPTS,split=2[a{i}][b{i}];"
                f"[a{i}]scale={ANCHO}:{ALTO}:force_original_aspect_ratio=increase,crop={ANCHO}:{ALTO},boxblur=30:2,"
                f"eq=brightness=-0.12[f{i}];"
                f"[b{i}]scale={ANCHO}:{ALTO}:force_original_aspect_ratio=decrease[c{i}];"
                f"[f{i}][c{i}]overlay=(W-w)/2:(H-h)/2,format=yuv420p,setsar=1,trim=0:{dur:.3f}[s{i}]")
        else:
            entradas += ["-loop", "1", "-t", f"{dur:.3f}", "-i", str(m.ruta)]
            filtros.append(
                f"[{i}:v]scale=2160:3840:force_original_aspect_ratio=decrease,split=2[a{i}][b{i}];"
                f"[a{i}]scale=2160:3840:force_original_aspect_ratio=increase,crop=2160:3840,boxblur=40:2,"
                f"eq=brightness=-0.12[f{i}];[f{i}][b{i}]overlay=(W-w)/2:(H-h)/2,"
                f"zoompan=z='1+0.06*on/{fr}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=1:s={ANCHO}x{ALTO}:fps={FPS},"
                f"format=yuv420p,setsar=1,trim=0:{dur:.3f}[s{i}]")
    # encadenar con fundidos cortos
    actual, largo_actual = "s0", plan[0][2]
    for i in range(1, len(plan)):
        off = largo_actual - trans
        filtros.append(f"[{actual}][s{i}]xfade=transition=fade:duration={trans}:offset={off:.3f}[x{i}]")
        actual, largo_actual = f"x{i}", largo_actual + plan[i][2] - trans
    en = 0.0
    for i, (m, desde, dur) in enumerate(plan):
        if m.tipo == "video" and m.sonido_ambiente and en < duracion:
            ambiente.append((m.ruta, desde, min(dur, duracion - en), en))
        en += dur - trans
    filtros.append(f"[{actual}]trim=0:{duracion:.3f},setpts=PTS-STARTPTS[out]")
    _ff([*entradas, "-filter_complex", ";".join(filtros), "-map", "[out]", "-an", "-c:v", "libx264",
         "-preset", "veryfast", "-crf", "17", "-r", str(FPS), str(salida)], limite=1800)
    return {"video": salida, "ambiente": ambiente,
            "tomas": [(m.tipo, m.ruta.name, round(desde, 2), round(dur, 2)) for m, desde, dur in plan]}


class LectorVideo:
    """Lee un video cuadro por cuadro en orden (para componer encima titulares y subtítulos)."""

    def __init__(self, ruta: Path):
        self.proc = subprocess.Popen(["ffmpeg", "-v", "error", "-i", str(ruta), "-f", "rawvideo", "-pix_fmt", "rgb24",
                                      "-s", f"{ANCHO}x{ALTO}", "-"], stdout=subprocess.PIPE)
        self.indice = -1
        self.ultimo = Image.new("RGB", (ANCHO, ALTO), CARBON)

    def cuadro(self, indice: int) -> Image.Image:
        while self.indice < indice:
            datos = self.proc.stdout.read(ANCHO * ALTO * 3)
            if len(datos) < ANCHO * ALTO * 3:
                break
            self.ultimo = Image.frombytes("RGB", (ANCHO, ALTO), datos)
            self.indice += 1
        return self.ultimo

    def cerrar(self):
        if self.proc.poll() is None:
            self.proc.kill()


# ---------------------------------------------------------------- tratamiento editorial

def _plano(texto: str) -> str:
    t = unicodedata.normalize("NFKD", (texto or "").lower())
    return "".join(c for c in t if not unicodedata.combining(c))


def tratamiento(historias: Sequence[Historia], tipo: str, cfg: dict) -> dict:
    """Decide música, cortina, color y rótulo según el contenido y la modalidad.

    tipo: 'resumen' | 'destacada' | 'urgente'."""
    reglas = cfg["tratamiento"]
    texto = _plano(" ".join(h.titulo + " " + " ".join(h.oraciones) for h in historias))
    principal = historias[0]

    def coincide(clave: str) -> bool:
        return any(re.search(p, texto) for p in reglas["palabras"][clave])

    if coincide("tragedia"):
        tema = "tragedia"
    elif tipo == "resumen":
        tema = "resumen"
    elif tipo == "urgente" or principal.urgente and coincide("emergencia"):
        tema = "urgente"
    elif principal.categoria == "policiales" or coincide("policial"):
        tema = "policial"
    elif coincide("clima_servicios"):
        tema = "clima_servicios"
    elif coincide("festivo"):
        tema = "festivo"
    elif coincide("reclamo"):
        tema = "reclamo"
    else:
        tema = "general"
    t = dict(reglas["temas"][tema])
    t["tema"] = tema
    variantes = t.get("musica") or []
    if variantes:
        semilla = int(hashlib.sha1(f"{principal.id}-{principal.fecha}".encode()).hexdigest(), 16)
        t["pista"] = variantes[semilla % len(variantes)]
    else:
        t["pista"] = None
    t["color"] = {"rojo": ROJO, "verde": VERDE}.get(t.get("acento"), DORADO)
    t["credito_musica"] = credito_musica(t["pista"])
    return t


def credito_musica(pista: Optional[str]) -> str:
    """Crédito obligatorio de la licencia CC BY 4.0 (va en pantalla y en la descripción)."""
    if not pista:
        return ""
    try:
        c = json.loads((DIR_ASSETS / "musica" / "creditos.json").read_text(encoding="utf-8"))[pista]
    except (OSError, ValueError, KeyError):
        return ""
    return f"Música: «{c['titulo']}», {c['autor']} (incompetech.com), licencia {c['licencia']}"


# ---------------------------------------------------------------- guion

_UNIDADES = ["cero", "uno", "dos", "tres", "cuatro", "cinco", "seis", "siete", "ocho", "nueve", "diez",
             "once", "doce", "trece", "catorce", "quince", "dieciséis", "diecisiete", "dieciocho",
             "diecinueve", "veinte", "veintiuno", "veintidós", "veintitrés", "veinticuatro",
             "veinticinco", "veintiséis", "veintisiete", "veintiocho", "veintinueve"]
_DECENAS = {3: "treinta", 4: "cuarenta", 5: "cincuenta", 6: "sesenta", 7: "setenta", 8: "ochenta", 9: "noventa"}
_CENTENAS = {1: "ciento", 2: "doscientos", 3: "trescientos", 4: "cuatrocientos", 5: "quinientos",
             6: "seiscientos", 7: "setecientos", 8: "ochocientos", 9: "novecientos"}


def numero_a_palabras(n: int) -> str:
    if n < 0:
        return "menos " + numero_a_palabras(-n)
    if n < 30:
        return _UNIDADES[n]
    if n < 100:
        d, u = divmod(n, 10)
        return _DECENAS[d] + ("" if u == 0 else " y " + _UNIDADES[u])
    if n < 1000:
        if n == 100:
            return "cien"
        c, r = divmod(n, 100)
        return _CENTENAS[c] + ("" if r == 0 else " " + numero_a_palabras(r))
    if n < 1_000_000:
        m, r = divmod(n, 1000)
        pre = "mil" if m == 1 else numero_a_palabras(m).replace("uno", "un") + " mil"
        return pre + ("" if r == 0 else " " + numero_a_palabras(r))
    if n < 1_000_000_000:
        m, r = divmod(n, 1_000_000)
        pre = "un millón" if m == 1 else numero_a_palabras(m).replace("uno", "un") + " millones"
        return pre + ("" if r == 0 else " " + numero_a_palabras(r))
    return str(n)


def a_voz(palabra: str, pronunciacion: dict) -> str:
    """Forma hablada de una palabra del texto (números, abreviaturas, pronunciación local)."""
    nucleo = palabra.strip("¿¡\"“”«»()[]")
    final = nucleo[len(nucleo.rstrip(".,;:!?")):]
    base = nucleo.rstrip(".,;:!?")
    if base in pronunciacion:
        return pronunciacion[base] + final
    clave = base.lower()
    if clave in pronunciacion:
        return pronunciacion[clave] + final
    m = re.fullmatch(r"(\d{1,2}):(\d{2})", base)
    if m:
        h, mi = int(m.group(1)), int(m.group(2))
        return numero_a_palabras(h) + ("" if mi == 0 else " y " + numero_a_palabras(mi)) + final
    m = re.fullmatch(r"\$?(\d{1,3}(?:\.\d{3})+|\d+)(%|°C|°)?", base)
    if m:
        n = int(m.group(1).replace(".", ""))
        sufijo = {"%": " por ciento", "°C": " grados", "°": " grados"}.get(m.group(2) or "", "")
        pesos = " pesos" if base.startswith("$") else ""
        return numero_a_palabras(n) + sufijo + pesos + final
    return palabra


def frases_de(texto: str) -> List[str]:
    texto = re.sub(r"\s+", " ", texto or "").strip()
    return [f.strip() for f in re.split(r"(?<=[.!?])\s+(?=[A-ZÁÉÍÓÚÑ¿¡\"“])", texto) if f.strip()]


def _palabras_clave(texto: str) -> set:
    return {w for w in re.findall(r"[a-z0-9ñ]+", _plano(texto)) if len(w) > 3 or w.isdigit()}


_LUGARES = r"(?:avenida|calle|ruta|plaza|barrio|parque|predio|playón|club|escuela|hospital|cancha|polideportivo)"


def oralizar(frases: List[str], lugar: str = "") -> List[str]:
    """Adapta el texto publicado para escucharlo, sin agregar datos: frases más
    cortas, verbos simples y sin repetir el nombre largo de la localidad."""
    salida, dicho = [], set()
    for f in frases:
        f = re.sub(r"\bse (realizará|llevará a cabo|desarrollará|concretará)\b", "será", f)
        f = re.sub(r"\bse (realizarán|llevarán a cabo|desarrollarán)\b", "serán", f)
        partes = [f]
        m = re.search(rf"^(.{{40,}}?\bserán?\b.{{10,}}?)\s+en (la|el) ({_LUGARES}\b.+?)\.$", f)
        if len(f.split()) > 20 and m:
            verbo = "Van a ser" if re.search(r"\bserán\b", m.group(1)) else "Va a ser"
            resto = re.sub(r"\s+de (Libertador General San Martín|Libertador|Calilegua|Fraile Pintado|Yuto|Caimancito"
                           r"|El Talar|San Pedro)$", r", en \1", m.group(3))
            partes = [m.group(1).rstrip(",") + ".", f"{verbo} en {m.group(2)} {resto}."]
        for parte in partes:
            for largo, corto in (("Libertador General San Martín", "Libertador"),):
                if largo in parte:
                    if largo in dicho:
                        parte = parte.replace(largo, corto)
                    dicho.add(largo)
            salida.append(parte)
    return salida


def guion(historias: Sequence[Historia], tipo: str, cfg: dict) -> List[dict]:
    """Bloques de locución. Cada bloque: {'historia': i, 'frases': [str]}.

    Reglas: solo texto de la noticia; si la bajada ya cuenta el titular, no se
    lee dos veces; máximo de palabras por modalidad; cierre con la fuente."""
    g = cfg["guion"]
    limite = g["max_palabras"][tipo]
    bloques: List[dict] = []
    if tipo == "resumen":
        bloques.append({"historia": None, "frases": [g["apertura_resumen"]]})
    usadas = sum(len(f.split()) for b in bloques for f in b["frases"])
    por_historia = max(18, (limite - usadas) // max(1, len(historias)))
    for i, h in enumerate(historias):
        cuerpo = [o for o in h.oraciones if o.endswith((".", "!", "?"))]
        clave_titulo = _palabras_clave(h.titulo)
        clave_cuerpo = _palabras_clave(" ".join(cuerpo))
        cubierto = clave_titulo and len(clave_titulo & clave_cuerpo) / len(clave_titulo) >= 0.7
        frases = [] if cubierto and cuerpo else [h.titulo.rstrip(".") + "."]
        for o in cuerpo:
            if sum(len(f.split()) for f in frases) + len(o.split()) > por_historia and frases:
                break
            frases.append(o)
        if g.get("oralizar", True):
            frases = oralizar(frases, h.lugar)
        if tipo != "resumen":
            frases.append(g["credito_fuente"].format(fuente=h.fuente))
        bloques.append({"historia": i, "frases": frases})
    if tipo == "resumen":
        fuentes = sorted({h.fuente for h in historias})
        bloques.append({"historia": None, "frases": [g["credito_fuentes"].format(fuentes=", ".join(fuentes))]})
    bloques.append({"historia": None, "frases": [g["cierre"]]})
    return bloques


# ---------------------------------------------------------------- locución

@dataclass
class Palabra:
    texto: str
    inicio: float
    fin: float
    bloque: int
    frase: int


@dataclass
class Locucion:
    ruta_wav: Path
    duracion: float
    palabras: List[Palabra]
    bloques: List[tuple]  # (inicio, fin) por bloque
    alineacion_exacta: int = 0
    alineacion_proporcional: int = 0


class VozKokoro:
    """Kokoro-82M (Apache-2.0) en ONNX, local. Fonemas con espeak-ng (incluido en
    piper-tts) en variante latinoamericana. Devuelve audio y duración por fonema,
    con lo que los subtítulos se sincronizan palabra por palabra."""

    def __init__(self, carpeta: Path, voz: str, variante: str):
        import onnxruntime as ort
        try:
            from piper_tts.phonemize_espeak import EspeakPhonemizer
        except ImportError:
            from piper.phonemize_espeak import EspeakPhonemizer
        self.tokens = {}
        for linea in (carpeta / "tokens.txt").read_text(encoding="utf-8").split("\n"):
            if not linea:
                continue
            simbolo, numero = linea.rsplit(" ", 1)
            self.tokens[simbolo if simbolo else " "] = int(numero)
        sess_opts = ort.SessionOptions()
        sess_opts.intra_op_num_threads = 2  # NEXORA tiene prioridad en el servidor
        self.sess = ort.InferenceSession(str(carpeta / "model.onnx"), sess_opts)
        nombres = self.sess.get_modelmeta().custom_metadata_map["speaker_names"].split(",")
        estilos = np.fromfile(str(carpeta / "voices.bin"), dtype=np.float32)
        self.estilos = estilos.reshape(len(nombres), -1, 256)
        self.sid = nombres.index(voz)
        self.fonemizador = EspeakPhonemizer()
        self.variante = variante
        self.sr = 24000
        self.hop = 600

    def sintetizar(self, texto: str, velocidad: float):
        """-> (audio float32, [(inicio_s, fin_s) por palabra] o None)."""
        audio, palabras, base = [], [], 0
        for oracion in self.fonemizador.phonemize(self.variante, texto):
            # espeak marca "iʲa" (día, energía): Kokoro lo leería como "ll"; se quita la marca.
            fon = "".join(oracion).replace("ʲ", "")
            simbolos = [c for c in fon if c in self.tokens]
            if len(simbolos) > 500:
                raise ErrorReel("Oración demasiado larga para la locución.")
            ids = [self.tokens[c] for c in simbolos]
            estilo = self.estilos[self.sid, min(len(ids), self.estilos.shape[1] - 1)][None, :]
            a, dur = self.sess.run(None, {"tokens": np.array([[0] + ids + [0]], dtype=np.int64), "style": estilo,
                                          "speed": np.array([velocidad], dtype=np.float32)})
            a = a.reshape(-1).astype(np.float32)
            dur = np.asarray(dur).reshape(-1)
            hop = len(a) / max(1, dur.sum())
            pos = float(dur[0])  # relleno inicial
            actual = None
            for c, d in zip(simbolos, dur[1:-1]):
                d = float(d)
                if c == " ":
                    if actual:
                        palabras.append(actual)
                        actual = None
                elif c in ".,;:!?¿¡—…\"“”()":
                    pass
                else:
                    if actual is None:
                        actual = [base + pos * hop, base + (pos + d) * hop]
                    else:
                        actual[1] = base + (pos + d) * hop
                pos += d
            if actual:
                palabras.append(actual)
            audio.append(a)
            base += len(a)
        x = np.concatenate(audio) if audio else np.zeros(1, dtype=np.float32)
        return x, [(i / self.sr, f / self.sr) for i, f in palabras]


_VOZ_CACHE = {}


def _voz(cfg: dict) -> VozKokoro:
    v = cfg["voz"].get("kokoro", cfg["voz"])
    carpeta = Path(v["modelo"])
    if not carpeta.is_absolute():
        carpeta = RAIZ / carpeta
    if not (carpeta / "model.onnx").exists():
        raise ErrorReel(f"Falta el modelo de voz en {carpeta}: instalarlo antes de producir Reels.")
    clave = (str(carpeta), v["voz"])
    if clave not in _VOZ_CACHE:
        _VOZ_CACHE[clave] = VozKokoro(carpeta, v["voz"], v.get("variante", "es-419"))
    return _VOZ_CACHE[clave]


def _recortar_silencio(x: np.ndarray, sr: int, umbral_db: float = -35.0):
    """Quita silencio y ruido de cola (respiración, soplido) antes y después de la frase."""
    w = max(1, int(0.02 * sr))
    rms = np.sqrt(np.convolve(np.square(x), np.ones(w) / w, mode="same"))
    if rms.max() <= 0:
        return x, 0
    db = 20 * np.log10(rms / rms.max() + 1e-9)
    idx = np.where(db > umbral_db)[0]
    if len(idx) == 0:
        return x, 0
    a = max(0, idx[0] - int(0.04 * sr))
    b = min(len(x), idx[-1] + int(0.12 * sr))
    y = x[a:b].copy()
    f = min(len(y), int(0.03 * sr))
    if f:
        y[-f:] *= np.linspace(1, 0, f)
    return y, a


def _norm_token(w: str) -> str:
    t = _plano(w)
    t = re.sub(r"[^a-z0-9ñ]", "", t)
    if t.isdigit():
        return "".join(numero_a_palabras(int(t)).split())
    return t


def alinear_palabras(habladas: List[str], reconocidas: List[tuple], duracion: float) -> List[tuple]:
    """Tiempo de cada palabra del guion hablado a partir de una transcripción
    con marcas por palabra (Whisper). Las que no se reconocen se interpolan."""
    import difflib

    # Whisper puede escribir "150" donde el guion dice "ciento cincuenta": se expande.
    rec_tokens, rec_tiempos = [], []
    for w, a, b in reconocidas:
        partes = _plano(w)
        partes = re.sub(r"\d+", lambda m: " " + numero_a_palabras(int(m.group(0))) + " ", partes).split()
        partes = [x for x in (re.sub(r"[^a-z0-9ñ]", "", y) for y in partes) if x] or [""]
        paso = (b - a) / len(partes)
        for k, x in enumerate(partes):
            rec_tokens.append(x)
            rec_tiempos.append((a + k * paso, a + (k + 1) * paso))
    guion_tokens = [re.sub(r"[^a-z0-9ñ]", "", _plano(w)) for w in habladas]
    tiempos: List[Optional[tuple]] = [None] * len(guion_tokens)
    sm = difflib.SequenceMatcher(a=guion_tokens, b=rec_tokens, autojunk=False)
    for bloque in sm.get_matching_blocks():
        for k in range(bloque.size):
            tiempos[bloque.a + k] = rec_tiempos[bloque.b + k]
    # interpolación de las no reconocidas, proporcional a sus letras
    pesos = [max(1, len(t)) for t in guion_tokens]
    i = 0
    while i < len(tiempos):
        if tiempos[i] is not None:
            i += 1
            continue
        j = i
        while j < len(tiempos) and tiempos[j] is None:
            j += 1
        ini = tiempos[i - 1][1] if i > 0 else 0.0
        fin = tiempos[j][0] if j < len(tiempos) else duracion
        fin = max(fin, ini + 0.05 * (j - i))
        total = sum(pesos[i:j])
        acum = ini
        for k in range(i, j):
            d = (fin - ini) * pesos[k] / total
            tiempos[k] = (acum, acum + d)
            acum += d
        i = j
    # monotonía
    salida, ultimo = [], 0.0
    for a, b in tiempos:
        a = max(a, ultimo)
        b = max(b, a + 0.03)
        salida.append((a, b))
        ultimo = a
    return salida


class _Alineador:
    _modelo = None
    hilos = 2

    @classmethod
    def palabras(cls, x: np.ndarray, sr: int, modelo: str = "small") -> List[tuple]:
        from faster_whisper import WhisperModel
        import librosa

        if cls._modelo is None:
            cls._modelo = WhisperModel(modelo, device="cpu", compute_type="int8", cpu_threads=cls.hilos)
        y = librosa.resample(x.astype(np.float32), orig_sr=sr, target_sr=16000)
        segs, _ = cls._modelo.transcribe(y, language="es", beam_size=5, word_timestamps=True)
        return [(w.word.strip(), w.start, w.end) for s in segs for w in (s.words or [])]


class VozChatterbox:
    """Chatterbox Multilingual (Resemble AI, licencia MIT), local y gratuita.
    Clona la voz de una grabación de referencia (con consentimiento o de un
    corpus libre) y habla en español con ese acento. Las marcas por palabra se
    obtienen alineando con Whisper (local)."""

    def __init__(self, cfg: dict):
        import os
        import time

        os.environ.setdefault("TQDM_DISABLE", "1")
        import torch
        from chatterbox.mtl_tts import ChatterboxMultilingualTTS

        v = cfg["voz"]
        hilos = int(v.get("hilos", 2))
        torch.set_num_threads(hilos)  # el proceso corre con nice 19: NEXORA conserva la prioridad
        _Alineador.hilos = hilos
        t0 = time.time()
        self.modelo = ChatterboxMultilingualTTS.from_pretrained(device="cpu")
        if v.get("cuantizar_t3"):
            # pesos de las capas lineales del modelo de texto a voz en 8 bits: la referencia
            # y el condicionamiento de la voz no cambian
            torch.ao.quantization.quantize_dynamic(self.modelo.t3.tfmr, {torch.nn.Linear}, dtype=torch.qint8,
                                                   inplace=True)
        ref = Path(v["referencia"])
        self.referencia = ref if ref.is_absolute() else RAIZ / ref
        if not self.referencia.exists():
            raise ErrorReel(f"Falta la grabación de referencia de la voz: {self.referencia}")
        self.cfg = v
        self.sr = self.modelo.sr
        self.expresividad = v.get("expresividad", 0.55)
        # la voz de referencia se analiza una sola vez (antes se repetía en cada frase)
        self.modelo.prepare_conditionals(str(self.referencia), exaggeration=self.expresividad)
        self.nombre = v["nombre"]
        self.tiempos = {"carga_s": round(time.time() - t0, 1), "voz_s": 0.0, "alineacion_s": 0.0, "intentos": 0,
                        "frases": 0}

    def _limpiar_ganchos(self):
        """Chatterbox registra un gancho nuevo en las capas de atención en cada frase y
        nunca lo quita: se acumulan y frenan cada paso. Se quitan después de cada frase."""
        for capa in getattr(self.modelo.t3.tfmr, "layers", []):
            capa.self_attn._forward_hooks.clear()

    def crudo(self, texto: str, velocidad: float):
        """-> (aciertos, audio, palabras reconocidas) del mejor intento."""
        import time

        import torch

        mejor = None
        minimo = float(self.cfg.get("aciertos_minimos", 0.95))
        self.tiempos["frases"] += 1
        for intento in range(int(self.cfg.get("intentos", 2))):
            torch.manual_seed(1000 + intento)
            t0 = time.time()
            try:
                wav = self.modelo.generate(texto, language_id="es", exaggeration=self.expresividad,
                                           cfg_weight=self.cfg.get("cfg", 0.5),
                                           temperature=self.cfg.get("temperatura", 0.7))
            finally:
                self._limpiar_ganchos()
            t1 = time.time()
            x = wav.squeeze(0).numpy().astype(np.float32)
            rec = _Alineador.palabras(x, self.sr)
            self.tiempos["voz_s"] += t1 - t0
            self.tiempos["alineacion_s"] += time.time() - t1
            self.tiempos["intentos"] += 1
            palabras = texto.split()
            tokens_rec = {_norm_token(w) for w, _, _ in rec}
            aciertos = sum(1 for w in palabras if _norm_token(w) in tokens_rec) / max(1, len(palabras))
            if mejor is None or aciertos > mejor[0]:
                mejor = (aciertos, x, rec)
            if aciertos >= minimo:
                break
        return mejor

    def sintetizar(self, texto: str, velocidad: float):
        _, x, rec = self.crudo(texto, velocidad)
        return x, alinear_palabras(texto.split(), rec, len(x) / self.sr)


VERSION_VOZ_GUARDADA = 1


class VozGuardada:
    """Locución preparada por adelantado (30/12/2026). Cada frase se genera UNA vez con
    el motor aprobado (Chatterbox, misma voz y mismos ajustes) y se guarda: audio exacto
    y palabras reconocidas para los subtítulos. La clave es el texto hablado más los
    ajustes de la voz, así que si la nota se corrige el texto cambia y el audio viejo no
    se usa nunca. El motor se carga solo si falta alguna frase."""

    def __init__(self, cfg: dict, carpeta: Optional[Path] = None, crear=None):
        self.cfg = cfg
        v = cfg["voz"]
        d = Path(carpeta or v.get("guardado", "data/reels_voz"))
        self.dir = d if d.is_absolute() else RAIZ / d
        self.dir.mkdir(parents=True, exist_ok=True)
        self.sr = int(v.get("sr", 24000))
        self.nombre = v["nombre"]
        self._crear = crear or (lambda: VozChatterbox(cfg))
        self._motor = None
        self.estado = {"guardadas_usadas": 0, "generadas": 0}

    def clave(self, texto: str) -> str:
        v = self.cfg["voz"]
        datos = {"texto": texto, "version": VERSION_VOZ_GUARDADA, "motor": v.get("motor"),
                 "referencia": Path(v["referencia"]).name, "expresividad": v.get("expresividad"),
                 "cfg": v.get("cfg"), "temperatura": v.get("temperatura"), "intentos": v.get("intentos"),
                 "aciertos_minimos": v.get("aciertos_minimos"), "cuantizar_t3": v.get("cuantizar_t3"),
                 "sr": self.sr}
        return hashlib.sha256(json.dumps(datos, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:32]

    def _rutas(self, texto: str):
        k = self.clave(texto)
        return self.dir / f"{k}.npy", self.dir / f"{k}.json"

    def tiene(self, texto: str) -> bool:
        a, j = self._rutas(texto)
        if a.is_file() and j.is_file():
            try:  # lo que se sigue usando (cierre, créditos) no vence
                os.utime(a)
                os.utime(j)
            except OSError:
                pass
            return True
        return False

    @property
    def tiempos(self) -> dict:
        t = dict(getattr(self._motor, "tiempos", None) or {})
        t.update(self.estado)
        return t

    def generar(self, texto: str) -> None:
        if self.tiene(texto):
            return
        if self._motor is None:
            self._motor = self._crear()
            if int(self._motor.sr) != self.sr:
                raise ErrorReel(f"Frecuencia de la voz inesperada: {self._motor.sr}")
        aciertos, x, rec = self._motor.crudo(texto, 1.0)
        a, j = self._rutas(texto)
        tmp = a.with_suffix(".tmp.npy")
        np.save(tmp, np.asarray(x, dtype=np.float32))
        tmp.replace(a)
        j.write_text(json.dumps({"texto": texto, "aciertos": round(float(aciertos), 3),
                                 "palabras": [[w, float(i), float(f)] for w, i, f in rec]}, ensure_ascii=False),
                     encoding="utf-8")
        self.estado["generadas"] += 1

    def sintetizar(self, texto: str, velocidad: float):
        if not self.tiene(texto):
            self.generar(texto)
        else:
            self.estado["guardadas_usadas"] += 1
        a, j = self._rutas(texto)
        x = np.load(a)
        rec = [tuple(p) for p in json.loads(j.read_text(encoding="utf-8"))["palabras"]]
        return x, alinear_palabras(texto.split(), rec, len(x) / self.sr)

    def limpiar(self, dias: float = 3.0) -> int:
        import time

        limite = time.time() - dias * 86400
        borrados = 0
        for f in self.dir.glob("*.*"):
            if f.stat().st_mtime < limite:
                f.unlink(missing_ok=True)
                borrados += 1
        return borrados


def frases_habladas(bloques: List[dict], cfg: dict) -> List[str]:
    """Textos exactos que se le piden a la voz para un guion (los mismos que usa locucion)."""
    pron = cfg["voz"].get("pronunciacion", {})
    return [" ".join(a_voz(w, pron) for w in frase.split()) for b in bloques for frase in b["frases"]]


def prelocutar(pedidos: List[dict], cfg: dict, voz: "VozGuardada", limite_s: float = 420.0,
               carga_maxima: Optional[float] = None) -> dict:
    """Genera por adelantado las frases que faltan de los guiones pedidos, de a una, hasta
    agotar el tiempo o si la carga del servidor sube. pedidos: [{"tipo", "historias": [Historia]}]."""
    import os
    import time

    inicio = time.time()
    pendientes = []
    for p in pedidos:
        if p["tipo"] == "fijas":  # frases que se repiten en todos los Reels (cierre, créditos de fuente)
            bloques = [{"historia": None, "frases": [f]} for f in p["frases"]]
        else:
            bloques = guion(p["historias"], p["tipo"], cfg)
        for t in frases_habladas(bloques, cfg):
            if t not in pendientes and not voz.tiene(t):
                pendientes.append(t)
    hechas, motivo = 0, "completo"
    for t in pendientes:
        if time.time() - inicio > limite_s:
            motivo = "tiempo"
            break
        if carga_maxima is not None and hasattr(os, "getloadavg") and os.getloadavg()[0] > carga_maxima:
            motivo = "carga alta"
            break
        voz.generar(t)
        hechas += 1
    return {"pendientes": len(pendientes), "generadas": hechas, "faltan": len(pendientes) - hechas,
            "motivo": motivo, "segundos": round(time.time() - inicio, 1)}


class VozArchivos:
    """Locución ya generada por el mismo motor fuera de esta máquina (prueba de
    voces): lee los WAV y las marcas de tiempo por palabra del JSON."""

    def __init__(self, ruta_json: Path):
        self.datos = json.loads(Path(ruta_json).read_text(encoding="utf-8"))
        self.dir = Path(ruta_json).parent
        self.sr = int(self.datos["sr"])
        self.nombre = self.datos.get("nombre") or f"Chatterbox Multilingual (MIT), voz {self.datos.get('voz', '')}"

    def sintetizar(self, texto: str, velocidad: float):
        import soundfile as sf

        f = next((f for f in self.datos["frases"] if f["hablado"] == texto), None)
        if f is None:
            raise ErrorReel(f"La locución externa no tiene la frase: {texto}")
        x, sr = sf.read(self.dir / f["wav"], dtype="float32")
        if sr != self.sr:
            raise ErrorReel("Frecuencia de muestreo inesperada en la locución externa.")
        return x, alinear_palabras(texto.split(), [tuple(p) for p in f["palabras"]], len(x) / sr)


def editar_silencios(x: np.ndarray, sr: int, tiempos: Optional[List[tuple]], cfg_voz: dict):
    """Edita los silencios de una frase sin tocar la voz: quita ruidos sueltos
    antes de la primera palabra y después de la última (respiraciones, soplidos)
    y acorta los silencios internos largos. Devuelve el audio y los tiempos de
    palabra corridos en consecuencia. No acelera ni corta palabras."""
    w = max(1, int(0.02 * sr))
    rms = np.sqrt(np.convolve(np.square(x), np.ones(w) / w, mode="same"))
    if len(x) == 0 or rms.max() <= 0:
        return x, tiempos
    db = 20 * np.log10(rms / rms.max() + 1e-9)
    voz_on = db > cfg_voz.get("umbral_silencio_db", -38.0)
    ini, fin = 0, len(x)
    idx = np.where(voz_on)[0]
    if len(idx):
        ini, fin = idx[0], idx[-1] + 1
    if tiempos:
        # lo que suena fuera de las palabras reconocidas es ruido de cola o de arranque
        ini = max(ini, int((tiempos[0][0] - 0.12) * sr))
        lim = int((tiempos[-1][1] + 0.25) * sr)
        cola = np.where(voz_on[:lim])[0]
        fin = min(fin, (cola[-1] + 1) if len(cola) else lim)
    ini = max(0, ini - int(0.03 * sr))
    fin = min(len(x), fin + int(0.08 * sr))
    # tramos de silencio interno largos -> se acortan
    maximo = cfg_voz.get("silencio_interno_max_s", 0.35)
    objetivo = cfg_voz.get("silencio_interno_s", 0.28)
    cortes = []  # (inicio_muestra, muestras_quitadas)
    k = ini
    while k < fin:
        if not voz_on[k]:
            j = k
            while j < fin and not voz_on[j]:
                j += 1
            largo = (j - k) / sr
            if largo > maximo and j < fin:
                quitar = int((largo - objetivo) * sr)
                cortes.append((k + int(objetivo * sr / 2), quitar))
            k = j
        else:
            k += 1
    partes, pos = [], ini
    fundido = int(0.008 * sr)
    for c, q in cortes:
        partes.append(x[pos:c].copy())
        pos = c + q
    partes.append(x[pos:fin].copy())
    for i in range(1, len(partes)):  # fundidos cortos en cada empalme
        if len(partes[i - 1]) > fundido and len(partes[i]) > fundido:
            partes[i - 1][-fundido:] *= np.linspace(1, 0, fundido)
            partes[i][:fundido] *= np.linspace(0, 1, fundido)
    y = np.concatenate(partes) if partes else x[ini:fin]
    f = min(len(y), int(0.03 * sr))
    if f:
        y[-f:] *= np.linspace(1, 0, f)

    def mapa(t: float) -> float:
        m = t * sr - ini
        for c, q in cortes:
            if t * sr >= c + q:
                m -= q
            elif t * sr > c:
                m -= t * sr - c
        return min(max(m, 0.0), len(y)) / sr

    nuevos = [(mapa(a), mapa(b)) for a, b in tiempos] if tiempos else tiempos
    return y, nuevos


def locucion(bloques: List[dict], cfg: dict, carpeta: Path, voz=None) -> Locucion:
    if voz is None:
        motor = cfg["voz"].get("motor", "kokoro")
        voz = VozChatterbox(cfg) if motor == "chatterbox" else _voz(cfg)
    sr = voz.sr
    velocidad = cfg["voz"].get("velocidad", cfg["voz"].get("kokoro", {}).get("velocidad", 1.0))
    pron = cfg["voz"].get("pronunciacion", {})
    pausa_frase = cfg["voz"]["pausa_frase_s"]
    pausa_bloque = cfg["voz"]["pausa_bloque_s"]
    partes: List[np.ndarray] = []
    palabras: List[Palabra] = []
    rangos = []
    t = 0.0
    sr_ref = None
    exactas = proporcionales = 0
    for bi, bloque in enumerate(bloques):
        inicio_bloque = t
        for fi, frase in enumerate(bloque["frases"]):
            visibles = frase.split()
            habladas = [a_voz(w, pron) for w in visibles]
            x, tiempos = voz.sintetizar(" ".join(habladas), velocidad)
            sr_ref = sr
            recortado, tiempos = editar_silencios(x, sr, tiempos, cfg["voz"])
            corte = 0
            dur = len(recortado) / sr
            n_habladas = [len(h.split()) for h in habladas]
            if tiempos is not None and len(tiempos) == sum(n_habladas):
                exactas += 1
                k = 0
                for w, n in zip(visibles, n_habladas):
                    a = tiempos[k][0] - corte / sr
                    b = tiempos[k + n - 1][1] - corte / sr
                    palabras.append(Palabra(w, t + max(0.0, a), t + min(dur, b), bi, fi))
                    k += n
            else:  # proporcional a la cantidad de letras habladas
                proporcionales += 1
                pesos = [max(1, len(re.sub(r"[^a-záéíóúüñ]", "", h.lower()))) for h in habladas]
                total = sum(pesos)
                acum = 0.0
                for w, p in zip(visibles, pesos):
                    a = acum / total * dur
                    acum += p
                    palabras.append(Palabra(w, t + a, t + acum / total * dur, bi, fi))
            partes.append(recortado)
            t += dur
            pausa = pausa_frase if fi < len(bloque["frases"]) - 1 else pausa_bloque
            partes.append(np.zeros(int(pausa * sr), dtype=np.float32))
            t += pausa
        rangos.append((inicio_bloque, t - pausa_bloque))
    audio = np.concatenate(partes)
    ruta = carpeta / "voz_cruda.wav"
    with wave.open(str(ruta), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr_ref)
        w.writeframes((np.clip(audio, -1, 1) * 32767).astype(np.int16).tobytes())
    return Locucion(ruta, len(audio) / sr_ref, palabras, rangos, exactas, proporcionales)


# ---------------------------------------------------------------- audio final

def _ff(args: list, limite: int = 900) -> None:
    r = subprocess.run(["ffmpeg", "-v", "error", "-y", *args], capture_output=True, text=True, timeout=limite)
    if r.returncode != 0:
        raise ErrorReel("ffmpeg: " + r.stderr.strip()[-400:])


def _leer_mono(ruta: Path, sr: int = SR) -> np.ndarray:
    r = subprocess.run(["ffmpeg", "-v", "error", "-i", str(ruta), "-ac", "1", "-ar", str(sr), "-f", "f32le", "-"],
                       capture_output=True, timeout=300)
    return np.frombuffer(r.stdout, dtype=np.float32).copy()


def mezclar_audio(loc: Locucion, trat: dict, cfg: dict, inicio_voz: float, duracion: float, carpeta: Path,
                  ambiente: Optional[list] = None) -> dict:
    """Voz procesada + cama musical atenuada bajo la voz + cortina. Devuelve rutas y mediciones."""
    m = cfg["mezcla"]
    voz = carpeta / "voz.wav"
    procesada = carpeta / "voz_procesada.wav"
    # dos pasadas: el filtro de sonoridad no debe ir en la misma cadena que el retardo (corre la voz)
    _ff(["-i", str(loc.ruta_wav), "-af",
         "highpass=f=85,lowpass=f=11000,equalizer=f=3200:t=q:w=1.2:g=2.5,equalizer=f=250:t=q:w=1:g=-2,"
         f"acompressor=threshold=-21dB:ratio=3:attack=8:release=120:makeup=3,loudnorm=I=-18:TP=-2:LRA=9,aresample={SR}",
         "-ac", "1", str(procesada)])
    _ff(["-i", str(procesada), "-af",
         f"adelay={int(inicio_voz * 1000)},apad=whole_dur={duracion:.3f},atrim=0:{duracion:.3f}",
         "-ac", "1", "-ar", str(SR), str(voz)])
    stems = {"voz": voz}
    if trat.get("cortina"):
        cortina = carpeta / "cortina.wav"
        _ff(["-i", str(DIR_ASSETS / "musica" / f"{trat['cortina']}.mp3"), "-af",
             f"volume={m['cortina_db']}dB,apad=whole_dur={duracion:.3f},atrim=0:{duracion:.3f},aresample={SR}",
             "-ac", "2", str(cortina)])
        stems["cortina"] = cortina
    if trat.get("pista"):
        cama = carpeta / "cama.wav"
        entra = m["cama_entra_s"]
        largo = duracion - entra
        _ff(["-stream_loop", "-1", "-i", str(DIR_ASSETS / "musica" / f"{trat['pista']}.mp3"), "-af",
             f"atrim=0:{largo:.3f},afade=t=in:st=0:d=0.6,afade=t=out:st={largo - m['cama_fundido_final_s']:.3f}:"
             f"d={m['cama_fundido_final_s']},volume={trat.get('nivel_db', m['cama_db'])}dB,"
             f"adelay={int(entra * 1000)}|{int(entra * 1000)},apad=whole_dur={duracion:.3f},aresample={SR}",
             "-ac", "2", str(cama)])
        # atenuación automática bajo la voz (sidechain)
        cama_d = carpeta / "cama_atenuada.wav"
        _ff(["-i", str(cama), "-i", str(voz), "-filter_complex",
             f"[1:a]asplit=1[sc];[0:a][sc]sidechaincompress=threshold={m['duck_umbral']}:ratio={m['duck_ratio']}:"
             f"attack=25:release=450:makeup=1[o]", "-map", "[o]", str(cama_d)])
        # identidad sonora: la cortina se oye plena en la apertura y en el cierre, y queda baja bajo la voz
        realce = float(trat.get("realce_cortina_db", m.get("realce_cortina_db", 0.0)))
        if realce:
            x = _leer_estereo(cama_d)
            t = np.arange(x.shape[0]) / SR
            fin_voz = inicio_voz + loc.duracion
            sube = np.clip((inicio_voz - 0.15 - t) / 0.6, 0, 1)            # baja antes de que hable
            vuelve = np.clip((t - (fin_voz + 0.15)) / 0.7, 0, 1)            # vuelve después de la última palabra
            ganancia = 10 ** (realce * np.maximum(sube, vuelve) / 20)
            _escribir_estereo(cama_d, x * ganancia[:, None])
        stems["cama"] = cama_d
    if ambiente:
        # sonido original de los videos reales, bajo y atenuado mientras se habla
        amb = carpeta / "ambiente.wav"
        entradas, partes = [], []
        for i, (ruta, desde, dur, en) in enumerate(ambiente):
            entradas += ["-ss", f"{desde:.3f}", "-t", f"{dur:.3f}", "-i", str(ruta)]
            partes.append(f"[{i}:a]aresample={SR},afade=t=in:d=0.3,afade=t=out:st={max(0.0, dur - 0.4):.3f}:d=0.4,"
                          f"adelay={int(en * 1000)}|{int(en * 1000)}[p{i}]")
        _ff([*entradas, "-filter_complex", ";".join(partes) + ";" + "".join(f"[p{i}]" for i in range(len(ambiente)))
             + f"amix=inputs={len(ambiente)}:normalize=0,volume={m['ambiente_db']}dB,apad=whole_dur={duracion:.3f},"
             f"atrim=0:{duracion:.3f}[a]", "-map", "[a]", "-ac", "2", "-ar", str(SR), str(amb)])
        amb_d = carpeta / "ambiente_atenuado.wav"
        _ff(["-i", str(amb), "-i", str(voz), "-filter_complex",
             f"[0:a][1:a]sidechaincompress=threshold={m['duck_umbral']}:ratio=8:attack=20:release=400[o]",
             "-map", "[o]", str(amb_d)])
        stems["ambiente"] = amb_d
    mezcla = carpeta / "mezcla.wav"
    entradas, etiquetas = [], []
    for i, (k, ruta) in enumerate(stems.items()):
        entradas += ["-i", str(ruta)]
        etiquetas.append(f"[{i}:a]")
    _ff([*entradas, "-filter_complex",
         f"{''.join(etiquetas)}amix=inputs={len(stems)}:normalize=0:duration=longest,"
         f"apad=whole_dur={duracion:.3f},atrim=0:{duracion:.3f},"
         f"loudnorm=I={m['lufs']}:TP=-1.5:LRA=11,aresample={SR}[a]",
         "-map", "[a]", "-ac", "2", "-ar", str(SR), str(mezcla)])
    medidas = medir_mezcla(stems, loc, inicio_voz)
    return {"mezcla": mezcla, "stems": stems, "medidas": medidas}


def _leer_estereo(ruta: Path) -> np.ndarray:
    r = subprocess.run(["ffmpeg", "-v", "error", "-i", str(ruta), "-ac", "2", "-ar", str(SR), "-f", "f32le", "-"],
                       capture_output=True, timeout=300)
    return np.frombuffer(r.stdout, dtype=np.float32).reshape(-1, 2).copy()


def _escribir_estereo(ruta: Path, x: np.ndarray) -> None:
    pico = float(np.abs(x).max()) if len(x) else 0.0
    if pico > 0.95:  # nunca saturar
        x = x * (0.95 / pico)
    with wave.open(str(ruta), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes((np.clip(x, -1, 1) * 32767).astype(np.int16).tobytes())


def _rms_db(x: np.ndarray) -> float:
    return float(20 * np.log10(np.sqrt(np.mean(np.square(x))) + 1e-9)) if len(x) else -120.0


def medir_mezcla(stems: dict, loc: Locucion, inicio_voz: float) -> dict:
    """Relación voz/música durante el habla (la música nunca debe tapar la voz)."""
    voz = _leer_mono(stems["voz"])
    musica = np.zeros_like(voz)
    if "cama" in stems:
        c = _leer_mono(stems["cama"])[: len(voz)]
        musica[: len(c)] += c
    mask = np.zeros(len(voz), dtype=bool)
    for p in loc.palabras:
        a, b = int((p.inicio + inicio_voz) * SR), int((p.fin + inicio_voz) * SR)
        mask[a:b] = True
    v_db = _rms_db(voz[mask])
    m_db = _rms_db(musica[mask]) if "cama" in stems else -120.0
    return {"voz_db": round(v_db, 1), "musica_bajo_voz_db": round(m_db, 1),
            "margen_voz_sobre_musica_db": round(v_db - m_db, 1)}


# ---------------------------------------------------------------- gráfica

_FUENTES = {}


def _f(peso: str, tam: int) -> ImageFont.FreeTypeFont:
    k = (peso, tam)
    if k not in _FUENTES:
        _FUENTES[k] = ImageFont.truetype(str(DIR_FUENTES / f"Montserrat-{peso}.ttf"), tam)
    return _FUENTES[k]


def _envolver(texto: str, fuente, ancho: int) -> List[str]:
    lineas, actual = [], ""
    for w in texto.split():
        prueba = (actual + " " + w).strip()
        if fuente.getlength(prueba) <= ancho or not actual:
            actual = prueba
        else:
            lineas.append(actual)
            actual = w
    if actual:
        lineas.append(actual)
    return lineas


def _ease(x: float) -> float:
    x = min(1.0, max(0.0, x))
    return 1 - (1 - x) ** 3


def _ease_io(x: float) -> float:
    x = min(1.0, max(0.0, x))
    return 3 * x * x - 2 * x * x * x


def _rrect(draw, caja, r, fill):
    draw.rounded_rectangle(caja, radius=r, fill=fill)


def icono(tipo: str, tam: int, color) -> Image.Image:
    """Íconos simples dibujados por código (sin recursos de terceros)."""
    s = 4
    im = Image.new("RGBA", (tam * s, tam * s), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    T = tam * s
    w = max(2, int(T * 0.075))
    if tipo == "calendario":
        d.rounded_rectangle((T * .14, T * .22, T * .86, T * .86), radius=T * .08, outline=color, width=w)
        d.rectangle((T * .14, T * .22, T * .86, T * .38), fill=color)
        for x in (.32, .68):
            d.rounded_rectangle((T * x - w / 2, T * .1, T * x + w / 2, T * .3), radius=w / 2, fill=color)
        for fx in (.3, .5, .7):
            for fy in (.52, .7):
                d.ellipse((T * fx - w * .7, T * fy - w * .7, T * fx + w * .7, T * fy + w * .7), fill=color)
    elif tipo == "ubicacion":
        d.ellipse((T * .22, T * .1, T * .78, T * .66), fill=color)
        d.polygon([(T * .26, T * .48), (T * .74, T * .48), (T * .5, T * .92)], fill=color)
        d.ellipse((T * .39, T * .27, T * .61, T * .49), fill=(0, 0, 0, 0))
    elif tipo == "cantidad":
        for fx in (.18, .5):
            for fy in (.18, .5):
                d.rounded_rectangle((T * fx, T * fy, T * fx + T * .28, T * fy + T * .28), radius=T * .05, fill=color)
    elif tipo == "reloj":
        d.ellipse((T * .12, T * .12, T * .88, T * .88), outline=color, width=w)
        d.line((T * .5, T * .5, T * .5, T * .26), fill=color, width=w)
        d.line((T * .5, T * .5, T * .68, T * .58), fill=color, width=w)
    else:  # dato
        d.ellipse((T * .14, T * .14, T * .86, T * .86), outline=color, width=w)
        d.rectangle((T * .46, T * .42, T * .54, T * .72), fill=color)
        d.ellipse((T * .45, T * .26, T * .55, T * .36), fill=color)
    return im.resize((tam, tam), Image.LANCZOS)


_MESES = "enero|febrero|marzo|abril|mayo|junio|julio|agosto|septiembre|setiembre|octubre|noviembre|diciembre"


def datos_clave(h: Historia, maximo: int = 3) -> List[dict]:
    """Datos visibles en tarjetas, extraídos literalmente del texto (fecha, lugar, cifra, hora)."""
    texto = " ".join(h.oraciones) or h.titulo
    datos: List[dict] = []
    m = re.search(rf"\b(\d{{1,2}})(?:\s*(?:,|y|al)\s*(?:el\s+)?(?:\w+\s+)?(\d{{1,2}}))?\s+de\s+({_MESES})\b", texto, re.I)
    if m:
        dias = m.group(1) + (f" y {m.group(2)}" if m.group(2) else "")
        datos.append({"icono": "calendario", "grande": f"{dias} de {m.group(3).lower()}", "chico": "FECHA",
                      "disparador": m.group(1)})
    m = re.search(r"\b(?:a las|desde las|hasta las)\s+(\d{1,2}(?::\d{2})?)\s*(?:h|hs|horas)?\b", texto, re.I)
    if m:
        datos.append({"icono": "reloj", "grande": m.group(1) + " h", "chico": "HORARIO", "disparador": m.group(1)})
    m = re.search(r"\b((?:la\s+)?(?:avenida|av\.|calle|ruta|plaza|barrio|parque|escuela|hospital|club)\s+"
                  r"(?:N\.º\s*\d+|[A-ZÁÉÍÓÚÑ0-9][\wáéíóúñ.]*)(?:\s+(?:de|del|N\.º)?\s*[A-ZÁÉÍÓÚÑ0-9][\wáéíóúñ.]*){0,2})", texto)
    if m:
        lugar = re.sub(r"^la\s+", "", m.group(1)).strip()
        lugar = lugar[0].upper() + lugar[1:]
        lugar = re.sub(r"\s+de\s+Libertador.*$", "", lugar)
        datos.append({"icono": "ubicacion", "grande": lugar, "chico": h.lugar.upper(),
                      "disparador": lugar.split()[-1]})
    m = re.search(r"\b((?:cerca de|unos|unas|más de|alrededor de)\s+)?(\d{1,3}(?:\.\d{3})*|\d+)\s+"
                  r"(puestos|personas|familias|vecinos|chicos|participantes|equipos|viviendas|cuadras|"
                  r"kilómetros|metros|feriantes|comercios|stands|alumnos|incidentes|trabajadores)\b", texto, re.I)
    if m:
        aprox = "≈ " if m.group(1) and re.match(r"(cerca|unos|unas|alrededor)", m.group(1), re.I) else (
            "+ de " if m.group(1) else "")
        datos.append({"icono": "cantidad", "grande": f"{aprox}{m.group(2)} {m.group(3).lower()}", "chico": "CIFRA",
                      "disparador": m.group(2)})
    return datos[:maximo]


@dataclass
class Escena:
    tipo: str           # apertura | historia | cierre
    inicio: float
    fin: float
    historia: Optional[int] = None
    extra: dict = field(default_factory=dict)


class Fondo:
    """Fondo animado: foto real con movimiento suave, o fondo gráfico de marca."""

    def __init__(self, foto: Optional[Path], acento, tema: str, semilla: int, video: Optional[Path] = None,
                 inicio: float = 0.0):
        self.acento = acento
        self.tema = tema
        self.rng = np.random.default_rng(semilla)
        self.foto = None
        self.lector = LectorVideo(video) if video else None
        self.inicio = inicio
        if self.lector:
            self.degrade = self._degrade()
        if foto and Path(foto).exists():
            im = Image.open(foto).convert("RGB")
            # cubrir 1080x1920 con margen para el movimiento
            esc = max(ANCHO * 1.12 / im.width, ALTO * 1.12 / im.height)
            self.foto = im.resize((int(im.width * esc), int(im.height * esc)), Image.LANCZOS)
            self.desenfoque = self.foto.filter(ImageFilter.GaussianBlur(30))
        base = np.zeros((ALTO, ANCHO, 3), dtype=np.float32)
        yy = np.linspace(0, 1, ALTO)[:, None]
        xx = np.linspace(0, 1, ANCHO)[None, :]
        c1 = np.array(CARBON_2, dtype=np.float32)
        c0 = np.array((10, 10, 12), dtype=np.float32)
        mezcla = np.clip(0.55 * yy + 0.25 * xx, 0, 1)[..., None]
        base[:] = c0 * mezcla + c1 * (1 - mezcla)
        r = np.sqrt((xx - .5) ** 2 + (yy - .45) ** 2)
        base *= (1 - 0.55 * np.clip(r - 0.25, 0, 1))[..., None]
        # textura diagonal muy tenue (identidad de marca)
        diag = ((np.arange(ANCHO)[None, :] + np.arange(ALTO)[:, None]) // 22) % 2
        base += diag[..., None].astype(np.float32) * 3.0
        self.base = base
        # Campos de luz precalculados (mismo resultado, mucho menos cálculo por cuadro):
        # el haz depende solo de x + 0,55·y (tabla 1D) y el brillo es separable en x e y.
        xs = np.arange(ANCHO, dtype=np.float32)
        ys = np.arange(ALTO, dtype=np.float32)
        self._xs, self._ys = xs, ys
        self._diag = np.rint(xs[None, :] + ys[:, None] * 0.55).astype(np.int32)
        self._diag_max = int(self._diag.max()) + 1
        if self.foto is not None and self.lector is None:
            self.degrade = self._degrade()
        n = 26 if tema == "festivo" else 16
        self.part = [{"x": self.rng.uniform(0, ANCHO), "y": self.rng.uniform(-ALTO, ALTO),
                      "v": self.rng.uniform(40, 110), "tam": self.rng.uniform(7, 16),
                      "giro": self.rng.uniform(0, 6.28), "col": [self.acento, BLANCO, GRIS][int(self.rng.integers(0, 3))],
                      "fase": self.rng.uniform(0, 6.28)} for _ in range(n)]

    @staticmethod
    def _degrade() -> Image.Image:
        capa = Image.new("RGBA", (ANCHO, ALTO), (0, 0, 0, 0))
        d = ImageDraw.Draw(capa)
        for i in range(360):
            d.line((0, i, ANCHO, i), fill=(0, 0, 0, int(170 * (1 - i / 360))))
        for i in range(900):
            d.line((0, ALTO - 900 + i, ANCHO, ALTO - 900 + i), fill=(8, 8, 8, int(235 * (i / 900) ** 0.8)))
        return capa

    @property
    def con_medios(self) -> bool:
        return self.lector is not None or self.foto is not None

    def cuadro(self, t: float, progreso: float) -> Image.Image:
        if self.lector is not None:
            im = self.lector.cuadro(max(0, int(round((t - self.inicio) * FPS))))
            return Image.alpha_composite(im.convert("RGBA"), self.degrade).convert("RGB")
        if self.foto is not None:
            fw, fh = self.foto.size
            z = 1.0 + 0.06 * progreso
            w, h = int(ANCHO * 1.06 / z * (fw / (ANCHO * 1.12))), int(ALTO * 1.06 / z * (fh / (ALTO * 1.12)))
            w, h = min(w, fw), min(h, fh)
            x = int((fw - w) * (0.35 + 0.3 * progreso))
            y = int((fh - h) * 0.45)
            im = self.foto.crop((x, y, x + w, y + h)).resize((ANCHO, ALTO), Image.BILINEAR)
            # degradés para leer el texto (precalculados una sola vez)
            return Image.alpha_composite(im.convert("RGBA"), self.degrade).convert("RGB")
        # fondo gráfico: haz de luz diagonal que se desplaza + partículas
        acento = np.array(self.acento, dtype=np.float32)
        pos = (t * 90) % (ANCHO + ALTO) - ALTO * 0.3
        tabla = np.exp(-((np.arange(self._diag_max, dtype=np.float32) - pos * 1.4) / 300.0) ** 2)
        banda = tabla[self._diag]
        # brillo cálido que respira detrás del titular (gaussiana separable: producto de x por y)
        cx, cy = ANCHO * (0.30 + 0.08 * math.sin(t * 0.35)), ALTO * (0.30 + 0.03 * math.cos(t * 0.27))
        gx = np.exp(-((self._xs - cx) / 520.0) ** 2)
        gy = np.exp(-((self._ys - cy) / 640.0) ** 2)
        k_brillo = np.float32(0.20 + 0.04 * math.sin(t * 1.1))
        luz = banda * np.float32(0.16)
        luz += np.outer(gy, gx) * k_brillo
        arr = self.base + luz[..., None] * acento
        np.clip(arr, 0, 255, out=arr)
        im = Image.fromarray(arr.astype(np.uint8))
        d = ImageDraw.Draw(im, "RGBA")
        for p in self.part:
            y = (p["y"] + p["v"] * t) % (ALTO + 40) - 20
            x = p["x"] + 18 * math.sin(t * 0.9 + p["fase"])
            a = 120 if self.tema == "festivo" else 50
            if self.tema == "festivo":
                ang = p["giro"] + t * 1.6
                dx, dy = p["tam"] * math.cos(ang), p["tam"] * 0.45 * math.sin(ang)
                d.polygon([(x - dx, y - dy), (x + dy, y - dx * 0.3), (x + dx, y + dy), (x - dy, y + dx * 0.3)],
                          fill=(*p["col"], a))
            else:
                r = p["tam"] * 0.6
                d.ellipse((x - r, y - r, x + r, y + r), fill=(*p["col"], a // 2))
        # marco fino de marca
        d.rectangle((40, 40, ANCHO - 40, ALTO - 40), outline=(*self.acento, 60), width=3)
        return im


class Grafica:
    def __init__(self, historias, trat, loc, escenas, cfg, inicio_voz, fecha_legible, tipo):
        self.h = historias
        self.trat = trat
        self.acento = trat["color"]
        self.loc = loc
        self.escenas = escenas
        self.cfg = cfg
        self.iv = inicio_voz
        self.fecha = fecha_legible
        self.tipo = tipo
        self.fondos = {}
        self.datos = {i: datos_clave(h) for i, h in enumerate(historias)}
        self.subs = self._armar_subtitulos()
        self.iconos = {k: icono(k, 64, self.acento) for k in ("calendario", "ubicacion", "cantidad", "reloj", "dato")}

    # ---- subtítulos: grupos de hasta 2 líneas cortas, siguiendo la voz
    def _armar_subtitulos(self):
        fuente = _f("Bold", 58)
        ancho = 840
        grupos, actual = [], []
        for p in self.loc.palabras:
            prueba = actual + [p]
            lineas = _envolver(" ".join(x.texto for x in prueba), fuente, ancho)
            corta = actual and (len(lineas) > 2 or p.frase != actual[-1].frase or p.bloque != actual[-1].bloque)
            if corta:
                grupos.append(actual)
                actual = [p]
            else:
                actual = prueba
                if re.search(r"[.,;:!?]$", p.texto) and len(actual) >= 4:
                    grupos.append(actual)
                    actual = []
        if actual:
            grupos.append(actual)
        subs = []
        for i, g in enumerate(grupos):
            fin = g[-1].fin + 0.25
            if i + 1 < len(grupos):
                fin = min(max(fin, g[-1].fin), grupos[i + 1][0].inicio)
            subs.append({"palabras": g, "inicio": g[0].inicio - 0.05, "fin": fin})
        return subs

    def _fondo(self, idx):
        if idx not in self.fondos:
            h = self.h[idx] if idx is not None else None
            foto = h.foto if h else None
            video = getattr(self, "videos_fondo", {}).get(idx)
            escena = next((e for e in self.escenas if e.tipo == "historia" and e.historia == idx), None)
            self.fondos[idx] = Fondo(None if video else foto, self.acento, self.trat["tema"],
                                     semilla=(h.id if h else 7), video=video,
                                     inicio=escena.inicio if escena else 0.0)
        return self.fondos[idx]

    def _logo(self, im, cx, cy, escala, alfa, progreso=1.0):
        capa = Image.new("RGBA", (ANCHO, ALTO), (0, 0, 0, 0))
        d = ImageDraw.Draw(capa)
        f = _f("ExtraBold", int(118 * escala))
        a1 = int(255 * alfa)
        x1 = cx - f.getlength("LEDESMA") / 2 - (1 - _ease(progreso * 1.6)) * 300
        x2 = cx - f.getlength("PARTICIPA") / 2 + (1 - _ease(progreso * 1.6 - 0.15)) * 300
        d.text((x1, cy - 130 * escala), "LEDESMA", font=f, fill=(*BLANCO, a1))
        d.text((x2, cy - 10 * escala), "PARTICIPA", font=f, fill=(*DORADO, a1))
        largo = int(620 * escala * _ease(progreso * 1.3 - 0.2))
        if largo > 0:
            d.rectangle((cx - largo / 2, cy + 128 * escala, cx + largo / 2, cy + 136 * escala), fill=(*self.acento, a1))
        return Image.alpha_composite(im, capa)

    def _apertura(self, t, e):
        p = (t - e.inicio) / (e.fin - e.inicio)
        fondo_h = self._fondo(e.historia)
        fondo = (fondo_h.cuadro(t, 0) if fondo_h.lector is None else Image.new("RGB", (ANCHO, ALTO), CARBON)).convert("RGBA")
        oscuro = Image.new("RGBA", (ANCHO, ALTO), (8, 8, 10, int(255 * (1 - 0.35 * p))))
        im = Image.alpha_composite(fondo, oscuro)
        d = ImageDraw.Draw(im)
        # marco que se dibuja desde las esquinas
        k = _ease(p * 1.5)
        m = 70
        d.line((m, m, m + (ANCHO - 2 * m) * k, m), fill=DORADO, width=5)
        d.line((ANCHO - m, ALTO - m, ANCHO - m - (ANCHO - 2 * m) * k, ALTO - m), fill=DORADO, width=5)
        d.line((m, m, m, m + (ALTO - 2 * m) * k), fill=DORADO, width=5)
        d.line((ANCHO - m, ALTO - m, ANCHO - m, ALTO - m - (ALTO - 2 * m) * k), fill=DORADO, width=5)
        im = self._logo(im, ANCHO / 2, ALTO / 2 - 40, 1.0, 1.0, p)
        rot = {"resumen": "EL DÍA EN LEDESMA PARTICIPA", "destacada": "NOTICIA DESTACADA",
               "urgente": "URGENTE"}[self.tipo]
        d = ImageDraw.Draw(im)
        f = _f("SemiBold", 40)
        a = int(255 * _ease(p * 2 - 0.8))
        capa = Image.new("RGBA", (ANCHO, ALTO), (0, 0, 0, 0))
        dc = ImageDraw.Draw(capa)
        w = f.getlength(rot)
        color = ROJO if self.tipo == "urgente" else self.acento
        dc.rounded_rectangle((ANCHO / 2 - w / 2 - 28, ALTO / 2 + 170, ANCHO / 2 + w / 2 + 28, ALTO / 2 + 236),
                             radius=12, fill=(*color, a))
        dc.text((ANCHO / 2 - w / 2, ALTO / 2 + 180), rot, font=f, fill=(*(BLANCO if self.tipo == "urgente" else CARBON), a))
        f2 = _f("Medium", 34)
        sub = "Libertador · Departamento Ledesma · Jujuy"
        dc.text((ANCHO / 2 - f2.getlength(sub) / 2, ALTO / 2 + 270), sub, font=f2, fill=(*GRIS, a))
        return Image.alpha_composite(im, capa)

    def _cierre(self, t, e):
        p = (t - e.inicio) / (e.fin - e.inicio)
        im = Image.new("RGBA", (ANCHO, ALTO), (*CARBON, 255))
        im = self._logo(im, ANCHO / 2, ALTO / 2 - 120, 1.0, 1.0, 0.4 + p)
        capa = Image.new("RGBA", (ANCHO, ALTO), (0, 0, 0, 0))
        d = ImageDraw.Draw(capa)
        a = int(255 * _ease(p * 3))
        f = _f("Bold", 48)
        s = "ledesmaparticipa.com.ar"
        d.text((ANCHO / 2 - f.getlength(s) / 2, ALTO / 2 + 90), s, font=f, fill=(*BLANCO, a))
        f2 = _f("Medium", 36)
        s2 = "Seguinos en Facebook e Instagram"
        d.text((ANCHO / 2 - f2.getlength(s2) / 2, ALTO / 2 + 165), s2, font=f2, fill=(*GRIS, a))
        fuentes = sorted({h.fuente for h in self.h})
        s3 = "Fuente: " + ", ".join(fuentes)
        f3 = _f("Medium", 30)
        lineas = _envolver(s3, f3, 900)
        for i, linea in enumerate(lineas):
            d.text((ANCHO / 2 - f3.getlength(linea) / 2, ALTO / 2 + 300 + i * 40), linea, font=f3, fill=(*GRIS, int(a * .8)))
        if self.trat.get("credito_musica"):
            f4 = _f("Medium", 24)
            for j, linea in enumerate(_envolver(self.trat["credito_musica"], f4, 900)):
                d.text((ANCHO / 2 - f4.getlength(linea) / 2, ALTO / 2 + 320 + len(lineas) * 40 + j * 32), linea,
                       font=f4, fill=(*GRIS, int(a * .7)))
        d.rectangle((70, 70, ANCHO - 70, ALTO - 70), outline=(*DORADO, a), width=4)
        return Image.alpha_composite(im, capa)

    def _historia(self, t, e):
        i = e.historia
        h = self.h[i]
        dur = e.fin - e.inicio
        p = (t - e.inicio) / dur
        im = self._fondo(i).cuadro(t, p).convert("RGBA")
        capa = Image.new("RGBA", (ANCHO, ALTO), (0, 0, 0, 0))
        d = ImageDraw.Draw(capa)
        lt = t - e.inicio
        con_foto = self._fondo(i).con_medios
        # cabecera: marca + territorio + fecha
        fm = _f("ExtraBold", 34)
        d.text((MARGEN, 112), "LEDESMA", font=fm, fill=BLANCO)
        d.text((MARGEN + fm.getlength("LEDESMA "), 112), "PARTICIPA", font=fm, fill=DORADO)
        ff = _f("SemiBold", 30)
        fecha = h.fecha or self.fecha
        d.text((ANCHO - MARGEN - ff.getlength(fecha), 116), fecha, font=ff, fill=GRIS)
        a = _ease(lt / 0.5)
        chip = h.lugar.upper()
        fc = _f("Bold", 34)
        wchip = fc.getlength(chip) + 92
        x0 = MARGEN - (1 - a) * 60
        d.rounded_rectangle((x0, 178, x0 + wchip, 236), radius=29, fill=(*self.acento, int(255 * a)))
        pin = self.iconos["ubicacion"].resize((34, 34))
        pin_oscuro = Image.new("RGBA", pin.size, (*CARBON, 255))
        pin_oscuro.putalpha(pin.getchannel("A"))
        capa.alpha_composite(pin_oscuro, (int(x0 + 22), 190))
        d.text((x0 + 66, 186), chip, font=fc, fill=(*CARBON, int(255 * a)))
        if self.tipo == "resumen":
            n = f"{i + 1} de {len(self.h)}"
            d.text((x0 + wchip + 24, 188), n, font=_f("Bold", 34), fill=(*BLANCO, int(255 * a)))
        # titular con aparición palabra por palabra
        if con_foto:
            # con fotos o video: titular arriba sobre una franja oscura; la toma queda libre en el centro
            ft = _f("ExtraBold", 60 if len(h.titulo) < 70 else 54)
            lineas = _envolver(h.titulo, ft, ANCHO - 2 * MARGEN)[:4]
            y = 278
            alto_t = len(lineas) * int(ft.size * 1.16) + 40
            d.rounded_rectangle((MARGEN - 24, y - 18, ANCHO - MARGEN + 24, y + alto_t), radius=22,
                                fill=(0, 0, 0, int(165 * _ease(lt / 0.4))))
        else:
            ft = _f("ExtraBold", 80 if len(h.titulo) < 70 else 68)
            lineas = _envolver(h.titulo, ft, ANCHO - 2 * MARGEN)[:5]
            y = 360
        k = 0
        for linea in lineas:
            x = MARGEN
            for w in linea.split():
                aw = _ease((lt - 0.15 - k * 0.06) / 0.35)
                if aw > 0:
                    d.text((x, y + (1 - aw) * 26), w, font=ft, fill=(*BLANCO, int(255 * aw)))
                x += ft.getlength(w + " ")
                k += 1
            y += int(ft.size * 1.16)
        barra = _ease((lt - 0.4) / 0.6)
        d.rectangle((MARGEN, y + 14, MARGEN + 180 * barra, y + 22), fill=self.acento)
        y_datos = y + 90
        # tarjetas de datos clave cuando la voz los nombra (sin foto)
        if not con_foto:
            palabras_h = [p_ for p_ in self.loc.palabras if self._bloque_de(p_) == i]
            for j, dato in enumerate(self.datos[i]):
                clave = _plano(dato["disparador"]).strip(".,;:")
                t_disp = next((p_.inicio + self.iv for p_ in palabras_h
                               if _plano(p_.texto).strip(".,;:!?¿¡\"“”()") == clave), None)
                if t_disp is None:
                    t_disp = e.inicio + 1.2 + j * 1.2
                ad = _ease((t - t_disp + 0.15) / 0.45)
                if ad <= 0:
                    continue
                yy = y_datos + j * 160
                xx = MARGEN - (1 - ad) * 80
                d.rounded_rectangle((xx, yy, xx + ANCHO - 2 * MARGEN, yy + 136), radius=24,
                                    fill=(12, 12, 12, int(170 * ad)), outline=(*self.acento, int(190 * ad)), width=3)
                ic = self.iconos[dato["icono"]].copy()
                ic.putalpha(ic.getchannel("A").point(lambda v: int(v * ad)))
                capa.alpha_composite(ic, (int(xx + 30), int(yy + 36)))
                d.text((xx + 124, yy + 18), dato["chico"], font=_f("SemiBold", 27), fill=(*self.acento, int(255 * ad)))
                fg = _f("Bold", 52)
                texto = dato["grande"]
                while fg.getlength(texto) > ANCHO - 2 * MARGEN - 150 and fg.size > 30:
                    fg = _f("Bold", fg.size - 2)
                d.text((xx + 124, yy + 54), texto, font=fg, fill=(*BLANCO, int(255 * ad)))
        # crédito de fuente
        fcr = _f("Medium", 28)
        d.text((MARGEN, 1560), f"Fuente: {h.fuente}", font=fcr, fill=(*GRIS, int(220 * a)))
        im = Image.alpha_composite(im, capa)
        if not con_foto:
            # acercamiento lento de cámara sobre la gráfica: nada queda quieto varios segundos
            z = 1.0 + 0.045 * _ease_io(p)
            w, hh = int(ANCHO / z), int(ALTO / z)
            x0, y0 = (ANCHO - w) // 2, int((ALTO - hh) * 0.42)
            im = im.crop((x0, y0, x0 + w, y0 + hh)).resize((ANCHO, ALTO), Image.BILINEAR)
        return self._subtitulos(im, t)

    def _bloque_de(self, palabra):
        """Índice de historia del bloque de una palabra (None para apertura/cierre del resumen)."""
        return self._mapa_bloques.get(palabra.bloque)

    def _subtitulos(self, im, t):
        tv = t - self.iv
        sub = next((s for s in self.subs if s["inicio"] <= tv < s["fin"]), None)
        if not sub:
            return im
        fuente = _f("Bold", 58)
        texto = " ".join(p.texto for p in sub["palabras"])
        lineas = _envolver(texto, fuente, 840)
        alto_l = 74
        h = len(lineas) * alto_l + 36
        y0 = 1470 - h
        capa = Image.new("RGBA", (ANCHO, ALTO), (0, 0, 0, 0))
        d = ImageDraw.Draw(capa)
        ancho_max = max(fuente.getlength(l_) for l_ in lineas)
        a = _ease((tv - sub["inicio"]) / 0.12)
        d.rounded_rectangle((MARGEN - 22, y0, MARGEN + ancho_max + 22, y0 + h), radius=20, fill=(0, 0, 0, int(175 * a)))
        k = 0
        palabras = sub["palabras"]
        for li, linea in enumerate(lineas):
            x = MARGEN
            for w in linea.split():
                p = palabras[k] if k < len(palabras) else None
                activa = p is not None and p.inicio <= tv < max(p.fin, p.inicio + 0.12)
                dicha = p is not None and tv >= p.fin
                color = self.acento if activa else (BLANCO if dicha or not p else (235, 235, 235))
                d.text((x, y0 + 16 + li * alto_l), w, font=fuente, fill=(*color, int(255 * a)))
                x += fuente.getlength(w + " ")
                k += 1
        return Image.alpha_composite(im, capa)

    def _progreso(self, im, t):
        d = ImageDraw.Draw(im)
        total = self.escenas[-1].fin
        d.rectangle((0, 0, ANCHO, 8), fill=(40, 40, 40))
        d.rectangle((0, 0, int(ANCHO * min(1.0, t / total)), 8), fill=self.acento)
        return im

    def cuadro(self, t: float) -> Image.Image:
        e = next((x for x in self.escenas if x.inicio <= t < x.fin), self.escenas[-1])
        if e.tipo == "apertura":
            im = self._apertura(t, e)
        elif e.tipo == "cierre":
            im = self._cierre(t, e)
        else:
            im = self._historia(t, e)
        # transición: fundido corto al entrar en cada escena
        trans = self.cfg["video"]["transicion_s"]
        idx = self.escenas.index(e)
        if idx > 0 and t - e.inicio < trans:
            previa = self.escenas[idx - 1]
            tp = previa.fin - 1e-3
            ant = {"apertura": self._apertura, "cierre": self._cierre, "historia": self._historia}[previa.tipo](tp, previa)
            im = Image.blend(ant.convert("RGB"), im.convert("RGB"), _ease_io((t - e.inicio) / trans))
        return self._progreso(im.convert("RGB"), t)


# ---------------------------------------------------------------- producción

def _escenas(loc: Locucion, bloques: List[dict], inicio_voz: float, cfg: dict, n_hist: int) -> List[Escena]:
    v = cfg["video"]
    escenas = [Escena("apertura", 0.0, v["apertura_s"], historia=0)]
    t = v["apertura_s"]
    rangos_hist = {}
    for bi, b in enumerate(bloques):
        if b["historia"] is not None:
            a, z = loc.bloques[bi]
            r = rangos_hist.setdefault(b["historia"], [a, z])
            r[1] = max(r[1], z)
    for i in range(n_hist):
        a, z = rangos_hist[i]
        fin = inicio_voz + z + 0.45
        if i + 1 < n_hist:
            fin = inicio_voz + rangos_hist[i + 1][0] - 0.05
        else:
            # la última historia se mantiene mientras se escucha el crédito de fuente
            fin = inicio_voz + loc.bloques[-1][0] - 0.1
        escenas.append(Escena("historia", t, fin, historia=i))
        t = fin
    escenas.append(Escena("cierre", t, inicio_voz + loc.duracion + v["cierre_extra_s"]))
    return escenas


_GRAFICA_HIJO = None
_TANDA = 12  # cuadros por pedido a cada proceso


def _render_tanda(desde: int, hasta: int) -> bytes:
    g = _GRAFICA_HIJO
    return b"".join(g.cuadro(k / FPS).tobytes() for k in range(desde, hasta))


def _cuadros(grafica: Grafica, n: int, procesos: int):
    """Cuadros en orden. Con varios procesos, cada uno dibuja tandas consecutivas
    (mismo resultado cuadro por cuadro, en una fracción del tiempo)."""
    import multiprocessing as mp

    if procesos <= 1 or n < _TANDA * 4 or "fork" not in mp.get_all_start_methods():
        for k in range(n):
            yield grafica.cuadro(k / FPS).tobytes()
        return
    global _GRAFICA_HIJO
    _GRAFICA_HIJO = grafica
    tandas = [(a, min(n, a + _TANDA)) for a in range(0, n, _TANDA)]
    from collections import deque

    try:
        with mp.get_context("fork").Pool(procesos) as pool:
            pendientes = deque()
            for rango in tandas:  # como máximo 2 tandas por proceso en memoria
                pendientes.append(pool.apply_async(_render_tanda, rango))
                if len(pendientes) >= procesos * 2:
                    yield pendientes.popleft().get(timeout=600)
            while pendientes:
                yield pendientes.popleft().get(timeout=600)
    finally:
        _GRAFICA_HIJO = None


def render_video(grafica: Grafica, duracion: float, audio: Path, salida: Path) -> None:
    n = int(math.ceil(duracion * FPS))
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{ANCHO}x{ALTO}",
           "-r", str(FPS), "-i", "-", "-i", str(audio), "-map", "0:v", "-map", "1:a",
           "-c:v", "libx264", "-preset", "medium", "-crf", "19", "-pix_fmt", "yuv420p", "-profile:v", "high",
           "-r", str(FPS), "-g", str(FPS * 2), "-c:a", "aac", "-b:a", "192k", "-ar", str(SR),
           "-shortest", "-movflags", "+faststart", str(salida)]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    procesos = max(1, int(grafica.cfg["video"].get("procesos_render", 1)))
    try:
        try:
            for datos in _cuadros(grafica, n, procesos):
                proc.stdin.write(datos)
            proc.stdin.close()
        except BrokenPipeError:
            raise ErrorReel("ffmpeg (video): " + proc.stderr.read().decode(errors="replace")[-400:])
        err = proc.stderr.read().decode(errors="replace")
        if proc.wait(timeout=600) != 0:
            raise ErrorReel("ffmpeg (video): " + err[-400:])
    finally:
        if proc.poll() is None:
            proc.kill()


def _probe(ruta: Path) -> dict:
    r = subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(ruta)],
                       capture_output=True, text=True, timeout=60)
    return json.loads(r.stdout or "{}")


def _lufs(ruta: Path) -> Optional[float]:
    r = subprocess.run(["ffmpeg", "-v", "info", "-i", str(ruta), "-af", "ebur128", "-f", "null", "-"],
                       capture_output=True, text=True, timeout=300)
    m = re.findall(r"I:\s+(-?[\d.]+) LUFS", r.stderr)
    return float(m[-1]) if m else None


def verificar(ruta: Path, tipo: str, cfg: dict, informe: dict) -> List[str]:
    """Control de calidad técnico. Devuelve la lista de problemas (vacía = aprobado)."""
    problemas = []
    info = _probe(ruta)
    v = next((s for s in info.get("streams", []) if s.get("codec_type") == "video"), None)
    a = next((s for s in info.get("streams", []) if s.get("codec_type") == "audio"), None)
    dur = float(info.get("format", {}).get("duration", 0))
    lo, hi = cfg["duracion"][tipo]
    if not v or (v.get("width"), v.get("height")) != (ANCHO, ALTO):
        problemas.append("formato de video distinto de 1080x1920")
    if v and v.get("pix_fmt") != "yuv420p":
        problemas.append("formato de color no compatible")
    if not a:
        problemas.append("sin pista de audio")
    if not lo <= dur <= hi:
        problemas.append(f"duración {dur:.1f} s fuera de {lo}-{hi} s")
    lufs = _lufs(ruta)
    if lufs is None or not -17.5 <= lufs <= -11.5:
        problemas.append(f"sonoridad fuera de rango ({lufs} LUFS)")
    med = informe["mezcla"]
    if informe["tratamiento"]["pista"] and med["margen_voz_sobre_musica_db"] < cfg["mezcla"]["margen_minimo_db"]:
        problemas.append(f"la música tapa la voz (margen {med['margen_voz_sobre_musica_db']} dB)")
    if informe["tratamiento"]["pista"] and med["margen_voz_sobre_musica_db"] > cfg["mezcla"]["margen_maximo_db"]:
        problemas.append(f"la música no se escucha (margen {med['margen_voz_sobre_musica_db']} dB)")
    total = informe["locucion"]["frases_exactas"] + informe["locucion"]["frases_proporcionales"]
    if total and informe["locucion"]["frases_exactas"] / total < 0.5:
        problemas.append("sincronía de subtítulos aproximada en la mayoría de las frases")
    informe["archivo"] = {"duracion_s": round(dur, 2), "lufs": lufs, "video": v and f"{v['width']}x{v['height']} "
                          f"{v.get('codec_name')} {v.get('r_frame_rate')}", "audio": a and f"{a.get('codec_name')} "
                          f"{a.get('sample_rate')} Hz {a.get('channels')} canales",
                          "bytes": int(info.get("format", {}).get("size", 0))}
    return problemas


def producir_reel(historias: Sequence[Historia], tipo: str, salida: Path, fecha_legible: str,
                  cfg: Optional[dict] = None, voz=None) -> dict:
    """Genera el Reel y devuelve un informe. Lanza ErrorReel si no pasa el control de calidad."""
    cfg = cfg or cargar_config()
    if not historias:
        raise ErrorReel("Sin noticias para el Reel.")
    salida = Path(salida)
    salida.parent.mkdir(parents=True, exist_ok=True)
    trat = tratamiento(historias, tipo, cfg)
    bloques = guion(historias, tipo, cfg)
    import time

    t_inicio = time.time()
    with tempfile.TemporaryDirectory() as tmp:
        carpeta = Path(tmp)
        if voz is None and cfg["voz"].get("motor", "kokoro") == "chatterbox":
            voz = VozGuardada(cfg) if cfg["voz"].get("guardado") else VozChatterbox(cfg)
        loc = locucion(bloques, cfg, carpeta, voz=voz)
        t_voz = time.time()
        inicio_voz = cfg["video"]["apertura_s"] - cfg["video"]["voz_anticipo_s"]
        duracion = inicio_voz + loc.duracion + cfg["video"]["cierre_extra_s"]
        escenas = _escenas(loc, bloques, inicio_voz, cfg, len(historias))
        # fondos con fotos y videos reales del hecho (solo material con permiso)
        videos_fondo, ambiente, tomas = {}, [], {}
        for e in escenas:
            if e.tipo != "historia":
                continue
            h = historias[e.historia]
            material = list(h.material)
            if h.foto and Path(h.foto).exists():
                material.append(Material("foto", Path(h.foto), permiso="regla de imágenes del medio"))
            if not any(m.tipo == "video" for m in material) and len(material) <= 1:
                continue  # una sola foto: la mueve el fondo clásico, más liviano
            armado = armar_fondo_medios(material, e.fin - e.inicio + cfg["video"]["transicion_s"],
                                        carpeta / f"fondo_{e.historia}.mp4", cfg)
            videos_fondo[e.historia] = armado["video"]
            tomas[h.id] = armado["tomas"]
            ambiente += [(r, desde, d, e.inicio + en) for r, desde, d, en in armado["ambiente"]]
        audio = mezclar_audio(loc, trat, cfg, inicio_voz, duracion, carpeta, ambiente=ambiente)
        grafica = Grafica(list(historias), trat, loc, escenas, cfg, inicio_voz, fecha_legible, tipo)
        grafica._mapa_bloques = {bi: b["historia"] for bi, b in enumerate(bloques)}
        grafica.videos_fondo = videos_fondo
        t_mezcla = time.time()
        try:
            render_video(grafica, duracion, audio["mezcla"], salida)
        finally:
            for f in grafica.fondos.values():
                if f.lector:
                    f.lector.cerrar()
        informe = {
            "tipo": tipo,
            "noticias": [h.id for h in historias],
            "tratamiento": {k: trat.get(k) for k in ("tema", "pista", "cortina", "credito_musica")},
            "guion": [f for b in bloques for f in b["frases"]],
            "locucion": {"duracion_s": round(loc.duracion, 2), "palabras": len(loc.palabras),
                         "frases_exactas": loc.alineacion_exacta, "frases_proporcionales": loc.alineacion_proporcional,
                         "voz": getattr(voz, "nombre", None) or cfg["voz"]["nombre"]},
            "mezcla": audio["medidas"],
            "escenas": [(e.tipo, round(e.inicio, 2), round(e.fin, 2)) for e in escenas],
            "subtitulos": len(grafica.subs),
            "tomas_reales": tomas,
            "sonido_ambiente": len(ambiente),
        }
        t_video = time.time()
        informe["tiempos"] = {"locucion_s": round(t_voz - t_inicio, 1), "mezcla_s": round(t_mezcla - t_voz, 1),
                              "video_s": round(t_video - t_mezcla, 1),
                              **{k: (round(v, 1) if isinstance(v, float) else v)
                                 for k, v in (getattr(voz, "tiempos", None) or {}).items()}}
    problemas = verificar(salida, tipo, cfg, informe)
    informe["problemas"] = problemas
    informe["tiempos"]["total_s"] = round(time.time() - t_inicio, 1)
    if problemas:
        raise ErrorReel("Control de calidad: " + "; ".join(problemas))
    return informe
