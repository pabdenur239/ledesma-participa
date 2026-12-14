"""Videos con presentadores virtuales en el VPS: noticiero, seguridad de publicacion y sección Videos."""
import json
import sys
from datetime import datetime
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ / "scripts" / "videos"))

import cola_publicacion as cp  # noqa: E402
import noticiero  # noqa: E402
import programador_audiovisual as pa  # noqa: E402
import publicador_meta_video as pm  # noqa: E402

from motor_noticias import videos as sitio  # noqa: E402


def _nota(i, titulo, territorio="local"):
    return {"id": i, "titulo": titulo, "bajada": "Hecho confirmado por fuentes oficiales.", "imagen": "https://x/f.jpg",
            "fuente_nombre": "Diario", "fecha_iso": "2026-12-14T18:00:00-03:00", "territorio": territorio}


AHORA = datetime.fromisoformat("2026-12-14T20:45:00-03:00")


def test_noticiero_respeta_90_segundos_y_minimo_dos(tmp_path):
    notas = [_nota(1, "Obra en el puente"), _nota(2, "Feria en la plaza"), _nota(3, "Corte de agua en Calilegua")]
    mp4, usadas = noticiero.armar(notas, lambda n, t, s: f"{n['id']}.mp4", tmp_path / "n.mp4", medir=lambda p: 40.0,
                                  juntar=lambda partes, salida: salida)
    assert mp4 and [n["id"] for n in usadas] == [1, 2]
    assert noticiero.armar(notas[:1], lambda n, t, s: "a.mp4", tmp_path / "n.mp4", medir=lambda p: 20.0) == (None, [])


def test_noticiero_fallido_no_se_reintenta_sin_limite(tmp_path, monkeypatch):
    monkeypatch.setenv("LEDESMA_COLA_DIR", str(tmp_path))
    llamadas = []

    def generar(n, tipo, sin_voz):
        llamadas.append(n["id"])
        raise RuntimeError("fallo")

    notas = [_nota(1, "Obra en el puente"), _nota(2, "Feria en la plaza")]
    for _ in range(5):
        pa.producir_noticiero(notas, AHORA, generar=generar, log=lambda m: None)
    assert len(llamadas) == 2 * pa.MAX_ERRORES


def test_prueba_sin_voz_nunca_se_publica(tmp_path, monkeypatch):
    monkeypatch.setenv("LEDESMA_COLA_DIR", str(tmp_path))
    monkeypatch.setattr(pm, "config", lambda: {**pm.DEFECTO, "publicacion_automatica": True})
    monkeypatch.setattr(pm, "publicar", lambda *a, **k: (_ for _ in ()).throw(AssertionError("publico")))
    it = pa._encolar_y_publicar(_nota(9, "Prueba"), "urgente", "mateo", "x.mp4", "t", [], "sociedad", True, lambda m: None)
    assert it["estado"] == "pendiente_revision"


def test_repositorio_no_publica_por_defecto():
    assert json.loads((RAIZ / "scripts" / "videos" / "config_publicacion.json").read_text("utf-8"))["publicacion_automatica"] is False


def test_reel_propio_aparece_en_la_seccion_videos(tmp_path):
    ruta = tmp_path / "videos_propios.json"
    sitio.registrar_video_propio("123", "Corte de agua", "https://x/f.jpg", "2026-12-14T19:00:00-03:00", ruta)
    sitio.registrar_video_propio("123", "Corte de agua", "https://x/f.jpg", "2026-12-14T19:00:00-03:00", ruta)
    lista = sitio.cargar_videos(tmp_path / "no_existe.json", propios=ruta)
    assert len(lista) == 1 and lista[0]["id"] == "reel-123"
    assert "plugins/video.php" in lista[0]["embed_url"] and "presentador virtual" in lista[0]["fuente"]
