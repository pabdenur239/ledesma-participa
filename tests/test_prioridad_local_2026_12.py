"""Ajustes editoriales del 14/12/2026 (prioridad a lo local).

Casos reales de la semana 7–13/12/2026:
- La reelección de Marcelo Soruco al frente del Concejo Deliberante de
  Libertador (Canal 6, 11/12) no llegó al sitio: el motor retenía todo lo
  institucional municipal para revisión manual.
- Un choque en Alto Comedero salió como departamental por "Avenida Valle
  Grande" (Valle Grande es otro departamento).
- Un parte policial con 17 operativos en varias localidades salió como local
  porque Libertador aparecía en el listado.
- Dos análisis económicos nacionales de Infobae salieron como URGENTE.
"""
import unittest
from datetime import datetime, timezone

from motor_noticias import portal
from motor_noticias.riesgo_editorial import evaluar_riesgo_editorial
from motor_noticias.scoring_editorial import evaluar_noticia
from motor_noticias.territorio import clasificar_territorio

AHORA = datetime(2026, 12, 13, 13, 0, tzinfo=timezone.utc)


class TestConcejoNoQuedaRetenido(unittest.TestCase):
    def test_eleccion_de_autoridades_del_concejo_no_requiere_revision(self):
        r = evaluar_riesgo_editorial(
            "Marcelo Soruco fue reelegido al frente del Concejo Deliberante de Libertador",
            "En la sesión preparatoria, los concejales de Libertador General San Martín "
            "reeligieron a Marcelo Soruco como presidente del Concejo Deliberante.",
        )
        self.assertFalse(r["requiere_revision_especial"])
        self.assertIsNone(r["categoria_riesgo"])

    def test_obra_municipal_no_requiere_revision(self):
        r = evaluar_riesgo_editorial(
            "El Intendente anunció obras en el barrio San José",
            "El Intendente de la Municipalidad presentó un nuevo plan de obras.",
        )
        self.assertFalse(r["requiere_revision_especial"])

    def test_figura_publica_relacionada_sigue_retenida(self):
        r = evaluar_riesgo_editorial(
            "Pablo Abdenur participó de una sesión del Concejo Deliberante",
            "Pablo Abdenur estuvo presente en la sesión del Concejo.",
        )
        self.assertTrue(r["requiere_revision_especial"])
        self.assertEqual(r["categoria_riesgo"], "figura_publica_relacionada")

    def test_judicial_sigue_retenido_aunque_mencione_al_municipio(self):
        r = evaluar_riesgo_editorial(
            "Imputaron a un funcionario de la Municipalidad",
            "La Fiscalía imputó a un funcionario municipal por presunto fraude.",
        )
        self.assertTrue(r["requiere_revision_especial"])
        self.assertNotEqual(r["categoria_riesgo"], "institucional_municipal")


class TestTerritorioMasPreciso(unittest.TestCase):
    def test_avenida_valle_grande_en_alto_comedero_es_provincial(self):
        r = clasificar_territorio(
            "Chocó a un motociclista de 16 años en Alto Comedero y huyó antes de que llegara la Policía",
            "El hecho ocurrió sobre la Avenida Valle Grande, en el barrio Alto Comedero de "
            "San Salvador de Jujuy. El conductor escapó antes de que llegara la Policía.",
        )
        self.assertEqual(r["territorio"], "provincial")

    def test_listado_de_localidades_no_vuelve_local_un_parte_provincial(self):
        r = clasificar_territorio(
            "Secuestraron casi mil dosis de droga en 17 operativos",
            "Los procedimientos se realizaron en San Salvador de Jujuy, Palpalá, Perico, "
            "La Quiaca, Humahuaca y Libertador General San Martín.",
        )
        self.assertEqual(r["territorio"], "provincial")

    def test_hecho_en_libertador_sigue_siendo_local(self):
        r = clasificar_territorio(
            "Estafaron a un vecino de Libertador con un falso préstamo",
            "Un vecino de Libertador General San Martín denunció que le vaciaron la cuenta.",
        )
        self.assertEqual(r["territorio"], "local")

    def test_mencion_de_jujuy_no_cuenta_como_otra_localidad(self):
        r = clasificar_territorio(
            "Vialidad repara la Ruta 34 en Libertador",
            "Vialidad de Jujuy trabaja en el tramo de la Ruta Nacional 34 en Libertador "
            "General San Martín. El gobernador Carlos Sadir recorrió la obra.",
        )
        self.assertEqual(r["territorio"], "local")

    def test_chalican_es_departamental(self):
        r = clasificar_territorio("Corte de agua en Chalicán", "Vecinos de Chalicán sin agua desde ayer.")
        self.assertEqual(r["territorio"], "departamental")


class TestAnalisisEconomicoNoEsUrgente(unittest.TestCase):
    def _clasificacion(self, titulo, texto, url):
        e = evaluar_noticia(
            {
                "titulo_original": titulo,
                "texto_original": texto,
                "nombre_fuente": "Infobae",
                "url_fuente": url,
                "origen_ingreso": "automatico",
                "fecha_recoleccion": "2026-12-13T12:00:00+00:00",
            },
            ahora=AHORA,
        )
        # Es análisis/opinión: no puede ir a la franja de urgentes.
        self.assertEqual(e["tematica"], "politica_opinion")
        return e["clasificacion"]

    def test_vision_de_ex_funcionario_del_fmi_no_es_urgente(self):
        c = self._clasificacion(
            "Posible cepo, dólar y deuda: la visión de un ex funcionario del FMI para que la "
            "Argentina preserve el cambio de rumbo que inició Milei",
            "Tras el salto del dólar de esta semana, un ex funcionario del FMI advierte sobre el "
            "riesgo de un nuevo cepo y de una devaluación, y analiza el impacto en la inflación, "
            "los salarios y la deuda.",
            "https://www.infobae.com/economia/2026/12/13/posible-cepo/",
        )
        self.assertNotEqual(c, "urgente")

    def test_carry_trade_no_es_urgente(self):
        c = self._clasificacion(
            "El carry trade perdió terreno con el salto del dólar y quedó reservado sólo para valientes",
            "El salto del dólar de esta semana golpeó la estrategia de carry trade. Con la "
            "inflación y las tasas en juego, los ahorristas evalúan el riesgo de una devaluación.",
            "https://www.infobae.com/economia/2026/12/13/el-carry-trade/",
        )
        self.assertNotEqual(c, "urgente")


class TestPortalMenosRelleno(unittest.TestCase):
    def test_topes_externos_dejan_lugar_a_lo_local(self):
        externos = sum(portal.TOPES_POR_TERRITORIO.values())
        self.assertLessEqual(externos, 20)
        self.assertLessEqual(portal.TOPES_POR_TERRITORIO["nacional"], 5)

    def test_horoscopo_no_entra_como_noticia(self):
        self.assertIn("horoscopo", portal.PERIODICAS_EXCLUIDAS)


if __name__ == "__main__":
    unittest.main()
