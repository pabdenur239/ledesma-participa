"""Sección especial EL NIÑO (/el-nino/): contenido de `config/el_nino.json`
(solo datos de organismos oficiales con fecha) más las noticias ya
publicadas que mencionan el fenómeno. Avisa si el informe está viejo; no
inventa actualizaciones."""
import json
import re
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo
from pathlib import Path
from typing import List, Optional

from .plantillas import cabecera_html, cierre_html, encabezado_html, escapar, grilla_noticias

CONFIG_PATH_DEFAULT = Path(__file__).resolve().parent.parent.parent / "config" / "el_nino.json"
MAX_NOTICIAS = 12
ZONA_JUJUY = ZoneInfo("America/Argentina/Jujuy")
MESES = ("enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre")


def cargar_config(path: Optional[Path] = None) -> dict:
    try:
        with open(path or CONFIG_PATH_DEFAULT, encoding="utf-8") as f:
            datos = json.load(f)
    except (OSError, json.JSONDecodeError):
        return {}
    return datos if datos.get("habilitada") else {}


def noticias_relacionadas(noticias: List[dict], cfg: dict) -> List[dict]:
    """Solo notas sobre el fenómeno: el TÍTULO debe nombrar a El Niño/ENSO (una
    nota de lluvia o tormenta sin esa mención no entra, y «el niño» en
    minúscula suele ser un menor), con contexto climático y sin temas de
    economía, deportes o política."""
    reglas = cfg.get("noticias", {})
    patron = re.compile(reglas["frase_titulo"])
    contexto = [c.lower() for c in reglas["debe_tener_contexto"]]
    excluir = [e.lower() for e in reglas["excluir_en_titulo"]]
    salida = []
    for n in noticias:
        titulo = n.get("titulo", "")
        if n.get("es_informe") or not patron.search(titulo):
            continue
        tl = titulo.lower()
        if any(e in tl for e in excluir):
            continue
        # "El Niño" con mayúscula (el fenómeno) o ENSO; «el niño» en minúscula es un menor.
        if "el niño" in titulo.lower() and not re.search(r"El Ni[ñn]o|EL NI[ÑN]O|el Ni[ñn]o", titulo) and "fenómeno" not in tl:
            continue
        completo = f"{tl} {n.get('resumen', '').lower()}"
        if not any(c in completo for c in contexto):
            continue
        salida.append(n)
    return salida[:MAX_NOTICIAS]


def _fecha_legible(iso: str) -> str:
    d = datetime.strptime(iso, "%Y-%m-%d")
    return f"{d.day} de {MESES[d.month - 1]} de {d.year}"


def bloque_portada(cfg: dict, *, ruta_raiz: str) -> str:
    if not cfg:
        return ""
    return (
        '<section class="seccion-portada seccion-el-nino" aria-label="El Niño">'
        f'<a class="el-nino-banner" href="{ruta_raiz}el-nino/"><strong>{escapar(cfg["banner"])}</strong></a></section>'
    )


def _fecha_hora_jujuy(iso: Optional[str]) -> Optional[str]:
    if not iso:
        return None
    try:
        momento = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    except ValueError:
        return None
    if momento.tzinfo is None:
        momento = momento.replace(tzinfo=timezone.utc)
    local = momento.astimezone(ZONA_JUJUY)
    return f"{local.day} de {MESES[local.month - 1]} de {local.year}, {local:%H:%M} (hora de Jujuy)"


def _bloque_situacion(cfg: dict, resumen: Optional[dict], hoy: date) -> tuple:
    """(html de «Situación actual», fecha del dato vigente, aviso). Prioriza
    el último boletín de NOAA leído automáticamente; si nunca se pudo leer,
    queda el texto manual del config con su fecha real."""
    boletin = (resumen or {}).get("boletin")
    verificado = _fecha_hora_jujuy((resumen or {}).get("verificado_en"))
    if boletin:
        fase = boletin.get("fase") or "Estado informado por NOAA (ver boletín)"
        rotulo = boletin.get("estado_es") or boletin.get("estado_oficial")
        sinopsis = boletin.get("sinopsis_es")
        sinopsis_html = (
            f'<p>Resumen oficial de NOAA (traducción del CPC): «{escapar(sinopsis)}»</p>' if sinopsis
            else (f'<p>Resumen oficial de NOAA, en inglés: «{escapar(boletin["sinopsis_en"])}»</p>' if boletin.get("sinopsis_en") else "")
        )
        proxima = (
            f" La próxima discusión mensual de NOAA está prevista para el {escapar(_fecha_legible(boletin['proxima']))}."
            if boletin.get("proxima") else ""
        )
        html_sit = (
            '<div class="el-nino-estado">'
            f'<p class="el-nino-fase"><strong>Estado del fenómeno: {escapar(fase)}</strong></p>'
            f'<p>Sistema de Alerta ENSO de NOAA: {escapar(rotulo)} (boletín del {escapar(_fecha_legible(boletin["fecha"]))}).{proxima}</p>'
            f'{sinopsis_html}'
            f'<p><small>Fuente: <a href="{escapar(boletin.get("url_es") or boletin["url"])}" rel="noopener" target="_blank">{escapar(boletin["fuente"])}</a>, '
            f'boletín del {escapar(_fecha_legible(boletin["fecha"]))}.'
            + (f" Última verificación automática: {escapar(verificado)}." if verificado else "")
            + "</small></p></div>"
        )
        fecha_dato = boletin["fecha"]
    else:
        sit = cfg["situacion"]
        html_sit = (
            f'<p>{escapar(sit["texto"])}</p>'
            f'<p><small>Fuente: <a href="{escapar(sit["fuente_url"])}" rel="noopener" target="_blank">{escapar(sit["fuente"])}</a>. '
            f'{escapar(sit["vigencia"])}</small></p>'
        )
        fecha_dato = cfg["actualizado"]
    avisos = []
    if resumen and resumen.get("ultima_consulta_ok") is False:
        avisos.append("La última consulta automática a NOAA no respondió; se muestra el último boletín confirmado.")
    if resumen and resumen.get("proxima_vencida"):
        avisos.append("NOAA ya debía publicar un boletín nuevo y todavía no pudimos confirmarlo.")
    dias = (hoy - datetime.strptime(fecha_dato, "%Y-%m-%d").date()).days
    if dias > cfg.get("dias_aviso_desactualizado", 45):
        avisos.append("El último boletín confirmado tiene más de un mes.")
    aviso = (
        '<p class="aviso-el-nino"><strong>Atención:</strong> ' + " ".join(escapar(a) for a in avisos)
        + " Consultá los informes vigentes en smn.gob.ar y noaa.gov.</p>"
    ) if avisos else ""
    return html_sit, fecha_dato, aviso


def _bloque_alertas(resumen: Optional[dict]) -> str:
    """Alertas de corto plazo del SMN para Jujuy, aparte del fenómeno."""
    intro = (
        "<p>Las alertas son avisos de corto plazo del Servicio Meteorológico Nacional. "
        "No se atribuyen a El Niño: una tormenta puntual no se explica por el fenómeno.</p>"
    )
    if not resumen or resumen.get("alertas_ok") is None:
        cuerpo = "<p>Todavía no pudimos consultar las alertas del SMN.</p>"
    elif resumen.get("alertas_ok") is False:
        cuerpo = "<p>La consulta automática al SMN no respondió. Revisá las alertas oficiales en smn.gob.ar.</p>"
    elif not resumen.get("alertas"):
        cuerpo = (
            "<p>En el canal oficial de avisos y alertas de tormentas, lluvias y vientos del SMN no hay "
            "avisos vigentes para Jujuy en este momento.</p>"
        )
    else:
        filas = []
        for a in resumen["alertas"]:
            zona = ", ".join(a.get("zonas_jujuy") or [])
            marca = " <strong>Incluye Ledesma.</strong>" if a.get("afecta_ledesma") else ""
            emitida = _fecha_hora_jujuy(a.get("emitida"))
            vence = _fecha_hora_jujuy(a.get("vence"))
            detalle = "".join(
                f" {t}" for t in (f"Emitida: {emitida}." if emitida else "", f"Vence: {vence}." if vence else "") if t
            )
            enlace = f' <a href="{escapar(a["url"])}" rel="noopener" target="_blank">Aviso oficial</a>' if a.get("url") else ""
            filas.append(f"<li><strong>{escapar(a['titulo'])}</strong>. Zonas de Jujuy: {escapar(zona)}.{marca}{escapar(detalle)}{enlace}</li>")
        cuerpo = f'<ul class="el-nino-alertas">{"".join(filas)}</ul>'
    verificado = _fecha_hora_jujuy((resumen or {}).get("alertas_verificadas_en"))
    pie = (
        "<p><small>Las alertas por calor o frío extremo el SMN las publica aparte: "
        '<a href="https://www.smn.gob.ar/alertas" rel="noopener" target="_blank">consultalas en smn.gob.ar</a>.'
        + (f" Fuente: SMN, avisos oficiales. Última consulta: {escapar(verificado)}." if verificado else "")
        + "</small></p>"
    )
    return intro + cuerpo + pie


def _pronosticos_html(cfg: dict, hoy: date, resumen: Optional[dict] = None) -> str:
    boletin = (resumen or {}).get("boletin") or {}
    salida = []
    for p in cfg["pronosticos"]:
        # La perspectiva de NOAA cargada a mano queda superada por el
        # boletín automático más nuevo (se muestra arriba, en Situación).
        if p["organismo"].startswith("NOAA") and boletin.get("fecha", "") > p["publicado"]:
            continue
        vencido = p.get("vigente_hasta") and hoy.isoformat() > p["vigente_hasta"]
        nota = (
            '<p class="aviso-el-nino">El período de este pronóstico ya terminó. '
            "Hasta confirmar el siguiente informe del organismo, queda como referencia.</p>" if vencido else ""
        )
        salida.append(
            f'<article class="el-nino-pron"><h3>{escapar(p["organismo"])}</h3>'
            f'<p><em>Período: {escapar(p["periodo"])} · publicado el {escapar(_fecha_legible(p["publicado"]))}</em></p>'
            f'{nota}<p>{escapar(p["texto"])}</p>'
            f'<p><a href="{escapar(p["fuente_url"])}" rel="noopener" target="_blank">Fuente oficial</a></p></article>'
        )
    return "".join(salida)


def pagina(cfg: dict, noticias: List[dict], *, ruta_raiz: str, config_sitio: dict, url_base: str, hoy: date,
           nav=None, extras_nav=(), resumen: Optional[dict] = None) -> str:
    html_sit, fecha_dato, aviso = _bloque_situacion(cfg, resumen, hoy)
    pron = _pronosticos_html(cfg, hoy, resumen)
    impacto = "".join(f'<li><strong>{escapar(i["tema"])}:</strong> {escapar(i["texto"])}</li>' for i in cfg["impacto"]["items"])
    prevencion = "".join(f"<li>{escapar(t)}</li>" for t in cfg["prevencion"])
    rel = noticias_relacionadas(noticias, cfg)
    bloque_noticias = (
        f'<div class="lista-compacta">{grilla_noticias(rel, ruta_raiz=ruta_raiz, variante="compacta")}</div>' if rel
        else "<p>Todavía no hay noticias publicadas sobre El Niño. Cuando haya novedades oficiales aparecerán acá.</p>"
    )
    app = cfg["app"]
    boton_app = (
        f'<p><a class="boton" href="{escapar(app["url_play"])}" rel="noopener" target="_blank">Instalar la app en Google Play</a></p>'
        if (app.get("url_play") or "").startswith("https://play.google.com/") else ""
    )
    verificado = _fecha_hora_jujuy((resumen or {}).get("verificado_en"))
    ultima = (
        f"<p>Dato vigente: boletín del {escapar(_fecha_legible(fecha_dato))}."
        + (f" Última verificación automática de las fuentes: {escapar(verificado)}." if verificado else "")
        + " Si un organismo no publicó novedades, se conserva su último informe con su fecha real.</p>"
    )
    cuerpo = f"""<main class="ancho ancho-articulo el-nino">
  <h1 class="titulo-seccion">{escapar(cfg["titulo"])}</h1>
  {aviso}
  <section><h2>Situación actual</h2>{html_sit}</section>
  <section><h2>Alertas meteorológicas vigentes en Jujuy</h2>{_bloque_alertas(resumen)}</section>
  <section><h2>¿Qué es El Niño?</h2><p>{escapar(cfg["que_es"])}</p></section>
  <section><h2>Pronósticos estacionales</h2>{pron}</section>
  <section><h2>Posible impacto en Jujuy y el norte argentino</h2><p>{escapar(cfg["impacto"]["intro"])}</p><ul>{impacto}</ul></section>
  <section><h2>Prevención</h2><ul>{prevencion}</ul></section>
  <section><h2>Noticias y novedades</h2>{bloque_noticias}</section>
  <section class="el-nino-app"><h2>Instalá la app de Ledesma Participa</h2><p>{escapar(app["texto"])}</p>{boton_app}</section>
  <section><h2>Última actualización</h2>{ultima}</section>
</main>"""
    return "\n".join([
        cabecera_html(
            titulo_pagina="El Niño: información y prevención para Libertador y Ledesma — Ledesma Participa",
            descripcion="Estado actual de El Niño según NOAA, alertas del SMN para Jujuy, pronósticos oficiales, posible impacto en Libertador y Ledesma y cómo prevenir.",
            url_canonica=url_base, ruta_raiz=ruta_raiz,
        ),
        encabezado_html(config_sitio=config_sitio, ruta_raiz=ruta_raiz, seccion_activa="el-nino", nav=nav, extras=extras_nav),
        cuerpo,
        cierre_html(ruta_raiz=ruta_raiz, config_sitio=config_sitio),
    ])


def datos_api(cfg: dict, base_url: str, resumen: Optional[dict] = None) -> dict:
    """JSON para la app (api/elnino.json): mismo contenido, sin HTML. Desde
    el 24/12/2026 suma el estado automático (boletín NOAA, alertas SMN,
    hora de verificación y si quedó desactualizado), que también leen los
    controles internos."""
    boletin = (resumen or {}).get("boletin")
    return {
        "titulo": cfg["titulo"], "banner": cfg["banner"],
        "actualizado": (boletin or {}).get("fecha") or cfg["actualizado"],
        "estado_enso": boletin,
        "verificado_en": (resumen or {}).get("verificado_en"),
        "ultima_consulta_ok": (resumen or {}).get("ultima_consulta_ok"),
        "desactualizado": (resumen or {}).get("desactualizado", True),
        "alertas_jujuy": (resumen or {}).get("alertas") or [],
        "alertas_verificadas_en": (resumen or {}).get("alertas_verificadas_en"),
        "url": base_url + "el-nino/", "que_es": cfg["que_es"], "situacion": cfg["situacion"],
        "pronosticos": cfg["pronosticos"], "impacto": cfg["impacto"], "prevencion": cfg["prevencion"],
        "app_disponible_publicamente": bool(cfg["app"].get("url_play")),
    }
