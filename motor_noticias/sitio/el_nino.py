"""Sección especial EL NIÑO (/el-nino/): contenido de `config/el_nino.json`
(solo datos de organismos oficiales con fecha) más las noticias ya
publicadas que mencionan el fenómeno. Avisa si el informe está viejo; no
inventa actualizaciones."""
import json
import re
from datetime import date, datetime
from pathlib import Path
from typing import List, Optional

from .plantillas import cabecera_html, cierre_html, encabezado_html, escapar, grilla_noticias

CONFIG_PATH_DEFAULT = Path(__file__).resolve().parent.parent.parent / "config" / "el_nino.json"
MAX_NOTICIAS = 12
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


def pagina(cfg: dict, noticias: List[dict], *, ruta_raiz: str, config_sitio: dict, url_base: str, hoy: date,
           nav=None, extras_nav=()) -> str:
    dias = (hoy - datetime.strptime(cfg["actualizado"], "%Y-%m-%d").date()).days
    aviso = (
        '<p class="aviso-el-nino"><strong>Atención:</strong> esta información puede estar desactualizada. '
        "Consultá los informes vigentes en smn.gob.ar y noaa.gov.</p>"
        if dias > cfg.get("dias_aviso_desactualizado", 45) else ""
    )
    sit = cfg["situacion"]
    pron = "".join(
        f'<article class="el-nino-pron"><h3>{escapar(p["organismo"])}</h3>'
        f'<p><em>Período: {escapar(p["periodo"])} · publicado el {escapar(_fecha_legible(p["publicado"]))}</em></p>'
        f'<p>{escapar(p["texto"])}</p>'
        f'<p><a href="{escapar(p["fuente_url"])}" rel="noopener" target="_blank">Fuente oficial</a></p></article>'
        for p in cfg["pronosticos"]
    )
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
    cuerpo = f"""<main class="ancho ancho-articulo el-nino">
  <h1 class="titulo-seccion">{escapar(cfg["titulo"])}</h1>
  {aviso}
  <section><h2>¿Qué es El Niño?</h2><p>{escapar(cfg["que_es"])}</p></section>
  <section><h2>Situación actual</h2><p>{escapar(sit["texto"])}</p>
    <p><small>Fuente: <a href="{escapar(sit["fuente_url"])}" rel="noopener" target="_blank">{escapar(sit["fuente"])}</a>. {escapar(sit["vigencia"])}</small></p></section>
  <section><h2>Pronósticos trimestrales</h2>{pron}</section>
  <section><h2>Impacto en Libertador y Ledesma</h2><p>{escapar(cfg["impacto"]["intro"])}</p><ul>{impacto}</ul></section>
  <section><h2>Prevención</h2><ul>{prevencion}</ul></section>
  <section><h2>Noticias y novedades</h2>{bloque_noticias}</section>
  <section class="el-nino-app"><h2>Instalá la app de Ledesma Participa</h2><p>{escapar(app["texto"])}</p>{boton_app}</section>
  <section><h2>Última actualización</h2><p>{escapar(_fecha_legible(cfg["actualizado"]))}. Fuentes: SMN, NOAA/CPC y OMM. Período de validez: pronóstico trimestral octubre-diciembre 2026 (SMN, 30/9/2026) e informe ENSO de septiembre 2026 (NOAA, 10/9/2026); se renuevan con cada nuevo informe oficial.</p></section>
</main>"""
    return "\n".join([
        cabecera_html(
            titulo_pagina="El Niño: información y prevención para Libertador y Ledesma — Ledesma Participa",
            descripcion="Qué es El Niño, situación actual, pronósticos oficiales, posible impacto en Libertador y Ledesma y cómo prevenir.",
            url_canonica=url_base, ruta_raiz=ruta_raiz,
        ),
        encabezado_html(config_sitio=config_sitio, ruta_raiz=ruta_raiz, seccion_activa="el-nino", nav=nav, extras=extras_nav),
        cuerpo,
        cierre_html(ruta_raiz=ruta_raiz, config_sitio=config_sitio),
    ])


def datos_api(cfg: dict, base_url: str) -> dict:
    """JSON para la app (api/elnino.json): mismo contenido, sin HTML."""
    return {
        "titulo": cfg["titulo"], "banner": cfg["banner"], "actualizado": cfg["actualizado"],
        "url": base_url + "el-nino/", "que_es": cfg["que_es"], "situacion": cfg["situacion"],
        "pronosticos": cfg["pronosticos"], "impacto": cfg["impacto"], "prevencion": cfg["prevencion"],
        "app_disponible_publicamente": bool(cfg["app"].get("url_play")),
    }
