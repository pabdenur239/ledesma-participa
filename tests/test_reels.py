"""Controles de los Reels: sin red ni publicaciones."""
from datetime import datetime, timedelta
from pathlib import Path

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
    config = {"habilitado": True, "destino": {"page_id": "otro", "ig_user_id": "2"}}
    assert reels.ciclo(None, ClienteFalso(), AHORA, config, tmp_path) == "destino_incorrecto"


def test_sin_entorno_de_voz_no_publica_aunque_se_habilite(tmp_path, monkeypatch):
    from motor_noticias import reels_formato

    monkeypatch.setattr(reels_formato, "disponible", lambda *a: False)
    cliente = ClienteFalso()
    config = {"habilitado": True, "destino": {"page_id": "1", "ig_user_id": "2"}}
    assert reels.ciclo(None, cliente, AHORA, config, tmp_path) == "sin_entorno_voz"
    assert cliente.subidas == 0


def test_el_generador_sin_audio_ya_no_existe():
    for viejo in ("componer", "placa_historia", "placa_texto", "verificar_video"):
        assert not hasattr(reels, viejo), viejo


def test_armar_usa_el_formato_aprobado_y_la_descripcion_lleva_el_credito(tmp_path, monkeypatch):
    from motor_noticias import reels_formato

    pedidos = []

    def producir(historias, tipo, salida, fecha_legible, **k):
        pedidos.append((historias, tipo))
        Path(salida).write_bytes(b"mp4")
        return {"noticias": [historias[0]["id"]], "tratamiento": {"credito_musica": "Música: «X», Kevin MacLeod (incompetech.com), licencia CC BY 4.0"},
                "archivo": {"duracion_s": 25.0}, "locucion": {"voz": "v"}, "subtitulos": 40, "tomas_reales": {}}

    monkeypatch.setattr(reels_formato, "producir", producir)
    monkeypatch.setattr(reels, "datos_historia", lambda n: {"titulo": n["t"], "oraciones": ["Una oración."], "lugar": "Calilegua",
                                                            "cuando": "30/12", "sin_foto": True})
    monkeypatch.setattr(reels, "momento_vigencia", lambda n: AHORA)
    monkeypatch.setattr(reels, "_categoria", lambda n: "servicios")
    notas = [{"id": 7, "t": "Corte de agua en Calilegua", "territorio": "departamental", "nombre_fuente": "Info Yunga"}]
    incluidas = reels.armar(None, "destacada", notas, tmp_path / "r.mp4", "30/12/2026")
    assert incluidas == notas
    historias, tipo = pedidos[0]
    assert tipo == "destacada" and historias[0]["fuente"] == "Info Yunga" and historias[0]["foto"] is None
    assert historias[0]["fecha"] == "28/12/2026"
    monkeypatch.setattr(reels, "datos_historia", lambda n: {"titulo": n["t"]})
    import motor_noticias.sitio.urls as urls
    monkeypatch.setattr(urls, "base_url", lambda: "https://x")
    monkeypatch.setattr(urls, "url_relativa_noticia", lambda n: "/n/7")
    texto = reels.descripcion("destacada", notas, "30/12/2026", reels.ULTIMO_INFORME["tratamiento"]["credito_musica"])
    assert "Kevin MacLeod" in texto and "CC BY 4.0" in texto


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


def test_prelocucion_apagada_o_fuera_de_horario_no_hace_nada(tmp_path):
    config = {"prelocucion": {"habilitado": False}}
    assert reels.prelocutar(None, AHORA, [], config, tmp_path) == "nada"
    config = {"prelocucion": {"habilitado": True, "desde": "07:00", "hasta": "09:00"}}
    assert reels.prelocutar(None, AHORA, [], config, tmp_path) == "nada"
