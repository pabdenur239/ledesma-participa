"""Evaluacion semanal (consenso 30/12/2026). Solo lee datos; escribe data/informes/semanal_AAAA-MM-DD.txt."""
import json, sqlite3
from datetime import date, timedelta
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
BASE_FECHA, META_FECHA, META_FB = date(2026, 12, 30), date(2027, 5, 1), 20000
BASE = {"facebook": 1344, "instagram": 321}

def seguidores(dia, red):
    try:
        d = json.loads((RAIZ / "data/metricas" / f"meta_{dia}.json").read_text(encoding="utf-8"))
        return int(d[red]["seguidores"]["valor"])
    except (OSError, KeyError, TypeError, ValueError):
        return None

hoy = date.today()
L = [f"EVALUACION SEMANAL LEDESMA PARTICIPA - {hoy} (interno, no se publica)", ""]
for red in BASE:
    actual, antes = seguidores(hoy, red), seguidores(hoy - timedelta(days=7), red)
    L.append(f"{red}: {actual if actual is not None else 'NO DISPONIBLE'}"
             + (f" | semana: {actual - antes:+d}" if actual is not None and antes is not None else "")
             + (f" | desde el 30/12: {actual - BASE[red]:+d}" if actual is not None else ""))
fb = seguidores(hoy, "facebook")
if fb is not None and hoy < META_FECHA:
    semanas = (META_FECHA - hoy).days / 7
    L.append(f"meta Facebook {META_FB} al {META_FECHA}: faltan {META_FB - fb}; necesarios por semana {round((META_FB - fb) / semanas)}")

db = sqlite3.connect(f"file:{RAIZ / 'data/ledesma_participa.db'}?mode=ro", uri=True)
# Notas recolectadas hace 2 a 9 dias (ya tuvieron tiempo de publicarse o vencer).
total, publicadas = db.execute(
    "select count(*), coalesce(sum(estado='publicada'),0) from noticias where territorio in ('local','departamental')"
    " and coalesce(requiere_revision_especial,0)=0 and coalesce(nombre_fuente,'') not like 'Informe%'"
    " and substr(fecha_recoleccion,1,10) between ? and ?",
    (str(hoy - timedelta(days=9)), str(hoy - timedelta(days=2)))).fetchone()
L.append(f"notas locales sin riesgo publicadas: {publicadas} de {total}" + (f" ({100 * publicadas // total}%)" if total else ""))
L.append("alcance mediano por tipo: no disponible en el servidor; completar en la revision con Metricool")

texto = "\n".join(L) + "\n"
salida = RAIZ / "data/informes" / f"semanal_{hoy}.txt"
salida.write_text(texto, encoding="utf-8")
print(texto)
