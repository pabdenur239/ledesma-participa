"""Plan editorial del 28/12/2026: cuota local, fuentes, fechas vencidas,
URGENTE con riesgo real, separación DOSIS/política, invitación a vecinos,
Reels semanales y seguimiento de metas."""
import json
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import pytest

from motor_noticias import motor_editorial as me
from motor_noticias.ciclo_continuo import FUENTES_CONTINUAS
from motor_noticias.db import Database
from motor_noticias.fechas import referencia_temporal_vencida
from motor_noticias.meta import contenido
from motor_noticias.models import Estado, Noticia
from motor_noticias.publicidad import cargar_config as cargar_publicidad, comercios_activos, elegir_comercio
from motor_noticias.scoring_editorial import SENALES_RIESGO_REAL_DEFECTO, _clasificar, motivo_descarte_urgente
from motor_noticias.separacion_editorial import motivo_separacion

UTC = timezone.utc
_N = iter(range(1, 10_000))


def _noticia(db, territorio, titulo=None, estado=Estado.PREPARADA.value, ahora=None, **extra):
    n = next(_N)
    ahora = ahora or datetime.now(UTC)
    noticia = Noticia(
        id=None,
        titulo_original=titulo or f"Noticia {territorio} {n}",
        texto_original="Texto con contenido suficiente para explicar el hecho de prueba.",
        url_fuente=f"https://ejemplo.test/{n}",
        url_normalizada=f"https://ejemplo.test/{n}",
        nombre_fuente="Fuente",
        fecha_fuente=ahora.isoformat(),
        fecha_recoleccion=ahora.isoformat(),
        estado=estado,
        hash_contenido=f"h{n}",
        territorio=territorio,
        motivo_territorio="prueba",
        revision_estado="aprobada",
        titulo_preparado=titulo or f"Noticia {territorio} {n}",
        texto_preparado="Texto preparado de prueba.",
        **extra,
    )
    db.guardar(noticia)
    return noticia


@pytest.fixture
def db():
    with tempfile.TemporaryDirectory() as d:
        base = Database(Path(d) / "t.db")
        yield base
        base.close()


def _publicar_fb(db, noticia, cuando):
    pid = db.reservar_programacion_meta(cuando.strftime("%Y-%m-%d"), f"{next(_N):05d}", noticia.id, "facebook", cuando.isoformat())
    db.actualizar_programacion_meta(pid, "publicado", publicada_en=cuando.isoformat())


# -- 1. Fuentes -----------------------------------------------------------------

def test_tmz_fuera_del_ciclo():
    assert "tmz" not in [f[0] for f in FUENTES_CONTINUAS]


# -- 1. Cuota local -------------------------------------------------------------

def test_estado_cuota_cuenta_solo_noticias(db):
    ahora = datetime.now(UTC)
    for territorio in ("local", "provincial", "provincial"):
        _publicar_fb(db, _noticia(db, territorio, estado=Estado.PUBLICADA.value), ahora - timedelta(hours=2))
    _publicar_fb(db, _noticia(db, "institucional", estado=Estado.PUBLICADA.value, origen_ingreso="institucional"),
                 ahora - timedelta(hours=1))
    cuota = me.estado_cuota_local(db, ahora)
    assert (cuota["locales"], cuota["total"]) == (1, 3)
    assert me._bajo_cuota_local(1, 3, 0.5) and not me._bajo_cuota_local(2, 4, 0.5)
    assert me._bajo_cuota_local(0, 0, 0.5)


def _evaluacion(base):
    return {"base": base, "total": base, "clima_rutinario": False}


def _cascada(db, notas, prioridad_local):
    puntajes = {n.id: p for n, p in notas}
    with patch.object(me, "evaluar_noticia", side_effect=lambda noticia, *a, **k: _evaluacion(puntajes[noticia["id"]])), \
            patch.object(me, "_rango_candidata", side_effect=lambda n, s, b: me._RANGO_DESEMPATE.get(n["territorio"])), \
            patch.object(me, "_apta_para_circuito_automatico", return_value=True), \
            patch.object(me, "penalizacion_repeticion", return_value=0):
        return me._buscar_candidato_cascada(
            db, set(), (datetime.now(UTC) - timedelta(days=2)).isoformat(), {}, datetime.now(UTC), [], {},
            prioridad_local=prioridad_local,
        )


def test_bajo_cuota_gana_la_local_aunque_puntue_menos(db):
    local = _noticia(db, "local")
    provincial = _noticia(db, "provincial")
    elegida = _cascada(db, [(local, 30), (provincial, 50)], prioridad_local=True)
    assert elegida["id"] == local.id
    assert _cascada(db, [(local, 30), (provincial, 50)], prioridad_local=False)["id"] == provincial.id


def test_bajo_cuota_no_hay_relleno_de_otro_territorio(db):
    provincial = _noticia(db, "provincial")
    assert _cascada(db, [(provincial, 40)], prioridad_local=True) is None
    importante = _noticia(db, "provincial")
    umbral = me._cargar_config_scoring()["umbrales"]["importante"]
    assert _cascada(db, [(provincial, 40), (importante, umbral + 5)], prioridad_local=True)["id"] == importante.id


def test_agenda_json_tiene_la_cuota():
    config = me._config_cuota_local()
    assert config["proporcion"] == 0.5 and config["dias"] == 7


# -- 2. Fechas vencidas ---------------------------------------------------------

AGUINALDO = {"titulo_original": "Este martes comienza el pago del aguinaldo", "fecha_fuente": "2026-12-21T10:00:00-03:00"}


def test_este_martes_vencido_el_miercoles():
    assert not referencia_temporal_vencida(AGUINALDO, datetime(2026, 12, 22, 15, tzinfo=UTC))
    assert referencia_temporal_vencida(AGUINALDO, datetime(2026, 12, 23, 15, tzinfo=UTC))


def test_alerta_para_este_miercoles_vencida_el_jueves():
    alerta = {"titulo_original": "Alerta por tormentas para este miércoles en Jujuy",
              "fecha_fuente": "2026-12-22T20:00:00-03:00"}
    assert referencia_temporal_vencida(alerta, datetime(2026, 12, 24, 12, tzinfo=UTC))
    assert not referencia_temporal_vencida(alerta, datetime(2026, 12, 23, 12, tzinfo=UTC))


@pytest.mark.parametrize("titulo", ["Corte de luz por la mañana en barrio Norte", "Obras en la avenida Wollmann"])
def test_sin_referencia_relativa_no_vence(titulo):
    nota = {"titulo_original": titulo, "fecha_fuente": "2026-12-01T10:00:00-03:00"}
    assert not referencia_temporal_vencida(nota, datetime(2026, 12, 28, tzinfo=UTC))


def test_hoy_y_manana():
    nota = {"titulo_original": "Hoy y mañana habrá cortes programados", "fecha_fuente": "2026-12-26T09:00:00-03:00"}
    assert not referencia_temporal_vencida(nota, datetime(2026, 12, 27, 15, tzinfo=UTC))
    assert referencia_temporal_vencida(nota, datetime(2026, 12, 28, 15, tzinfo=UTC))


# -- 2. URGENTE solo con riesgo real --------------------------------------------

@pytest.mark.parametrize("titulo,motivo", [
    ("Choque en la Ruta 34: sin heridos", "sin_riesgo_real"),
    ("Alerta amarilla por tormentas en Jujuy", "alerta_leve"),
])
def test_descartes_de_urgente(titulo, motivo):
    assert motivo_descarte_urgente({"titulo_original": titulo}) == motivo


def test_alerta_roja_puede_ser_urgente():
    assert motivo_descarte_urgente({"titulo_original": "Jujuy bajo alerta roja por tormentas"}) is None


def test_senal_sin_riesgo_no_alcanza_para_urgente():
    from motor_noticias.scoring_editorial import cargar_config

    config = cargar_config()
    componentes = {"urgencia": 20, "relevancia": 15}
    noticia = {"titulo_original": "Libertador: anuncian aumento", "origen_ingreso": "automatico"}
    clase, _ = _clasificar(noticia, "local", 95, componentes, ["economia_inmediata"], False, config)
    assert clase != "urgente"
    clase, _ = _clasificar(noticia, "local", 95, componentes, ["incendio"], False, config)
    assert clase == "urgente"
    assert "accidente" not in SENALES_RIESGO_REAL_DEFECTO


# -- 2. Separación DOSIS / política ----------------------------------------------

def test_separacion():
    assert motivo_separacion({"titulo_original": "Promo de DOSIS Jeans en zapatillas"}) == "comercio_propio"
    assert motivo_separacion({"titulo_original": "Arranca la segunda dosis de la vacuna"}) is None
    saludo = {"titulo_original": "El concejal Pablo Abdenur saludó a los vecinos", "revision_estado": "aprobada",
              "revision_automatica": True}
    assert motivo_separacion(saludo) == "comunicacion_partidaria"
    assert motivo_separacion({**saludo, "revision_automatica": False}) is None


def test_dosis_fuera_de_la_rotacion_comercial():
    config = cargar_publicidad()
    assert "dosis_jeans" not in [c["id"] for c in comercios_activos(config)]
    assert elegir_comercio(config, [])["id"] != "dosis_jeans"


# -- 4. Invitación a vecinos e impacto local --------------------------------------

def _dict(n: Noticia) -> dict:
    return dict(n.__dict__)


def test_invitacion_en_nota_local_y_no_en_policial(db):
    local = _dict(_noticia(db, "local", titulo="Libertador: obras en la avenida Wollmann", localidad="Libertador General San Martín"))
    with patch.object(contenido, "etiqueta_territorio_copy", return_value="LIBERTADOR"), \
            patch.object(contenido, "_categoria_de", return_value="general"):
        assert contenido.invita_a_comunidad(local)
    with patch.object(contenido, "etiqueta_territorio_copy", return_value="LIBERTADOR"), \
            patch.object(contenido, "_categoria_de", return_value="policiales"):
        assert not contenido.invita_a_comunidad(local)


def test_linea_impacto_local_solo_con_lugares_de_la_fuente():
    nota = {"titulo_original": "Alerta por tormentas en Jujuy",
            "texto_original": "El SMN incluye a Ledesma y Calilegua en la alerta."}
    with patch.object(contenido, "etiqueta_territorio_copy", return_value="JUJUY"):
        linea = contenido.linea_impacto_local(nota, ["Rige una alerta por tormentas fuertes."])
        assert linea == "En la zona: la información de la fuente incluye a Calilegua y el departamento Ledesma."
        assert contenido.linea_impacto_local({**nota, "texto_original": "Rige en toda la provincia."}, ["x"]) is None


# -- 3. Reels semanales ---------------------------------------------------------

class _ClienteFalso:
    def __init__(self):
        self.reels = []

    def publicar_reel_facebook(self, ruta, texto, dry_run=True):
        self.reels.append(("facebook", texto))
        return "fb-1"


def test_reel_del_dia_publica_una_local_y_respeta_el_cupo(db, tmp_path):
    ahora = datetime(2026, 12, 28, 23, 0, tzinfo=UTC)  # 20:00 en Jujuy
    local = _noticia(db, "local", titulo="Libertador: vecinos limpian la plaza central", estado=Estado.PUBLICADA.value,
                     ahora=ahora - timedelta(hours=3))
    _publicar_fb(db, local, ahora - timedelta(hours=2))
    placa = tmp_path / "placa.png"
    placa.write_bytes(b"png")
    cliente = _ClienteFalso()
    config = {**json.loads(Path("config/reels.json").read_text(encoding="utf-8")), "habilitado": True}
    from motor_noticias import reels_semanales as rs

    with patch("motor_noticias.meta.preparacion.preparar_publicacion_story", return_value=str(placa)), \
            patch.object(rs, "_textos", return_value=("texto fb", "texto ig")), \
            patch.object(rs, "_reel_instagram_resumable", return_value="ig-1"), \
            patch.object(rs, "_categoria", return_value="general"):
        estado = rs.publicar_reel_del_dia(
            db, cliente=cliente, ahora=ahora, config=config, directorio=tmp_path,
            generar_video=lambda png, ruta, dur: Path(ruta).write_bytes(b"mp4"),
        )
        assert estado == "publicado"
        assert cliente.reels == [("facebook", "texto fb")]
        # Idempotente en el mismo día.
        assert rs.publicar_reel_del_dia(db, cliente=cliente, ahora=ahora, config=config, directorio=tmp_path) == "publicado"
        assert len(cliente.reels) == 1
        assert rs.publicar_reel_del_dia(db, cliente=cliente, ahora=ahora - timedelta(hours=4), config=config,
                                        directorio=tmp_path) == "temprano"
        assert rs.publicar_reel_del_dia(db, cliente=cliente, ahora=ahora + timedelta(days=1),
                                        config={**config, "por_semana": 1}, directorio=tmp_path) == "cupo_semanal"


def test_reel_nunca_con_policiales(db):
    from motor_noticias import reels_semanales as rs

    nota = {"territorio": "local", "titulo_original": "Libertador: detienen a un hombre"}
    with patch.object(rs, "_categoria", return_value="policiales"):
        assert rs.apta_para_reel(nota, {"categorias_excluidas": ["policiales"]}, datetime.now(UTC)) is None


def test_generar_agenda_con_cuota_activa_no_falla(db):
    _noticia(db, "local", titulo="Libertador: corte de agua en barrio Jardín por reparación de cañería")
    _noticia(db, "provincial", titulo="Jujuy: anuncian obras en rutas provinciales")
    entradas = me.generar_agenda(db, horarios=("23:59",), ahora=datetime.now(me.ZONA_JUJUY).replace(hour=8))
    normales = [e for e in entradas if e.tipo == "normal"]
    assert normales and all(e.territorio in (None, "local", "departamental") or e.territorio != "provincial" for e in normales)


def test_reel_sin_ffmpeg_descarta_la_nota_y_no_insiste(db, tmp_path):
    from motor_noticias import reels_semanales as rs

    ahora = datetime(2026, 12, 28, 23, 0, tzinfo=UTC)
    local = _noticia(db, "local", titulo="Libertador: arreglan la plaza", estado=Estado.PUBLICADA.value, ahora=ahora)
    _publicar_fb(db, local, ahora - timedelta(hours=1))

    def _falla(*a):
        raise RuntimeError("sin ffmpeg")

    with patch("motor_noticias.meta.preparacion.preparar_publicacion_story", return_value=str(tmp_path / "p.png")), \
            patch.object(rs, "_categoria", return_value="general"):
        (tmp_path / "p.png").write_bytes(b"x")
        config = {"habilitado": True, "hora_minima": "19:30", "por_semana": 7}
        assert rs.publicar_reel_del_dia(db, ahora=ahora, config=config, directorio=tmp_path, generar_video=_falla) == "sin_video"
        assert rs.publicar_reel_del_dia(db, ahora=ahora, config=config, directorio=tmp_path, generar_video=_falla) == "sin_candidata"
