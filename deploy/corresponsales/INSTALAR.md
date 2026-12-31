# Corresponsales por WhatsApp — puesta en marcha (31/12/2026)

Código: `motor_noticias/corresponsales/`, `run_corresponsales.py`,
`config/corresponsales.json`, pruebas en `tests/test_corresponsales.py`.
El despliegue automático copia el código, pero **no** instala el servicio ni
toca el túnel: eso se hace una vez, a mano, en el VPS.

## Costo cero (cómo se garantiza)
- Solo API oficial de WhatsApp (Cloud API de Meta). Nada de librerías que
  emulen WhatsApp Web (riesgo de bloqueo del número).
- Solo mensajes de servicio: respuestas dentro de las 24 h desde el último
  mensaje de esa persona. Desde el 1/10/2026 Meta da 1.000 por mes y por
  número gratis; **sin método de pago cargado, Meta no entrega más allá de
  ese tramo y no cobra**. No cargar nunca una tarjeta en la cuenta de WhatsApp.
- Nunca plantillas (son pagas fuera de la ventana). Si la ventana con la
  dirección está cerrada, los avisos quedan en cola hasta que escriba.

## 1. Pasos en Meta (solo los puede hacer el dueño)
1. developers.facebook.com → la app del medio (tipo Business) → Agregar
   producto **WhatsApp** (acepta las condiciones de WhatsApp Business).
2. Número: el sistema funciona con el número que se registre en la API.
   Registrar el número oficial del medio exige **borrar antes esa cuenta de la app
   WhatsApp Business** (se pierde el historial y el número deja de andar en
   la app). La convivencia app + API en el mismo número solo existe vía un
   proveedor o "Tech Provider" verificado: hoy no es gratis ni posible.
3. Agregar el número, verificarlo con el código por SMS/llamada y cargar el
   nombre visible "Ledesma Participa" (Meta lo revisa).
4. Business Settings → Usuarios del sistema → crear uno con rol admin,
   asignarle la app y la cuenta de WhatsApp, y generar un token **sin
   vencimiento** con `whatsapp_business_messaging` y
   `whatsapp_business_management`.
5. Anotar: token, Phone number ID, App Secret (Configuración → Básica).

## 2. En el VPS (sesión local de Claude Code, como root)
Credenciales (las carga el dueño en su propia terminal, nunca por chat):
```bash
ssh -t -i ~/.ssh/ledesma_vps root@169.58.199.220 "cd /opt/ledesma-participa && .venv/bin/python run_corresponsales.py configurar && systemctl restart ledesma-corresponsales && .venv/bin/python run_corresponsales.py comprobar"
```
Instalación (una vez):
```bash
cp deploy/systemd/ledesma-corresponsales.service /etc/systemd/system/   # desde una copia del repo
systemctl daemon-reload && systemctl enable --now ledesma-corresponsales
curl -s http://127.0.0.1:8030/whatsapp/salud
```
Túnel: agregar en `/etc/ledesma-medicion-tunnel/config.yml` la regla de
`deploy/cloudflared/ledesma-medicion-config.yml` (ruta `^/whatsapp/(webhook|salud)$`
→ 127.0.0.1:8030) y `systemctl restart ledesma-medicion-tunnel`.
Comprobar: `curl -s https://medicion.ledesmaparticipa.com.ar/whatsapp/salud`.

## 3. Conectar el webhook
1. Pasar a `CORRESPONSALES_MODO=real` en el .env y `systemctl restart ledesma-corresponsales`.
2. Meta → WhatsApp → Configuración → Webhook: URL
   `https://medicion.ledesmaparticipa.com.ar/whatsapp/webhook`, token de
   verificación = `WHATSAPP_VERIFY_TOKEN`. Suscribir el campo **messages**.
3. Prueba controlada (sin publicar nada ficticio): desde el WhatsApp
   personal de la dirección mandar `ESTADO` y `AYUDA` al número del medio;
   dar de alta un corresponsal de prueba con `ALTA …`, que mande un texto
   real o de prueba, y responder `CANCELAR N…` a la vista previa. Con
   `CORRESPONSALES_PUBLICACION_AUTOMATICA=no` nada se publica solo durante la
   prueba: todo llega como vista previa.
4. Cuando la prueba dio bien: `CORRESPONSALES_PUBLICACION_AUTOMATICA=si` y
   reiniciar el servicio.

## Operación
- Órdenes: `AYUDA` desde el WhatsApp personal de la dirección.
- Estado sin datos privados: `python run_corresponsales.py estado`.
- Apagar: `CORRESPONSALES_MODO=apagado` y reiniciar el servicio.
- Datos: `data/corresponsales.db` (registro, envíos, bitácora, cola de
  avisos) y `data/corresponsales/media/` (fotos, audios y videos recibidos;
  solo la primera foto se usa en la nota).
- Audios: se transcriben en el VPS (faster-whisper, sin costo) y la noticia va
  siempre a revisión. Los videos quedan como referencia interna.
- Tope propio de 950 mensajes salientes cada 31 días (`max_mensajes_salientes_mes`).
