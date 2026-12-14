import pytest

from motor_noticias import zona


@pytest.fixture(autouse=True)
def _sin_filtro_de_zona(request, monkeypatch):
    """Las pruebas anteriores al filtro de zona (14/12/2026) miden otras reglas
    con noticias inventadas sin lugar; la de la zona está en test_zona_jujuy."""
    if request.module.__name__.endswith("test_zona_jujuy"):
        return
    monkeypatch.setattr(zona, "filtro_de_zona_activo", lambda path=None: False)
