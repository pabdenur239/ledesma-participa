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
import random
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
    return t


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

    @classmethod
    def palabras(cls, x: np.ndarray, sr: int, modelo: str = "small") -> List[tuple]:
        from faster_whisper import WhisperModel
        import librosa

        if cls._modelo is None:
            cls._modelo = WhisperModel(modelo, device="cpu", compute_type="int8", cpu_threads=2)
        y = librosa.resample(x.astype(np.float32), orig_sr=sr, target_sr=16000)
        segs, _ = cls._modelo.transcribe(y, language="es", beam_size=5, word_timestamps=True)
        return [(w.word.strip(), w.start, w.end) for s in segs for w in (s.words or [])]


class VozChatterbox:
    """Chatterbox Multilingual (Resemble AI, licencia MIT), local y gratuita.
    Clona la voz de una grabación de referencia (con consentimiento o de un
    corpus libre) y habla en español con ese acento. Las marcas por palabra se
    obtienen alineando con Whisper (local)."""

    def __init__(self, cfg: dict):
        import torch
        from chatterbox.mtl_tts import ChatterboxMultilingualTTS

        v = cfg["voz"]
        torch.set_num_threads(int(v.get("hilos", 2)))  # NEXORA tiene prioridad en el servidor
        self.modelo = ChatterboxMultilingualTTS.from_pretrained(device="cpu")
        ref = Path(v["referencia"])
        self.referencia = ref if ref.is_absolute() else RAIZ / ref
        if not self.referencia.exists():
            raise ErrorReel(f"Falta la grabación de referencia de la voz: {self.referencia}")
        self.cfg = v
        self.sr = self.modelo.sr
        self.expresividad = v.get("expresividad", 0.55)
        self.nombre = v["nombre"]

    def sintetizar(self, texto: str, velocidad: float):
        import torch

        mejor = None
        for intento in range(int(self.cfg.get("intentos", 2))):
            torch.manual_seed(1000 + intento)
            wav = self.modelo.generate(texto, language_id="es", audio_prompt_path=str(self.referencia),
                                       exaggeration=self.expresividad, cfg_weight=self.cfg.get("cfg", 0.5),
                                       temperature=self.cfg.get("temperatura", 0.7))
            x = wav.squeeze(0).numpy().astype(np.float32)
            rec = _Alineador.palabras(x, self.sr)
            palabras = texto.split()
            tokens_rec = {_norm_token(w) for w, _, _ in rec}
            aciertos = sum(1 for w in palabras if _norm_token(w) in tokens_rec) / max(1, len(palabras))
            if mejor is None or aciertos > mejor[0]:
                mejor = (aciertos, x, rec)
            if aciertos >= 0.95:
                break
        _, x, rec = mejor
        return x, alinear_palabras(texto.split(), rec, len(x) / self.sr)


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
            recortado, corte = _recortar_silencio(x, sr)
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


def mezclar_audio(loc: Locucion, trat: dict, cfg: dict, inicio_voz: float, duracion: float, carpeta: Path) -> dict:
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
        stems["cama"] = cama_d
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

    def __init__(self, foto: Optional[Path], acento, tema: str, semilla: int):
        self.acento = acento
        self.tema = tema
        self.rng = np.random.default_rng(semilla)
        self.foto = None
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
        self._xx, self._yy = np.meshgrid(np.arange(ANCHO, dtype=np.float32), np.arange(ALTO, dtype=np.float32))
        n = 26 if tema == "festivo" else 16
        self.part = [{"x": self.rng.uniform(0, ANCHO), "y": self.rng.uniform(-ALTO, ALTO),
                      "v": self.rng.uniform(40, 110), "tam": self.rng.uniform(7, 16),
                      "giro": self.rng.uniform(0, 6.28), "col": [self.acento, BLANCO, GRIS][int(self.rng.integers(0, 3))],
                      "fase": self.rng.uniform(0, 6.28)} for _ in range(n)]

    def cuadro(self, t: float, progreso: float) -> Image.Image:
        if self.foto is not None:
            fw, fh = self.foto.size
            z = 1.0 + 0.06 * progreso
            w, h = int(ANCHO * 1.06 / z * (fw / (ANCHO * 1.12))), int(ALTO * 1.06 / z * (fh / (ALTO * 1.12)))
            w, h = min(w, fw), min(h, fh)
            x = int((fw - w) * (0.35 + 0.3 * progreso))
            y = int((fh - h) * 0.45)
            im = self.foto.crop((x, y, x + w, y + h)).resize((ANCHO, ALTO), Image.BILINEAR)
            # degradés para leer el texto
            capa = Image.new("RGBA", (ANCHO, ALTO), (0, 0, 0, 0))
            d = ImageDraw.Draw(capa)
            for i in range(360):
                d.line((0, i, ANCHO, i), fill=(0, 0, 0, int(170 * (1 - i / 360))))
            for i in range(900):
                d.line((0, ALTO - 900 + i, ANCHO, ALTO - 900 + i), fill=(8, 8, 8, int(235 * (i / 900) ** 0.8)))
            im = Image.alpha_composite(im.convert("RGBA"), capa).convert("RGB")
            return im
        # fondo gráfico: haz de luz diagonal que se desplaza + partículas
        arr = self.base.copy()
        pos = (t * 90) % (ANCHO + ALTO) - ALTO * 0.3
        banda = np.exp(-(((self._xx + self._yy * 0.55) - pos * 1.4) / 300.0) ** 2)
        arr += banda[..., None] * np.array(self.acento, dtype=np.float32) * 0.16
        # brillo cálido que respira detrás del titular
        cx, cy = ANCHO * (0.30 + 0.08 * math.sin(t * 0.35)), ALTO * (0.30 + 0.03 * math.cos(t * 0.27))
        brillo = np.exp(-(((self._xx - cx) / 520.0) ** 2 + ((self._yy - cy) / 640.0) ** 2))
        arr += brillo[..., None] * np.array(self.acento, dtype=np.float32) * (0.20 + 0.04 * math.sin(t * 1.1))
        im = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8))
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
            self.fondos[idx] = Fondo(foto, self.acento, self.trat["tema"], semilla=(h.id if h else 7))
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
        fondo = self._fondo(e.historia).cuadro(t, 0).convert("RGBA")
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
        for i, linea in enumerate(_envolver(s3, f3, 900)):
            d.text((ANCHO / 2 - f3.getlength(linea) / 2, ALTO / 2 + 300 + i * 40), linea, font=f3, fill=(*GRIS, int(a * .8)))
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
        con_foto = self._fondo(i).foto is not None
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
        ft = _f("ExtraBold", 80 if len(h.titulo) < 70 else 68)
        lineas = _envolver(h.titulo, ft, ANCHO - 2 * MARGEN)[:5]
        y = 1010 if con_foto else 360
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


def render_video(grafica: Grafica, duracion: float, audio: Path, salida: Path) -> None:
    n = int(math.ceil(duracion * FPS))
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{ANCHO}x{ALTO}",
           "-r", str(FPS), "-i", "-", "-i", str(audio), "-map", "0:v", "-map", "1:a",
           "-c:v", "libx264", "-preset", "medium", "-crf", "19", "-pix_fmt", "yuv420p", "-profile:v", "high",
           "-r", str(FPS), "-g", str(FPS * 2), "-c:a", "aac", "-b:a", "192k", "-ar", str(SR),
           "-shortest", "-movflags", "+faststart", str(salida)]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        try:
            for k in range(n):
                proc.stdin.write(grafica.cuadro(k / FPS).tobytes())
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
    with tempfile.TemporaryDirectory() as tmp:
        carpeta = Path(tmp)
        loc = locucion(bloques, cfg, carpeta, voz=voz)
        inicio_voz = cfg["video"]["apertura_s"] - cfg["video"]["voz_anticipo_s"]
        duracion = inicio_voz + loc.duracion + cfg["video"]["cierre_extra_s"]
        audio = mezclar_audio(loc, trat, cfg, inicio_voz, duracion, carpeta)
        escenas = _escenas(loc, bloques, inicio_voz, cfg, len(historias))
        grafica = Grafica(list(historias), trat, loc, escenas, cfg, inicio_voz, fecha_legible, tipo)
        grafica._mapa_bloques = {bi: b["historia"] for bi, b in enumerate(bloques)}
        render_video(grafica, duracion, audio["mezcla"], salida)
        informe = {
            "tipo": tipo,
            "noticias": [h.id for h in historias],
            "tratamiento": {k: trat[k] for k in ("tema", "pista", "cortina")},
            "guion": [f for b in bloques for f in b["frases"]],
            "locucion": {"duracion_s": round(loc.duracion, 2), "palabras": len(loc.palabras),
                         "frases_exactas": loc.alineacion_exacta, "frases_proporcionales": loc.alineacion_proporcional,
                         "voz": getattr(voz, "nombre", None) or cfg["voz"]["nombre"]},
            "mezcla": audio["medidas"],
            "escenas": [(e.tipo, round(e.inicio, 2), round(e.fin, 2)) for e in escenas],
            "subtitulos": len(grafica.subs),
        }
    problemas = verificar(salida, tipo, cfg, informe)
    informe["problemas"] = problemas
    if problemas:
        raise ErrorReel("Control de calidad: " + "; ".join(problemas))
    return informe
