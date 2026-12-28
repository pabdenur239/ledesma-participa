import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional, Union

from .models import Estado, Noticia, OrigenIngreso, RevisionEstado

SCHEMA = """
CREATE TABLE IF NOT EXISTS noticias (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    titulo_original TEXT NOT NULL,
    texto_original TEXT NOT NULL,
    url_fuente TEXT NOT NULL,
    url_normalizada TEXT NOT NULL,
    nombre_fuente TEXT,
    fecha_fuente TEXT,
    fecha_recoleccion TEXT NOT NULL,
    localidad TEXT,
    relevancia_local INTEGER,
    motivo_relevancia TEXT,
    titulo_preparado TEXT,
    texto_preparado TEXT,
    estado TEXT NOT NULL,
    hash_contenido TEXT NOT NULL UNIQUE
);
CREATE INDEX IF NOT EXISTS idx_url_normalizada ON noticias(url_normalizada);

-- Salud del motor continuo (una fila por fuente, se sobrescribe en cada
-- ciclo) y el historial de ciclos ejecutados. Tablas nuevas: no afectan ni
-- alteran ninguna fila existente de `noticias`.
CREATE TABLE IF NOT EXISTS fuente_salud (
    nombre_fuente TEXT PRIMARY KEY,
    ultima_consulta TEXT,
    ultimo_resultado TEXT,
    elementos_obtenidos INTEGER NOT NULL DEFAULT 0,
    noticias_nuevas INTEGER NOT NULL DEFAULT 0,
    ultima_noticia_fecha TEXT,
    ultimo_error TEXT,
    fallos_consecutivos INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS ciclo_ejecucion (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fecha_inicio TEXT NOT NULL,
    fecha_fin TEXT NOT NULL,
    intervalo_segundos INTEGER,
    total_fuentes INTEGER NOT NULL,
    total_noticias_nuevas INTEGER NOT NULL,
    total_errores INTEGER NOT NULL
);

-- Agenda editorial en cascada: una fila por espacio de publicación (franja
-- horaria fija) o por propuesta urgente (hora NULL). No reemplaza ninguna
-- fila existente que ya tenga noticia_id asignado: eso es lo que garantiza
-- que una decisión humana (aprobada/rechazada, vía revision_estado de la
-- propia noticia) nunca se pisa automáticamente en una regeneración.
CREATE TABLE IF NOT EXISTS agenda_item (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fecha TEXT NOT NULL,
    hora TEXT,
    tipo TEXT NOT NULL DEFAULT 'normal',
    territorio TEXT,
    noticia_id INTEGER,
    creada_en TEXT NOT NULL,
    actualizada_en TEXT
);
CREATE INDEX IF NOT EXISTS idx_agenda_fecha ON agenda_item(fecha);

-- Programación de publicación en Meta (Facebook/Instagram): una fila por
-- franja horaria fija x red social. UNIQUE(fecha, hora, red_social) impide
-- programar dos veces la misma franja en la misma red (sin duplicados). El
-- estado de cada red es independiente: un fallo en Instagram nunca toca la
-- fila de Facebook de la misma franja, y viceversa.
CREATE TABLE IF NOT EXISTS programacion_meta (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fecha TEXT NOT NULL,
    hora TEXT NOT NULL,
    noticia_id INTEGER NOT NULL,
    red_social TEXT NOT NULL,
    estado TEXT NOT NULL DEFAULT 'pendiente',
    meta_id TEXT,
    referencia_extra TEXT,
    intentos INTEGER NOT NULL DEFAULT 0,
    ultimo_error TEXT,
    creada_en TEXT NOT NULL,
    actualizada_en TEXT,
    publicada_en TEXT,
    UNIQUE(fecha, hora, red_social)
);
CREATE INDEX IF NOT EXISTS idx_programacion_meta_fecha ON programacion_meta(fecha);
CREATE INDEX IF NOT EXISTS idx_programacion_meta_estado ON programacion_meta(estado);

-- Trazabilidad de información detectada que NO termina publicada (agregada
-- 17/9/2026): un duplicado nunca se guardaba en `noticias` (se descartaba en
-- silencio, sin dejar rastro) y una `noticia` que sí queda `descartada` no
-- tenía un motivo normalizado y consultable aparte de sus propios campos de
-- texto libre. No reemplaza ni reescribe la deduplicación ni los filtros
-- existentes: solo deja constancia de cuándo actúan, para poder detectar si
-- el sistema está descartando noticias locales válidas por error.
CREATE TABLE IF NOT EXISTS descarte_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fecha_hora TEXT NOT NULL,
    noticia_id INTEGER,
    titulo TEXT NOT NULL,
    fuente TEXT,
    localidad TEXT,
    territorio TEXT,
    motivo TEXT NOT NULL,
    detalle TEXT
);
CREATE INDEX IF NOT EXISTS idx_descarte_log_fecha ON descarte_log(fecha_hora);

-- Trazabilidad interna del canal rápido de noticias locales (panel →
-- "Cargar noticia local", 9/10/2026): una fila por envío del operador,
-- incluidos duplicados y rechazos. Nunca se muestra públicamente.
CREATE TABLE IF NOT EXISTS ingreso_rapido_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fecha_hora TEXT NOT NULL,
    canal TEXT NOT NULL,
    fuente TEXT NOT NULL,
    fuente_en_padron INTEGER NOT NULL DEFAULT 0,
    url_original TEXT,
    origen_texto TEXT NOT NULL,
    es_video INTEGER NOT NULL DEFAULT 0,
    territorio_informado TEXT,
    resultado TEXT NOT NULL,
    duplicado_de INTEGER,
    noticia_id INTEGER,
    estado TEXT
);
CREATE INDEX IF NOT EXISTS idx_ingreso_rapido_fecha ON ingreso_rapido_log(fecha_hora);

-- Selección diaria del portal web/app (Etapa 1, 9/10/2026): noticias
-- válidas que se muestran en la web y la app además de las publicadas en
-- redes (motor_noticias/portal.py). Persistida para que el histórico quede
-- estable y cada regeneración del sitio solo complete el día en curso. No
-- publica nada en Meta: redes siguen con su propia frecuencia.
CREATE TABLE IF NOT EXISTS portal_seleccion (
    noticia_id INTEGER PRIMARY KEY,
    fecha TEXT NOT NULL,
    puntaje INTEGER,
    seleccionada_en TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_portal_seleccion_fecha ON portal_seleccion(fecha);
"""

# Riesgo editorial en el portal web/app (cobertura 9/10/2026): sin riesgo,
# o una local/departamental de categoría REVISABLE que una persona aprobó en
# el panel (revisión rápida en vez de descarte definitivo). Bloqueo duro
# siempre, aun aprobada: menores identificables, contenido violento, salud
# dudosa y control de calidad (no figuran en la lista). Nunca afecta a Meta:
# solo lo usan `candidatas_portal` y `listar_portal`.
CATEGORIAS_RIESGO_REVISABLES_PORTAL = (
    "institucional_municipal", "politica_partidaria", "figura_publica_relacionada",
    "fiscal_institucional", "judicial", "muertes", "salud_sensible",
)
_CONDICION_RIESGO_PORTAL = (
    "(((requiere_revision_especial = 0 OR requiere_revision_especial IS NULL) "
    "AND (categoria_riesgo IS NULL OR categoria_riesgo = '')) "
    "OR (revision_estado = 'aprobada' AND (revision_automatica = 0 OR revision_automatica IS NULL) "
    "AND territorio IN ('local', 'departamental') "
    "AND categoria_riesgo IN (" + ", ".join(f"'{c}'" for c in CATEGORIAS_RIESGO_REVISABLES_PORTAL) + ")))"
)

# Motivos normalizados de descarte (INFORMACIÓN LOCAL NO PUBLICADA): la
# lista es fija a propósito, para que el resumen operativo pueda agrupar sin
# depender de texto libre. "otro" cubre cualquier caso real no previsto acá.
MOTIVOS_DESCARTE = (
    "irrelevante",
    "duplicado",
    "fuente_insuficiente",
    "informacion_no_verificable",
    "ya_publicada",
    "error_tecnico",
    "filtro_demasiado_restrictivo",
    "fuera_de_alcance",
    "contenido_vencido",
    "otro",
)

# Columnas agregadas en migraciones no destructivas: una base ya existente
# conserva sus filas y solo suma las columnas que le falten.
COLUMNAS_REVISION = {
    "revision_estado": "TEXT NOT NULL DEFAULT 'pendiente'",
    "fecha_revision": "TEXT",
    "titulo_revisado": "TEXT",
    "texto_revisado": "TEXT",
}

COLUMNAS_RIESGO_EDITORIAL = {
    "requiere_revision_especial": "INTEGER NOT NULL DEFAULT 0",
    "motivo_revision_especial": "TEXT",
    "categoria_riesgo": "TEXT",
}

COLUMNAS_IMAGEN = {
    "tiene_imagen_original": "INTEGER NOT NULL DEFAULT 0",
    "imagen_publicacion_ruta": "TEXT",
    "imagen_generada_automaticamente": "INTEGER NOT NULL DEFAULT 0",
}

COLUMNAS_TERRITORIO = {
    "territorio": "TEXT",
    "motivo_territorio": "TEXT",
    "urgente": "INTEGER NOT NULL DEFAULT 0",
}

# Carga manual desde el panel (Cargar noticia): campo aditivo simple para
# distinguir origen sin migrar nada existente. `localidad_informada` es solo
# una pista editorial auditable (no se usa para forzar la clasificación
# territorial); `observacion_interna` es privada, nunca se muestra en el
# contenido preparado ni público.
COLUMNAS_INGRESO_MANUAL = {
    "origen_ingreso": "TEXT NOT NULL DEFAULT 'automatico'",
    "localidad_informada": "TEXT",
    "observacion_interna": "TEXT",
}

# Auditoría de aprobación automática (publicación en Meta sin revisión
# humana): distingue, para siempre, si una noticia llegó a "aprobada" por
# una persona en el panel o por el motor de elegibilidad automática. No
# cambia el significado de revision_estado, solo deja constancia del origen.
COLUMNAS_REVISION_AUTOMATICA = {
    "revision_automatica": "INTEGER NOT NULL DEFAULT 0",
}

# `referencia_extra` en programacion_meta: para la fila de Facebook, guarda
# el photo_id (distinto del post_id) para poder reobtener la URL pública de
# esa misma foto en un reintento posterior sin volver a subirla. Migración
# separada porque es una tabla distinta de `noticias`.
COLUMNAS_PROGRAMACION_META_EXTRA = {
    "referencia_extra": "TEXT",
}

# Placa vertical (9:16) para Instagram Stories: columna aparte de
# `imagen_publicacion_ruta` (la placa cuadrada del feed) porque son dos
# imágenes distintas de la misma noticia. Igual criterio de reutilización:
# una vez generada, no se regenera en reintentos posteriores.
COLUMNAS_STORY = {
    "imagen_story_ruta": "TEXT",
}

# Categoría temática (espectaculos/internacional/gastronomia/salud/...) de
# fuentes no geográficas agregadas al padrón: aditiva, no reemplaza ni
# interfiere con `territorio` (que sigue siendo la única clasificación que
# usa la cascada editorial para seleccionar qué se publica). Se completa
# directamente desde el collector (fuente temáticamente dedicada a un solo
# tema, igual criterio que `localidad` para fuentes geográficas).
COLUMNAS_CATEGORIA_TEMATICA = {
    "categoria_tematica": "TEXT",
}

# Salud de fuentes (cobertura web/app, 9/10/2026): consultas OK seguidas
# que no trajeron ningún ítem y cuántos ítems de la última consulta
# llegaron sin texto utilizable. Alimentan `alertas.calcular_alertas`.
COLUMNAS_FUENTE_SALUD = {
    "vacios_consecutivos": "INTEGER NOT NULL DEFAULT 0",
    "items_sin_texto": "INTEGER NOT NULL DEFAULT 0",
}

# Notificaciones push (motor_noticias/push_notificaciones.py): NULL hasta
# que se envía, timestamp UTC ISO una vez enviada — evita mandar más de un
# push por la misma noticia (dedup) y sirve de marca de "ya evaluada" para
# no volver a escanearla en cada corrida.
# Deduplicación por acontecimiento (motor_noticias/eventos.py): id de la
# noticia ya publicada del mismo acontecimiento cuando esta es una
# ACTUALIZACIÓN real (apareció la persona, hubo una detención…). NULL =
# noticia independiente. Se usa para rotularla "ACTUALIZACIÓN" en redes y web.
COLUMNAS_EVENTO = {
    "actualizacion_de": "INTEGER",
}

COLUMNAS_PUSH = {
    "push_enviado_en": "TEXT",
}


class Database:
    def __init__(self, path: Union[str, Path]):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.path)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        self.conn.commit()
        self._migrar_columnas(COLUMNAS_REVISION)
        self._migrar_columnas(COLUMNAS_RIESGO_EDITORIAL)
        self._migrar_columnas(COLUMNAS_IMAGEN)
        self._migrar_columnas(COLUMNAS_TERRITORIO)
        self._migrar_columnas(COLUMNAS_INGRESO_MANUAL)
        self._migrar_columnas(COLUMNAS_REVISION_AUTOMATICA)
        self._migrar_columnas(COLUMNAS_PROGRAMACION_META_EXTRA, tabla="programacion_meta")
        self._migrar_columnas(COLUMNAS_STORY)
        self._migrar_columnas(COLUMNAS_CATEGORIA_TEMATICA)
        self._migrar_columnas(COLUMNAS_PUSH)
        self._migrar_columnas(COLUMNAS_EVENTO)
        self._migrar_columnas(COLUMNAS_FUENTE_SALUD, tabla="fuente_salud")

    def _migrar_columnas(self, columnas: dict, tabla: str = "noticias"):
        """Migración no destructiva, aditiva y segura entre procesos: varios
        procesos cortos (MetaPublicar, MetaUrgentes, SitioWeb, etc.) pueden
        abrir la misma base casi al mismo tiempo, cada uno con su propio
        `PRAGMA table_info` desactualizado en el instante en que otro ya
        agregó la columna — bug real visto en producción (dos tareas
        arrancando en el mismo segundo). Si el `ALTER TABLE` choca porque
        la columna ya existe (el otro proceso ganó la carrera), se trata
        como éxito: la columna ya está, que es exactamente lo que se
        buscaba. Cualquier otro error de `ALTER TABLE` sigue propagándose
        tal cual (nunca se oculta un fallo real de esquema)."""
        columnas_existentes = {
            fila[1] for fila in self.conn.execute(f"PRAGMA table_info({tabla})").fetchall()
        }
        for columna, definicion in columnas.items():
            if columna not in columnas_existentes:
                try:
                    self.conn.execute(f"ALTER TABLE {tabla} ADD COLUMN {columna} {definicion}")
                except sqlite3.OperationalError as error:
                    if "duplicate column name" not in str(error):
                        raise
        self.conn.commit()

    def existe_duplicado(self, url_normalizada: str, hash_contenido: str) -> bool:
        cur = self.conn.execute(
            "SELECT 1 FROM noticias WHERE url_normalizada = ? OR hash_contenido = ? LIMIT 1",
            (url_normalizada, hash_contenido),
        )
        return cur.fetchone() is not None

    def registrar_descarte(
        self,
        titulo: str,
        motivo: str,
        fuente: Optional[str] = None,
        localidad: Optional[str] = None,
        territorio: Optional[str] = None,
        detalle: Optional[str] = None,
        noticia_id: Optional[int] = None,
        fecha_hora: Optional[str] = None,
    ) -> None:
        """Deja constancia de una noticia detectada que no se publica (ver
        `MOTIVOS_DESCARTE`). Nunca bloquea ni altera el flujo que la llama:
        solo trazabilidad. Un `motivo` fuera de `MOTIVOS_DESCARTE` se guarda
        igual (mejor un registro con motivo inesperado que perderlo)."""
        self.conn.execute(
            "INSERT INTO descarte_log (fecha_hora, noticia_id, titulo, fuente, localidad, territorio, motivo, detalle) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                fecha_hora or datetime.now(timezone.utc).isoformat(),
                noticia_id, titulo, fuente, localidad, territorio, motivo, detalle,
            ),
        )
        self.conn.commit()

    def actualizar_redaccion(
        self,
        id_noticia: int,
        titulo_preparado: str,
        texto_preparado: str,
        requiere_revision_especial: bool,
        categoria_riesgo: Optional[str],
        motivo_revision_especial: Optional[str],
    ) -> None:
        """Reintento de redacción (`pipeline.reintentar_redaccion`): nuevo
        texto preparado y riesgo editorial reevaluado sobre ese texto."""
        self.conn.execute(
            "UPDATE noticias SET titulo_preparado = ?, texto_preparado = ?, requiere_revision_especial = ?, "
            "categoria_riesgo = ?, motivo_revision_especial = ? WHERE id = ?",
            (titulo_preparado, texto_preparado, int(requiere_revision_especial), categoria_riesgo,
             motivo_revision_especial, id_noticia),
        )
        self.conn.commit()

    def id_noticia_por_url(self, url_normalizada: str) -> Optional[int]:
        cur = self.conn.execute(
            "SELECT id FROM noticias WHERE url_normalizada = ? ORDER BY id LIMIT 1", (url_normalizada,)
        )
        fila = cur.fetchone()
        return fila[0] if fila else None

    def registrar_ingreso_rapido(self, **datos) -> None:
        """Una fila de trazabilidad del canal rápido local (ver tabla
        `ingreso_rapido_log`). Solo registro: nunca altera el circuito."""
        columnas = (
            "canal", "fuente", "fuente_en_padron", "url_original", "origen_texto", "es_video",
            "territorio_informado", "resultado", "duplicado_de", "noticia_id", "estado",
        )
        valores = [datetime.now(timezone.utc).isoformat()] + [datos.get(c) for c in columnas]
        self.conn.execute(
            f"INSERT INTO ingreso_rapido_log (fecha_hora, {', '.join(columnas)}) "
            f"VALUES ({', '.join('?' * (len(columnas) + 1))})",
            valores,
        )
        self.conn.commit()

    def noticias_ingresadas_desde(self, fecha_limite: str) -> list:
        """Noticias recolectadas desde `fecha_limite` (cualquier estado salvo
        descartada): base de la detección de "mismo hecho" del canal rápido."""
        cur = self.conn.execute(
            "SELECT id, titulo_original, texto_original, nombre_fuente, estado FROM noticias "
            "WHERE fecha_recoleccion >= ? AND estado != ? ORDER BY fecha_recoleccion DESC",
            (fecha_limite, Estado.DESCARTADA.value),
        )
        return [dict(fila) for fila in cur.fetchall()]

    def resumen_descartes(self, fecha_limite: str, territorios: Optional[tuple] = None) -> dict:
        """Totales por motivo desde `fecha_limite` (ISO UTC), opcionalmente
        acotado a un subconjunto de territorios (p.ej. `("local",
        "departamental")` para el control específico de información local no
        publicada). Base del resumen diario — sin auditoría compleja."""
        query = "SELECT motivo, COUNT(*) AS cantidad FROM descarte_log WHERE fecha_hora >= ?"
        params: list = [fecha_limite]
        if territorios:
            placeholders = ",".join("?" * len(territorios))
            query += f" AND territorio IN ({placeholders})"
            params.extend(territorios)
        query += " GROUP BY motivo"
        cur = self.conn.execute(query, params)
        por_motivo = {fila["motivo"]: fila["cantidad"] for fila in cur.fetchall()}
        return {"total": sum(por_motivo.values()), "por_motivo": por_motivo}

    def listar_descartes(self, fecha_limite: str, territorios: Optional[tuple] = None) -> list:
        query = "SELECT * FROM descarte_log WHERE fecha_hora >= ?"
        params: list = [fecha_limite]
        if territorios:
            placeholders = ",".join("?" * len(territorios))
            query += f" AND territorio IN ({placeholders})"
            params.extend(territorios)
        query += " ORDER BY fecha_hora DESC"
        cur = self.conn.execute(query, params)
        return [dict(fila) for fila in cur.fetchall()]

    def noticias_publicadas_recientes(self, fecha_limite: str, excluir_id: Optional[int] = None) -> list:
        """Noticias ya publicadas (`estado = 'publicada'`) desde
        `fecha_limite`, para el gate de deduplicación por contenido antes de
        publicar (ver `motor_noticias.meta.publicador`): compara una
        candidata nueva contra lo que ya salió, sin importar por qué
        circuito (franja fija, urgente o reintento) haya salido."""
        query = (
            "SELECT id, url_normalizada, titulo_original, texto_original, nombre_fuente, "
            "fecha_recoleccion, fecha_fuente, actualizacion_de "
            "FROM noticias WHERE estado = ? AND fecha_recoleccion >= ?"
        )
        params: list = [Estado.PUBLICADA.value, fecha_limite]
        if excluir_id is not None:
            query += " AND id != ?"
            params.append(excluir_id)
        cur = self.conn.execute(query, params)
        return [dict(fila) for fila in cur.fetchall()]

    def territorios_publicados_desde(self, desde: str) -> list:
        """Territorio de cada noticia publicada en Facebook desde `desde`
        (`programacion_meta.publicada_en`), sin piezas propias fijas
        (institucional, resumen del día, informe diario): base de la cuota
        local del plan editorial del 28/12/2026."""
        cur = self.conn.execute(
            "SELECT n.territorio FROM programacion_meta pm JOIN noticias n ON n.id = pm.noticia_id "
            "WHERE pm.red_social = 'facebook' AND pm.estado = 'publicado' AND pm.publicada_en >= ? "
            "AND COALESCE(n.origen_ingreso, 'automatico') NOT IN ('institucional', 'resumen_diario') "
            "AND COALESCE(n.url_normalizada, '') NOT LIKE 'https://ledesma-participa.local/informe-diario/%'",
            (desde,),
        )
        return [fila[0] for fila in cur.fetchall()]

    def noticias_de_fuentes_recientes(self, nombres_fuente: list, fecha_limite: str) -> list:
        """Noticias no descartadas de un conjunto de fuentes dado (pensado
        para las fuentes primarias oficiales de `contenido_propio`, ver
        `motor_noticias.contenido_propio`), recolectadas desde
        `fecha_limite`, más reciente primero. Incluye cualquier estado
        salvo 'descartada': una noticia todavía 'encontrada' (pipeline no
        corrido) o ya 'preparada'/'publicada' por su cuenta igual puede
        ser la base de una nota propia distinta."""
        if not nombres_fuente:
            return []
        placeholders = ",".join("?" * len(nombres_fuente))
        cur = self.conn.execute(
            f"SELECT * FROM noticias WHERE nombre_fuente IN ({placeholders}) "
            "AND estado != ? AND fecha_recoleccion >= ? ORDER BY fecha_recoleccion DESC",
            (*nombres_fuente, Estado.DESCARTADA.value, fecha_limite),
        )
        return [dict(fila) for fila in cur.fetchall()]

    def noticias_recolectadas_entre(self, fecha_inicio_utc: str, fecha_fin_utc: str) -> list:
        """Todas las noticias (cualquier estado) recolectadas en un rango UTC
        semiabierto [inicio, fin). Base del resumen operativo diario: a
        diferencia de `noticias_de_fuentes_recientes`, no filtra por fuente
        ni excluye `descartada`."""
        cur = self.conn.execute(
            "SELECT * FROM noticias WHERE fecha_recoleccion >= ? AND fecha_recoleccion < ?",
            (fecha_inicio_utc, fecha_fin_utc),
        )
        return [dict(fila) for fila in cur.fetchall()]

    def contar_por_origen_desde(
        self, origen_ingreso: str, fecha_limite: str, excluir_descartadas: bool = False
    ) -> int:
        """Cuántas noticias con este `origen_ingreso` se recolectaron desde
        `fecha_limite` — usado por `contenido_propio` para respetar el tope
        diario acumulado (no por corrida). Con `excluir_descartadas=True` no
        cuenta las que quedaron `descartada`: un borrador fallido o filtrado
        no debe consumir el cupo diario de notas útiles."""
        query = "SELECT COUNT(*) FROM noticias WHERE origen_ingreso = ? AND fecha_recoleccion >= ?"
        params = [origen_ingreso, fecha_limite]
        if excluir_descartadas:
            query += " AND estado != ?"
            params.append(Estado.DESCARTADA.value)
        cur = self.conn.execute(query, params)
        return cur.fetchone()[0]

    def guardar(self, noticia: Noticia) -> int:
        cur = self.conn.execute(
            """
            INSERT INTO noticias (
                titulo_original, texto_original, url_fuente, url_normalizada,
                nombre_fuente, fecha_fuente, fecha_recoleccion, localidad,
                relevancia_local, motivo_relevancia, titulo_preparado,
                texto_preparado, estado, hash_contenido, revision_estado,
                fecha_revision, titulo_revisado, texto_revisado,
                requiere_revision_especial, motivo_revision_especial, categoria_riesgo,
                tiene_imagen_original, imagen_publicacion_ruta, imagen_generada_automaticamente,
                territorio, motivo_territorio, urgente,
                origen_ingreso, localidad_informada, observacion_interna, revision_automatica,
                categoria_tematica
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                noticia.titulo_original,
                noticia.texto_original,
                noticia.url_fuente,
                noticia.url_normalizada,
                noticia.nombre_fuente,
                noticia.fecha_fuente,
                noticia.fecha_recoleccion,
                noticia.localidad,
                noticia.relevancia_local,
                noticia.motivo_relevancia,
                noticia.titulo_preparado,
                noticia.texto_preparado,
                noticia.estado,
                noticia.hash_contenido,
                noticia.revision_estado,
                noticia.fecha_revision,
                noticia.titulo_revisado,
                noticia.texto_revisado,
                noticia.requiere_revision_especial,
                noticia.motivo_revision_especial,
                noticia.categoria_riesgo,
                noticia.tiene_imagen_original,
                noticia.imagen_publicacion_ruta,
                noticia.imagen_generada_automaticamente,
                noticia.territorio,
                noticia.motivo_territorio,
                noticia.urgente,
                noticia.origen_ingreso,
                noticia.localidad_informada,
                noticia.observacion_interna,
                int(noticia.revision_automatica),
                noticia.categoria_tematica,
            ),
        )
        self.conn.commit()
        noticia.id = cur.lastrowid
        return noticia.id

    def listar(self) -> list:
        cur = self.conn.execute("SELECT * FROM noticias ORDER BY id")
        return [dict(fila) for fila in cur.fetchall()]

    def listar_preparadas(self, filtro_revision: Optional[str] = None) -> list:
        """Noticias en estado preparada, opcionalmente filtradas por
        revision_estado ('pendiente', 'aprobada' o 'rechazada')."""
        if filtro_revision:
            cur = self.conn.execute(
                "SELECT * FROM noticias WHERE estado = ? AND revision_estado = ? ORDER BY id DESC",
                (Estado.PREPARADA.value, filtro_revision),
            )
        else:
            cur = self.conn.execute(
                "SELECT * FROM noticias WHERE estado = ? ORDER BY id DESC",
                (Estado.PREPARADA.value,),
            )
        return [dict(fila) for fila in cur.fetchall()]

    def listar_publicadas(self) -> list:
        """Noticias ya publicadas, más nuevas primero: única lectura que usa
        el generador del sitio web público (motor_noticias/sitio). No
        escribe nada; no interfiere con el pipeline de publicación."""
        cur = self.conn.execute(
            "SELECT * FROM noticias WHERE estado = ? ORDER BY fecha_recoleccion DESC, id DESC",
            (Estado.PUBLICADA.value,),
        )
        return [dict(fila) for fila in cur.fetchall()]

    def candidatas_portal(self, fecha_limite: str) -> list:
        """Pool del portal web/app: `preparada` (o `solo_portal`) no
        rechazada, sin riesgo editorial obligatorio, recolectada desde
        `fecha_limite` y todavía no seleccionada. Mismas protecciones que
        `candidatos_editoriales` (riesgo y rechazo siempre excluyen); la
        deduplicación ya la aplicó el pipeline al ingresar. Única excepción
        al riesgo: una local/departamental de categoría revisable que una
        PERSONA aprobó en el panel (`_CONDICION_RIESGO_PORTAL`)."""
        cur = self.conn.execute(
            "SELECT * FROM noticias WHERE estado IN (?, ?) AND revision_estado != ? AND fecha_recoleccion >= ? "
            f"AND {_CONDICION_RIESGO_PORTAL} "
            "AND id NOT IN (SELECT noticia_id FROM portal_seleccion) "
            "ORDER BY fecha_recoleccion DESC",
            (Estado.PREPARADA.value, Estado.SOLO_PORTAL.value, RevisionEstado.RECHAZADA.value, fecha_limite),
        )
        return [dict(fila) for fila in cur.fetchall()]

    def contar_usos_imagen(self, imagen_url: str, excluir_id: Optional[int] = None) -> int:
        """Cuántas OTRAS noticias (títulos distintos) usan exactamente la
        misma imagen: una foto de archivo que el medio reutiliza para notas
        distintas no es la foto del hecho (ver `regla_imagenes`)."""
        cur = self.conn.execute(
            "SELECT COUNT(DISTINCT titulo_original) FROM noticias WHERE imagen_publicacion_ruta = ? AND id != ?",
            (imagen_url, excluir_id if excluir_id is not None else -1),
        )
        return int(cur.fetchone()[0] or 0)

    def portal_seleccion_por_fecha(self, fechas: list) -> dict:
        """{fecha: [noticia_id, ...]} ya seleccionadas para esas fechas."""
        if not fechas:
            return {}
        placeholders = ",".join("?" * len(fechas))
        cur = self.conn.execute(
            f"SELECT fecha, noticia_id FROM portal_seleccion WHERE fecha IN ({placeholders})", list(fechas)
        )
        resultado: dict = {}
        for fila in cur.fetchall():
            resultado.setdefault(fila["fecha"], []).append(fila["noticia_id"])
        return resultado

    def guardar_portal_seleccion(self, noticia_id: int, fecha: str, puntaje: int, seleccionada_en: str) -> None:
        self.conn.execute(
            "INSERT OR IGNORE INTO portal_seleccion (noticia_id, fecha, puntaje, seleccionada_en) VALUES (?, ?, ?, ?)",
            (noticia_id, fecha, puntaje, seleccionada_en),
        )
        self.conn.commit()

    def listar_portal(self, fecha_limite: str) -> list:
        """Noticias del portal web/app: las publicadas (en redes) más las
        seleccionadas por `portal.py`, excluidas las rechazadas o con riesgo
        editorial obligatorio que se hayan marcado después de
        seleccionarlas, y siempre que no hayan sido descartadas."""
        cur = self.conn.execute(
            "SELECT * FROM noticias WHERE estado = ? OR (id IN (SELECT noticia_id FROM portal_seleccion WHERE fecha >= ?) "
            "AND estado IN (?, ?) AND revision_estado != ? "
            f"AND {_CONDICION_RIESGO_PORTAL}) "
            "ORDER BY fecha_recoleccion DESC, id DESC",
            (
                Estado.PUBLICADA.value, fecha_limite[:10], Estado.PREPARADA.value, Estado.SOLO_PORTAL.value,
                RevisionEstado.RECHAZADA.value,
            ),
        )
        return [dict(fila) for fila in cur.fetchall()]

    def noticias_candidatas_a_push(self, fecha_limite: str) -> list:
        """Noticias ya publicadas, locales o departamentales, recolectadas
        desde `fecha_limite`, que todavía no generaron ningún push
        (`push_enviado_en IS NULL`) — pool de entrada para
        `push_notificaciones.evaluar_push`, que aplica el resto del
        filtro (palabras clave, categoría/origen excluidos). El filtro por
        fecha evita reescanear para siempre noticias viejas que nunca
        calificaron."""
        cur = self.conn.execute(
            "SELECT * FROM noticias WHERE estado = ? AND territorio IN ('local', 'departamental') "
            "AND push_enviado_en IS NULL AND fecha_recoleccion >= ? "
            "ORDER BY fecha_recoleccion DESC",
            (Estado.PUBLICADA.value, fecha_limite),
        )
        return [dict(fila) for fila in cur.fetchall()]

    def marcar_push_enviado(self, id_noticia: int, enviado_en: str) -> None:
        self.conn.execute(
            "UPDATE noticias SET push_enviado_en = ? WHERE id = ?", (enviado_en, id_noticia)
        )
        self.conn.commit()

    def obtener(self, id_noticia: int) -> Optional[dict]:
        cur = self.conn.execute("SELECT * FROM noticias WHERE id = ?", (id_noticia,))
        fila = cur.fetchone()
        return dict(fila) if fila else None

    def actualizar_revision(
        self,
        id_noticia: int,
        revision_estado: str,
        titulo_revisado: Optional[str] = None,
        texto_revisado: Optional[str] = None,
        fecha_revision: Optional[str] = None,
        automatica: bool = False,
    ) -> None:
        self.conn.execute(
            """
            UPDATE noticias
            SET revision_estado = ?, titulo_revisado = ?, texto_revisado = ?, fecha_revision = ?,
                revision_automatica = ?
            WHERE id = ?
            """,
            (revision_estado, titulo_revisado, texto_revisado, fecha_revision, int(automatica), id_noticia),
        )
        self.conn.commit()

    def actualizar_estado_noticia(self, id_noticia: int, estado: str) -> None:
        self.conn.execute("UPDATE noticias SET estado = ? WHERE id = ?", (estado, id_noticia))
        self.conn.commit()

    def obtener_por_url(self, url_normalizada: str) -> Optional[dict]:
        cur = self.conn.execute(
            "SELECT * FROM noticias WHERE url_normalizada = ? LIMIT 1", (url_normalizada,)
        )
        fila = cur.fetchone()
        return dict(fila) if fila else None

    def actualizar_imagen_publicacion(
        self,
        id_noticia: int,
        imagen_publicacion_ruta: Optional[str],
        imagen_generada_automaticamente: bool,
    ) -> None:
        self.conn.execute(
            """
            UPDATE noticias
            SET imagen_publicacion_ruta = ?, imagen_generada_automaticamente = ?
            WHERE id = ?
            """,
            (imagen_publicacion_ruta, imagen_generada_automaticamente, id_noticia),
        )
        self.conn.commit()

    def actualizar_imagen_story(self, id_noticia: int, imagen_story_ruta: Optional[str]) -> None:
        self.conn.execute(
            "UPDATE noticias SET imagen_story_ruta = ? WHERE id = ?",
            (imagen_story_ruta, id_noticia),
        )
        self.conn.commit()

    def registrar_salud_fuente(
        self,
        nombre_fuente: str,
        resultado: str,
        elementos_obtenidos: int = 0,
        noticias_nuevas: int = 0,
        mensaje_error: Optional[str] = None,
        fecha_consulta: Optional[str] = None,
        items_sin_texto: int = 0,
    ) -> None:
        """Registra el resultado de la última consulta a una fuente del motor
        continuo. `resultado` es "ok" o "error". Acumula fallos consecutivos
        (se resetea a 0 en cuanto la fuente vuelve a responder "ok") y solo
        actualiza `ultima_noticia_fecha` cuando esta consulta trajo alguna
        noticia nueva (no inferimos esa fecha de otra forma)."""
        fecha_consulta = fecha_consulta or datetime.now(timezone.utc).isoformat()
        existente = self.obtener_salud_fuente(nombre_fuente)

        fallos_consecutivos = 0 if resultado == "ok" else (existente["fallos_consecutivos"] if existente else 0) + 1
        ultima_noticia_fecha = existente["ultima_noticia_fecha"] if existente else None
        if noticias_nuevas > 0:
            ultima_noticia_fecha = fecha_consulta
        # Vacíos seguidos: solo cuentan las consultas OK sin ningún ítem; un
        # error no los resetea ni los suma (ya lo cuenta fallos_consecutivos).
        vacios_previos = (existente.get("vacios_consecutivos") or 0) if existente else 0
        if resultado != "ok":
            vacios_consecutivos = vacios_previos
        else:
            vacios_consecutivos = vacios_previos + 1 if elementos_obtenidos == 0 else 0

        self.conn.execute(
            """
            INSERT INTO fuente_salud (
                nombre_fuente, ultima_consulta, ultimo_resultado, elementos_obtenidos,
                noticias_nuevas, ultima_noticia_fecha, ultimo_error, fallos_consecutivos,
                vacios_consecutivos, items_sin_texto
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(nombre_fuente) DO UPDATE SET
                ultima_consulta = excluded.ultima_consulta,
                ultimo_resultado = excluded.ultimo_resultado,
                elementos_obtenidos = excluded.elementos_obtenidos,
                noticias_nuevas = excluded.noticias_nuevas,
                ultima_noticia_fecha = excluded.ultima_noticia_fecha,
                ultimo_error = excluded.ultimo_error,
                fallos_consecutivos = excluded.fallos_consecutivos,
                vacios_consecutivos = excluded.vacios_consecutivos,
                items_sin_texto = excluded.items_sin_texto
            """,
            (
                nombre_fuente,
                fecha_consulta,
                resultado,
                elementos_obtenidos,
                noticias_nuevas,
                ultima_noticia_fecha,
                mensaje_error,
                fallos_consecutivos,
                vacios_consecutivos,
                items_sin_texto,
            ),
        )
        self.conn.commit()

    def obtener_salud_fuente(self, nombre_fuente: str) -> Optional[dict]:
        cur = self.conn.execute(
            "SELECT * FROM fuente_salud WHERE nombre_fuente = ?", (nombre_fuente,)
        )
        fila = cur.fetchone()
        return dict(fila) if fila else None

    def listar_salud_fuentes(self) -> list:
        cur = self.conn.execute("SELECT * FROM fuente_salud ORDER BY nombre_fuente")
        return [dict(fila) for fila in cur.fetchall()]

    def registrar_ciclo(
        self,
        fecha_inicio: str,
        fecha_fin: str,
        total_fuentes: int,
        total_noticias_nuevas: int,
        total_errores: int,
        intervalo_segundos: Optional[int] = None,
    ) -> None:
        self.conn.execute(
            """
            INSERT INTO ciclo_ejecucion (
                fecha_inicio, fecha_fin, intervalo_segundos, total_fuentes,
                total_noticias_nuevas, total_errores
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (fecha_inicio, fecha_fin, intervalo_segundos, total_fuentes, total_noticias_nuevas, total_errores),
        )
        self.conn.commit()

    def ultimo_ciclo(self) -> Optional[dict]:
        cur = self.conn.execute("SELECT * FROM ciclo_ejecucion ORDER BY id DESC LIMIT 1")
        fila = cur.fetchone()
        return dict(fila) if fila else None

    def ultima_noticia_relevante_fecha(self) -> Optional[str]:
        """Fecha de recolección de la noticia relevante (para Libertador o el
        Departamento Ledesma) más reciente, sin importar la fuente."""
        cur = self.conn.execute(
            "SELECT MAX(fecha_recoleccion) AS fecha FROM noticias WHERE relevancia_local = 1"
        )
        fila = cur.fetchone()
        return fila["fecha"] if fila and fila["fecha"] else None

    def marcar_urgente(self, id_noticia: int, urgente: bool = True) -> None:
        self.conn.execute(
            "UPDATE noticias SET urgente = ? WHERE id = ?", (1 if urgente else 0, id_noticia)
        )
        self.conn.commit()

    def candidato_editorial(
        self, territorio: str, excluidos_ids: set, fecha_limite: str
    ) -> Optional[dict]:
        """Mejor candidato `preparada` de un territorio dado para la cascada
        del Motor Editorial: no rechazado, no usado en ninguna agenda previa,
        no marcado con riesgo editorial obligatorio (esos quedan disponibles
        para revisión humana en el panel, pero nunca ocupan automáticamente
        una franja), y dentro de la antigüedad máxima permitida. El más
        reciente primero."""
        query = (
            "SELECT * FROM noticias WHERE estado = ? AND territorio = ? "
            "AND revision_estado != ? AND fecha_recoleccion >= ? "
            "AND (requiere_revision_especial = 0 OR requiere_revision_especial IS NULL)"
        )
        params: list = [Estado.PREPARADA.value, territorio, RevisionEstado.RECHAZADA.value, fecha_limite]
        if excluidos_ids:
            placeholders = ",".join("?" * len(excluidos_ids))
            query += f" AND id NOT IN ({placeholders})"
            params.extend(sorted(excluidos_ids))
        query += " ORDER BY fecha_recoleccion DESC LIMIT 1"
        cur = self.conn.execute(query, params)
        fila = cur.fetchone()
        return dict(fila) if fila else None

    def candidato_contenido_propio(self, excluidos_ids: set, fecha_limite: str) -> Optional[dict]:
        """Mejor candidato `preparada` de origen `contenido_propio` para la
        regla de mezcla editorial (>=50% de contenido propio en las franjas
        normales, ver `motor_editorial.generar_agenda`). Mismas protecciones
        que `candidato_editorial` (no rechazado, no usado en ninguna agenda,
        sin riesgo editorial obligatorio, dentro de la antigüedad máxima),
        pero filtrando por `origen_ingreso` en vez de por un territorio
        fijo: se prefiere el mejor territorio (local > departamental >
        provincial > nacional) y, a igualdad, el más reciente. No sustituye
        a `candidato_editorial` en la cascada: es una consulta aparte que el
        Motor Editorial usa solo cuando decide cubrir una franja con
        contenido propio en lugar de una publicación externa."""
        query = (
            "SELECT * FROM noticias WHERE estado = ? AND origen_ingreso = ? "
            "AND revision_estado != ? AND fecha_recoleccion >= ? "
            "AND (requiere_revision_especial = 0 OR requiere_revision_especial IS NULL) "
            "AND territorio IN ('local', 'departamental', 'provincial', 'nacional')"
        )
        params: list = [
            Estado.PREPARADA.value,
            OrigenIngreso.CONTENIDO_PROPIO.value,
            RevisionEstado.RECHAZADA.value,
            fecha_limite,
        ]
        if excluidos_ids:
            placeholders = ",".join("?" * len(excluidos_ids))
            query += f" AND id NOT IN ({placeholders})"
            params.extend(sorted(excluidos_ids))
        query += (
            " ORDER BY CASE territorio WHEN 'local' THEN 0 WHEN 'departamental' THEN 1 "
            "WHEN 'provincial' THEN 2 ELSE 3 END, fecha_recoleccion DESC LIMIT 1"
        )
        cur = self.conn.execute(query, params)
        fila = cur.fetchone()
        return dict(fila) if fila else None

    def publicadas_para_resumen(self, fecha_limite: str) -> list:
        """Noticias reales publicadas (`estado = 'publicada'`) desde
        `fecha_limite`, para armar el Resumen del Día: excluye las
        publicaciones sintéticas propias (institucional/resumen_diario/
        informe diario — este último queda afuera por su propio
        `nombre_fuente`, no tiene un origen_ingreso especial) para no
        resumir una publicación sobre la página como si fuera una noticia
        real del día."""
        cur = self.conn.execute(
            "SELECT * FROM noticias WHERE estado = ? AND fecha_recoleccion >= ? "
            "AND origen_ingreso NOT IN (?, ?) "
            "ORDER BY fecha_recoleccion DESC",
            (
                Estado.PUBLICADA.value,
                fecha_limite,
                "institucional",
                "resumen_diario",
            ),
        )
        return [dict(fila) for fila in cur.fetchall()]

    def candidato_tematico(self, categoria_tematica: str, excluidos_ids: set, fecha_limite: str) -> Optional[dict]:
        """Mejor candidato `preparada` de una categoría temática dada
        (espectaculos/internacional/gastronomia/salud) para el nivel de
        diversificación de la cascada editorial: mismas protecciones que
        `candidato_editorial` (no rechazado, no usado, sin riesgo editorial
        obligatorio, dentro de la antigüedad máxima), filtrando por
        `categoria_tematica` en vez de `territorio` — se usa como último
        nivel antes del fallback genérico de entretenimiento/curiosidades,
        nunca reemplaza a local/departamental/provincial/nacional."""
        query = (
            "SELECT * FROM noticias WHERE estado = ? AND categoria_tematica = ? "
            "AND revision_estado != ? AND fecha_recoleccion >= ? "
            "AND (requiere_revision_especial = 0 OR requiere_revision_especial IS NULL)"
        )
        params: list = [Estado.PREPARADA.value, categoria_tematica, RevisionEstado.RECHAZADA.value, fecha_limite]
        if excluidos_ids:
            placeholders = ",".join("?" * len(excluidos_ids))
            query += f" AND id NOT IN ({placeholders})"
            params.extend(sorted(excluidos_ids))
        query += " ORDER BY fecha_recoleccion DESC LIMIT 1"
        cur = self.conn.execute(query, params)
        fila = cur.fetchone()
        return dict(fila) if fila else None

    def candidatos_editoriales(self, excluidos_ids: set, fecha_limite: str) -> list:
        """Todas las candidatas `preparada` para competir por una franja
        (scoring editorial único, ver `motor_editorial`): mismas protecciones
        que `candidato_editorial` (no rechazadas, no usadas en ninguna
        agenda, sin riesgo editorial obligatorio, dentro de la antigüedad
        máxima), sin filtrar por territorio — el motor decide en Python qué
        territorios/categorías compiten y cuál gana por puntaje."""
        query = (
            "SELECT * FROM noticias WHERE estado = ? "
            "AND revision_estado != ? AND fecha_recoleccion >= ? "
            "AND (requiere_revision_especial = 0 OR requiere_revision_especial IS NULL)"
        )
        params: list = [Estado.PREPARADA.value, RevisionEstado.RECHAZADA.value, fecha_limite]
        if excluidos_ids:
            placeholders = ",".join("?" * len(excluidos_ids))
            query += f" AND id NOT IN ({placeholders})"
            params.extend(sorted(excluidos_ids))
        query += " ORDER BY fecha_recoleccion DESC"
        cur = self.conn.execute(query, params)
        return [dict(fila) for fila in cur.fetchall()]

    def candidatos_urgentes(self, excluidos_ids: set, fecha_limite: str) -> list:
        """Noticias marcadas urgentes, `preparada`, no rechazadas, sin riesgo
        editorial obligatorio, no usadas todavía en ninguna agenda. Desde el
        scoring editorial único (2/10/2026) incluye provincial/nacional: el
        flag lo pone `scoring_editorial` (solo acontecimientos
        extraordinarios) y `motor_editorial.resolver_urgentes` lo confirma."""
        query = (
            "SELECT * FROM noticias WHERE estado = ? AND urgente = 1 "
            "AND territorio IN ('local', 'departamental', 'provincial', 'nacional') "
            "AND revision_estado != ? AND fecha_recoleccion >= ? "
            "AND (requiere_revision_especial = 0 OR requiere_revision_especial IS NULL)"
        )
        params: list = [Estado.PREPARADA.value, RevisionEstado.RECHAZADA.value, fecha_limite]
        if excluidos_ids:
            placeholders = ",".join("?" * len(excluidos_ids))
            query += f" AND id NOT IN ({placeholders})"
            params.extend(sorted(excluidos_ids))
        query += " ORDER BY fecha_recoleccion DESC"
        cur = self.conn.execute(query, params)
        return [dict(fila) for fila in cur.fetchall()]

    def noticias_comprometidas_desde(self, fecha_limite: str, excluir_id: Optional[int] = None) -> list:
        """Noticias ya publicadas, o ya asignadas a una franja/urgente de la
        agenda, recolectadas desde `fecha_limite`: contra ellas se compara
        una candidata para no publicar dos veces el mismo acontecimiento
        (ver `motor_noticias.eventos`) por ningún circuito."""
        query = (
            "SELECT * FROM noticias WHERE fecha_recoleccion >= ? AND ("
            "estado = ? OR id IN (SELECT noticia_id FROM agenda_item WHERE noticia_id IS NOT NULL))"
        )
        params: list = [fecha_limite, Estado.PUBLICADA.value]
        if excluir_id is not None:
            query += " AND id != ?"
            params.append(excluir_id)
        cur = self.conn.execute(query, params)
        return [dict(fila) for fila in cur.fetchall()]

    def marcar_actualizacion(self, id_noticia: int, id_base: Optional[int]) -> None:
        self.conn.execute("UPDATE noticias SET actualizacion_de = ? WHERE id = ?", (id_base, id_noticia))
        self.conn.commit()

    def fechas_publicacion(self) -> dict:
        """published_at real por noticia: la primera confirmación de
        publicación en cualquier red (`programacion_meta.publicada_en`)."""
        cur = self.conn.execute(
            "SELECT noticia_id, MIN(publicada_en) AS publicada_en FROM programacion_meta "
            "WHERE estado = 'publicado' AND publicada_en IS NOT NULL GROUP BY noticia_id"
        )
        return {fila["noticia_id"]: fila["publicada_en"] for fila in cur.fetchall()}

    def estado_por_plataforma(self, id_noticia: int) -> dict:
        """Estado independiente por plataforma de una noticia: facebook /
        instagram / instagram_story (de `programacion_meta`) y web (la web
        publica toda noticia en estado `publicada`). Un fallo de Instagram
        nunca se reporta como publicación global exitosa: `completa` exige
        Facebook e Instagram publicados."""
        cur = self.conn.execute(
            "SELECT red_social, estado, intentos, ultimo_error, publicada_en, actualizada_en, fecha, hora "
            "FROM programacion_meta WHERE noticia_id = ? ORDER BY actualizada_en",
            (id_noticia,),
        )
        redes: dict = {}
        for fila in cur.fetchall():
            actual = redes.get(fila["red_social"])
            if actual is None or fila["estado"] == "publicado" or actual["estado"] != "publicado":
                redes[fila["red_social"]] = dict(fila)
        noticia = self.obtener(id_noticia)
        estados = {red: datos["estado"] for red, datos in redes.items()}
        return {
            "noticia_id": id_noticia,
            "facebook": redes.get("facebook"),
            "instagram": redes.get("instagram"),
            "instagram_story": redes.get("instagram_story"),
            "web": "publicado" if noticia and noticia["estado"] == Estado.PUBLICADA.value else "no_publicado",
            "completa": estados.get("facebook") == "publicado" and estados.get("instagram") == "publicado",
        }

    def noticias_ids_usadas_en_agenda(self) -> set:
        cur = self.conn.execute("SELECT DISTINCT noticia_id FROM agenda_item WHERE noticia_id IS NOT NULL")
        return {fila["noticia_id"] for fila in cur.fetchall()}

    def ids_fuente_reelaborados(self) -> set:
        """Ids de noticias de medios que ya tienen una nota propia
        reelaborada a partir de ellas (traza `reelaboracion_de:<id>` en
        `observacion_interna`). El Motor Editorial las trata como ya usadas
        para no agendar a la vez la nota original externa y su reelaboración
        propia (canibalización)."""
        cur = self.conn.execute(
            "SELECT observacion_interna FROM noticias "
            "WHERE origen_ingreso = ? AND observacion_interna LIKE 'reelaboracion_de:%'",
            (OrigenIngreso.CONTENIDO_PROPIO.value,),
        )
        ids = set()
        for fila in cur.fetchall():
            try:
                ids.add(int((fila["observacion_interna"] or "").split(":", 1)[1]))
            except (IndexError, ValueError):
                continue
        return ids

    def obtener_agenda_item(self, fecha: str, hora: Optional[str]) -> Optional[dict]:
        cur = self.conn.execute(
            "SELECT * FROM agenda_item WHERE fecha = ? AND hora = ? AND tipo = 'normal'",
            (fecha, hora),
        )
        fila = cur.fetchone()
        return dict(fila) if fila else None

    def obtener_agenda_item_por_id(self, id_item: int) -> Optional[dict]:
        cur = self.conn.execute("SELECT * FROM agenda_item WHERE id = ?", (id_item,))
        fila = cur.fetchone()
        return dict(fila) if fila else None

    def guardar_agenda_item(
        self,
        fecha: str,
        hora: Optional[str],
        tipo: str,
        territorio: Optional[str],
        noticia_id: Optional[int],
        creada_en: str,
        actualizada_en: Optional[str] = None,
        id_existente: Optional[int] = None,
    ) -> int:
        actualizada_en = actualizada_en or creada_en
        if id_existente:
            self.conn.execute(
                "UPDATE agenda_item SET territorio = ?, noticia_id = ?, actualizada_en = ? WHERE id = ?",
                (territorio, noticia_id, actualizada_en, id_existente),
            )
            self.conn.commit()
            return id_existente

        cur = self.conn.execute(
            """
            INSERT INTO agenda_item (fecha, hora, tipo, territorio, noticia_id, creada_en, actualizada_en)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (fecha, hora, tipo, territorio, noticia_id, creada_en, actualizada_en),
        )
        self.conn.commit()
        return cur.lastrowid

    def listar_agenda(self, fecha: Optional[str] = None) -> list:
        if fecha:
            cur = self.conn.execute(
                "SELECT * FROM agenda_item WHERE fecha = ? ORDER BY tipo DESC, hora IS NULL, hora",
                (fecha,),
            )
        else:
            cur = self.conn.execute(
                "SELECT * FROM agenda_item ORDER BY fecha DESC, tipo DESC, hora IS NULL, hora"
            )
        return [dict(fila) for fila in cur.fetchall()]

    def obtener_programacion_meta(self, fecha: str, hora: str, red_social: str) -> Optional[dict]:
        cur = self.conn.execute(
            "SELECT * FROM programacion_meta WHERE fecha = ? AND hora = ? AND red_social = ?",
            (fecha, hora, red_social),
        )
        fila = cur.fetchone()
        return dict(fila) if fila else None

    def reservar_programacion_meta(
        self, fecha: str, hora: str, noticia_id: int, red_social: str, creada_en: str
    ) -> int:
        """Crea (o devuelve, sin tocar) la fila de programación de una franja
        x red social. Idempotente: si ya existe una fila para esa franja y
        red, nunca la duplica ni la pisa (evita reprogramar/republicar).

        Claim atómico entre workers concurrentes: el SELECT previo no basta
        por sí solo (dos procesos pueden pasar ambos el SELECT antes de que
        cualquiera haga el INSERT — ventana de carrera real). La garantía de
        unicidad real es `UNIQUE(fecha, hora, red_social)` en el propio
        motor de SQLite: si dos workers intentan reservar la misma franja al
        mismo tiempo, solo uno consigue insertar; el otro recibe
        `IntegrityError` acá mismo y, en vez de propagar el error (lo que
        tumbaría a ese worker antes de llegar a publicar), relee la fila que
        el otro worker ya creó y la devuelve — igual que si hubiera llegado
        un instante después. Así nunca hay dos filas para la misma franja x
        red, y el worker que pierde la carrera queda bloqueado antes de
        cualquier POST a Meta, no crasheado."""
        existente = self.obtener_programacion_meta(fecha, hora, red_social)
        if existente:
            return existente["id"]
        try:
            cur = self.conn.execute(
                """
                INSERT INTO programacion_meta (fecha, hora, noticia_id, red_social, estado, creada_en)
                VALUES (?, ?, ?, ?, 'pendiente', ?)
                """,
                (fecha, hora, noticia_id, red_social, creada_en),
            )
            self.conn.commit()
            return cur.lastrowid
        except sqlite3.IntegrityError:
            self.conn.rollback()
            ganador = self.obtener_programacion_meta(fecha, hora, red_social)
            if ganador is None:
                raise  # no debería pasar: el conflicto UNIQUE implica que existe
            return ganador["id"]

    def actualizar_programacion_meta(
        self,
        id_programacion: int,
        estado: str,
        meta_id: Optional[str] = None,
        referencia_extra: Optional[str] = None,
        ultimo_error: Optional[str] = None,
        intentos: Optional[int] = None,
        actualizada_en: Optional[str] = None,
        publicada_en: Optional[str] = None,
    ) -> None:
        """`referencia_extra`, si no se pasa explícitamente, conserva el
        valor existente (mismo criterio que `intentos`): por ejemplo, un
        reintento de Instagram no debe borrar el photo_id de Facebook que
        ya se guardó en un intento anterior."""
        actual = self.conn.execute(
            "SELECT intentos, referencia_extra FROM programacion_meta WHERE id = ?", (id_programacion,)
        ).fetchone()
        if actual is None:
            return
        nuevos_intentos = intentos if intentos is not None else actual["intentos"]
        nueva_referencia_extra = referencia_extra if referencia_extra is not None else actual["referencia_extra"]
        self.conn.execute(
            """
            UPDATE programacion_meta
            SET estado = ?, meta_id = ?, referencia_extra = ?, ultimo_error = ?, intentos = ?,
                actualizada_en = ?, publicada_en = ?
            WHERE id = ?
            """,
            (
                estado,
                meta_id,
                nueva_referencia_extra,
                ultimo_error,
                nuevos_intentos,
                actualizada_en,
                publicada_en,
                id_programacion,
            ),
        )
        self.conn.commit()

    def listar_programacion_meta(self, fecha: Optional[str] = None) -> list:
        if fecha:
            cur = self.conn.execute(
                "SELECT * FROM programacion_meta WHERE fecha = ? ORDER BY hora, red_social", (fecha,)
            )
        else:
            cur = self.conn.execute(
                "SELECT * FROM programacion_meta ORDER BY fecha DESC, hora, red_social"
            )
        return [dict(fila) for fila in cur.fetchall()]

    def listar_programacion_meta_para_reintentar(self, max_intentos: int) -> list:
        cur = self.conn.execute(
            "SELECT * FROM programacion_meta WHERE estado = 'error' AND intentos < ? "
            "ORDER BY fecha, hora",
            (max_intentos,),
        )
        return [dict(fila) for fila in cur.fetchall()]

    def close(self):
        self.conn.close()
