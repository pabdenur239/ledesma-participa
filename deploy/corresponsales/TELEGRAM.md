# Corresponsales por Telegram

Servicio `ledesma-telegram` (`run_telegram.py`). Usa el mismo núcleo editorial
que la integración de WhatsApp, que queda apagada. Solo conexiones salientes.
Costo cero: API de bots gratuita; no activar envíos pagos.

## Puesta en marcha (una vez)
1. En Telegram, abrir **@BotFather**, mandar `/newbot`, elegir nombre y usuario.
2. En tu PowerShell (el token no se pega en ningún chat):
   `ssh -t -i ~/.ssh/ledesma_vps root@169.58.199.220 "cd /opt/ledesma-participa && .venv/bin/python run_telegram.py configurar && systemctl restart ledesma-telegram"`
3. Abrir en tu celular el enlace que muestra y tocar INICIAR.

## Uso desde el celular (chat con el bot)
| Orden | Para qué |
|---|---|
| `ALTA 3886123456 Nombre Apellido` | registra y entrega el enlace para reenviar |
| `INVITAR 3886123456` | enlace nuevo (venció, cambió de teléfono) |
| `SUSPENDER` / `REACTIVAR` / `BAJA` + número | administrar |
| `CORRESPONSALES`, `PENDIENTES`, `ESTADO`, `AYUDA` | consultar |
| `PUBLICAR 12`, `CANCELAR 12`, `CORREGIR 12 TÍTULO: … TEXTO: …` | decidir |
| `AUTOMATICA SI` / `AUTOMATICA NO` | publicación automática |

Lo que mande o reenvíe la dirección vuelve como vista previa y espera `PUBLICAR`.

## Límites
Archivos de hasta 20 MB. Videos: referencia interna. Audios y reenvíos: siempre
a revisión. Telegram guarda 24 h lo pendiente si el servicio está caído.
Perdiste tu teléfono: `run_telegram.py enlace-admin` en el VPS.
