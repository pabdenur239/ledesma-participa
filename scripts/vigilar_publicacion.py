#!/usr/bin/env python3
"""Vigilancia EXTERNA del sitio y de la publicación en redes.

La corre GitHub Actions (.github/workflows/vigilar.yml), fuera del VPS, así
detecta también un corte del servidor entero. Solo lee la web pública.
Señales, en `api/version.json`:
  - generado_en: se renueva cada vez que el sitio se regenera y publica;
  - ultima_publicacion_redes: última publicación confirmada en Facebook.
Los umbrales salen de medir los huecos normales (7 al 14/12/2026)."""
import argparse
import json
import sys
import urllib.request
from datetime import datetime, time, timedelta, timezone

SITIO = "https://ledesmaparticipa.com.ar/"
ART = timezone(timedelta(hours=-3))

SITIO_MAXIMO_DIA = timedelta(minutes=45)      # normal de día: hasta 17 min
SITIO_MAXIMO_NOCHE = timedelta(minutes=90)    # normal de noche: hasta 63 min
REDES_MAXIMO = timedelta(hours=4, minutes=30)  # normal de 9 a 20: hasta 4 h


def _fecha(texto):
    if not texto:
        return None
    valor = datetime.fromisoformat(texto)
    return valor if valor.tzinfo else valor.replace(tzinfo=timezone.utc)


def _hace(delta):
    minutos = int(delta.total_seconds() // 60)
    return f"{minutos // 60} h {minutos % 60:02d} min" if minutos >= 60 else f"{minutos} min"


def evaluar(estado, ahora):
    """Lista de problemas (vacía = todo bien). `estado` es el version.json
    publicado, o None si el sitio no respondió."""
    if estado is None:
        return ["El sitio no responde (no se pudo leer api/version.json)."]
    local = ahora.astimezone(ART)
    problemas = []

    generado = _fecha(estado.get("generado_en"))
    de_dia = time(8, 30) <= local.time() < time(22, 0)
    maximo = SITIO_MAXIMO_DIA if de_dia else SITIO_MAXIMO_NOCHE
    if generado is None:
        problemas.append("El sitio no informa cuándo se generó.")
    elif ahora - generado > maximo:
        problemas.append(
            f"El sitio no se actualiza hace {_hace(ahora - generado)} "
            f"(desde las {generado.astimezone(ART):%H:%M del %d/%m})."
        )

    # Redes: solo en horario de publicación, contando desde las 07:30 de hoy.
    ultima = _fecha(estado.get("ultima_publicacion_redes"))
    if ultima is not None and time(9, 0) <= local.time() < time(23, 0):
        desde = max(ultima, datetime.combine(local.date(), time(7, 30), ART))
        if ahora - desde > REDES_MAXIMO:
            problemas.append(
                f"No sale nada en Facebook hace {_hace(ahora - ultima)} "
                f"(última publicación: {ultima.astimezone(ART):%H:%M del %d/%m})."
            )
    return problemas


def leer_estado(url_sitio, intentos=3):
    url = url_sitio.rstrip("/") + "/api/version.json"
    for intento in range(intentos):
        try:
            # El parámetro evita una copia vieja en caché.
            pedido = urllib.request.Request(
                f"{url}?v={int(datetime.now().timestamp())}-{intento}",
                headers={"User-Agent": "vigilancia-sitio", "Cache-Control": "no-cache"},
            )
            with urllib.request.urlopen(pedido, timeout=20) as respuesta:
                return json.load(respuesta)
        except Exception as error:  # cualquier falla cuenta como sitio caído
            print(f"Intento {intento + 1}: {error}", file=sys.stderr)
    return None


def estado_simulado(tipo, ahora):
    """Datos falsos para probar el aviso sin tocar producción."""
    viejo = (ahora - timedelta(hours=7)).isoformat()
    return {"sitio": None, "atrasado": {"generado_en": viejo, "ultima_publicacion_redes": viejo}}[tipo]


def main(argumentos=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--url", default=SITIO)
    parser.add_argument("--simular", choices=["sitio", "atrasado"])
    opciones = parser.parse_args(argumentos)
    ahora = datetime.now(timezone.utc)
    estado = estado_simulado(opciones.simular, ahora) if opciones.simular else leer_estado(opciones.url)
    problemas = evaluar(estado, ahora)
    for problema in problemas:
        print(f"- {problema}")
    return 1 if problemas else 0


if __name__ == "__main__":
    sys.exit(main())
