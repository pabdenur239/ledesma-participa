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


def test_identidad_sonora_unica_y_adaptada():
    temas = CFG["tratamiento"]["temas"]
    pistas = {p for t in temas.values() for p in t["musica"]}
    assert pistas == {"km_movement_proposition"}  # una sola cortina institucional, estable
    assert (rn.DIR_ASSETS / "musica" / "km_movement_proposition.mp3").exists()
    assert "Kevin MacLeod" in rn.credito_musica("km_movement_proposition")
    assert temas["tragedia"]["musica"] == []
    assert temas["urgente"]["nivel_db"] < temas["general"]["nivel_db"]
    assert temas["policial"]["nivel_db"] < temas["urgente"]["nivel_db"]


def test_datos_clave_salen_del_texto():
    datos = rn.datos_clave(_h())
    textos = [d["grande"] for d in datos]
    assert "5 y 6 de enero" in textos
    assert "Avenida Wollmann" in textos
    assert "≈ 150 puestos" in textos


def test_voz_guardada_se_genera_una_vez_y_se_invalida_si_cambia_el_texto(tmp_path):
    import numpy as np

    cfg = rn.cargar_config()

    class Motor:
        sr = 24000
        llamadas = 0

        def crudo(self, texto, velocidad):
            Motor.llamadas += 1
            return 1.0, np.zeros(2400, dtype=np.float32) + 0.1, [(w, i * 0.02, i * 0.02 + 0.02)
                                                                for i, w in enumerate(texto.split())]

    voz = rn.VozGuardada(cfg, carpeta=tmp_path, crear=Motor)
    x, tiempos = voz.sintetizar("Corte de agua en Calilegua.", 1.0)
    assert Motor.llamadas == 1 and len(x) == 2400 and len(tiempos) == 5
    otra = rn.VozGuardada(cfg, carpeta=tmp_path, crear=lambda: (_ for _ in ()).throw(AssertionError("motor")))
    otra.sintetizar("Corte de agua en Calilegua.", 1.0)  # guardada: no carga el motor
    assert otra.estado["guardadas_usadas"] == 1
    assert voz.clave("Corte de agua en Calilegua.") != voz.clave("Corte de luz en Calilegua.")  # nota corregida


def test_prelocutar_respeta_tiempo_y_carga(tmp_path):
    cfg = rn.cargar_config()

    class Voz:
        hechas = []

        def tiene(self, t):
            return False

        def generar(self, t):
            Voz.hechas.append(t)

    h = rn.Historia(id=1, titulo="Corte de agua en Calilegua", oraciones=["Será el jueves."], fuente="Info Yunga",
                    lugar="Calilegua")
    inf = rn.prelocutar([{"tipo": "destacada", "historias": [h]}], cfg, Voz(), limite_s=60, carga_maxima=-1)
    assert inf["motivo"] == "carga alta" and inf["generadas"] == 0
    inf = rn.prelocutar([{"tipo": "destacada", "historias": [h]}], cfg, Voz(), limite_s=60, carga_maxima=None)
    assert inf["faltan"] == 0 and inf["generadas"] == len(Voz.hechas) >= 2


def test_frases_fijas_coinciden_con_las_del_guion():
    cfg = rn.cargar_config()

    class Voz:
        hechas = []

        def tiene(self, t):
            return False

        def generar(self, t):
            Voz.hechas.append(t)

    h = rn.Historia(id=1, titulo="Corte de agua en Calilegua", oraciones=["Será el jueves."], fuente="Info Yunga",
                    lugar="Calilegua")
    fijas = [cfg["guion"]["cierre"], cfg["guion"]["credito_fuente"].format(fuente="Info Yunga")]
    rn.prelocutar([{"tipo": "fijas", "frases": fijas, "historias": []}], cfg, Voz(), 60, None)
    del_guion = rn.frases_habladas(rn.guion([h], "urgente", cfg), cfg)
    assert all(t in del_guion for t in Voz.hechas) and len(Voz.hechas) == 2
