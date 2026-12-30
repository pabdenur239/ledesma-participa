"""Puente al formato aprobado: sin torch ni red (la producción se simula)."""
import json
from pathlib import Path

import pytest

from motor_noticias import reels_formato


def _cfg(tmp_path, python):
    p = tmp_path / "cfg.json"
    p.write_text(json.dumps({"entorno": {"python": str(python), "nice": 19, "limite_s": 60}}), encoding="utf-8")
    return p


def test_sin_entorno_no_disponible(tmp_path):
    assert not reels_formato.disponible(_cfg(tmp_path, tmp_path / "no-existe"))


def test_pedido_con_prioridad_baja_y_reel_aprobado(tmp_path):
    vistos = {}

    def ejecutar(cmd, pedido, informe):
        vistos["cmd"] = cmd
        vistos["pedido"] = json.loads(Path(pedido).read_text(encoding="utf-8"))
        Path(vistos["pedido"]["salida"]).write_bytes(b"mp4")
        Path(informe).write_text(json.dumps({"aprobado": True, "noticias": [5]}), encoding="utf-8")
        return 0

    salida = tmp_path / "r.mp4"
    inf = reels_formato.producir([{"id": 5, "titulo": "T"}], "urgente", salida, "30/12/2026",
                                 cfg_path=_cfg(tmp_path, tmp_path / "py"), ejecutar=ejecutar)
    assert inf["noticias"] == [5] and salida.exists()
    assert vistos["cmd"][:3] == ["nice", "-n", "19"]
    assert vistos["pedido"]["tipo"] == "urgente"


def test_reel_rechazado_no_deja_archivo(tmp_path):
    def ejecutar(cmd, pedido, informe):
        salida = json.loads(Path(pedido).read_text(encoding="utf-8"))["salida"]
        Path(salida).write_bytes(b"a medias")
        Path(informe).write_text(json.dumps({"aprobado": False, "motivo": "la música tapa la voz"}), encoding="utf-8")
        return 3

    salida = tmp_path / "r.mp4"
    with pytest.raises(reels_formato.ReelNoAprobado, match="música"):
        reels_formato.producir([{"id": 1}], "resumen", salida, "30/12/2026",
                               cfg_path=_cfg(tmp_path, tmp_path / "py"), ejecutar=ejecutar)
    assert not salida.exists()


def test_prelocutar_corre_con_prioridad_baja_y_nunca_lanza(tmp_path):
    vistos = {}

    def ejecutar(cmd, pedido, informe):
        vistos["cmd"] = cmd
        vistos["pedido"] = json.loads(Path(pedido).read_text(encoding="utf-8"))
        Path(informe).write_text(json.dumps({"aprobado": True, "generadas": 3, "faltan": 0}), encoding="utf-8")

    inf = reels_formato.prelocutar([{"tipo": "resumen", "historias": [{"id": 1}]}], 300, 8.0,
                                   cfg_path=_cfg(tmp_path, tmp_path / "py"), ejecutar=ejecutar)
    assert inf["generadas"] == 3
    assert vistos["cmd"][:5] == ["nice", "-n", "19", "ionice", "-c3"]
    assert vistos["pedido"]["modo"] == "prelocutar" and vistos["pedido"]["carga_maxima"] == 8.0
    assert reels_formato.prelocutar([], 300, 8.0, cfg_path=_cfg(tmp_path, tmp_path / "no"))["aprobado"] is False
