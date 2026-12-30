"""Reel de demostración del formato noticiero a partir de una noticia ya
publicada en la web (docs/api/noticia/<id>.json de la rama main). No publica
nada: solo deja el MP4 y un informe JSON al lado.

    python3 scripts/videos/demo_reel_noticiero.py <noticia.json> <salida.mp4> [destacada|urgente] [locucion.json]

locucion.json: locución ya generada por el motor de voz en otra máquina (WAV por
frase + marcas por palabra), como la que deja scripts/videos/voces/evaluar_voces.py.
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from motor_noticias.control_editorial import revisar_texto, revisar_titular  # noqa: E402
from motor_noticias.reels_noticiero import Historia, VozArchivos, frases_de, producir_reel  # noqa: E402


def historia_desde_api(d: dict) -> Historia:
    titulo = revisar_titular(d["titulo"]).texto
    texto = revisar_texto(" ".join(d.get("texto_parrafos") or [d.get("bajada") or ""])).texto
    lugar = d.get("localidad") or d.get("territorio_etiqueta") or "Jujuy"
    if lugar == "Libertador":
        lugar = "Libertador Gral. San Martín"
    fecha = d["fecha_iso"][8:10] + "/" + d["fecha_iso"][5:7] + "/" + d["fecha_iso"][:4]
    return Historia(id=int(d["id"]), titulo=titulo, oraciones=frases_de(texto), fuente=d["fuente_nombre"],
                    lugar=lugar, territorio=d.get("territorio", "local"), categoria=d.get("categoria_tema"),
                    urgente=bool(d.get("urgente")), foto=None, fecha=fecha)


if __name__ == "__main__":
    datos = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    tipo = sys.argv[3] if len(sys.argv) > 3 else "destacada"
    h = historia_desde_api(datos)
    voz = VozArchivos(Path(sys.argv[4])) if len(sys.argv) > 4 else None
    informe = producir_reel([h], tipo, Path(sys.argv[2]), h.fecha, voz=voz)
    Path(sys.argv[2]).with_suffix(".json").write_text(json.dumps(informe, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(informe, ensure_ascii=False, indent=2))
