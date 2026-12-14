"""Registro diario de cuánto sale de cada zona (objetivo orientativo
Libertador / Ledesma / Jujuy 70/20/10). Se publica en
`api/distribucion_zonas.json`: una fila por día (hora de Jujuy), que cada
regeneración del sitio actualiza; la última del día es la definitiva."""
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .categorias import territorio_vigente

ZONAS = {"local": "libertador", "departamental": "ledesma", "provincial": "jujuy"}
DIAS_GUARDADOS = 60
ART = timezone(timedelta(hours=-3))


def contar(territorios) -> dict:
    conteo = {"libertador": 0, "ledesma": 0, "jujuy": 0, "otros": 0}
    for territorio in territorios:
        conteo[ZONAS.get(territorio, "otros")] += 1
    conteo["total"] = sum(conteo.values())
    return conteo


def territorios_publicados_en_redes(db, fecha: str) -> list:
    """Territorio de cada nota publicada en Facebook ese día (sin las piezas
    institucionales)."""
    ids = [
        fila[0]
        for fila in db.conn.execute(
            "SELECT noticia_id FROM programacion_meta WHERE red_social = 'facebook' "
            "AND estado = 'publicado' AND fecha = ?",
            (fecha,),
        ).fetchall()
    ]
    noticias = [db.obtener(i) for i in ids]
    territorios = [territorio_vigente(n) for n in noticias if n]
    return [t for t in territorios if t != "institucional"]


def ids_de_portada(portada: dict) -> list:
    """Notas distintas que se ven en la portada, con su territorio."""
    vistas = {}
    notas = list(portada["urgentes"]) + ([portada["principal"]] if portada["principal"] else [])
    for _, _, items in portada["secciones"]:
        notas += items
    for nota in notas:
        vistas[nota["id"]] = nota["territorio"]
    return list(vistas.values())


def registrar(ruta: Path, ahora: datetime, portada: list, redes: list) -> None:
    hoy = ahora.astimezone(ART).date().isoformat()
    try:
        dias = json.loads(ruta.read_text(encoding="utf-8"))["dias"]
    except (OSError, ValueError, KeyError):
        dias = {}
    dias[hoy] = {"portada": contar(portada), "redes": contar(redes)}
    ruta.parent.mkdir(parents=True, exist_ok=True)
    recientes = dict(sorted(dias.items())[-DIAS_GUARDADOS:])
    ruta.write_text(
        json.dumps({"objetivo": {"libertador": 70, "ledesma": 20, "jujuy": 10}, "dias": recientes}, ensure_ascii=False, indent=1),
        encoding="utf-8",
    )
