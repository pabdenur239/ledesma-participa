import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

from motor_noticias import crecimiento
from motor_noticias.db import Database

RAIZ = Path(__file__).resolve().parents[1]


class MetaFacebookTest(unittest.TestCase):
    def test_la_meta_de_20000_usa_solo_facebook(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            db = Database(Path(d) / "t.db")
            plan = crecimiento.seguimiento_plan(
                db, date(2026, 12, 30), {"seguidores": 1344}, {"seguidores": 321}, [])
        self.assertEqual(plan["metas"]["aspiracional"]["faltan"], 20000 - 1344)
        self.assertEqual(plan["metas"]["control"]["faltan"], 3000 - 1665)
        self.assertIn("solo Facebook", "\n".join(crecimiento._lineas_plan(plan)))


class EvaluacionSemanalTest(unittest.TestCase):
    def test_genera_el_informe_sin_modificar_la_base(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            raiz = Path(d)
            (raiz / "scripts").mkdir()
            (raiz / "data" / "metricas").mkdir(parents=True)
            (raiz / "data" / "informes").mkdir()
            shutil.copy(RAIZ / "scripts" / "evaluacion_semanal.py", raiz / "scripts")
            Database(raiz / "data" / "ledesma_participa.db")
            hoy = date.today()
            for dia, fb in ((hoy - timedelta(days=7), 1000), (hoy, 1100)):
                (raiz / "data" / "metricas" / f"meta_{dia}.json").write_text(json.dumps(
                    {"facebook": {"seguidores": {"valor": fb}}, "instagram": {"seguidores": {"valor": 300}}}
                ), encoding="utf-8")
            antes = (raiz / "data" / "ledesma_participa.db").read_bytes()
            subprocess.run([sys.executable, str(raiz / "scripts" / "evaluacion_semanal.py")],
                           check=True, capture_output=True)
            informe = (raiz / "data" / "informes" / f"semanal_{hoy}.txt").read_text(encoding="utf-8")
            self.assertIn("facebook: 1100 | semana: +100", informe)
            self.assertIn("publicadas: 0 de 0", informe)
            self.assertEqual(antes, (raiz / "data" / "ledesma_participa.db").read_bytes())


if __name__ == "__main__":
    unittest.main()
