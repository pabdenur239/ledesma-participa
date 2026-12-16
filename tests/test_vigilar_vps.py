import json
from datetime import datetime, timedelta, timezone

from scripts import vigilar_vps as v


def test_ok_y_alerta_conservan_desde(tmp_path):
    f = tmp_path / "e.json"
    ahora = datetime(2026, 12, 15, 15, 0, tzinfo=timezone.utc)
    viejo = {"generado_en": (ahora - timedelta(hours=3)).isoformat(), "ultima_publicacion_redes": ahora.isoformat()}
    assert v.correr(estado_path=f, leer=lambda u: viejo, ahora=ahora)
    d1 = json.loads(f.read_text())["problema_desde"]
    assert v.correr(estado_path=f, leer=lambda u: viejo, ahora=ahora + timedelta(minutes=15))
    assert json.loads(f.read_text())["problema_desde"] == d1
    bueno = {"generado_en": (ahora).isoformat(), "ultima_publicacion_redes": ahora.isoformat()}
    assert not v.correr(estado_path=f, leer=lambda u: bueno, ahora=ahora + timedelta(minutes=16))
    assert json.loads(f.read_text())["ok"] is True
