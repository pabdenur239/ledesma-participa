#!/usr/bin/env python3
"""Corresponsales de Ledesma Participa por WhatsApp (API oficial de Meta).
Ver motor_noticias/corresponsales/ y deploy/corresponsales/INSTALAR.md.

  python run_corresponsales.py servir [--puerto 8030]
  python run_corresponsales.py estado"""
from motor_noticias.corresponsales.servicio import main

if __name__ == "__main__":
    main()
