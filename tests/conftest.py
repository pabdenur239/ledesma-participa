import pytest

from motor_noticias import zona


@pytest.fixture(autouse=True)
def _sin_filtro_de_zona(request, monkeypatch):
    """Las pruebas anteriores al filtro de zona (14/12/2026) miden otras reglas
    con noticias inventadas sin lugar; la de la zona está en test_zona_jujuy."""
    if request.module.__name__.endswith("test_zona_jujuy"):
        return
    monkeypatch.setattr(zona, "filtro_de_zona_activo", lambda path=None: False)


@pytest.fixture(autouse=True)
def _el_nino_sin_red(monkeypatch, tmp_path):
    """La generación del sitio consulta NOAA y el SMN (24/12/2026): en las
    pruebas, nunca la red ni el estado real de data/."""
    from motor_noticias import el_nino_fuentes

    monkeypatch.setenv("LEDESMA_EL_NINO_SIN_RED", "1")
    monkeypatch.setattr(el_nino_fuentes, "ESTADO_PATH_DEFAULT", tmp_path / "el_nino_estado.json")
