"""Reels formato noticiero (29/12/2026): reglas editoriales puras, sin voz ni video."""
from pathlib import Path

from motor_noticias import reels_noticiero as rn

CFG = rn.cargar_config()


def _h(**kw):
    base = dict(id=1, titulo="La Feria de Reyes tendrá cerca de 150 puestos en la avenida Wollmann de Libertador",
                oraciones=["La Feria de Juguetes por el Día de Reyes se realizará el martes 5 y el miércoles 6 de enero "
                           "en la avenida Wollmann de Libertador General San Martín.",
                           "La Municipalidad dispuso cerca de 150 puestos, una cantidad similar a la de la edición anterior."],
                fuente="Canal 6 Libertador", lugar="Libertador Gral. San Martín", fecha="29/12/2026")
    base.update(kw)
    return rn.Historia(**base)


def test_numeros_en_palabras():
    assert rn.numero_a_palabras(150) == "ciento cincuenta"
    assert rn.numero_a_palabras(100) == "cien"
    assert rn.numero_a_palabras(21) == "veintiuno"
    assert rn.numero_a_palabras(1500) == "mil quinientos"
    assert rn.numero_a_palabras(31000) == "treinta y un mil"
    assert rn.a_voz("150,", {}) == "ciento cincuenta,"
    assert rn.a_voz("40°C", {}) == "cuarenta grados"
    assert rn.a_voz("19:30", {}) == "diecinueve y treinta"
    assert rn.a_voz("Wollmann.", {"Wollmann": "Uólman"}) == "Uólman."


def test_guion_no_repite_el_titular_si_la_bajada_lo_cuenta_y_nombra_la_fuente():
    frases = [f for b in rn.guion([_h()], "destacada", CFG) for f in b["frases"]]
    assert frases[0].startswith("La Feria de Juguetes")
    assert "Información de Canal 6 Libertador." in frases
    assert frases[-1] == CFG["guion"]["cierre"]
    assert not any(f.startswith("La Feria de Reyes tendrá") for f in frases)


def test_guion_lee_el_titular_si_la_bajada_no_lo_cubre():
    h = _h(titulo="Cortaron el tránsito en la ruta 34", oraciones=["Personal municipal trabaja en el lugar."])
    frases = [f for b in rn.guion([h], "destacada", CFG) for f in b["frases"]]
    assert frases[0] == "Cortaron el tránsito en la ruta 34."


def test_musica_segun_el_tipo_de_noticia():
    assert rn.tratamiento([_h()], "destacada", CFG)["tema"] == "festivo"
    trag = rn.tratamiento([_h(titulo="Murió un motociclista en la ruta 34", oraciones=["El hecho ocurrió de noche."])],
                          "urgente", CFG)
    assert trag["tema"] == "tragedia" and trag["pista"] is None
    assert rn.tratamiento([_h()], "resumen", CFG)["tema"] == "resumen"
    urg = rn.tratamiento([_h(titulo="Alerta por tormentas en Ledesma", oraciones=["Rige hasta la noche."], urgente=True)],
                         "urgente", CFG)
    assert urg["tema"] == "urgente" and urg["color"] == rn.ROJO
    pol = rn.tratamiento([_h(titulo="Operativo policial en Calilegua", oraciones=["Intervino la policía."])], "destacada", CFG)
    assert pol["tema"] == "policial"
    acc = rn.tratamiento([_h(titulo="Volcó un auto en la ruta 34", oraciones=["El conductor resultó herido."])],
                         "destacada", CFG)
    assert acc["tema"] == "tragedia" and acc["pista"] is None


def test_variantes_musicales_y_archivos_existentes():
    pistas = set()
    for tema in CFG["tratamiento"]["temas"].values():
        for nombre in tema["musica"] + ([tema["cortina"]] if tema.get("cortina") else []):
            assert (rn.DIR_ASSETS / "musica" / f"{nombre}.mp3").exists(), nombre
            if tema["musica"]:
                assert rn.credito_musica(nombre if nombre in tema["musica"] else None) or nombre not in tema["musica"]
        if tema["musica"]:
            assert len(tema["musica"]) >= 2  # nunca la misma música en todas las publicaciones
        pistas.update(tema["musica"])
    assert len(pistas) >= 10
    assert "Kevin MacLeod" in rn.credito_musica("km_wallpaper")


def test_datos_clave_salen_del_texto():
    datos = rn.datos_clave(_h())
    textos = [d["grande"] for d in datos]
    assert "5 y 6 de enero" in textos
    assert "Avenida Wollmann" in textos
    assert "≈ 150 puestos" in textos
