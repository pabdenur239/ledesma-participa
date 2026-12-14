import json
from datetime import datetime, timezone

import pytest

from motor_noticias import distribucion, zona
from motor_noticias.motor_editorial import _rango_candidata
from motor_noticias.portal import _apta
from motor_noticias.sitio.generador import armar_portada


def _nota(titulo, origen="automatico", **extra):
    return {
        "titulo_original": titulo,
        "texto_original": titulo + ". Se detallaron los alcances de la medida y cómo afecta a los vecinos.",
        "nombre_fuente": "La Nación",
        "url_fuente": "https://medio.example/nota",
        "origen_ingreso": origen,
        **extra,
    }


NEUQUEN = _nota("Confirman un segundo caso de sarampión en Neuquén y refuerzan la alerta sanitaria")
CALILEGUA = _nota("El Colegio Secundario de Calilegua despidió a la promoción 2026")


@pytest.fixture
def activo(monkeypatch):
    monkeypatch.setattr(zona, "filtro_de_zona_activo", lambda path=None: True)


def test_la_configuracion_del_repositorio_activa_el_filtro():
    assert zona.filtro_de_zona_activo()


def test_corta_la_nota_de_neuquen_y_deja_la_local(activo):
    assert zona.fuera_de_zona(NEUQUEN)
    assert not zona.fuera_de_zona(CALILEGUA)


def test_no_compite_en_redes_ni_entra_al_portal(activo):
    nota = {**NEUQUEN, "territorio": "nacional"}
    assert _rango_candidata(nota, True, 100) is None
    assert not _apta(nota, "nacional")


def test_respeta_lo_cargado_a_mano_e_institucional(activo):
    assert not zona.fuera_de_zona(_nota(NEUQUEN["titulo_original"], origen="manual"))
    assert not zona.fuera_de_zona(_nota("Argentinos que dejaron huella", origen="institucional"))


def test_apagado_no_cambia_nada(monkeypatch):
    monkeypatch.setattr(zona, "filtro_de_zona_activo", lambda path=None: False)
    assert not zona.fuera_de_zona(NEUQUEN)


def test_la_portada_no_muestra_lo_de_afuera(activo):
    ahora = datetime(2026, 12, 14, 15, tzinfo=timezone.utc)

    def vista(i, territorio):
        return {"id": i, "territorio": territorio, "es_informe": False, "urgente": True, "puntaje": 90 - i,
                "fecha_orden": ahora, "categoria_tema": "general", "origen_ingreso": "automatico",
                "seccion_slug": territorio, "temas": []}

    portada = armar_portada([vista(1, "nacional"), vista(2, "local"), vista(3, "internacional")], ahora, [], [], None)
    assert distribucion.ids_de_portada(portada) == ["local"]


def test_registro_diario(tmp_path):
    ruta = tmp_path / "distribucion_zonas.json"
    ahora = datetime(2026, 12, 14, 15, tzinfo=timezone.utc)
    distribucion.registrar(ruta, ahora, ["local", "local", "departamental", "provincial"], ["local", "nacional"])
    distribucion.registrar(ruta, ahora, ["local"], ["local"])
    dias = json.loads(ruta.read_text(encoding="utf-8"))["dias"]
    assert list(dias) == ["2026-12-14"]
    assert dias["2026-12-14"]["portada"] == {"libertador": 1, "ledesma": 0, "jujuy": 0, "otros": 0, "total": 1}


def test_autopromocion_una_vez_por_dia_en_franja_fija(tmp_path):
    from motor_noticias.db import Database
    from motor_noticias.institucional import HORA_INSTITUCIONAL, reservar_franja_institucional

    db = Database(tmp_path / "x.db")
    manana = datetime(2026, 12, 14, 8, 0, tzinfo=timezone.utc)
    primera = reservar_franja_institucional(db, fecha="2026-12-14", ahora=manana)
    segunda = reservar_franja_institucional(db, fecha="2026-12-14", ahora=manana.replace(hour=18))
    piezas = db.conn.execute("SELECT COUNT(*) FROM noticias WHERE origen_ingreso = 'institucional'").fetchone()[0]
    db.close()
    assert primera.hora == segunda.hora == HORA_INSTITUCIONAL == "20:30"
    assert primera.noticia_id == segunda.noticia_id
    assert piezas == 1
