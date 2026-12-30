# Reglas del proyecto — Ledesma Participa

- Claude Code es el ejecutor técnico del proyecto.
- ChatGPT define arquitectura, alcance, prioridades y decisiones estratégicas.
- No modificar otros repositorios; trabajar exclusivamente en `pabdenur239/ledesma-participa`.
- Minimizar investigaciones y consumo de tokens.
- No ampliar el alcance de las tareas asignadas.
- Reportar únicamente bloqueos, errores o riesgos reales.
- Cerrar cada tarea cuando cumple su objetivo, sin trabajo adicional.

## Línea editorial y publicación automática en Meta (vigente desde 15/8/2026)

Autorizada la publicación automática en Facebook e Instagram sin aprobación
individual por publicación, mientras esta notebook funcione como servidor
provisional (hasta migrar a un servidor real). Estas reglas son la
referencia estable — no reinterpretar por criterio propio en cada tarea:

- **Prueba editorial 30/9/2026 al 6/10/2026 (vigente, sin otros cambios
  durante el período)**: feed normal de 6 publicaciones/día (informe 07:30
  + 4 franjas de cascada + institucional 20:30) y cascada cortada en
  provincial (`"solo_territorios_prioritarios": true` en
  `config/agenda.json`: sin nacional ni entretenimiento de relleno).
  Urgentes y Stories sin cambios. Al terminar, decidir si se revierte.
- **Objetivo de 12 a 15 publicaciones diarias** (informe diario de
  clima/dólar a las 07:30 + una franja por hora de 09:00 a 22:00 por
  cascada, `HORARIOS_DEFAULT` en `motor_noticias/motor_editorial.py`).
- **Cascada de selección de contenido**, en este orden, sin dejar una franja
  vacía si existe una candidata apta en algún nivel:
  1. Libertador General San Martín.
  2. Departamento Ledesma.
  3. Provincia de Jujuy.
  4. Noticias nacionales argentinas.
  5. Como último recurso, entretenimiento/espectáculos/curiosidades/tendencia
     viral verificable (`motor_noticias/entretenimiento.py` +
     `config/entretenimiento.json`), apuntando a 1-2 publicaciones diarias
     de este tipo cuando haya contenido verificado disponible.
  El 70% Libertador / 20% Ledesma / 10% Jujuy es una prioridad editorial
  acumulativa (la implementa el propio orden de la cascada), no una cuota
  rígida diaria ni un bloqueo — no condicionar la selección a un cálculo de
  porcentaje por día.
- **Padrón de fuentes locales prioritarias** (26 fuentes, aprobado
  17/8/2026): `config/fuentes_locales.json` — Libertador, Fraile Pintado,
  Calilegua, Caimancito y Yuto. Clasificación editorial: A = oficial/primaria,
  B = medio o periodista confiable (exige corroboración adicional en
  hechos policiales/judiciales/fallecimientos/acusaciones/riesgo), C =
  alerta/comunitaria (incluye La Guía Fraile Pintado — nunca es la única
  base de una publicación, exige corroborar con A o B). 13 fuentes marcadas
  `monitoreo_inmediato: true` son las de mayor prioridad para detectar
  noticia local urgente. La gran mayoría son páginas de Facebook: no hay
  forma técnica de sondearlas automáticamente sin acceso oficial de esa
  página (token de admin que no tenemos) ni scraping que evada las
  restricciones de Meta — ninguna de las dos cosas se implementa. Se
  monitorean humanamente y se cargan vía el panel ("Cargar noticia",
  `motor_noticias/ingreso_manual.py`), que aplica el mismo circuito
  editorial que un collector automático, incluida la nueva regla de
  publicación local inmediata. Las únicas fuentes del padrón con collector
  automático real son la Municipalidad de Libertador (`municipio_libertador`,
  ya existente, sobre su sitio oficial), Jujuy al día (`jujuyaldia`, RSS
  real sobre jujuyaldia.com.ar/feed/) y Canal 6 Libertador (`canal6-libertador`,
  RSS real sobre canalseis.com.ar/feed/, agregado 17/8/2026 — su feed
  existe pero suele traer poco contenido propio, porque publican la mayor
  parte en Facebook) — ninguna de las tres es Facebook. Automatizar el
  resto por Graph API (Page Public Content Access) requiere Business
  Verification y App Review de Meta, todavía no iniciados.
- **Policiales y accidentes**: permitidos dentro de la cascada normal (no
  son un nivel aparte) solo con información verificable de fuente
  confiable, sin especular ni acusar, respetando la presunción de
  inocencia. El mero hecho policial o accidente (choque, incendio,
  intervención policial) no activa revisión humana obligatoria; sí la
  activa cualquier contenido de proceso penal contra una persona
  identificada (imputado, detenido, denunciado, causa judicial, condena,
  etc. — ver categoría `judicial` abajo), que sigue bloqueado para
  publicación automática.
- **Nunca rellenar con contenido de riesgo obligatorio** aunque una franja
  quede vacía: política, judicial (proceso penal contra una persona
  identificada), fiscal-institucional, institucional sensible,
  fallecimientos, salud sensible, violencia, menores identificables.
  Categorías y palabras clave en `config/riesgo_editorial.json`; ampliarlo
  ahí cuando aparezca un caso real no cubierto (no resolver casos puntuales
  sin dejar la regla registrada).
- No publicar rumores, acusaciones sin confirmar, datos privados, contenido
  difamatorio, ni noticias sobre menores o tragedias usadas como
  entretenimiento.
- **Scoring editorial único (vigente desde 2/10/2026)** —
  `motor_noticias/scoring_editorial.py` + `config/scoring_editorial.json`.
  Una sola clasificación alimenta franjas, circuito inmediato y placa roja.
  Base 0–100 = impacto (25) + urgencia (20) + magnitud (20) + relevancia
  para nuestra audiencia (15) + actualidad (10) + interés (10); bonus
  territorial aparte (Libertador +12, Ledesma +9, Jujuy +5, nacional 0).
  Cada franja de cascada elige la candidata de mayor puntaje total: ser
  local suma pero no garantiza ganar. **Inmediato (URGENTE)**: local/
  departamental con base ≥ 70 (sin bonus) y urgencia real en el título;
  provincial/nacional solo si es extraordinaria (base ≥ 80, urgencia ≥ 16,
  relevancia para la audiencia ≥ 10). Ya NO se publica de inmediato una
  local solo por ser local. El tildado manual "Urgente" del panel (carga
  manual) se sigue respetando. `pipeline.procesar_noticia` marca
  `urgente`, `resolver_urgentes` lo confirma con el mismo scoring y
  `publicar_urgentes` (cada 15 min) publica con la identidad visual roja
  (banda URGENTE sobre la foto, o placa roja sin foto). El rojo queda
  reservado exclusivamente a URGENTES. Riesgo editorial, rechazo,
  deduplicación y vigencia siguen excluyendo de todo circuito automático.
  Ajustar señales/umbrales solo en el JSON, con caso real documentado.
- Deduplicación, vigencia (`ANTIGUEDAD_MAXIMA_HORAS`), fuente verificable y
  filtros de riesgo siempre activos — no se eliminan ni se relajan.
- Cada publicación real: imagen + texto autocontenido con el formato de
  copy de la Etapa 1 (ver abajo): fuente siempre atribuida y enlace a la
  nota propia en ledesmaparticipa.com.ar; si la nota propia todavía no
  está generada, "Nota original:" + URL de la fuente. Nunca usar ni
  prometer un primer comentario.
- Verificar cada publicación con GET antes de marcarla como publicada. Si
  una red falla, no duplicar la publicación en la otra ni reiniciar el
  proceso completo.
- No publicar anticipadamente una franja futura; no recuperar retroactivamente
  una franja ya pasada.
- Variables `META_*` de usuario ya configuradas: usarlas sin mostrarlas ni
  registrarlas nunca.

## Etapa 1 — rediseño funcional, editorial y visual (implementada 9/10/2026)

Producción: VPS Contabo (`/opt/ledesma-participa`, servicios `ledesma-*`).
La notebook no publica. Frecuencia y horarios de Facebook/Instagram sin
cambios: no todo lo que entra a web/app se publica en redes.

- **Clasificación separada** (`motor_noticias/clasificacion.py`), nunca
  mezclada:
  - TERRITORIO con confianza propia (Libertador General San Martín,
    Departamento Ledesma, Jujuy, Nacional, Internacional) —
    `territorio.clasificar_territorio` (`CONFIANZA` por tipo de evidencia).
    Marcadores nacionales genéricos (Banco Central, inflación, "de la
    Nación"…: `nacional_generico` en `config/localidades.json`) no le
    ganan a un país extranjero en el título; protagonistas jujeños (Sadir)
    y deporte argentino (AFA, Selección, Messi…) ubican la nota.
  - CATEGORÍA por tema principal con confianza (`categorias.clasificar_categoria`,
    reglas en `config/categorias.json`): Policiales, Salud, Deportes,
    Gastronomía, Espectáculos, Política, Servicios, Economía, Educación,
    Cultura. > 0.85 automática; 0.50–0.85 → General / Últimas; < 0.50 sin
    categoría (no aparece en grillas temáticas). Palabras débiles
    ("partido", "hospital", "asado") nunca deciden solas; exclusiones por
    título (banco/jubilados ≠ Gastronomía, hecho policial ≠ Salud).
  - URGENTE (bool): no es categoría; lo decide el scoring editorial único
    (`scoring_editorial.urgente_confirmado`).
- **Volumen web/app** (`motor_noticias/portal.py`, tabla `portal_seleccion`):
  ~45 noticias válidas por día + urgentes (cobertura web/app 9/10/2026,
  antes 15–25) = lo publicado en redes + lo agendado hoy + las preparadas
  de mayor puntaje. Local/departamental sin tope y nunca bloqueadas por el
  cupo general; topes para el resto (Jujuy 15, nacional 10, internacional
  4) y por categoría (10, sin contar "general"); recuperación de locales
  vigentes hasta 48 h. Internacional relevante entra como `solo_portal`
  (texto original, nunca va a Meta). Una local de riesgo revisable
  (muertes, judicial, política…) aprobada por una persona en el panel
  entra al portal; menores, violencia y salud dudosa nunca. Nunca entran:
  riesgo editorial, rechazadas, descartadas, el mismo hecho de dos
  medios, piezas periódicas de cotización/pronóstico. No se rellena. Web y
  app leen la misma fuente (`sitio/generador.py` → `docs/` + `docs/api/`).
  InfoYungas, Jujuy al Momento y El Tribuno se leen por RSS oficial con el
  listado HTML como respaldo (`collectors/rss_regionales.py`). Alertas de
  fuentes (vacías, sin texto, HTTP, certificado, parser) en el panel
  (/estado) y en el informe interno de crecimiento. Si Ollama falla, o el
  texto preparado es copia literal de más de 300 caracteres de la fuente
  (fallback seguro del redactor, control de calidad), la noticia queda en
  REVISIÓN con riesgo `sin_redaccion_propia` (no revisable: no va a ningún
  circuito automático ni al portal); el original queda solo como referencia
  interna y se libera con "Reintentar redacción" en el panel (9/10/2026).
- **Canal rápido local** (9/10/2026, panel → "Cargar noticia local",
  `ingreso_manual.cargar_noticia_local`): URL + fuente; texto leído solo de
  sitios web abiertos (nunca redes sociales); misma publicación y mismo
  hecho (48 h) se consolidan salvo "es un hecho distinto"; el territorio
  informado es solo respaldo y se pide si el texto nombra Libertador/Ledesma
  sin contexto. Las fuentes locales del padrón están en `medios_locales`
  (`config/localidades.json`): mantener ambas listas sincronizadas.
  Acceso desde el celular: panel remoto LIMITADO aparte
  (`panel/remoto.py`, servicio `ledesma-panel-remoto`, 127.0.0.1:8020,
  `https://panel.ledesmaparticipa.com.ar/cargar-noticia-local` por el túnel
  existente) con contraseña + TOTP propios (sin Cloudflare Access). Solo
  cargar, ver y reintentar redacción; aprobar/rechazar y rutas
  administrativas, nunca desde remoto. Credenciales en
  `/etc/ledesma-panel-remoto.env` (600), se generan con
  `python -m motor_noticias.panel.remoto configurar` en la terminal del
  operador; nunca mostrarlas ni registrarlas.
- **Web mobile-first** (`sitio/plantillas.py`, `assets_fuente/site.css`):
  portada Urgente → Clima + Dólar → principal (prioriza Libertador /
  Ledesma / Jujuy) → Libertador → Ledesma → Jujuy → Policiales → Salud →
  Deportes → Servicios → Videos → Guía Comercial → redes. Nunca secciones
  vacías; los informes de clima no compiten como noticia. Histórico en
  `/categoria/<slug>/`. API nueva: `portada.json`, `clima_dolar.json`,
  `guia_comercial.json`, `videos.json`, `categoria/<slug>.json` nuevos;
  los endpoints de la app publicada se mantienen (feed ahora cronológico).
- **App Android** (`app/`, mismo package): Inicio con accesos (Últimas,
  Libertador, Departamento Ledesma, Jujuy, Policiales, Salud, Deportes,
  Servicios, Videos, Guía Comercial, Multimedia), listado, nota completa,
  Guía Comercial. Consume `api/portada.json`.
- **Identidad Versión C** (`meta/identidad_visual.py`, tipografía
  Montserrat OFL en `meta/fuentes/`): carbón + dorado, blanco para leer;
  ROJO solo urgente, VERDE servicios. Feed 1080x1350, titular dominante
  (~10 palabras), territorio visible, logo discreto. Plantillas: noticia
  con foto, placa editorial sin foto, urgente, servicio, institucional,
  clima + dólar; Story 1080x1920; carrusel 3–5 placas; cuadros de Reel
  10–20 s (`meta/video.generar_reel_desde_cuadros`). Carrusel y Reel están
  preparados, NO automatizados. Canva queda como laboratorio manual.
- **Regla de imágenes** (`regla_imagenes.py`, `config/imagenes.json`):
  1) foto real del hecho, 2) oficial, 3) recurso relacionado permitido,
  4) PLACA EDITORIAL GRÁFICA. Stock, archivos genéricos y fotos de archivo
  reutilizadas en varias notas distintas → placa. Nunca párrafos en
  miniatura.
- **Copy** (`meta/contenido.py`): `[TERRITORIO] | TITULAR EN MAYÚSCULAS`,
  párrafos con oraciones completas (máx. 4, nunca truncados), `Fuente:`,
  CTA breve variable (estable por noticia), enlace a la nota propia en
  ledesmaparticipa.com.ar (o "Nota original:" si aún no existe), dos
  hashtags como máximo. Sin URLs externas dentro del cuerpo.
- **Clima + Dólar** (`informe_diario.py`, `informe_diario_datos.py`): una
  sola publicación "CLIMA + DÓLAR | INFORME DE LA MAÑANA" (07:30, sin
  cambio de cantidad). Temperatura actual/mín/máx, condición, lluvia,
  oficial y blue compra/venta, hora y fuentes. Si una fuente falla, esa
  parte dice "No disponible"; sin ningún dato no hay informe.
- **Guía Comercial Ledesma Participa** (nunca "Marketplace";
  `config/guia_comercial.json`, `guia_comercial.py`): listado + ficha,
  separada de las noticias. Solo datos reales; lo que falta va en null y
  no se muestra.
- **Videos** (`config/videos.json`, `videos.py`): YouTube con reproductor
  oficial embebido; sin URL/ID válido no se muestra; sección oculta si no
  hay videos. Estructura Multimedia preparada; entrevistas/podcast no.
- **Push** (`push_notificaciones.py`): solo urgentes confirmados por el
  scoring o cortes/servicios críticos e información pública inmediata en el
  TÍTULO de una noticia local/departamental publicada.
- **Métricas Meta**: la tabla de 10 publicaciones de Gemini está PENDIENTE
  DE VERIFICACIÓN VISUAL; no se usa como verdad operativa ni para cambiar
  reglas.

### Cierre de Etapa 1 (9/10/2026): riesgos aceptados
- 57 tests de la suite ya fallaban antes de la Etapa 1 (tests
  desincronizados con código de producción no commiteado:
  `test_meta_publicador`, `test_motor_editorial`, `test_territorio`…).
  Comparados contra la línea base: ninguno es regresión de la Etapa 1. No
  se corrigieron; cubren menos de lo que parece.
- Enlace propio en el copy: si la página de la nota todavía no existe
  (sitio cada 15 min), el post usa "Nota original:" + URL externa. Afecta
  sobre todo a URGENTES (se publican apenas se confirman). Hacer esperar al
  post cambiaría la inmediatez de urgentes/horarios: queda para decisión
  posterior, sin cambios.
- Videos vacío hasta tener URLs reales de YouTube (no se inventan).
- App: código verificado; release a Google Play pendiente (prueba cerrada
  sin tocar).

## Etapa 2 — RADIOS EN VIVO (implementada 9/10/2026, rama `etapa2-radios-en-vivo`)

- **Datos** (`config/radios.json`, `motor_noticias/radios.py`): una entrada
  por emisora con id, nombre, dial, localidad, zona, logo_url, stream_url,
  player_url, sitio_web, facebook, instagram, estado (`activa` | `baja` =
  baja lógica), activa (mostrar/ocultar), orden, tipo_stream (mp3 | aac |
  ogg | hls), `fuente_autorizacion` (obligatoria si hay stream/player) y
  ultima_verificacion (la completa el sistema). Zonas: Libertador,
  Departamento Ledesma, Jujuy, Argentina. Arranca VACÍO: no se inventan
  emisoras ni URLs.
- **Cómo cargar una radio real**: editar `config/radios.json` (alta, baja
  lógica, cambio de URL/zona/orden, activar/desactivar) con la URL que la
  propia radio publica, anotando de dónde sale en `fuente_autorizacion`;
  copiar el archivo al VPS. El sitio (timer `ledesma-sitio-web`) la publica
  en la siguiente corrida. Sin panel nuevo.
- **Fuentes autorizadas, regla legal**: solo stream oficial, player oficial
  embebible, URL oficial publicada por la radio o integración autorizada.
  Prohibido capturar audio de Facebook, extraer de YouTube, retransmitir,
  hacer proxy, descargar o inventar URLs. El código descarta streams que no
  sean https o que apunten a Facebook/Instagram/YouTube/TikTok, y los que no
  tienen `fuente_autorizacion`. Sin stream ni player: ficha con "Sin
  transmisión online disponible", sin botón.
- **Demo**: `config/radios_demo.json` (FM DEMO 95.5, Radio Demo Jujuy, Radio
  Demo Argentina, `demo: true`, URLs `.invalid`) solo con
  `LEDESMA_RADIOS_DEMO=1` en local. Un `demo: true` en `config/radios.json`
  se descarta siempre. Nunca se despliega `radios_demo.json` al VPS.
- **Verificación de stream**: un GET por radio (timeout 8 s, se cierra al
  recibir encabezados, sin descargar audio), solo al generar el sitio y
  como máximo cada `verificacion_minutos` (60) o al cambiar la URL; caché en
  `data/radios_estado.json`. EN VIVO solo con verificación reciente OK;
  fallo → "Transmisión no disponible temporalmente". Solo-player → sin
  indicador (no es verificable).
- **API** (JSON estático de GitHub Pages, sin servidor nuevo; no admite
  query strings): `GET /api/radios` → `api/radios.json`; `?zona=X` →
  `api/radios/zona/<libertador|ledesma|jujuy|argentina>.json`;
  `/api/radios/:id` → `api/radios/<id>.json`; status →
  `api/radios/<id>/status.json`. Solo radios activas; una baja borra su JSON.
- **Web**: `/multimedia/` (Videos, Radios en vivo, Entrevistas y Podcast
  "Próximamente", sin enlace) y `/radios/` (filtro por zona, buscador,
  tarjetas). Menú: "Multimedia" siempre; "Radios en vivo" solo si hay
  radios. Mini reproductor (`assets_fuente/radio.js`) en todas las páginas:
  nombre + dial, Play/Pausa, volumen (oculto en pantallas chicas), cerrar.
  **Limitación**: el sitio es HTML estático con recarga completa; al cambiar
  de página el audio se corta un instante y se retoma solo (estado en
  sessionStorage). Si el navegador bloquea la reproducción automática,
  queda en pausa con "Tocá Reproducir para seguir escuchando". Persistencia
  sin corte exigiría convertir el sitio en SPA: no se hizo.
- **App** (`app/lib/screens/radios_screen.dart`, `services/reproductor_radio.dart`,
  `widgets/mini_reproductor.dart`, `just_audio`): acceso en Inicio (tarjeta
  RADIOS EN VIVO), en Multimedia y en el menú de accesos; listado con filtro
  por zona y Favoritas, ficha de emisora y mini reproductor global
  (`MaterialApp.builder`, fuera del Navigator: el audio sigue al cambiar de
  pantalla). Favoritos solo locales (SharedPreferences). Sin grabación ni
  descarga.
- **Segundo plano (app)**: sin `audio_service`/servicio en primer plano
  (requeriría cambiar MainActivity, el manifest y declarar el permiso de
  foreground service en Play Console: invasivo, no se hizo). Con
  just_audio el audio sigue al bloquear la pantalla o minimizar mientras
  Android no cierre el proceso, pero no hay controles en la pantalla de
  bloqueo ni garantía de que el sistema no lo corte. No verificado en
  dispositivo físico.
- **Futuro**: Entrevistas y Podcast quedan como "Próximamente" en Multimedia,
  sin producción activa.

### Cierre operativo de Etapa 2 (9/10/2026)
- Emisoras reales cargadas (stream tomado del reproductor OFICIAL de cada
  radio, `fuente_autorizacion` en el JSON): Radio City Ledesma
  (Libertador, HLS, sin dial: la fuente oficial no publica el dial local),
  Radio Nacional Jujuy LRA 22 AM 790 (mp3) y Radio City Jujuy 107.1 FM
  (HLS). Otras radios de Libertador (Bajando Caña 101.5, FM Ciudad 101.9,
  Radio del Valle 99.1…) solo aparecen en directorios o Facebook, sin
  stream oficial verificable: no se cargaron.
- Prueba real en producción (Chrome 154): reproducción mp3 y HLS, Play/
  Pausa, filtro por zona, mini reproductor y aviso de stream caído OK. Al
  cambiar de página el audio SE REINICIA (nueva conexión al vivo, corte de
  1–2 s), no continúa sin corte. HLS sin soporte nativo (p. ej. Firefox):
  aviso claro + enlace "Reproductor oficial", sin convertir el stream.
- Teléfono físico (Motorola Edge 60 Pro, Android 16, APK de prueba con id
  `.prueba` instalado junto a la versión de Play): reproducción, Play/Pausa,
  navegación entre pantallas y pantalla bloqueada CON LA APP EN PRIMER
  PLANO (>3 min) OK. App MINIMIZADA: el sistema congela el proceso
  (`moto_freezer`) a los ~10–60 s y el audio se corta (sin servicio en
  primer plano, ver "Segundo plano"). Corregido el estado falso: la app
  escucha el estado real del audio (`MotorAudio.sonandoReal`) y lo
  re-verifica al volver al frente; si se cortó muestra "Transmisión
  interrumpida. Tocá Play para reconectar." y Play reconecta.

## Etapa 3 — MEDICIÓN, CRECIMIENTO Y OPTIMIZACIÓN (implementada 9/10/2026, rama `etapa3-crecimiento-medicion`)

Sin publicidad paga (prohibido activar/reactivar campañas; el gasto previo
de ~$3.014,49 ARS no se usa para calcular costo por seguidor). Frecuencia de
redes sin cambios.

- **Línea base** `data/metricas/baseline_2026-09-30.json` (23–29/09, FUENTE =
  auditoría Meta confirmada): solo referencia histórica, no se modifica. Las
  tablas de Gemini no son verdad operativa.
- **Métricas Meta** (`motor_noticias/metricas_meta.py`, solo lectura, sin
  permisos nuevos), verificado contra la API real el 9/10/2026:
  DISPONIBLE = FB seguidores (`followers_count`); IG seguidores, cantidad de
  medios y likes/comentarios por publicación. NO DISPONIBLE = todo insight
  (FB devuelve `data: []` → falta `read_insights`; IG "Application does not
  have permission" → falta `instagram_manage_insights`; listar posts de FB
  requiere `pages_read_user_content`). `data: []` nunca se toma como 0. Las
  respuestas de paginación de Meta traen el token: siempre se descartan.
  Snapshot diario `data/metricas/meta_<fecha>.json` (no versionado).
- **content_id** (`motor_noticias/contenido_registro.py`, tabla
  `contenido_registro`): `lp_AAAAMMDD_HHMM_NNN` por noticia publicada, con
  territorio, categoría, urgente, `visual_format` (PHOTO_HEADLINE,
  EDITORIAL_CARD, URGENT_CARD, SERVICE_CARD, INSTITUTIONAL, STORY, CAROUSEL,
  REEL, EXTERNAL_IMAGE), has_real_photo/has_video/has_link, fuente,
  propia/externa, URL web, `reel_candidate` (solo marca, no publica Reels) y
  alertas de titular. Los IDs de Meta se leen de `programacion_meta`. Lo
  publicado antes de Etapa 3 se registra con `formato_inferido = 1`. El
  publicador lo registra tras publicar (try/except: nunca afecta la
  publicación).
- **Titulares** (`motor_noticias/titulares.py`, `config/titulares.json`):
  solo limpieza mecánica (espacios, "…" final de título cortado); largo,
  clickbait, exageración y frases sin información quedan como alertas,
  nunca se reescribe. Copy sin cambios (urgente sin nota propia sigue
  enlazando a la fuente; futura mejora: actualizar el enlace cuando exista
  la nota propia).
- **Medición propia web/app** (`motor_noticias/medicion.py`,
  `run_medicion.py`, `assets_fuente/medicion.js`, app
  `services/telemetria.dart`): contadores agregados (fecha, origen, evento,
  clave de contenido) en `data/medicion.db`; sin IP, cookies, IDs de
  dispositivo ni texto libre; respeta Do Not Track; sin terceros. **Estado:
  instalada y DESACTIVADA** (`medicion_endpoint` vacío en
  `config/sitio.json`): no hay endpoint HTTPS público de Ledesma en la
  infraestructura actual (sitio estático en GitHub Pages; en Contabo solo
  SSH es público, el proxy 80/443 y los túneles son de otros proyectos).
  **ACTIVA desde 9/10/2026**: `https://medicion.ledesmaparticipa.com.ar/e`
  (`medicion_endpoint`). Túnel Cloudflare propio `ledesma-medicion`
  (id cd0dc903-01ac-49b8-968f-a8e451542794, servicio systemd
  `ledesma-medicion-tunnel`, config `/etc/ledesma-medicion-tunnel/config.yml`,
  credenciales en `/root/ledesma-cf/`, separadas del cert.pem de otros
  proyectos). El ingress expone SOLO `/e` y `/salud` → 127.0.0.1:8010; todo
  lo demás 404. Sin puertos públicos. Receptor: servicio `ledesma-medicion`.
  Copias de referencia en `deploy/` (sin credenciales). Con el endpoint cargado, la web lo usa
  en la siguiente regeneración y la app lo lee de `api/medicion.json`
  (la app instrumentada sale con la próxima versión publicada).
- **Informe interno CRECIMIENTO LEDESMA PARTICIPA**
  (`motor_noticias/crecimiento.py`): se genera dentro de la tarea existente
  del Informe Diario (07:30), en `data/informes/crecimiento_<fecha>.{json,txt}`
  y en el panel (`/crecimiento`). Nunca se publica en redes. Ranking interno
  transparente (interacción IG, aperturas web/app, clics de portada,
  recencia, prioridad territorial); informativo, no altera la selección
  editorial; lo local tiene listado propio. Alertas: interacción alta, local
  destacado, caída de actividad/web y alcance (si Meta no da alcance: "no
  evaluable"; con ≥2 publicaciones en 0, la frase fija de alcance 0, sin
  atribuir causas).
- **Web**: NewsArticle JSON-LD (autor/editor = la organización, nunca un
  autor falso; `image` solo si la nota tiene imagen real), og:image por
  defecto en páginas sin imagen, `article:published_time`, lastmod real en
  sitemap; CTA "Seguí Ledesma Participa" (cabecera, portada, final de nota)
  con Facebook e Instagram (`instagram_url` = @ledesmaparticipa, verificado
  por API); "También puede interesarte" (misma localidad > territorio >
  categoría > recientes, máx. 4); acceso a Radios en portada.

## Etapa 4 — CONSOLIDACIÓN Y RELEASE CANDIDATE (9/10/2026, rama `etapa4-release-candidate`)

Estado: ETAPA 1 = TERMINADA · ETAPA 2 = TERMINADA · ETAPA 3 = TERMINADA ·
ETAPA 4 = TERMINADA. Sin funcionalidades nuevas.

- **Integración git**: las ramas de etapa son lineales (etapa1 ⊂ etapa2 ⊂
  etapa3); `etapa4-release-candidate` parte de etapa3. El código de
  `motor_noticias/` coincide con producción (Contabo).
- **Regresión corregida (app)**: el commit snapshot del VPS (base de Etapa 1)
  había revertido en `app/` la firma de release, el fix de apertura por
  notificación y la corrección del rechazo de Google Play (pantalla
  Contacto, fuente siempre visible, filtro de 90 días, versión 1.0.1+2):
  el VPS tenía una copia vieja de `app/`. Restaurados y combinados con las
  Etapas 1–3. La web nunca lo perdió.
- **Regresión corregida (Meta)**: desde la Etapa 1 el título del informe
  Clima + Dólar es fijo (sin fecha) y la deduplicación por huella de título
  bloqueó el informe del 9/10 como duplicado del día anterior. Ahora el
  informe diario se deduplica solo por su URL interna con fecha
  (`meta/publicador._buscar_duplicado_ya_publicado`, test
  `tests/test_etapa4_informe_dedup.py`). Desplegado 9/10 09:33.
- **Release candidate Android**: `1.1.0+3`, package
  `com.ledesmaparticipa.ledesma_participa_app`, firmado con el keystore de
  release existente (SHA-1 D1:0A:…:6D:F8). Archivo local (no versionado):
  `exports/android/ledesma-participa-1.1.0+3-release-candidate.aab`. NO
  subido a Google Play.
- **Google Play**: prueba cerrada con el requisito de 12 testers cumplido;
  corre el período obligatorio de 14 días. El acceso a producción depende
  del contador oficial de Play Console (sin fecha asumida). No se modificó
  nada en Play Console.

### Limitaciones aceptadas
1. Audio Android minimizado sin servicio en primer plano (el sistema puede
   congelar el proceso y cortar la radio).
2. Métricas Meta limitadas por permisos actuales (solo seguidores y
   likes/comentarios de IG; insights NO DISPONIBLE).
3. 57 tests históricos desincronizados (sin corregir). Además
   `test_estado_muestra_ollama_no_disponible_si_no_responde` falla si hay
   un Ollama corriendo en la máquina que ejecuta los tests (ambiente).
4. App pendiente de producción en Google Play.
5. Videos solo cuando existan URLs reales.

### Backlog futuro (NO implementar sin pedido explícito)
- Servicio en primer plano para radios.
- Entrevistas y Podcast.
- Mayor producción de Reels.
- Integración futura de UniFeed dentro de Ledesma Participa cuando UniFeed
  esté terminado.

## Control editorial obligatorio (27/12/2026)

`motor_noticias/control_editorial.py` + `config/control_editorial.json`. Todo
texto pasa por acá antes de salir: copy de Facebook/Instagram
(`meta/contenido.py`, con segunda validación del copy armado), placas de feed,
urgentes y Stories (`meta/preparacion.py`, `meta/identidad_visual.py`,
`meta/imagen.py`), envío final a Meta (`meta/cliente._texto_publicable`, cubre
también publicidad propia y Reels), web/app (`sitio/generador.py`; la URL de la
nota sigue saliendo del título sin corregir para no romper enlaces) y push.
- Corrige solo lo inequívoco y revalida hasta que una pasada no cambia nada:
  espacios y signos, ¿ de apertura, acentos de lista cerrada y -ción/-sión,
  «de el»/«a el», y→e / o→u, palabras gramaticales repetidas, concordancia
  artículo-sustantivo y sustantivo-adjetivo del léxico, mayúscula inicial.
  No toca nombres propios ni siglas en medio de la oración.
- Titular cortado: se completa con la misma frase del texto, o se usa el de la
  fuente, o se quita la cita final en suspenso / las palabras colgadas. Si nada
  sirve (o quedan signos sin cerrar), no se genera la placa ni se publica
  (`ErrorControlEditorial`, franja `bloqueada_control_editorial`) y
  `calidad_editorial` no lo selecciona.
- La placa ya no recorta el titular con «…»: va completo con letra más chica.
- Ampliar el léxico solo en el JSON y con caso real; nunca agregar palabras cuya
  forma sin tilde sea otra palabra válida (esta/está, ultima/última, publico).
- Sin servicios pagos ni modelos: reglas locales en Python puro.
- No cubre lo que publica /opt/gestion-redes (n8n, fuera de este repo).

## Plan editorial del 28/12/2026 (orden de Pablo)

- **Cuota local** (`config/agenda.json` → `proporcion_minima_local` 0.5,
  `ventana_dias_proporcion_local` 7; `motor_editorial.estado_cuota_local`):
  mientras lo publicado en Facebook en los últimos 7 días (sin institucional,
  resumen ni informe) tenga menos de la mitad de Libertador/departamento
  Ledesma, en las franjas gana una local/departamental apta y una de otro
  territorio solo entra con base ≥ `importante`. Reemplaza, mientras dure la
  cuota, la regla «ser local suma pero no garantiza ganar». Las urgentes e
  inmediatas extraordinarias no cambian.
- **TMZ** fuera de `FUENTES_CONTINUAS` (403 permanente, sin aporte local).
- **Fechas vencidas** (`fechas.referencia_temporal_vencida`): «este martes»,
  «hoy», «mañana» en el título o la primera oración, contados desde la fecha
  de la fuente; si ese día ya pasó, no sale a redes (agenda y publicador).
- **URGENTE** solo con señal de riesgo real
  (`scoring_editorial.SENALES_RIESGO_REAL_DEFECTO`); «sin heridos» / daños
  materiales y alerta amarilla sin naranja/roja no llevan el rótulo.
- **Separación** (`separacion_editorial.py`, `config/separacion_editorial.json`):
  una nota que nombra a DOSIS no sale por circuitos periodísticos; una que
  nombra al concejal solo con aprobación humana. DOSIS fuera de la rotación
  de ESPACIO COMERCIAL (`"activo": false` en `config/publicidad.json`).
- **Series**: la frase de «Argentinos que dejaron huella» no se repite en 120 días.
- **Copy**: en notas locales y alertas/servicios, CTA que invita a mandar fotos
  o videos por privado (nunca en policiales, salud o política); «En la zona: …»
  solo si la fuente nombra lugares de la zona; «Informado el dd/mm» si el
  texto no dice cuándo.
- **Reels** (`reels_semanales.py`, `config/reels.json`): hasta 7 por semana,
  uno por día desde las 19:30, sobre la placa vertical de una nota local ya
  publicada (o alerta/servicio de Jujuy), 18 s, sin audio, rotulado como
  pieza editada. Corre en el Motor Continuo. Requiere `ffmpeg` en el servidor.
- **Seguimiento**: el informe interno de crecimiento suma la proporción
  local, seguidores combinados frente a 3.000 al 31/1/2027 y 20.000 al
  1/5/2027, y Reels de la semana.
- No cubre lo que corre en `/opt/gestion-redes` (respuestas a comentarios).

## Reels formato noticiero (29/12/2026)

`motor_noticias/reels_noticiero.py` + `config/reels_noticiero.json`: locución
(Chatterbox local con voz argentina de referencia; pausas editadas 0,2-0,4 s),
cortina institucional única de Kevin MacLeod CC BY 4.0, ~20 dB bajo la voz (crédito obligatorio, ver
`motor_noticias/assets_reels/LICENCIAS.md`; accidentes y tragedias sin música),
fotos y videos reales SOLO con permiso (`data/material_reels/<id>/material.json`),
subtítulos sincronizados palabra por palabra, titular y datos clave animados,
apertura y cierre de marca, control de calidad técnico (`verificar`).
APROBADO por el propietario el 30/12/2026 y conectado a las tres modalidades de
`motor_noticias/reels.py` (urgente, 12:30, 19:30; temporizador `ledesma-reels`,
`publicar_reels.py`): `armar` arma el pedido y `motor_noticias/reels_formato.py`
corre `scripts/videos/producir_reel.py` en el entorno aparte `.venv-voz`
(`requirements-voz.txt`, torch CPU) con `nice 19`; sin ese entorno el ciclo
devuelve `sin_entorno_voz` y no publica. La descripción lleva el crédito de la
cortina. El generador anterior sin audio se eliminó y el Reel del día de
`reels_semanales` ya no lo llama el Motor Continuo. No modificar voz, música ni
edición aprobadas. Demo: `scripts/videos/demo_reel_noticiero.py`.
