from datetime import datetime, timedelta, timezone

from scripts.vigilar_publicacion import ART, evaluar


def _a(hora, minuto=0):
    return datetime(2026, 12, 14, hora, minuto, tzinfo=ART).astimezone(timezone.utc)


def _estado(ahora, sitio_min, redes_horas=1):
    return {
        "generado_en": (ahora - timedelta(minutes=sitio_min)).isoformat(),
        "ultima_publicacion_redes": (ahora - timedelta(hours=redes_horas)).isoformat(),
    }


def test_todo_al_dia_no_avisa():
    ahora = _a(14)
    assert evaluar(_estado(ahora, 15), ahora) == []


def test_sitio_frenado_de_dia():
    ahora = _a(14)
    assert "no se actualiza" in evaluar(_estado(ahora, 60), ahora)[0]


def test_de_noche_el_margen_es_mayor():
    ahora = _a(1, 30)
    assert evaluar(_estado(ahora, 60), ahora) == []
    assert evaluar(_estado(ahora, 95), ahora)


def test_el_corte_del_14_de_diciembre_se_habria_avisado():
    # Última publicación del sitio 00:28; el corte siguió hasta las 02:21.
    ultimo = _a(0, 28).isoformat()
    assert evaluar({"generado_en": ultimo}, _a(2, 0))


def test_redes_frenadas_en_horario():
    ahora = _a(15)
    assert "Facebook" in evaluar(_estado(ahora, 10, redes_horas=5), ahora)[0]


def test_silencio_nocturno_de_redes_no_avisa():
    ahora = _a(9, 0)
    assert evaluar(_estado(ahora, 10, redes_horas=11), ahora) == []
    ahora = _a(12, 30)
    assert evaluar(_estado(ahora, 10, redes_horas=14), ahora)


def test_sitio_caido():
    assert "no responde" in evaluar(None, _a(14))[0]


def test_version_json_informa_la_ultima_publicacion(tmp_path):
    import json

    from motor_noticias.sitio.generador import _escribir_api_json

    _escribir_api_json(tmp_path, [], "https://ejemplo.test/", ultima_publicacion_redes="2026-12-14T16:30:18+00:00")
    version = json.loads((tmp_path / "api" / "version.json").read_text(encoding="utf-8"))
    assert version["ultima_publicacion_redes"] == "2026-12-14T16:30:18+00:00"
    assert version["generado_en"]
