"""Animacion facial de los presentadores virtuales (Valentina / Mateo) sobre el retrato oficial, sin servicios pagos.

Sin redes neuronales: solo numpy + Pillow (liviano para el VPS compartido). A partir del AUDIO real de cada cuadro:
  - sincronizacion labial: apertura de mandibula/labios segun la energia de la voz (ataque rapido, caida lenta) y
    redondeo ("o/u") segun el centro espectral; el interior de la boca se pinta con dientes superiores y sombra;
  - parpadeo natural (intervalos irregulares), cejas que se elevan con el enfasis, cabeceo y balanceo leves de la cabeza.
El rostro nunca se regenera: se deforma localmente la imagen oficial. Cualquier falla devuelve el retrato estatico.
"""
import math
import random
import subprocess
from pathlib import Path

import numpy as np
from PIL import Image

AQUI = Path(__file__).resolve().parent
OFICIAL = AQUI / "assets" / "presentadores" / "valentina_y_mateo.png"
FPS = 25
SR = 16000

# Coordenadas sobre la imagen conjunta oficial (1333x1180). recorte = el mismo de generar_noticia_presentador.RECORTES.
ROSTROS = {
    "valentina": {
        "recorte": (30, 170, 650, 687),
        "boca": (362, 464), "ancho_boca": 86, "y_corte": 468, "apertura_max": 17, "dientes": True,
        "ojos": [(332, 379, 34), (410, 388, 34)], "cejas": [(335, 352, 50), (415, 362, 50)],
        "cabeza": (365, 420, 190), "cuello_y": 585,
        "piel": (205, 150, 125),
    },
    "mateo": {
        "recorte": (688, 150, 1333, 688),
        "boca": (1030, 457), "ancho_boca": 80, "y_corte": 456, "apertura_max": 15, "dientes": False,
        "ojos": [(980, 368, 34), (1062, 360, 34)], "cejas": [(985, 349, 52), (1065, 341, 52)],
        "cabeza": (1030, 400, 200), "cuello_y": 560,
        "piel": (190, 135, 110),
    },
}


def _decodificar(ruta, ffmpeg):
    r = subprocess.run([ffmpeg, "-v", "error", "-i", str(ruta), "-ac", "1", "-ar", str(SR), "-f", "s16le", "-"],
                       capture_output=True)
    if r.returncode != 0 or not r.stdout:
        raise RuntimeError("no se pudo leer el audio para la animacion")
    return np.frombuffer(r.stdout, dtype=np.int16).astype(np.float32) / 32768.0


def caracteristicas(x):
    """Por cuadro de video: energia suavizada (0-1), enfasis lento (0-1) y centro espectral normalizado (0-1)."""
    n = int(len(x) / SR * FPS) + 1
    ven = int(SR * 0.040)
    rms = np.zeros(n, np.float32)
    cen = np.zeros(n, np.float32)
    freqs = np.fft.rfftfreq(ven, 1 / SR)
    for i in range(n):
        c = int(i / FPS * SR)
        seg = x[max(0, c - ven // 2): c + ven // 2]
        if len(seg) < ven:
            seg = np.pad(seg, (0, ven - len(seg)))
        rms[i] = math.sqrt(float(np.mean(seg * seg)) + 1e-12)
        if rms[i] > 0.004:
            esp = np.abs(np.fft.rfft(seg * np.hanning(ven)))
            cen[i] = float((esp * freqs).sum() / (esp.sum() + 1e-9))
    db = 20 * np.log10(rms + 1e-6)
    techo = float(np.percentile(db, 95)) if len(db) else -20.0
    if techo < -48.0:                                      # pista practicamente muda: ni un solo movimiento de boca
        return np.zeros(n, np.float32), np.zeros(n, np.float32), np.zeros(n, np.float32)
    piso = techo - 26.0                                   # rango dinamico de la voz: silabas fuertes vs. pausas
    e = np.clip((db - piso) / (techo - piso), 0, 1) ** 1.7 * (db > -50.0)  # contraste: la boca no queda abierta todo el tiempo
    # ataque rapido / caida lenta: la boca abre al instante y cierra con inercia (mas natural)
    o = np.zeros_like(e)
    for i in range(len(e)):
        prev = o[i - 1] if i else 0.0
        o[i] = e[i] if e[i] > prev else prev + (e[i] - prev) * 0.45
    lento = np.convolve(e, np.ones(int(FPS * 0.6)) / int(FPS * 0.6), mode="same")
    cen_n = np.clip((cen - 500.0) / 2500.0, 0, 1)
    cen_n = np.convolve(cen_n, np.ones(3) / 3, mode="same")
    return o.astype(np.float32), lento.astype(np.float32), cen_n.astype(np.float32)


def _bilineal(img, mx, my):
    """img HxWx3 float32; mx,my coordenadas de origen para cada pixel de salida."""
    h, w = img.shape[:2]
    mx = np.clip(mx, 0, w - 1.001)
    my = np.clip(my, 0, h - 1.001)
    x0 = mx.astype(np.int32)
    y0 = my.astype(np.int32)
    fx = (mx - x0)[..., None]
    fy = (my - y0)[..., None]
    a = img[y0, x0] * (1 - fx) + img[y0, x0 + 1] * fx
    b = img[y0 + 1, x0] * (1 - fx) + img[y0 + 1, x0 + 1] * fx
    return a * (1 - fy) + b * fy


class Animador:
    def __init__(self, presentador, audio, ffmpeg, semilla=7):
        self.cfg = ROSTROS[presentador]
        l, t, r, b = self.cfg["recorte"]
        self.ox, self.oy = l, t
        self.base = np.asarray(Image.open(OFICIAL).convert("RGB").crop((l, t, r, b)), dtype=np.float32)
        x = _decodificar(audio, ffmpeg) if not isinstance(audio, np.ndarray) else audio
        self.apertura, self.enfasis, self.centro = caracteristicas(x)
        self.duracion = len(x) / SR
        self._cache = {}
        rnd = random.Random(semilla)
        self.parpadeos, t_ = [], rnd.uniform(0.8, 2.0)
        while t_ < self.duracion + 5:
            self.parpadeos.append(t_)
            t_ += rnd.uniform(2.4, 5.2)

    # ----------------------------------------------------------------- piezas
    def _boca(self, arr, o, redondeo):
        c = self.cfg
        d = c["apertura_max"] * (o ** 0.85)
        if d < 0.8:
            return
        cx, cy = c["boca"][0] - self.ox, c["boca"][1] - self.oy
        ys = c["y_corte"] - self.oy
        mw = c["ancho_boca"] / 2.0
        x0, x1 = int(cx - mw * 1.5), int(cx + mw * 1.5)
        y0, y1 = int(ys - 30), int(ys + d + 95)
        sub = arr[y0:y1, x0:x1].copy()
        h, w = sub.shape[:2]
        gy, gx = self._rejilla(y0, y1, x0, x1)
        hw = mw * 0.80
        dxn = (gx - cx) / hw
        rx = np.clip(1 - np.abs(gx - cx) / (mw * 1.2), 0, 1)
        fx = np.sin(rx * math.pi / 2) ** 1.3                               # 1 en el centro, 0 en las comisuras
        yy = gy - ys
        fy = np.where(yy < 0, 0.0, np.where(yy < 24, 1.0, np.clip(1 - (yy - 24) / 66.0, 0, 1) ** 1.5))
        desp = d * fx * fy
        k = 1 - 0.14 * redondeo * np.exp(-((gy - ys - d * 0.5) / 38.0) ** 2)   # redondeo (o/u)
        sx = cx + (gx - cx) / np.clip(k, 0.8, 1.0)
        out = _bilineal(sub, sx - x0, gy - desp - y0)
        # interior de la boca: forma de lente entre el labio superior (fijo) y el inferior (desplazado)
        ext = d * np.sqrt(np.clip(1 - dxn * dxn, 0, 1))
        prof = np.clip((gy - ys) / np.maximum(ext, 1e-3), 0, 1)
        borde = np.clip((gy - ys) / 1.6, 0, 1) * np.clip((ext - (gy - ys)) / 1.6, 0, 1)
        oscuro = np.array([62, 24, 30], np.float32)
        lengua = np.array([150, 72, 84], np.float32)
        t2 = (0.6 * prof ** 2)[..., None]
        interior = oscuro * (1 - t2) + lengua * t2
        if c["dientes"]:   # dientes superiores visibles al abrir
            td = np.clip(1 - (gy - ys) / np.maximum(ext * 0.5, 1e-3), 0, 1)[..., None]
            interior = interior * (1 - td) + np.array([236, 230, 224], np.float32) * td
        elif d > 5:
            td = (np.clip(1 - (gy - ys) / np.maximum(ext * 0.3, 1e-3), 0, 1) * 0.75)[..., None]
            interior = interior * (1 - td) + np.array([222, 212, 202], np.float32) * td
        m = borde[..., None]
        arr[y0:y1, x0:x1] = out * (1 - m) + interior * m

    def _rejilla(self, y0, y1, x0, x1):
        k = (y0, y1, x0, x1)
        g = self._cache.get(k)
        if g is None:
            gy, gx = np.mgrid[y0:y1, x0:x1].astype(np.float32)
            g = self._cache[k] = (gy, gx)
        return g

    def _parpadeo(self, arr, t):
        c = 0.0
        for tb in self.parpadeos:
            if tb <= t < tb + 0.16:
                c = math.sin((t - tb) / 0.16 * math.pi)
                break
        if c < 0.08:
            return
        for (ex, ey, ew) in self.cfg["ojos"]:
            cx, cy = ex - self.ox, ey - self.oy
            a, b = ew * 0.47, 8.0                       # semiejes del ojo abierto
            x0, x1, y0, y1 = int(cx - a - 3), int(cx + a + 3), int(cy - b - 4), int(cy + b + 4)
            gy, gx = self._rejilla(y0, y1, x0, x1)
            sub = arr[y0:y1, x0:x1]
            en_ojo = np.clip(1 - ((gx - cx) / a) ** 2 - ((gy - cy) / (b + 2.0)) ** 2, 0, 1)
            mask_elipse = np.clip(en_ojo * 3.2, 0, 1)
            baja = cy - b + min(1.0, c * 1.25) * (2 * b + 4)               # borde del parpado que desciende
            cubre = np.clip((baja - gy) / 1.4, 0, 1) * mask_elipse
            arriba = arr[int(cy - b - 7):int(cy - b - 3), int(cx - a * 0.6):int(cx + a * 0.6)].mean(axis=(0, 1))
            abajo = arr[int(cy + b + 9):int(cy + b + 14), int(cx - a * 0.6):int(cx + a * 0.6)].mean(axis=(0, 1))
            tono = (arriba * 0.45 + abajo * 0.55) * 0.93
            pestana = np.clip(1 - np.abs(gy - baja) / 1.5, 0, 1)[..., None] * mask_elipse[..., None] * np.array([40, 28, 28], np.float32)
            m = cubre[..., None]
            arr[y0:y1, x0:x1] = sub * (1 - m) + tono * m + pestana * 0.55

    def _cabeza(self, im, t, e, lento):
        """Cabeceo y balanceo: malla de cuadriculas (PIL, rapido) con desplazamiento que decae hacia fondo y hombros."""
        cx, cy, rad = self.cfg["cabeza"]
        cx -= self.ox
        ny = self.cfg["cuello_y"] - self.oy
        dx = 2.2 * math.sin(t * 0.55) + 1.0 * math.sin(t * 1.3 + 1)
        dy = 1.4 * math.sin(t * 0.8 + 2) + 2.4 * e - 0.8 * lento       # cabeceo con el enfasis
        W, H = im.size
        x0, x1 = max(int(cx - rad * 1.3), 4), min(int(cx + rad * 1.3), W - 4)
        y0, y1 = 4, min(ny + 90, H - 4)

        def peso(x, y):
            wx = max(0.0, 1 - ((x - cx) / (rad * 1.25)) ** 2)
            wy = min(1.0, max(0.0, (ny + 70 - y) / 130.0))
            return (wx * wy) ** 0.8

        paso = 24
        xs = list(range(x0, x1, paso)) + [x1]
        ys = list(range(y0, y1, paso)) + [y1]
        malla = []
        for a_, b_ in zip(xs, xs[1:]):
            for c_, d_ in zip(ys, ys[1:]):
                q = []
                for (px, py) in ((a_, c_), (a_, d_), (b_, d_), (b_, c_)):
                    w = peso(px, py) if (x0 < px < x1 and y0 < py < y1) else 0.0
                    q += [px - dx * w, py - dy * w]
                malla.append(((a_, c_, b_, d_), tuple(q)))
        tr = im.transform(im.size, Image.MESH, malla, Image.BILINEAR)
        out = im.copy()
        out.paste(tr.crop((x0, y0, x1, y1)), (x0, y0))   # solo la region de la cabeza; el resto queda intacto
        return out

    def _cejas(self, arr, e):
        if e < 0.25:
            return
        up = 2.2 * (e - 0.25)
        for (bx, by, bw) in self.cfg["cejas"]:
            cx, cy = bx - self.ox, by - self.oy
            x0, x1, y0, y1 = int(cx - bw), int(cx + bw), int(cy - 20), int(cy + 20)
            sub = arr[y0:y1, x0:x1].copy()
            gy, gx = self._rejilla(y0, y1, x0, x1)
            wgt = np.clip(1 - ((gx - cx) / bw) ** 2, 0, 1) * np.exp(-((gy - cy) / 11.0) ** 2)
            arr[y0:y1, x0:x1] = _bilineal(sub, gx - x0, gy + up * wgt - y0)

    # ----------------------------------------------------------------- API
    def cuadro(self, t):
        i = min(max(int(t * FPS), 0), len(self.apertura) - 1)
        o, e, cn = float(self.apertura[i]), float(self.enfasis[i]), float(self.centro[i])
        redondeo = float(np.clip((0.45 - cn) / 0.45, 0, 1)) * min(o * 2, 1)
        arr = self.base.copy()
        self._boca(arr, o, redondeo)
        self._parpadeo(arr, t)
        self._cejas(arr, e)
        im = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8))
        return self._cabeza(im, t, e, float(self.enfasis[i]))
