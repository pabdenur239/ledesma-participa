"""Controles de los Reels: sin red ni publicaciones."""
from datetime import datetime, timedelta

from motor_noticias import reels
from motor_noticias.motor_editorial import ZONA_JUJUY

AHORA = datetime(2026, 12, 28, 19, 35, tzinfo=ZONA_JUJUY)


class ClienteFalso:
    page_id, ig_user_id, _access_token = "1", "2", "x"

    def __init__(self):
        self.subidas = 0

    def publicar_reel_facebook(self, *a, **k):
        self.subidas += 1
        return "v1"


def test_destino_incorrecto_no_publica(tmp_path):
    config = {"habilitado": True, "formato_sin_voz_autorizado": True, "destino": {"page_id": "otro", "ig_user_id": "2"}}
    assert reels.ciclo(None, ClienteFalso(), AHORA, config, tmp_path) == "destino_incorrecto"


def test_formato_sin_voz_no_publica_aunque_se_habilite(tmp_path):
    cliente = ClienteFalso()
    assert reels.ciclo(None, cliente, AHORA, {"habilitado": True}, tmp_path) == "formato_no_autorizado"
    assert cliente.subidas == 0


def test_mismo_hecho_y_registro():
    registro = [{"fecha": "2026-12-28", "noticia_ids": [1], "titulos": ["Corte de luz en el barrio Alfonsín de Libertador"]}]
    assert reels.ya_en_reel({"id": 1, "titulo_original": "x"}, registro, AHORA)
    assert reels.ya_en_reel({"id": 2, "titulo_original": "Libertador: corte de luz en barrio Alfonsín"}, registro, AHORA)
    assert not reels.ya_en_reel({"id": 3, "titulo_original": "Abren inscripciones de talleres en Calilegua"}, registro, AHORA)


def test_hechos_sensibles():
    for t in ("un hombre murio en la ruta", "detienen: detenido un vecino", "un menor de 12", "abuso"):
        assert reels.SENSIBLE.search(t), t
    assert not reels.SENSIBLE.search("corte de luz programado en libertador")


def test_no_reenvia_lo_enviado_ni_lo_incierto(tmp_path, monkeypatch):
    monkeypatch.setattr(reels, "_confirmado", lambda *a: None)
    cliente = ClienteFalso()
    item = {"tipo": "resumen", "ruta_mp4": "x", "texto": "t",
            "facebook": {"estado": "enviado", "meta_id": "v"}, "instagram": {"estado": "en_curso"}}
    reels.publicar(item, cliente, [item], tmp_path / "r.json")
    assert cliente.subidas == 0
    assert item["instagram"]["estado"] == "incierto"
    assert item["facebook"]["estado"] == "enviado"  # no se declara publicado sin confirmación
