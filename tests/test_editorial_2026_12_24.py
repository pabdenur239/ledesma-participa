"""Correcciones editoriales del 24/12/2026: lugar repetido en el titular,
URGENTE injustificado y publicaciones que serían solo un título."""
from motor_noticias.meta.contenido import cuerpo_suficiente, encabezado_copy, titulo_para_copy
from motor_noticias.scoring_editorial import motivo_descarte_urgente


def test_no_repite_jujuy_en_el_titular():
    assert titulo_para_copy("Jujuy: se busca a Jorge Rafael Iriarte de 46 años", "JUJUY") == "Se busca a Jorge Rafael Iriarte de 46 años"
    assert titulo_para_copy("Libertador: demoraron a 34 personas en un boliche", "LIBERTADOR").startswith("Demoraron")


def test_lugar_que_es_parte_de_la_frase_no_se_toca():
    assert titulo_para_copy("Jujuy bajo triple alerta", "JUJUY") == "Jujuy bajo triple alerta"
    # Si quedaría un titular sin información, no se recorta.
    assert titulo_para_copy("Jujuy: alerta", "JUJUY") == "Jujuy: alerta"
    # Otro lugar distinto de la etiqueta tampoco se quita.
    assert titulo_para_copy("Jujuy: corte de luz en el Ramal", "LIBERTADOR") == "Jujuy: corte de luz en el Ramal"


def test_urgente_de_la_fuente_no_pasa_al_copy():
    assert titulo_para_copy("URGENTE: corte de agua en el barrio Jardín", "LIBERTADOR") == "corte de agua en el barrio Jardín"
    encabezado = encabezado_copy({"territorio": "provincial"}, "URGENTE | Choque en la Ruta 34 deja heridos")
    assert "URGENTE" not in encabezado


def test_descarte_de_urgente_casos_reales_de_diciembre():
    casos = {
        "Apagón en Jujuy: el servicio eléctrico se normalizó en toda la provincia": "ya_resuelto",
        "Corte de agua programado en Libertador": "programado_o_agenda",
        "Pandacom festejará 12 años de eventos con una búsqueda de boletos dorados": "programado_o_agenda",
        "La encuesta que mira el peronismo: empate técnico": "opinion_politica",
        "Jujuy: alerta amarilla por tormentas fuertes en Puna y Quebrada": "zona_lejana",
    }
    for titulo, motivo in casos.items():
        assert motivo_descarte_urgente({"titulo_original": titulo}) == motivo, titulo


def test_urgencias_reales_siguen_pudiendo_ser_urgentes():
    for titulo in (
        "Corte general de luz en Jujuy: toda la provincia está sin suministro eléctrico",
        "Alerta naranja por tormentas en Ledesma y San Pedro",
        "Libertador: incendio en una vivienda del barrio Jardín",
        "Alerta por tormentas en la Quebrada y el Ramal",
    ):
        assert motivo_descarte_urgente({"titulo_original": titulo}) is None, titulo


def _noticia(texto):
    return {"titulo_preparado": "Corte de agua en Libertador", "texto_preparado": texto,
            "nombre_fuente": "Municipalidad de Libertador", "url_fuente": "https://libertador.gob.ar/nota"}


def test_publicacion_solo_titulo_no_alcanza():
    assert not cuerpo_suficiente(_noticia(""))
    assert not cuerpo_suficiente(_noticia("Corte de agua en Libertador."))
    assert cuerpo_suficiente(_noticia(
        "Agua de los Andes informó que este jueves, de 8 a 14, no habrá servicio en el barrio Jardín por "
        "trabajos en la red. Recomendó reservar agua."
    ))


def test_busqueda_de_persona_de_otra_localidad_no_va_a_redes():
    from motor_noticias.zona import busqueda_sin_vinculo_local

    assert busqueda_sin_vinculo_local({"territorio": "provincial", "titulo_original": "Jujuy: se busca a Jorge Rafael Iriarte de 46 años"})
    assert not busqueda_sin_vinculo_local({"territorio": "provincial", "titulo_original": "Buscan a un joven de Fraile Pintado"})
    assert not busqueda_sin_vinculo_local({"territorio": "local", "titulo_original": "Se busca a vecino de Libertador"})
    assert not busqueda_sin_vinculo_local({"territorio": "provincial", "origen_ingreso": "manual", "titulo_original": "Se busca a María"})
