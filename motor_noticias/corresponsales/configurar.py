"""Carga de credenciales y comprobación contra Meta. Lo corre el dueño en su
propia terminal (como root en el VPS): los secretos se piden sin eco, se
guardan solo en el archivo de entorno (600) y nunca se muestran."""
import getpass
import json
import os
import secrets
import urllib.request
from pathlib import Path

from .numeros import canonico, enmascarado, es_valido

RUTA_ENV = Path("/etc/ledesma-corresponsales.env")
CLAVES = ("CORRESPONSALES_MODO", "WHATSAPP_TOKEN", "WHATSAPP_PHONE_NUMBER_ID", "WHATSAPP_APP_SECRET",
          "WHATSAPP_VERIFY_TOKEN", "CORRESPONSALES_ADMIN", "CORRESPONSALES_PUBLICACION_AUTOMATICA")


def leer_env(ruta: Path) -> dict:
    valores = {}
    if ruta.exists():
        for linea in ruta.read_text(encoding="utf-8").splitlines():
            clave, sep, valor = linea.partition("=")
            if sep and not clave.lstrip().startswith("#"):
                valores[clave.strip()] = valor.strip()
    return valores


def escribir_env(ruta: Path, valores: dict, claves: tuple = CLAVES) -> None:
    texto = "".join(f"{c}={valores.get(c, '')}\n" for c in claves)
    descriptor = os.open(str(ruta), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as archivo:
        archivo.write(texto)
    os.chmod(ruta, 0o600)


def configurar(ruta: Path = RUTA_ENV, pedir=input, pedir_secreto=getpass.getpass) -> None:
    valores = leer_env(ruta)
    print("Enter deja el valor actual.")
    for clave, etiqueta, pregunta in (
        ("WHATSAPP_TOKEN", "Token permanente del usuario del sistema", pedir_secreto),
        ("WHATSAPP_PHONE_NUMBER_ID", "Phone number ID", pedir),
        ("WHATSAPP_APP_SECRET", "App Secret", pedir_secreto),
        ("CORRESPONSALES_ADMIN", "Número personal de la dirección", pedir),
        ("CORRESPONSALES_MODO", "Modo (apagado / real)", pedir),
        ("CORRESPONSALES_PUBLICACION_AUTOMATICA", "Publicación automática (si / no)", pedir),
    ):
        nuevo = pregunta(f"{etiqueta}: ").strip()
        if nuevo:
            valores[clave] = nuevo
    if valores.get("CORRESPONSALES_ADMIN"):
        if not es_valido(valores["CORRESPONSALES_ADMIN"]):
            raise SystemExit("Número de la dirección no válido; no se guardó nada.")
        valores["CORRESPONSALES_ADMIN"] = canonico(valores["CORRESPONSALES_ADMIN"])
    valores.setdefault("CORRESPONSALES_MODO", "apagado")
    valores.setdefault("CORRESPONSALES_PUBLICACION_AUTOMATICA", "no")
    if not valores.get("WHATSAPP_VERIFY_TOKEN"):
        valores["WHATSAPP_VERIFY_TOKEN"] = secrets.token_urlsafe(32)
    escribir_env(ruta, valores)
    print(f"Guardado en {ruta}. Dirección: {enmascarado(valores.get('CORRESPONSALES_ADMIN'))}. "
          "Reiniciá el servicio: systemctl restart ledesma-corresponsales")
    if pedir("¿Mostrar el token de verificación para pegarlo en Meta? (s/N): ").strip().lower() == "s":
        print(valores["WHATSAPP_VERIFY_TOKEN"])


def comprobar(ruta: Path = RUTA_ENV, abrir=urllib.request.urlopen, version: str = "v23.0") -> bool:
    """Consulta (gratis, sin enviar mensajes) el número configurado."""
    valores = leer_env(ruta)
    token, numero_id = valores.get("WHATSAPP_TOKEN"), valores.get("WHATSAPP_PHONE_NUMBER_ID")
    if not token or not numero_id:
        print("Faltan el token o el Phone number ID.")
        return False
    pedido = urllib.request.Request(
        f"https://graph.facebook.com/{version}/{numero_id}?fields=display_phone_number,verified_name,quality_rating")
    pedido.add_header("Authorization", f"Bearer {token}")
    try:
        with abrir(pedido, timeout=20) as respuesta:
            datos = json.loads(respuesta.read().decode("utf-8"))
    except (OSError, ValueError) as error:
        print(f"Meta no aceptó la consulta ({type(error).__name__}).")
        return False
    print(f"Número: {datos.get('display_phone_number')} | nombre: {datos.get('verified_name')} "
          f"| calidad: {datos.get('quality_rating')}")
    return True
