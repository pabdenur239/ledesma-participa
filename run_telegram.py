"""Bot de Telegram de corresponsales (servicio `ledesma-telegram`)."""
import sys

from motor_noticias.corresponsales.servicio_telegram import main

if __name__ == "__main__":
    main(sys.argv[1:])
