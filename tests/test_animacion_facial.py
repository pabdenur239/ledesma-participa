"""Animacion facial de los presentadores virtuales (sin servicios): la boca se mueve con la voz, hay parpadeo y el rostro
no se altera cuando no hay voz. Audio sintetico; no usa red ni modelos."""
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts" / "videos"))

import animacion_facial as af  # noqa: E402
import voz_local as vl  # noqa: E402


def _audio():
    t = np.arange(int(af.SR * 4.0)) / af.SR
    voz = 0.4 * np.sin(2 * np.pi * 180 * t) * (np.sin(2 * np.pi * 3.0 * t) > 0)   # silabas con pausas
    voz[: int(0.3 * af.SR)] = 0
    return voz.astype(np.float32)


@pytest.mark.parametrize("pres", ["valentina", "mateo"])
def test_la_boca_se_mueve_con_la_voz_y_descansa_en_silencio(pres):
    a = af.Animador(pres, _audio(), ffmpeg=None)
    callado = np.asarray(a.cuadro(0.1), dtype=np.int16)
    fuerte_t = int(np.argmax(a.apertura)) / af.FPS
    hablando = np.asarray(a.cuadro(fuerte_t), dtype=np.int16)
    cx, cy = a.cfg["boca"][0] - a.ox, a.cfg["boca"][1] - a.oy
    zona = (slice(cy - 5, cy + 40), slice(cx - 60, cx + 60))
    assert a.apertura.max() > 0.5
    assert np.abs(hablando[zona] - callado[zona]).mean() > 3.0          # la boca cambia
    assert callado.shape == hablando.shape == a.base.shape


def test_sin_voz_no_hay_apertura_y_hay_parpadeo():
    a = af.Animador("valentina", np.zeros(af.SR * 3, dtype=np.float32), ffmpeg=None)
    assert float(a.apertura.max()) < 0.05
    assert a.parpadeos and 0.5 < a.parpadeos[0] < 2.5
    t = a.parpadeos[0] + 0.1
    abierto = np.asarray(a.cuadro(t - 0.5), dtype=np.int16)
    cerrado = np.asarray(a.cuadro(t), dtype=np.int16)
    ex, ey, _ = a.cfg["ojos"][0]
    z = (slice(ey - a.oy - 8, ey - a.oy + 8), slice(ex - a.ox - 14, ex - a.ox + 14))
    assert np.abs(abierto[z] - cerrado[z]).mean() > 2.0


def test_voz_local_sin_modelos_no_esta_disponible(monkeypatch, tmp_path):
    monkeypatch.setenv("LEDESMA_PIPER_DIR", str(tmp_path))
    assert vl.disponible("valentina") is False
    with pytest.raises(vl.SinVozLocal):
        vl.sintetizar("Hola.", "valentina", tmp_path / "x.wav")


def test_frases_para_tiempos_exactos():
    assert vl._frases("Una frase. Otra frase! ¿Y una más? Sin punto") == ["Una frase.", "Otra frase!", "¿Y una más?", "Sin punto"]
