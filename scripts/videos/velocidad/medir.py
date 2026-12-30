"""Medición de velocidad de producción de Reels (solo rama de prueba; no publica nada).

    python scripts/videos/velocidad/medir.py <variante> <tipo> <salida_dir> <noticia.json> [<noticia.json> ...]

variante: antes (código en producción hasta hoy), nuevo, nuevo_int8.
Deja <salida_dir>/<variante>_<tipo>.json con tiempos, naturalidad (UTMOS) y
transcripción por frase, y el MP4 al lado.
"""
import importlib.util
import json
import os
import platform
import re
import subprocess
import sys
import time
import unicodedata
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(RAIZ))
sys.path.insert(0, str(RAIZ / "scripts" / "videos"))

import numpy as np  # noqa: E402

from demo_reel_noticiero import historia_desde_api  # noqa: E402


def plano(t):
    t = unicodedata.normalize("NFKD", t.lower())
    return re.sub(r"[^a-z0-9ñ ]", " ", "".join(c for c in t if not unicodedata.combining(c))).split()


def wer(ref, hyp):
    r, h = plano(ref), plano(hyp)
    d = np.zeros((len(r) + 1, len(h) + 1), dtype=int)
    d[:, 0] = range(len(r) + 1)
    d[0, :] = range(len(h) + 1)
    for i in range(1, len(r) + 1):
        for j in range(1, len(h) + 1):
            d[i, j] = min(d[i - 1, j] + 1, d[i, j - 1] + 1, d[i - 1, j - 1] + (r[i - 1] != h[j - 1]))
    return float(d[-1, -1] / max(1, len(r)))


def main():
    variante, tipo, salida = sys.argv[1], sys.argv[2], Path(sys.argv[3])
    salida.mkdir(parents=True, exist_ok=True)
    historias = [historia_desde_api(json.loads(Path(p).read_text(encoding="utf-8"))) for p in sys.argv[4:]]
    if variante == "antes":
        spec = importlib.util.spec_from_file_location("motor_noticias.reels_noticiero_antes",
                                                      RAIZ / "motor_noticias" / "reels_noticiero_antes.py")
        rn = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = rn
        spec.loader.exec_module(rn)
    else:
        from motor_noticias import reels_noticiero as rn
    cfg = rn.cargar_config()
    if variante == "antes":
        cfg["voz"]["hilos"] = 2
    else:
        cfg["voz"]["hilos"] = int(os.environ.get("HILOS", "4"))
        cfg["video"]["procesos_render"] = int(os.environ.get("PROCESOS", "3"))
        cfg["voz"]["cuantizar_t3"] = "int8" in variante
        cfg["voz"]["atencion_rapida"] = "sdpa" in variante
        cfg["voz"]["cuantizar_s3gen"] = "s3q" in variante
        cfg["voz"]["sonido_en_bloque"] = "bloque" in variante
        if "085" in variante:
            cfg["voz"]["aciertos_minimos"] = 0.85
    frases = []
    original = rn.VozChatterbox.sintetizar

    perfil = {"t3_s": 0.0, "s3gen_s": 0.0, "marca_s": 0.0, "flujo_s": 0.0, "vocoder_s": 0.0,
              "codificador_s": 0.0, "cfm_s": 0.0}

    def cronometrar(obj, nombre, clave):
        f = getattr(obj, nombre)

        def envuelta(*a, **k):
            t = time.time()
            try:
                return f(*a, **k)
            finally:
                perfil[clave] += time.time() - t
        setattr(obj, nombre, envuelta)

    def instalar(self):
        if not getattr(self, "_cronometrado", False):
            cronometrar(self.modelo.t3, "inference", "t3_s")
            cronometrar(self.modelo.s3gen, "inference", "s3gen_s")
            cronometrar(self.modelo.watermarker, "apply_watermark", "marca_s")
            cronometrar(self.modelo.s3gen, "flow_inference", "flujo_s")
            cronometrar(self.modelo.s3gen, "hift_inference", "vocoder_s")
            cronometrar(self.modelo.s3gen.flow.encoder, "forward", "codificador_s")
            cronometrar(self.modelo.s3gen.flow.decoder, "forward", "cfm_s")
            self._cronometrado = True

    if hasattr(rn.VozChatterbox, "preparar"):
        prep_original = rn.VozChatterbox.preparar

        def prep(self, textos):
            instalar(self)
            return prep_original(self, textos)
        rn.VozChatterbox.preparar = prep

    def espia(self, texto, velocidad):
        instalar(self)
        x, tiempos = original(self, texto, velocidad)
        frases.append((texto, x.copy(), self.sr))
        return x, tiempos

    rn.VozChatterbox.sintetizar = espia
    mp4 = salida / f"{variante}_{tipo}.mp4"
    t0 = time.time()
    informe = rn.producir_reel(historias, tipo, mp4, historias[0].fecha, cfg=cfg)
    total = time.time() - t0

    import librosa
    import torch
    from faster_whisper import WhisperModel

    mos = torch.hub.load("tarepan/SpeechMOS:v1.2.0", "utmos22_strong", trust_repo=True, skip_validation=True)
    asr = WhisperModel("small", device="cpu", compute_type="int8")
    detalle = []
    for texto, x, sr in frases:
        y = librosa.resample(x.astype(np.float32), orig_sr=sr, target_sr=16000)
        with torch.no_grad():
            u = float(mos(torch.from_numpy(y)[None, :], 16000).item())
        segs, _ = asr.transcribe(y, language="es", beam_size=5)
        hyp = " ".join(s.text.strip() for s in segs)
        detalle.append({"texto": texto, "duracion_s": round(len(x) / sr, 2), "utmos": round(u, 3),
                        "wer": round(wer(texto, hyp), 3), "transcripcion": hyp})
    cpu = subprocess.run(["bash", "-c", "lscpu | grep -m1 'Model name'"], capture_output=True, text=True).stdout.strip()
    res = {"variante": variante, "tipo": tipo, "cpu": cpu, "nucleos": os.cpu_count(), "python": platform.python_version(),
           "total_s": round(total, 1), "tiempos": informe.get("tiempos"),
           "perfil": {k: round(v, 1) for k, v in perfil.items()}, "problemas": informe.get("problemas"),
           "duracion_reel_s": (informe.get("archivo") or {}).get("duracion_s"),
           "utmos_medio": round(float(np.mean([d["utmos"] for d in detalle])), 3) if detalle else None,
           "wer_medio": round(float(np.mean([d["wer"] for d in detalle])), 3) if detalle else None,
           "frases": detalle, "mezcla": informe.get("mezcla")}
    (salida / f"{variante}_{tipo}.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: v for k, v in res.items() if k != "frases"}, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
