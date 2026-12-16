#!/usr/bin/env python3
"""Respaldo LOCAL (en el VPS) de la vigilancia de corte: lo corre un timer systemd cada 15 minutos.
Usa exactamente las mismas reglas que scripts/vigilar_publicacion.py (que corre fuera, en GitHub Actions, y es la unica
que detecta la caida del servidor entero). Aca se escribe el estado en data/estado_vigilancia.json (lo lee el panel / el
informe) y, si hay problemas, se registra un aviso por ciclo en el journal. No cuesta nada y no publica."""
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import vigilar_publicacion as vp  # noqa: E402

ESTADO = Path(__file__).resolve().parent.parent / "data" / "estado_vigilancia.json"


def correr(url=vp.SITIO, estado_path=ESTADO, leer=vp.leer_estado, ahora=None):
    ahora = ahora or datetime.now(timezone.utc)
    problemas = vp.evaluar(leer(url), ahora)
    previo = {}
    try:
        previo = json.loads(Path(estado_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    desde = previo.get("problema_desde") if problemas and previo.get("problemas") else (ahora.isoformat() if problemas else None)
    Path(estado_path).parent.mkdir(parents=True, exist_ok=True)
    Path(estado_path).write_text(json.dumps({"revisado_en": ahora.isoformat(), "ok": not problemas, "problemas": problemas,
                                             "problema_desde": desde}, ensure_ascii=False, indent=2), encoding="utf-8")
    return problemas


def main():
    problemas = correr()
    for p in problemas:
        print("ALERTA DE CORTE:", p, file=sys.stderr)
    return 1 if problemas else 0


if __name__ == "__main__":
    sys.exit(main())
