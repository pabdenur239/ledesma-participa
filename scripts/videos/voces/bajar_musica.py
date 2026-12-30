"""Baja candidatas de música con licencia libre para los Reels (30/12/2026).

Kevin MacLeod (incompetech.com), licencia Creative Commons Attribution 4.0:
uso comercial permitido, en redes incluido, con crédito en la descripción.
Solo baja y mide; la elección y el uso los decide el generador.
"""
import json
import subprocess
import sys
import urllib.parse
from pathlib import Path

CANDIDATAS = [
    "Wallpaper", "Inspired", "Easy Lemon", "Bright Wish", "Blue Feather", "Dreams Become Real",
    "Local Forecast - Elevator", "Local Forecast", "Investigations", "Hidden Agenda", "Lightless Dawn",
    "Cipher", "Exit the Premises", "Movement Proposition", "Life of Riley", "Daily Beetle", "Pamgaea",
    "Funkorama", "Fresh Air", "Carefree", "Volatile Reaction", "Ossuary 6 - Air", "Stay the Course",
    "Rising Game", "Sneaky Adventure", "Airport Lounge", "Laid Back Guitars", "Bossa Antigua",
    "Fiesta Latina", "Merry Go", "Happy Alley", "Arroz Con Pollo", "Spanish Summer", "Latin Industries",
]
BASE = "https://incompetech.com/music/royalty-free/mp3-royaltyfree/"


def main(destino: str) -> None:
    out = Path(destino)
    out.mkdir(parents=True, exist_ok=True)
    resultado = {"fuente": "incompetech.com (Kevin MacLeod)", "licencia": "CC BY 4.0", "pistas": {}}
    for titulo in CANDIDATAS:
        archivo = out / (titulo.replace(" ", "_").replace("-", "").replace("__", "_") + ".mp3")
        url = BASE + urllib.parse.quote(titulo + ".mp3")
        r = subprocess.run(["curl", "-sfL", "--retry", "2", "-o", str(archivo), url])
        if r.returncode != 0 or not archivo.exists() or archivo.stat().st_size < 50_000:
            archivo.unlink(missing_ok=True)
            resultado["pistas"][titulo] = {"ok": False}
            continue
        p = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(archivo)],
                           capture_output=True, text=True)
        resultado["pistas"][titulo] = {"ok": True, "archivo": archivo.name, "url": url,
                                       "duracion_s": round(float(p.stdout.strip() or 0), 1)}
        print(titulo, resultado["pistas"][titulo], flush=True)
    (out / "musica.json").write_text(json.dumps(resultado, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main(sys.argv[1])
