"""Control editorial obligatorio previo a toda publicación (27/12/2026)."""
import pytest

from motor_noticias.control_editorial import controlar, revisar_texto, revisar_titular
from motor_noticias.meta.contenido import generar_caption_instagram, generar_contenido_facebook
from motor_noticias.meta.identidad_visual import titular_placa
from motor_noticias.calidad_editorial import problemas_de_texto

CASO_PRUEBA = "Temporal en Jujuy: caída de árboles e interrupciones en el servicio eléctrico"


def test_titular_de_prueba_pasa_sin_cambios():
    revision = revisar_titular(CASO_PRUEBA)
    assert revision.texto == CASO_PRUEBA
    assert revision.correcciones == []
    assert revision.apto


@pytest.mark.parametrize(
    "con_error",
    [
        "Temporal en Jujuy: caida de arboles y interrupciones en el servicio electrico",
        "Temporal en Jujuy: caída de árboles e interrupciones en la servicio eléctrica",
        "Temporal en Jujuy :caída de de árboles e interrupciones en el servicio eléctrico.",
        "temporal en Jujuy: caída de árboles y interrupciones en el servicio eléctricos",
        "Temporal en  Jujuy: caída de árboles e interrupciones en el servicio eléctrico…",
    ],
)
def test_corrige_y_revalida(con_error):
    revision = revisar_titular(con_error)
    assert revision.texto == CASO_PRUEBA
    assert revision.correcciones
    assert revision.apto
    # Revalidación: una segunda pasada ya no encuentra nada.
    segunda = revisar_titular(revision.texto)
    assert segunda.texto == revision.texto and segunda.correcciones == []


def test_mayusculas_se_respetan():
    revision = revisar_titular("TEMPORAL EN JUJUY: CAIDA DE ARBOLES Y INTERRUPCIONES EN EL SERVICIO ELECTRICO")
    assert revision.texto == CASO_PRUEBA.upper()


@pytest.mark.parametrize(
    "texto,esperado",
    [
        ("Corte de agua de el barrio Jardín", "Corte de agua del barrio Jardín"),
        ("Operativo a el ingreso de la ciudad", "Operativo al ingreso de la ciudad"),
        ("Vecinos y hinchas en la plaza", "Vecinos e hinchas en la plaza"),
        ("Siete o ocho árboles caídos", "Siete u ocho árboles caídos"),
        ("Vecinos preguntan cuándo vuelve la luz?", "¿Vecinos preguntan cuándo vuelve la luz?"),
        ("Los interrupción del servicio", "La interrupción del servicio"),
        ("La agua llegó a la ruta", "El agua llegó a la ruta"),
    ],
)
def test_reglas_puntuales(texto, esperado):
    assert revisar_titular(texto).texto == esperado


@pytest.mark.parametrize(
    "titulo",
    [
        "Sadir entregó una retroexcavadora y anunció nuevas obras para El Fuerte",
        "El recuerdo a Ernestina Pais en el Martín Fierro de Radio",
        "Los mejores looks de las famosas que se sumaron a la tendencia bling bling",
        "Milei llevó al Gabinete el debate: ¿puede crecer Argentina con un dólar bajo?",
        "Se percibe sismo de magnitud 4.1 este domingo en Carrizal Bajo",
        "Gripe en Jujuy: el 97% de las muestras correspondió a influenza A",
        "Inflación de agosto: estiman cerca del 1,6%",
        "Encontraron con vida al policía federal desaparecido en Jujuy",
        "Proyecto Ree Sí! fortalece redes de participación",
        "Ledesma: llegó el agua a El Talar y nada más",
        "Corte de luz programado en Libertador",
        "Paro docente",
        "Hielo y nieve en la Puna",
    ],
)
def test_no_toca_lo_correcto(titulo):
    assert revisar_titular(titulo).texto == titulo


def test_titular_cortado_se_arregla_sin_inventar():
    cortado = "Temporal en Jujuy: caída de árboles e interrupciones en el"
    assert not revisar_titular(cortado).apto
    # 1) con el título de la fuente
    control = controlar(cortado, "Texto.", (CASO_PRUEBA,))
    assert control.apto and control.titulo == CASO_PRUEBA
    # 2) completando con la misma frase del texto
    texto = CASO_PRUEBA + ", según informó la empresa. Hubo cortes en tres barrios."
    assert controlar(cortado, texto).titulo == CASO_PRUEBA
    # 3) cita final cortada
    assert controlar('Latorre apuntó contra Vigna: "Dice cosas y..."', "Otro.").titulo == "Latorre apuntó contra Vigna"
    # 4) último recurso: sin las palabras finales colgadas
    assert controlar(cortado, "Otro texto.").titulo == "Temporal en Jujuy: caída de árboles e interrupciones"


def test_signos_sin_cerrar_en_titular():
    assert revisar_titular("Corte de agua en Libertador (barrio Jardín").texto == "Corte de agua en Libertador (barrio Jardín)"
    assert revisar_titular('Talleres recibe a Atlético San Pedro en "La Tablada').texto.endswith('"La Tablada"')
    assert revisar_titular("Gismondi: “Hay más dudas que certezas en 2027″").apto
    assert not revisar_titular("Corte de agua en Libertador barrio Jardín)").apto


def test_cuerpo_corrige_sin_tocar_urls_ni_hashtags():
    texto = (
        "El viento derribo arboles.ademas ,hubo cortes en la zona. "
        "Mas informacion en https://ledesmaparticipa.com.ar/noticias/1-caida-de-arboles/ #Jujuy"
    )
    revision = revisar_texto(texto)
    assert "árboles. Además, hubo cortes" in revision.texto
    assert "Más información" in revision.texto
    assert "https://ledesmaparticipa.com.ar/noticias/1-caida-de-arboles/" in revision.texto
    assert "#Jujuy" in revision.texto


def test_placa_nunca_corta_el_titular_con_puntos_suspensivos():
    largo = "Vecinos del barrio San Martín reclaman por la falta de agua potable desde hace tres semanas en Libertador"
    assert "…" not in titular_placa(largo)
    assert titular_placa(CASO_PRUEBA) == CASO_PRUEBA
    assert titular_placa(CASO_PRUEBA.replace("caída", "caida")) == CASO_PRUEBA


def test_calidad_editorial_retiene_titular_sin_arreglo():
    problemas = problemas_de_texto(
        "En el marco de la",
        "El corte de agua afecta a varios barrios de la ciudad desde la mañana de hoy.",
    )
    assert any("control editorial" in p for p in problemas)
    assert not any(
        "control editorial" in p
        for p in problemas_de_texto(CASO_PRUEBA, "El temporal provocó la caída de árboles y cortes de luz.")
    )


def _noticia(titulo):
    return {
        "id": 7,
        "titulo_preparado": titulo,
        "titulo_original": CASO_PRUEBA,
        "texto_preparado": (
            "El temporal de la tarde provoco la caida de arboles en varios barrios.ademas hubo cortes de luz. "
            "La empresa trabaja para normalizar el servicio."
        ),
        "nombre_fuente": "Jujuy al día",
        "url": "https://www.jujuyaldia.com.ar/nota",
        "territorio": "provincial",
        "localidad": "Jujuy",
        "revision_estado": "aprobada",
    }


def test_copy_de_facebook_e_instagram_sale_corregido():
    noticia = _noticia("Temporal en Jujuy: caida de arboles y interrupciones en el servicio electrico")
    post = generar_contenido_facebook(noticia).post_principal
    caption = generar_caption_instagram(noticia)
    for texto in (post, caption):
        assert CASO_PRUEBA.upper() in texto
        assert "caída de árboles en varios barrios." in texto
        assert "Además hubo cortes de luz." in texto


def test_preparacion_bloquea_titular_sin_arreglo(tmp_path, monkeypatch):
    from motor_noticias.meta import preparacion

    noticia = _noticia("En el marco de la")
    noticia["titulo_original"] = "En el marco de la"
    with pytest.raises(preparacion.ErrorControlEditorial):
        preparacion.preparar_publicacion(noticia, dry_run=True)
    with pytest.raises(preparacion.ErrorControlEditorial):
        preparacion.preparar_publicacion_story(noticia)


def test_cliente_meta_corrige_el_texto_que_envia():
    from motor_noticias.meta.cliente import _texto_publicable

    assert _texto_publicable("Corte de luz en la zona.ademas hay demoras") == "Corte de luz en la zona. Además hay demoras"
