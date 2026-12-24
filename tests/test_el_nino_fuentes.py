"""Sección El Niño automática (24/12/2026): lectura de NOAA y del SMN, sin red."""
from datetime import date, datetime, timezone

from motor_noticias import el_nino_fuentes as f
from motor_noticias.sitio import el_nino

NOAA_HTML = """<html><body><table>
<tr><td>EL NI&Ntilde;O/SOUTHERN OSCILLATION (ENSO) DIAGNOSTIC DISCUSSION</td></tr>
<tr><td>issued by<br>CLIMATE PREDICTION CENTER/NCEP/NWS<br>and the International Research Institute for Climate and Society</td></tr>
<tr><td>10 December 2026</td></tr><tr><td></td></tr>
<tr><td><b>ENSO Alert System Status:</b> <a href="#"><b>El Ni&ntilde;o Advisory</b></a></td></tr>
<tr><td><b>Synopsis:</b> A strong-to-very strong El Ni&ntilde;o is likely through January-March 2027. A transition is expected later in 2027.</td></tr>
<tr><td>During November, the Ni&ntilde;o-3.4 index was +2.3&deg;C.</td></tr>
<tr><td>The next ENSO Diagnostics Discussion is scheduled for 14 January 2027.</td></tr>
</table></body></html>"""

NOAA_ES = """<html><body><p>emitido por el CENTRO DE PREDICCI&Oacute;N CLIM&Aacute;TICA</p><p>10 de diciembre de 2026</p>
<p>Estatus del Sistema de alerta ENSO: Advertencia de El Ni&ntilde;o</p>
<p>Sinopsis: Es probable un El Ni&ntilde;o de fuerte a muy fuerte hasta enero-marzo de 2027. Luego se espera una transici&oacute;n.</p></body></html>"""

SMN_RSS = """<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel>
<item><title>TORMENTAS FUERTES CON RAFAGAS</title>
<link>https://ssl.smn.gob.ar/feeds/CAP/avisocortoplazo/2026_12_23_0929_cap_es.xml</link>
<description>Afectando parcialmente los siguientes Partidos y Departamentos: SALTA: Orán - San Martín JUJUY: Ledesma - San Pedro - Santa Bárbara</description></item>
<item><title>VIENTO ZONDA</title>
<link>https://ssl.smn.gob.ar/feeds/CAP/avisocortoplazo/2026_12_23_0813_cap_es.xml</link>
<description>Afectando parcialmente los siguientes Partidos y Departamentos: JUJUY: Humahuaca - Tilcara</description></item>
<item><title>LLUVIAS</title><link>https://ssl.smn.gob.ar/feeds/CAP/avisocortoplazo/2026_12_23_0700_cap_es.xml</link>
<description>Afectando parcialmente los siguientes Partidos y Departamentos: SANTA FE: La Capital</description></item>
</channel></rss>"""

CAP_VIGENTE = """<alert xmlns="urn:oasis:names:tc:emergency:cap:1.2"><info><event>Tormentas</event><severity>Moderate</severity>
<onset>2026-12-23T12:00:00-03:00</onset><expires>2026-12-24T06:00:00-03:00</expires></info></alert>"""
CAP_VENCIDA = CAP_VIGENTE.replace("2026-12-24T06:00:00-03:00", "2026-12-23T10:00:00-03:00")

AHORA = datetime(2026, 12, 23, 18, 0, tzinfo=timezone.utc)


def _descargar(mapa):
    def descargar(url):
        if url not in mapa:
            raise OSError(f"sin red: {url}")
        return mapa[url]
    return descargar


def test_parsea_boletin_noaa():
    b = f.parsear_noaa(NOAA_HTML)
    assert b["fecha"] == "2026-12-10"
    assert b["estado_oficial"] == "El Niño Advisory"
    assert b["fase"] == "El Niño en curso"
    assert b["proxima"] == "2027-01-14"
    assert b["sinopsis_en"].startswith("A strong-to-very strong")


def test_pagina_sin_formato_reconocible_no_inventa():
    assert f.parsear_noaa("<html>mantenimiento</html>") is None


def test_alertas_smn_solo_jujuy_y_vigentes():
    mapa = {
        "https://ssl.smn.gob.ar/feeds/CAP/avisocortoplazo/2026_12_23_0929_cap_es.xml": CAP_VIGENTE,
        "https://ssl.smn.gob.ar/feeds/CAP/avisocortoplazo/2026_12_23_0813_cap_es.xml": CAP_VENCIDA,
    }
    alertas = f.parsear_alertas_smn(SMN_RSS, AHORA, leer_cap=_descargar(mapa))
    assert [a["titulo"] for a in alertas] == ["Tormentas fuertes con rafagas"]
    assert alertas[0]["zonas_jujuy"] == ["Ledesma", "San Pedro", "Santa Bárbara"]
    assert alertas[0]["afecta_ledesma"] is True


def test_actualiza_y_conserva_ultimo_boletin_si_falla(tmp_path):
    ruta = tmp_path / "estado.json"
    mapa = {f.URL_NOAA: NOAA_HTML, f.URL_NOAA_ES: NOAA_ES, f.URL_SMN_CAP: SMN_RSS}
    estado = f.actualizar_si_corresponde(AHORA, ruta, descargar=_descargar(mapa))
    assert estado["noaa"]["ok"] is True
    assert estado["noaa"]["boletin"]["sinopsis_es"].startswith("Es probable")
    # Más tarde NOAA no responde: el boletín confirmado queda, con el error.
    despues = datetime(2026, 12, 24, 3, 0, tzinfo=timezone.utc)
    estado = f.actualizar_si_corresponde(despues, ruta, descargar=_descargar({}))
    assert estado["noaa"]["ok"] is False
    assert estado["noaa"]["boletin"]["fecha"] == "2026-12-10"
    assert estado["noaa"]["consultado_en"] == despues.isoformat()
    resumen = f.resumen_estado(estado, date(2026, 12, 24))
    assert resumen["desactualizado"] is True


def test_no_consulta_antes_de_tiempo(tmp_path):
    ruta = tmp_path / "estado.json"
    mapa = {f.URL_NOAA: NOAA_HTML, f.URL_NOAA_ES: NOAA_ES, f.URL_SMN_CAP: SMN_RSS}
    f.actualizar_si_corresponde(AHORA, ruta, descargar=_descargar(mapa))
    pedidos = []

    def contar(url):
        pedidos.append(url)
        return mapa[url]

    f.actualizar_si_corresponde(datetime(2026, 12, 23, 18, 10, tzinfo=timezone.utc), ruta, descargar=contar)
    assert pedidos == []


def test_pagina_muestra_estado_alertas_y_fechas(tmp_path):
    ruta = tmp_path / "estado.json"
    mapa = {f.URL_NOAA: NOAA_HTML, f.URL_NOAA_ES: NOAA_ES, f.URL_SMN_CAP: SMN_RSS,
            "https://ssl.smn.gob.ar/feeds/CAP/avisocortoplazo/2026_12_23_0929_cap_es.xml": CAP_VIGENTE}
    estado = f.actualizar_si_corresponde(AHORA, ruta, descargar=_descargar(mapa))
    resumen = f.resumen_estado(estado, date(2026, 12, 23))
    cfg = el_nino.cargar_config()
    html = el_nino.pagina(cfg, [], ruta_raiz="../", config_sitio={}, url_base="https://x/el-nino/",
                          hoy=date(2026, 12, 23), resumen=resumen)
    assert "Estado del fenómeno: El Niño en curso" in html
    assert "boletín del 10 de diciembre de 2026" in html
    assert "Última verificación automática" in html
    assert "Incluye Ledesma" in html
    assert "No se atribuyen a El Niño" in html
    assert "El período de este pronóstico ya terminó" not in html  # SMN OND vigente hasta el 31/12
    assert "Atención:" not in html
    api = el_nino.datos_api(cfg, "https://x/", resumen)
    assert api["actualizado"] == "2026-12-10" and api["desactualizado"] is False


def test_pagina_sin_estado_usa_respaldo_y_avisa():
    cfg = el_nino.cargar_config()
    html = el_nino.pagina(cfg, [], ruta_raiz="../", config_sitio={}, url_base="https://x/el-nino/",
                          hoy=date(2027, 1, 5), resumen=None)
    assert "Atención:" in html
    assert "El período de este pronóstico ya terminó" in html
