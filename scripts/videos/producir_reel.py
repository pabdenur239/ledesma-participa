"""Produce un Reel con el formato de noticiero aprobado (30/12/2026).

Corre en el entorno de voz aparte (.venv-voz: torch CPU, Chatterbox, Whisper),
llamado por motor_noticias/reels_formato.py desde el ciclo de Reels. No publica
nada: deja el MP4 y escribe el informe en JSON.

    .venv-voz/bin/python scripts/videos/producir_reel.py <pedido.json> <informe.json>

Con "modo": "prelocutar" y "guiones": [{tipo, historias}] solo prepara la voz de esas
notas (de a una frase, con tope de tiempo y de carga) y no produce video.

pedido.json: {"tipo": "urgente|destacada|resumen", "salida": "...mp4",
              "fecha_legible": "dd/mm/aaaa", "historias": [{id, titulo, oraciones,
              fuente, lugar, territorio, categoria, urgente, foto, fecha}]}
Salida: 0 si el Reel pasó el control de calidad; 3 si no (motivo en el informe).
"""
import json
import sys
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from motor_noticias.reels_noticiero import (  # noqa: E402
    ErrorReel, Historia, VozGuardada, cargar_config, cargar_material, prelocutar, producir_reel)


def historias_de(pedido: dict, cfg: dict, con_material: bool = True) -> list:
    salida = []
    for h in pedido["historias"]:
        foto = Path(h["foto"]) if h.get("foto") else None
        salida.append(Historia(
            id=int(h["id"]), titulo=h["titulo"], oraciones=list(h.get("oraciones") or []),
            fuente=h.get("fuente") or "Ledesma Participa", lugar=h.get("lugar") or "Jujuy",
            territorio=h.get("territorio") or "local", categoria=h.get("categoria"),
            urgente=bool(h.get("urgente")), foto=foto if foto and foto.is_file() else None,
            fecha=h.get("fecha") or pedido.get("fecha_legible", ""),
            material=cargar_material(int(h["id"]), h.get("fecha") or pedido.get("fecha_legible", ""), cfg)
            if con_material else []))
    return salida


def main(ruta_pedido: str, ruta_informe: str) -> int:
    pedido = json.loads(Path(ruta_pedido).read_text(encoding="utf-8"))
    informe_path = Path(ruta_informe)
    try:
        cfg = cargar_config()
        if pedido.get("modo") == "prelocutar":
            # voz por adelantado para notas candidatas a Reel: no produce video ni publica
            voz = VozGuardada(cfg)
            voz.limpiar(float(cfg["voz"].get("guardado_dias", 3)))
            pedidos = [{"tipo": g["tipo"], "frases": g.get("frases") or [],
                        "historias": historias_de(g, cfg, con_material=False)} for g in pedido["guiones"]]
            informe = prelocutar(pedidos, cfg, voz, float(pedido.get("limite_s", 420)), pedido.get("carga_maxima"))
            informe.update(aprobado=True, tiempos=voz.tiempos)
            informe_path.write_text(json.dumps(informe, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
            return 0
        informe = producir_reel(historias_de(pedido, cfg), pedido["tipo"], Path(pedido["salida"]),
                                pedido["fecha_legible"], cfg=cfg)
        informe["aprobado"] = True
        codigo = 0
    except ErrorReel as error:
        informe, codigo = {"aprobado": False, "motivo": str(error)[:400]}, 3
    except Exception as error:  # noqa: BLE001 — el ciclo de Reels lee el motivo
        informe = {"aprobado": False, "motivo": f"{type(error).__name__}: {error}"[:400],
                   "detalle": traceback.format_exc()[-1500:]}
        codigo = 3
    informe_path.write_text(json.dumps(informe, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    return codigo


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2]))
