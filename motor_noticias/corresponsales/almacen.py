"""Base propia de los corresponsales (data/corresponsales.db), separada de la
base de noticias: registro de corresponsales, mensajes recibidos, envíos
(una noticia = un envío, que puede juntar varios mensajes), cola de avisos
salientes y bitácora auditable de cada paso.

Privacidad: de un número que no es corresponsal ni administrador no se
guarda nada del contenido; solo se cuenta cuántos mensajes llegaron por día."""
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import List, Optional, Union

ESTADOS_CORRESPONSAL = ("activo", "suspendido", "eliminado")

# Estados de un envío.
ABIERTO = "abierto"            # recibiendo mensajes (ventana de agrupación)
PENDIENTE = "pendiente"        # espera PUBLICAR / CORREGIR / CANCELAR de la dirección
AUTORIZADA = "autorizada"      # aprobada; esperando que la nota exista en la web
PUBLICADA = "publicada"        # nota pública verificada, enlace enviado
CANCELADA = "cancelada"
DESCARTADA = "descartada"      # el circuito editorial no la tomó
DUPLICADA = "duplicada"
ERROR = "error"
ESTADOS_ACTIVOS = (ABIERTO, PENDIENTE, AUTORIZADA)

ESQUEMA = """
CREATE TABLE IF NOT EXISTS corresponsales (
    numero TEXT PRIMARY KEY,
    nombre TEXT NOT NULL,
    estado TEXT NOT NULL DEFAULT 'activo',
    alta_en TEXT NOT NULL,
    actualizado_en TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS contactos (
    numero TEXT PRIMARY KEY,
    wa_id TEXT NOT NULL,
    ultimo_entrante TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS mensajes (
    wamid TEXT PRIMARY KEY,
    numero TEXT NOT NULL,
    rol TEXT NOT NULL,
    tipo TEXT NOT NULL,
    texto TEXT,
    media_id TEXT,
    mime TEXT,
    reenviado INTEGER NOT NULL DEFAULT 0,
    recibido_en TEXT NOT NULL,
    procesado INTEGER NOT NULL DEFAULT 0,
    envio_id INTEGER,
    archivo TEXT
);
CREATE TABLE IF NOT EXISTS envios (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    numero TEXT NOT NULL,
    rol TEXT NOT NULL,
    nombre TEXT,
    estado TEXT NOT NULL,
    creado_en TEXT NOT NULL,
    ultimo_mensaje_en TEXT NOT NULL,
    noticia_id INTEGER,
    motivo TEXT,
    enlace TEXT,
    autorizado_en TEXT,
    publicado_en TEXT,
    aviso_demora INTEGER NOT NULL DEFAULT 0,
    pedido_texto INTEGER NOT NULL DEFAULT 0,
    automatica INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS salida (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    numero TEXT NOT NULL,
    texto TEXT NOT NULL,
    creado_en TEXT NOT NULL,
    expira_en TEXT NOT NULL,
    enviado_en TEXT,
    intentos INTEGER NOT NULL DEFAULT 0,
    ultimo_error TEXT
);
CREATE TABLE IF NOT EXISTS bitacora (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    momento TEXT NOT NULL,
    envio_id INTEGER,
    evento TEXT NOT NULL,
    detalle TEXT
);
CREATE TABLE IF NOT EXISTS ajustes (
    clave TEXT PRIMARY KEY,
    valor TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS invitaciones (
    huella TEXT PRIMARY KEY,
    numero TEXT NOT NULL,
    rol TEXT NOT NULL,
    creada_en TEXT NOT NULL,
    expira_en TEXT NOT NULL,
    usada_en TEXT
);
CREATE TABLE IF NOT EXISTS vinculos (
    usuario_id TEXT PRIMARY KEY,
    numero TEXT NOT NULL UNIQUE,
    vinculado_en TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS desconocidos (
    fecha TEXT PRIMARY KEY,
    cantidad INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_mensajes_procesado ON mensajes (procesado);
CREATE INDEX IF NOT EXISTS idx_envios_estado ON envios (estado);
CREATE INDEX IF NOT EXISTS idx_salida_pendiente ON salida (enviado_en);
"""


def ahora_iso(ahora: Optional[datetime] = None) -> str:
    return (ahora or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat()


def desde_iso(texto: Optional[str]) -> Optional[datetime]:
    if not texto:
        return None
    momento = datetime.fromisoformat(texto)
    return momento if momento.tzinfo else momento.replace(tzinfo=timezone.utc)


class Almacen:
    def __init__(self, path: Union[str, Path]):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.conn = sqlite3.connect(str(self.path), check_same_thread=False, timeout=30)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.executescript(ESQUEMA)
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    def _ejecutar(self, sql: str, params: tuple = ()) -> sqlite3.Cursor:
        with self._lock:
            cur = self.conn.execute(sql, params)
            self.conn.commit()
            return cur

    def _filas(self, sql: str, params: tuple = ()) -> List[dict]:
        with self._lock:
            return [dict(f) for f in self.conn.execute(sql, params).fetchall()]

    def _fila(self, sql: str, params: tuple = ()) -> Optional[dict]:
        filas = self._filas(sql, params)
        return filas[0] if filas else None

    # --- bitácora -----------------------------------------------------------
    def registrar(self, evento: str, envio_id: Optional[int] = None, detalle: Optional[str] = None,
                  ahora: Optional[datetime] = None) -> None:
        self._ejecutar(
            "INSERT INTO bitacora (momento, envio_id, evento, detalle) VALUES (?, ?, ?, ?)",
            (ahora_iso(ahora), envio_id, evento, detalle),
        )

    def bitacora(self, envio_id: Optional[int] = None) -> List[dict]:
        if envio_id is None:
            return self._filas("SELECT * FROM bitacora ORDER BY id")
        return self._filas("SELECT * FROM bitacora WHERE envio_id = ? ORDER BY id", (envio_id,))

    # --- corresponsales -----------------------------------------------------
    def corresponsal(self, numero: str) -> Optional[dict]:
        return self._fila("SELECT * FROM corresponsales WHERE numero = ?", (numero,))

    def guardar_corresponsal(self, numero: str, nombre: str, estado: str = "activo",
                             ahora: Optional[datetime] = None) -> None:
        if estado not in ESTADOS_CORRESPONSAL:
            raise ValueError(estado)
        momento = ahora_iso(ahora)
        self._ejecutar(
            "INSERT INTO corresponsales (numero, nombre, estado, alta_en, actualizado_en) VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(numero) DO UPDATE SET nombre = excluded.nombre, estado = excluded.estado, "
            "actualizado_en = excluded.actualizado_en",
            (numero, nombre, estado, momento, momento),
        )

    def cambiar_estado_corresponsal(self, numero: str, estado: str, ahora: Optional[datetime] = None) -> bool:
        if estado not in ESTADOS_CORRESPONSAL:
            raise ValueError(estado)
        cur = self._ejecutar(
            "UPDATE corresponsales SET estado = ?, actualizado_en = ? WHERE numero = ?",
            (estado, ahora_iso(ahora), numero),
        )
        return cur.rowcount > 0

    def listar_corresponsales(self, incluir_eliminados: bool = False) -> List[dict]:
        if incluir_eliminados:
            return self._filas("SELECT * FROM corresponsales ORDER BY nombre")
        return self._filas("SELECT * FROM corresponsales WHERE estado != 'eliminado' ORDER BY nombre")

    # --- contactos (ventana de 24 h) ----------------------------------------
    def registrar_entrante(self, numero: str, wa_id: str, momento: datetime) -> None:
        self._ejecutar(
            "INSERT INTO contactos (numero, wa_id, ultimo_entrante) VALUES (?, ?, ?) "
            "ON CONFLICT(numero) DO UPDATE SET wa_id = excluded.wa_id, "
            "ultimo_entrante = MAX(contactos.ultimo_entrante, excluded.ultimo_entrante)",
            (numero, wa_id, ahora_iso(momento)),
        )

    def contacto(self, numero: str) -> Optional[dict]:
        return self._fila("SELECT * FROM contactos WHERE numero = ?", (numero,))

    def contar_desconocido(self, fecha: str) -> None:
        self._ejecutar(
            "INSERT INTO desconocidos (fecha, cantidad) VALUES (?, 1) "
            "ON CONFLICT(fecha) DO UPDATE SET cantidad = cantidad + 1",
            (fecha,),
        )

    def desconocidos(self, fecha: str) -> int:
        fila = self._fila("SELECT cantidad FROM desconocidos WHERE fecha = ?", (fecha,))
        return int(fila["cantidad"]) if fila else 0

    # --- mensajes -----------------------------------------------------------
    def guardar_mensaje(self, *, wamid: str, numero: str, rol: str, tipo: str, texto: Optional[str],
                        media_id: Optional[str], mime: Optional[str], reenviado: bool,
                        recibido_en: datetime) -> bool:
        """False si el mensaje ya estaba (Meta reintenta los webhooks)."""
        with self._lock:
            cur = self.conn.execute(
                "INSERT OR IGNORE INTO mensajes (wamid, numero, rol, tipo, texto, media_id, mime, reenviado, recibido_en) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (wamid, numero, rol, tipo, texto, media_id, mime, int(reenviado), ahora_iso(recibido_en)),
            )
            self.conn.commit()
            return cur.rowcount > 0

    def mensajes_sin_procesar(self) -> List[dict]:
        return self._filas("SELECT * FROM mensajes WHERE procesado = 0 ORDER BY recibido_en, rowid")

    def marcar_mensaje(self, wamid: str, envio_id: Optional[int] = None) -> None:
        self._ejecutar("UPDATE mensajes SET procesado = 1, envio_id = ? WHERE wamid = ?", (envio_id, wamid))

    def mensajes_de_envio(self, envio_id: int) -> List[dict]:
        return self._filas("SELECT * FROM mensajes WHERE envio_id = ? ORDER BY recibido_en, rowid", (envio_id,))

    def guardar_archivo_mensaje(self, wamid: str, archivo: Optional[str]) -> None:
        self._ejecutar("UPDATE mensajes SET archivo = ? WHERE wamid = ?", (archivo, wamid))

    # --- envíos -------------------------------------------------------------
    def crear_envio(self, numero: str, rol: str, nombre: Optional[str], momento: datetime) -> int:
        cur = self._ejecutar(
            "INSERT INTO envios (numero, rol, nombre, estado, creado_en, ultimo_mensaje_en) VALUES (?, ?, ?, ?, ?, ?)",
            (numero, rol, nombre, ABIERTO, ahora_iso(momento), ahora_iso(momento)),
        )
        return int(cur.lastrowid)

    def envio(self, envio_id: int) -> Optional[dict]:
        return self._fila("SELECT * FROM envios WHERE id = ?", (envio_id,))

    def envio_abierto(self, numero: str) -> Optional[dict]:
        return self._fila(
            "SELECT * FROM envios WHERE numero = ? AND estado = ? ORDER BY id DESC LIMIT 1", (numero, ABIERTO)
        )

    def envios_en_estado(self, *estados: str) -> List[dict]:
        marcas = ",".join("?" * len(estados))
        return self._filas(f"SELECT * FROM envios WHERE estado IN ({marcas}) ORDER BY id", tuple(estados))

    def actualizar_envio(self, envio_id: int, **campos) -> None:
        if not campos:
            return
        columnas = ", ".join(f"{c} = ?" for c in campos)
        self._ejecutar(f"UPDATE envios SET {columnas} WHERE id = ?", (*campos.values(), envio_id))

    def envios_recientes_de(self, numero: str, desde: datetime) -> int:
        fila = self._fila(
            "SELECT COUNT(*) AS n FROM envios WHERE numero = ? AND creado_en >= ?", (numero, ahora_iso(desde))
        )
        return int(fila["n"]) if fila else 0

    def resumen_estados(self) -> dict:
        return {f["estado"]: f["n"] for f in self._filas("SELECT estado, COUNT(*) AS n FROM envios GROUP BY estado")}

    # --- avisos salientes ---------------------------------------------------
    def encolar(self, numero: str, texto: str, ahora: Optional[datetime] = None, dias_vencimiento: int = 7) -> int:
        momento = ahora or datetime.now(timezone.utc)
        cur = self._ejecutar(
            "INSERT INTO salida (numero, texto, creado_en, expira_en) VALUES (?, ?, ?, ?)",
            (numero, texto, ahora_iso(momento), ahora_iso(momento + timedelta(days=dias_vencimiento))),
        )
        return int(cur.lastrowid)

    def salida_pendiente(self, ahora: Optional[datetime] = None) -> List[dict]:
        return self._filas(
            "SELECT * FROM salida WHERE enviado_en IS NULL AND expira_en > ? ORDER BY id", (ahora_iso(ahora),)
        )

    def salida_pendiente_de(self, numero: str, ahora: Optional[datetime] = None) -> int:
        fila = self._fila(
            "SELECT COUNT(*) AS n FROM salida WHERE numero = ? AND enviado_en IS NULL AND expira_en > ?",
            (numero, ahora_iso(ahora)),
        )
        return int(fila["n"]) if fila else 0

    def marcar_salida(self, salida_id: int, *, enviado: bool, error: Optional[str] = None,
                      ahora: Optional[datetime] = None) -> None:
        if enviado:
            self._ejecutar("UPDATE salida SET enviado_en = ?, intentos = intentos + 1, ultimo_error = NULL WHERE id = ?",
                           (ahora_iso(ahora), salida_id))
        else:
            self._ejecutar("UPDATE salida SET intentos = intentos + 1, ultimo_error = ? WHERE id = ?",
                           ((error or "")[:300], salida_id))

    def enviados_desde(self, desde: datetime) -> int:
        fila = self._fila("SELECT COUNT(*) AS n FROM salida WHERE enviado_en >= ?", (ahora_iso(desde),))
        return int(fila["n"]) if fila else 0

    # --- ajustes ------------------------------------------------------------
    def ajuste(self, clave: str) -> Optional[str]:
        fila = self._fila("SELECT valor FROM ajustes WHERE clave = ?", (clave,))
        return fila["valor"] if fila else None

    def guardar_ajuste(self, clave: str, valor: str) -> None:
        self._ejecutar("INSERT INTO ajustes (clave, valor) VALUES (?, ?) "
                       "ON CONFLICT(clave) DO UPDATE SET valor = excluded.valor", (clave, valor))

    # --- invitaciones y vínculos (Telegram) ----------------------------------
    def crear_invitacion(self, huella: str, numero: str, rol: str, ahora: datetime, expira: datetime) -> None:
        with self._lock:
            # Una invitación nueva anula las anteriores de esa persona.
            self.conn.execute("DELETE FROM invitaciones WHERE numero = ? AND usada_en IS NULL", (numero,))
            self.conn.execute("INSERT INTO invitaciones (huella, numero, rol, creada_en, expira_en) VALUES (?, ?, ?, ?, ?)",
                              (huella, numero, rol, ahora_iso(ahora), ahora_iso(expira)))
            self.conn.commit()

    def invitacion_vigente(self, huella: str, ahora: datetime) -> Optional[dict]:
        return self._fila("SELECT * FROM invitaciones WHERE huella = ? AND usada_en IS NULL AND expira_en > ?",
                          (huella, ahora_iso(ahora)))

    def vincular(self, huella: str, usuario_id: str, numero: str, ahora: datetime) -> None:
        with self._lock:
            self.conn.execute("UPDATE invitaciones SET usada_en = ? WHERE huella = ?", (ahora_iso(ahora), huella))
            self.conn.execute("DELETE FROM vinculos WHERE numero = ? OR usuario_id = ?", (numero, usuario_id))
            self.conn.execute("INSERT INTO vinculos (usuario_id, numero, vinculado_en) VALUES (?, ?, ?)",
                              (usuario_id, numero, ahora_iso(ahora)))
            self.conn.commit()

    def numero_vinculado(self, usuario_id: str) -> Optional[str]:
        fila = self._fila("SELECT numero FROM vinculos WHERE usuario_id = ?", (usuario_id,))
        return fila["numero"] if fila else None

    def desvincular(self, numero: str) -> None:
        self._ejecutar("DELETE FROM vinculos WHERE numero = ?", (numero,))
        self._ejecutar("DELETE FROM invitaciones WHERE numero = ? AND usada_en IS NULL", (numero,))

    def salida_enviada(self) -> List[dict]:
        return self._filas("SELECT * FROM salida WHERE enviado_en IS NOT NULL ORDER BY id")
