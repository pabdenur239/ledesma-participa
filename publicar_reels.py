#!/usr/bin/env python3
"""Ciclo de Reels de Ledesma Participa (temporizador ledesma-reels, cada 5 minutos)."""
import logging
from pathlib import Path

from motor_noticias import reels
from motor_noticias.db import Database

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

db = Database(str(Path(__file__).resolve().parent / "data" / "ledesma_participa.db"))
try:
    print("Reels:", reels.ciclo(db))
finally:
    db.close()
