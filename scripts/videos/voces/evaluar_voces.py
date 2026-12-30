"""Evaluación de voces gratuitas en español argentino para los Reels (30/12/2026).

Corre en GitHub Actions (necesita bajar modelos de Hugging Face y OpenSLR).
No publica nada. Pasos:
  1. Referencias argentinas: hablantes del corpus OpenSLR 61 (español
     argentino, grabado para tecnologías de voz, CC BY-SA 4.0). Se eligen las
     grabaciones más limpias por puntaje UTMOS.
  2. Chatterbox Multilingual (Resemble AI, licencia MIT) clona cada
     referencia y lee un texto de prueba con localidades del departamento.
  3. Se mide naturalidad (UTMOS, 1 a 5) e inteligibilidad (Whisper: tasa de
     error de palabras) también para las voces ya probadas (Kokoro, Piper).
  4. Con la mejor voz femenina y la mejor masculina se lee el guion del Reel
     de demostración, frase por frase, con marcas de tiempo por palabra.

Salida (en --salida): resultados.json, prueba_<voz>.wav, guion_<voz>_<n>.wav,
guion_<voz>.json y las referencias usadas.
"""
import argparse
import json
import random
import re
import subprocess
import time
import unicodedata
import zipfile
from pathlib import Path

import numpy as np
import soundfile as sf

TEXTO_PRUEBA = ("La Feria de Juguetes por el Día de Reyes será el martes cinco y el miércoles seis de enero. "
                "Habrá puestos en Libertador General San Martín, Calilegua, Fraile Pintado y todo el departamento Ledesma.")
SLR = {"femenina": "es_ar_female.zip", "masculina": "es_ar_male.zip"}
ESPEJOS = ["https://www.openslr.org/resources/61/", "https://us.openslr.org/resources/61/",
           "https://openslr.trmal.net/resources/61/"]


def bajar(nombre: str, destino: Path) -> Path:
    ruta = destino / nombre
    if ruta.exists():
        return ruta
    for espejo in ESPEJOS:
        r = subprocess.run(["curl", "-sfL", "--retry", "3", "-o", str(ruta), espejo + nombre])
        if r.returncode == 0 and ruta.stat().st_size > 1_000_000:
            return ruta
    raise RuntimeError(f"No se pudo bajar {nombre}")


def plano(t: str) -> str:
    t = unicodedata.normalize("NFKD", t.lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9ñ ]+", " ", t)


NUM = {"5": "cinco", "6": "seis", "150": "ciento cincuenta"}


def normal(t: str) -> list:
    t = plano(t)
    for k, v in NUM.items():
        t = re.sub(rf"\b{k}\b", v, t)
    return t.split()


def wer(ref: str, hyp: str) -> float:
    r, h = normal(ref), normal(hyp)
    d = np.zeros((len(r) + 1, len(h) + 1), dtype=int)
    d[:, 0] = range(len(r) + 1)
    d[0, :] = range(len(h) + 1)
    for i in range(1, len(r) + 1):
        for j in range(1, len(h) + 1):
            d[i, j] = min(d[i - 1, j] + 1, d[i, j - 1] + 1, d[i - 1, j - 1] + (r[i - 1] != h[j - 1]))
    return float(d[-1, -1] / max(1, len(r)))


class Jueces:
    def __init__(self):
        import torch
        from faster_whisper import WhisperModel

        self.torch = torch
        self.mos = torch.hub.load("tarepan/SpeechMOS:v1.2.0", "utmos22_strong", trust_repo=True, skip_validation=True)
        self.asr = WhisperModel("small", device="cpu", compute_type="int8")

    def utmos(self, x: np.ndarray, sr: int) -> float:
        import librosa

        y = librosa.resample(x.astype(np.float32), orig_sr=sr, target_sr=16000)
        with self.torch.no_grad():
            return float(self.mos(self.torch.from_numpy(y)[None, :], 16000).item())

    def transcribir(self, ruta: Path, palabras: bool = False):
        segs, _ = self.asr.transcribe(str(ruta), language="es", beam_size=5, word_timestamps=palabras,
                                      vad_filter=False)
        segs = list(segs)
        texto = " ".join(s.text.strip() for s in segs)
        if not palabras:
            return texto
        return texto, [(w.word.strip(), round(w.start, 3), round(w.end, 3)) for s in segs for w in (s.words or [])]


def referencias(trabajo: Path, jueces: Jueces, por_genero: int, salida: Path) -> dict:
    import librosa

    elegidas = {}
    for genero, zipname in SLR.items():
        z = zipfile.ZipFile(bajar(zipname, trabajo))
        wavs = [n for n in z.namelist() if n.endswith(".wav")]
        por_hablante = {}
        for n in wavs:
            hablante = Path(n).stem.split("_")[1]
            por_hablante.setdefault(hablante, []).append(n)
        rng = random.Random(61)
        candidatos = [h for h, ns in por_hablante.items() if len(ns) >= 15]
        rng.shuffle(candidatos)
        puntajes = []
        for h in candidatos[:10]:
            partes, total = [], 0.0
            for n in sorted(por_hablante[h])[:12]:
                x, sr = sf.read(z.open(n))
                x = x.astype(np.float32)
                if x.ndim > 1:
                    x = x.mean(axis=1)
                x = librosa.resample(x, orig_sr=sr, target_sr=24000)
                x, _ = librosa.effects.trim(x, top_db=35)
                d = len(x) / 24000
                if 2.5 <= d <= 7.0:
                    partes += [x, np.zeros(int(0.3 * 24000), dtype=np.float32)]
                    total += d + 0.3
                if total >= 11:
                    break
            if total < 8:
                continue
            ref = np.concatenate(partes)
            ref = ref / (np.abs(ref).max() + 1e-6) * 0.9
            puntajes.append((jueces.utmos(ref, 24000), h, ref))
        puntajes.sort(key=lambda p: -p[0])
        for mos, h, ref in puntajes[:por_genero]:
            clave = f"{'f' if genero == 'femenina' else 'm'}{h}"
            ruta = salida / f"referencia_{clave}.wav"
            sf.write(ruta, ref, 24000)
            elegidas[clave] = {"genero": genero, "hablante_slr61": h, "utmos_referencia": round(mos, 3), "ruta": ruta}
            print("referencia", clave, round(mos, 3), flush=True)
    return elegidas


def chatterbox():
    import torch
    from chatterbox.mtl_tts import ChatterboxMultilingualTTS

    torch.set_num_threads(4)
    return ChatterboxMultilingualTTS.from_pretrained(device="cpu")


def hablar(modelo, texto: str, ref: Path, exag: float, cfg: float) -> np.ndarray:
    wav = modelo.generate(texto, language_id="es", audio_prompt_path=str(ref), exaggeration=exag, cfg_weight=cfg,
                          temperature=0.7)
    return wav.squeeze(0).numpy().astype(np.float32)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--salida", required=True)
    ap.add_argument("--guion", required=True)
    ap.add_argument("--trabajo", default="/tmp/voces")
    ap.add_argument("--por-genero", type=int, default=3)
    a = ap.parse_args()
    salida, trabajo = Path(a.salida), Path(a.trabajo)
    salida.mkdir(parents=True, exist_ok=True)
    trabajo.mkdir(parents=True, exist_ok=True)
    resultados = {"texto_prueba": TEXTO_PRUEBA, "candidatas": {}, "inicio": time.time()}

    jueces = Jueces()
    refs = referencias(trabajo, jueces, a.por_genero, salida)
    modelo = chatterbox()
    sr = modelo.sr
    for clave, info in refs.items():
        for exag, cfgw in ((0.5, 0.5),):
            nombre = f"chatterbox_{clave}"
            t0 = time.time()
            try:
                x = hablar(modelo, TEXTO_PRUEBA, info["ruta"], exag, cfgw)
            except Exception as e:  # una voz que falla no frena la evaluación
                resultados["candidatas"][nombre] = {"error": str(e)[:300]}
                continue
            ruta = salida / f"prueba_{nombre}.wav"
            sf.write(ruta, x, sr)
            texto = jueces.transcribir(ruta)
            resultados["candidatas"][nombre] = {
                "motor": "Chatterbox Multilingual (MIT)", "genero": info["genero"],
                "referencia": info["hablante_slr61"], "utmos_referencia": info["utmos_referencia"],
                "utmos": round(jueces.utmos(x, sr), 3), "wer": round(wer(TEXTO_PRUEBA, texto), 3),
                "transcripcion": texto, "duracion_s": round(len(x) / sr, 2), "segundos_calculo": round(time.time() - t0, 1),
            }
            print(nombre, resultados["candidatas"][nombre], flush=True)
            (salida / "resultados.json").write_text(json.dumps(resultados, ensure_ascii=False, indent=1, default=str))

    # voces ya probadas, para comparar con la misma vara
    for nombre, ruta in (("kokoro_ef_dora", Path("/tmp/kokoro_prueba.wav")), ("piper_es_AR_daniela", Path("/tmp/piper_prueba.wav"))):
        if ruta.exists():
            x, srb = sf.read(ruta)
            texto = jueces.transcribir(ruta)
            resultados["candidatas"][nombre] = {"motor": nombre, "utmos": round(jueces.utmos(x.astype(np.float32), srb), 3),
                                                "wer": round(wer(TEXTO_PRUEBA, texto), 3), "transcripcion": texto}

    def puntaje(r):
        return r["utmos"] - 4.0 * r["wer"]

    mejores = {}
    for nombre, r in resultados["candidatas"].items():
        if not nombre.startswith("chatterbox") or "error" in r:
            continue
        g = r["genero"]
        if g not in mejores or puntaje(r) > puntaje(resultados["candidatas"][mejores[g]]):
            mejores[g] = nombre
    resultados["mejores"] = mejores

    guion = json.loads(Path(a.guion).read_text(encoding="utf-8"))
    for genero, nombre in mejores.items():
        clave = nombre.replace("chatterbox_", "")
        ref = refs[clave]["ruta"]
        frases = []
        for i, f in enumerate(guion["frases"]):
            exag = f.get("expresividad", 0.55)
            x = None
            # hasta 3 intentos por frase: se queda con la que Whisper entiende mejor
            intentos = []
            for semilla in range(3):
                import torch

                torch.manual_seed(1000 + semilla)
                y = hablar(modelo, f["hablado"], ref, exag, 0.5)
                tmp = salida / f"_tmp.wav"
                sf.write(tmp, y, sr)
                t = jueces.transcribir(tmp)
                intentos.append((wer(f["hablado"], t), -jueces.utmos(y, sr), y))
                if intentos[-1][0] == 0:
                    break
            intentos.sort(key=lambda z: (z[0], z[1]))
            x = intentos[0][2]
            ruta = salida / f"guion_{nombre}_{i}.wav"
            sf.write(ruta, x, sr)
            texto, palabras = jueces.transcribir(ruta, palabras=True)
            frases.append({"texto": f["texto"], "hablado": f["hablado"], "wav": ruta.name, "transcripcion": texto,
                           "palabras": palabras, "wer": round(intentos[0][0], 3), "utmos": round(-intentos[0][1], 3)})
            print(nombre, i, frases[-1]["wer"], frases[-1]["utmos"], texto, flush=True)
        (salida / f"guion_{nombre}.json").write_text(json.dumps({"voz": nombre, "sr": sr, "frases": frases},
                                                                 ensure_ascii=False, indent=1))
    (salida / "_tmp.wav").unlink(missing_ok=True)
    resultados["fin"] = time.time()
    (salida / "resultados.json").write_text(json.dumps(resultados, ensure_ascii=False, indent=1, default=str))


if __name__ == "__main__":
    main()
