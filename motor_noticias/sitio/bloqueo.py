"""Exclusión mutua para regenerar/desplegar el sitio: la tarea del sitio, el
motor continuo y la preparación de urgentes comparten `docs/` y el repositorio
git, así que no pueden correr a la vez."""
import contextlib
import os
import time
from pathlib import Path

RAIZ_PROYECTO = Path(__file__).resolve().parent.parent.parent
LOCK_DEFAULT = RAIZ_PROYECTO / "data" / "sitio.lock"


def _intentar(f) -> bool:
    try:
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


def _soltar(f) -> None:
    try:
        if os.name == "nt":
            import msvcrt

            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(f, fcntl.LOCK_UN)
    except OSError:
        pass


@contextlib.contextmanager
def bloqueo_sitio(espera_maxima: float = 600, lock_path: Path = LOCK_DEFAULT):
    """Toma el lock (espera hasta `espera_maxima` s). Se libera solo si el
    proceso muere. Entrega True si lo obtuvo, False si venció la espera."""
    lock_path = Path(lock_path)
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with open(lock_path, "a+b") as f:
        limite = time.monotonic() + espera_maxima
        obtenido = _intentar(f)
        while not obtenido and time.monotonic() < limite:
            time.sleep(2)
            obtenido = _intentar(f)
        try:
            yield obtenido
        finally:
            if obtenido:
                _soltar(f)
