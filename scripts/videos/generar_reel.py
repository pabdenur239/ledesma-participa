#!/usr/bin/env python3
"""Genera un Reel noticiero a partir de un pedido JSON. Corre en .venv-voz; no publica.

    python generar_reel.py pedido.json salida.mp4 informe.json
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from motor_noticias import reels_noticiero as rn  # noqa: E402


def main(pedido: str, salida: str, informe: str) -> None:
    datos = json.loads(Path(pedido).read_text(encoding="utf-8"))
    cfg = rn.cargar_config()
    historias = []
    for h in datos["historias"]:
        h = dict(h, foto=Path(h["foto"]) if h.get("foto") else None)
        h["material"] = rn.cargar_material(h["id"], h["fecha"], cfg)
        historias.append(rn.Historia(**h))
    resultado = rn.producir_reel(historias, datos["tipo"], Path(salida), datos["fecha"], cfg=cfg)
    Path(informe).write_text(json.dumps(resultado, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main(*sys.argv[1:4])
