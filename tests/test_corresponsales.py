"""Corresponsales por WhatsApp (31/12/2026): todo con base temporal, redactor
de prueba y cliente de WhatsApp simulado. Nada sale a Meta ni a la web."""
import hashlib
import hmac
import http.client
import json
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from motor_noticias.corresponsales import almacen as A
from motor_noticias.corresponsales.almacen import Almacen
from motor_noticias.corresponsales.comandos import interpretar
from motor_noticias.corresponsales.nucleo import Corresponsales, cargar_config, palabras_sensibles
from motor_noticias.corresponsales.numeros import canonico, enmascarado
from motor_noticias.corresponsales.servicio import Contexto, RUTA_WEBHOOK, crear_handler
from motor_noticias.corresponsales.whatsapp import ClienteWhatsApp, ErrorWhatsApp, firma_valida
from motor_noticias.db import Database
from motor_noticias.models import RevisionEstado
from motor_noticias.redaccion.mock import RedactorMock

ADMIN = "5493880000001"
CORRESPONSAL = "5493880000002"
OTRO_CORRESPONSAL = "5493880000003"
DESCONOCIDO = "5493880000009"
INICIO = datetime(2026, 12, 31, 15, 0, tzinfo=timezone.utc)

TEXTO_LOCAL = (
    "Vecinos del barrio San Francisco de Libertador General San Martín pintaron la plaza principal "
    "este sábado y plantaron veinte árboles con apoyo de la cooperadora de la escuela del barrio."
)
TEXTO_OTRO_LOCAL = (
    "La Municipalidad de Libertador General San Martín habilitó la nueva parada de colectivos de la "
    "avenida Libertad, frente al hospital, con techo y bancos, según informaron vecinos del lugar."
)
TEXTO_SENSIBLE = (
    "En Libertador General San Martín un vecino denunció que habría robos reiterados en el barrio "
    "Jardín y pidió más presencia policial durante la noche en la zona de la plaza."
)


class Reloj:
    def __init__(self, momento):
        self.momento = momento

    def __call__(self):
        return self.momento

    def avanzar(self, **delta):
        self.momento = self.momento + timedelta(**delta)


def _payload(numero, wamid, momento, *, texto=None, tipo="text", media_id=None, reenviado=False):
    mensaje = {"from": numero, "id": wamid, "timestamp": str(int(momento.timestamp())), "type": tipo}
    if tipo == "text":
        mensaje["text"] = {"body": texto}
    else:
        mensaje[tipo] = {"id": media_id or f"media-{wamid}", "mime_type": "image/jpeg"}
        if texto:
            mensaje[tipo]["caption"] = texto
    if reenviado:
        mensaje["context"] = {"forwarded": True}
    return {"object": "whatsapp_business_account", "entry": [{"id": "WABA", "changes": [{"field": "messages", "value": {
        "messaging_product": "whatsapp", "metadata": {"phone_number_id": "PNID"},
        "contacts": [{"wa_id": numero}], "messages": [mensaje]}}]}]}


class BaseCorresponsales(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.db = Database(base / "noticias.db")
        self.almacen = Almacen(base / "corresponsales.db")
        self.cliente = ClienteWhatsApp(token=None, phone_number_id="PNID", modo="simulacion")
        self.reloj = Reloj(INICIO)
        self.enlaces = {}
        self.parches = [
            patch("motor_noticias.corresponsales.nucleo.generar_agenda"),
            patch("motor_noticias.ingreso_manual.generar_agenda"),
        ]
        self.agenda = [p.start() for p in self.parches]
        self.c = Corresponsales(
            almacen=self.almacen, db=self.db, redactor=RedactorMock(), cliente=self.cliente,
            admin_numero=ADMIN, media_dir=base / "media", config=cargar_config(),
            verificar_enlace=lambda n: self.enlaces.get(n["id"]), publicar_en_portal=True, reloj=self.reloj,
        )
        self.almacen.guardar_corresponsal(CORRESPONSAL, "Ana Gómez", "activo", INICIO)
        self.almacen.guardar_corresponsal(OTRO_CORRESPONSAL, "Luis Díaz", "activo", INICIO)
        self._n = 0

    def tearDown(self):
        for p in self.parches:
            p.stop()
        self.db.close()
        self.almacen.close()
        self.tmp.cleanup()

    def mandar(self, numero, texto=None, **kw):
        self._n += 1
        self.c.recibir(_payload(numero, f"wamid.{self._n}", self.reloj(), texto=texto, **kw), "PNID")
        self.c.ciclo()

    def cerrar(self):
        self.reloj.avanzar(seconds=self.c.config["segundos_agrupacion"] + 1)
        self.c.ciclo()

    def enviados_a(self, numero):
        return [m["texto"] for m in self.cliente.enviados_simulados if m["a"] == numero]

    def ultimo_a(self, numero):
        enviados = self.enviados_a(numero)
        return enviados[-1] if enviados else ""

    def envio(self, n=1):
        return self.almacen.envio(n)

    def abrir_ventana_admin(self):
        self.mandar(ADMIN, "ESTADO")


class TestPublicacionAutomatica(BaseCorresponsales):
    def test_corresponsal_autorizado_se_publica_solo_y_avisa_con_enlace(self):
        self.abrir_ventana_admin()
        self.mandar(CORRESPONSAL, TEXTO_LOCAL)
        self.assertIn("Recibido (N1)", self.ultimo_a(CORRESPONSAL))
        self.assertEqual(self.envio()["estado"], A.ABIERTO)
        self.cerrar()
        envio = self.envio()
        self.assertEqual(envio["estado"], A.AUTORIZADA, envio["motivo"])
        noticia = self.db.obtener(envio["noticia_id"])
        self.assertEqual(noticia["revision_estado"], RevisionEstado.APROBADA.value)
        self.assertEqual(noticia["nombre_fuente"], "Ana Gómez, corresponsal de Ledesma Participa")
        seleccion = self.db.conn.execute("SELECT COUNT(*) FROM portal_seleccion WHERE noticia_id = ?", (noticia["id"],)).fetchone()[0]
        self.assertEqual(seleccion, 1)
        # Hasta que la nota no está en la web no se manda enlace.
        self.assertNotIn("http", self.ultimo_a(ADMIN))
        self.enlaces[noticia["id"]] = "https://ledesmaparticipa.com.ar/noticias/1-plaza/"
        self.reloj.avanzar(minutes=15)
        self.c.ciclo()
        self.assertEqual(self.envio()["estado"], A.PUBLICADA)
        aviso = self.ultimo_a(ADMIN)
        self.assertIn("publicada automáticamente", aviso)
        self.assertIn("Título:", aviso)
        self.assertIn("Fuente: Ana Gómez", aviso)
        self.assertIn("https://ledesmaparticipa.com.ar/noticias/1-plaza/", aviso)
        self.assertIn("Se publicó tu información (N1)", self.ultimo_a(CORRESPONSAL))
        eventos = [b["evento"] for b in self.almacen.bitacora(1)]
        self.assertEqual(eventos, ["recibida", "autorizada", "publicada"])

    def test_varios_mensajes_seguidos_forman_una_sola_noticia(self):
        self.mandar(CORRESPONSAL, TEXTO_LOCAL[:100])
        self.reloj.avanzar(seconds=30)
        self.mandar(CORRESPONSAL, TEXTO_LOCAL[100:])
        self.mandar(CORRESPONSAL, tipo="image", texto=None)
        self.cerrar()
        self.assertEqual(len(self.almacen.envios_en_estado(A.AUTORIZADA, A.PENDIENTE)), 1)
        self.assertEqual(len(self.almacen.mensajes_de_envio(1)), 3)

    def test_aviso_de_demora_si_la_nota_no_aparece(self):
        self.abrir_ventana_admin()
        self.mandar(CORRESPONSAL, TEXTO_LOCAL)
        self.cerrar()
        self.reloj.avanzar(hours=4)
        self.abrir_ventana_admin()
        self.assertTrue(any("todavía no aparece en la web" in t for t in self.enviados_a(ADMIN)))


class TestRevisionObligatoria(BaseCorresponsales):
    def test_tema_sensible_queda_retenido_y_no_entra_al_portal(self):
        self.abrir_ventana_admin()
        self.mandar(CORRESPONSAL, TEXTO_SENSIBLE)
        self.cerrar()
        envio = self.envio()
        self.assertEqual(envio["estado"], A.PENDIENTE)
        noticia = self.db.obtener(envio["noticia_id"])
        self.assertEqual(noticia["revision_estado"], RevisionEstado.RECHAZADA.value)  # retenida
        self.assertEqual(self.db.candidatas_portal("2000-01-01"), [])
        vista = self.ultimo_a(ADMIN)
        self.assertIn("VISTA PREVIA N1", vista)
        self.assertIn("PUBLICAR 1", vista)
        self.assertIn("quedó en revisión", self.ultimo_a(CORRESPONSAL))

    def test_mensaje_reenviado_por_corresponsal_va_a_revision(self):
        self.mandar(CORRESPONSAL, TEXTO_LOCAL, reenviado=True)
        self.cerrar()
        self.assertEqual(self.envio()["estado"], A.PENDIENTE)
        self.assertIn("reenviados", self.envio()["motivo"])

    def test_posible_duplicado_va_a_revision(self):
        self.mandar(CORRESPONSAL, TEXTO_LOCAL)
        self.cerrar()
        self.mandar(OTRO_CORRESPONSAL, TEXTO_LOCAL.replace("este sábado", "el sábado pasado"))
        self.cerrar()
        segundo = self.envio(2)
        self.assertIn(segundo["estado"], (A.PENDIENTE, A.DUPLICADA))
        self.assertNotEqual(segundo["estado"], A.AUTORIZADA)

    def test_duplicado_exacto_no_se_publica_dos_veces(self):
        self.mandar(CORRESPONSAL, TEXTO_LOCAL)
        self.cerrar()
        self.mandar(OTRO_CORRESPONSAL, TEXTO_LOCAL)
        self.cerrar()
        self.assertEqual(self.envio(2)["estado"], A.DUPLICADA)

    def test_foto_sin_texto_pide_el_texto_y_espera(self):
        self.mandar(CORRESPONSAL, tipo="image")
        self.cerrar()
        self.assertEqual(self.envio()["estado"], A.ABIERTO)
        self.assertIn("necesitamos el texto", self.ultimo_a(CORRESPONSAL))
        self.mandar(CORRESPONSAL, TEXTO_LOCAL)
        self.cerrar()
        self.assertEqual(self.envio()["estado"], A.AUTORIZADA)
        self.assertEqual(len(self.almacen.mensajes_de_envio(1)), 2)

    def test_audio_sin_transcribir_va_a_revision(self):
        self.mandar(CORRESPONSAL, TEXTO_LOCAL)
        self.mandar(CORRESPONSAL, tipo="audio")
        self.cerrar()
        self.assertEqual(self.envio()["estado"], A.PENDIENTE)
        self.assertIn("audio", self.envio()["motivo"])


class TestOrdenesDeLaDireccion(BaseCorresponsales):
    def test_noticia_de_la_direccion_siempre_pide_autorizacion(self):
        self.mandar(ADMIN, TEXTO_LOCAL)
        self.cerrar()
        envio = self.envio()
        self.assertEqual(envio["estado"], A.PENDIENTE)
        self.assertIn("VISTA PREVIA N1", self.ultimo_a(ADMIN))
        self.mandar(ADMIN, "PUBLICAR")
        self.assertEqual(self.envio()["estado"], A.AUTORIZADA)
        self.assertIn("Autorizada N1", self.ultimo_a(ADMIN))
        noticia = self.db.obtener(envio["noticia_id"])
        self.assertEqual(noticia["revision_estado"], RevisionEstado.APROBADA.value)
        self.assertEqual(noticia["revision_automatica"], 0)
        self.assertEqual(noticia["nombre_fuente"], "Redacción Ledesma Participa")

    def test_con_varias_pendientes_exige_el_numero(self):
        self.mandar(ADMIN, TEXTO_LOCAL)
        self.cerrar()
        self.mandar(ADMIN, TEXTO_OTRO_LOCAL)
        self.cerrar()
        self.mandar(ADMIN, "PUBLICAR")
        self.assertIn("Hay 2 pendientes", self.ultimo_a(ADMIN))
        self.assertEqual(self.envio(1)["estado"], A.PENDIENTE)
        self.assertEqual(self.envio(2)["estado"], A.PENDIENTE)
        self.mandar(ADMIN, "publicar 2")
        self.assertEqual(self.envio(2)["estado"], A.AUTORIZADA)
        self.assertEqual(self.envio(1)["estado"], A.PENDIENTE)

    def test_corregir_cambia_titulo_y_texto_y_manda_nueva_vista(self):
        self.mandar(ADMIN, TEXTO_LOCAL)
        self.cerrar()
        self.mandar(ADMIN, "CORREGIR 1 TÍTULO: Vecinos renovaron la plaza del barrio San Francisco\n"
                           "TEXTO: Los vecinos pintaron la plaza y plantaron veinte árboles.")
        noticia = self.db.obtener(self.envio()["noticia_id"])
        self.assertEqual(noticia["titulo_revisado"], "Vecinos renovaron la plaza del barrio San Francisco")
        self.assertEqual(noticia["texto_revisado"], "Los vecinos pintaron la plaza y plantaron veinte árboles.")
        self.assertEqual(noticia["revision_estado"], RevisionEstado.RECHAZADA.value)  # sigue retenida
        self.assertIn("corregida, revisá de nuevo", self.ultimo_a(ADMIN))
        self.assertEqual(self.envio()["estado"], A.PENDIENTE)
        self.mandar(ADMIN, "PUBLICAR 1")
        noticia = self.db.obtener(self.envio()["noticia_id"])
        self.assertEqual(noticia["revision_estado"], RevisionEstado.APROBADA.value)
        self.assertEqual(noticia["titulo_revisado"], "Vecinos renovaron la plaza del barrio San Francisco")

    def test_cancelar_pendiente_y_avisar_al_corresponsal(self):
        self.mandar(CORRESPONSAL, TEXTO_SENSIBLE)
        self.cerrar()
        self.mandar(ADMIN, "CANCELAR 1")
        self.assertEqual(self.envio()["estado"], A.CANCELADA)
        self.assertIn("Cancelada N1", self.ultimo_a(ADMIN))
        self.assertIn("no se va a publicar", self.ultimo_a(CORRESPONSAL))
        self.mandar(ADMIN, "PUBLICAR 1")
        self.assertEqual(self.envio()["estado"], A.CANCELADA)
        self.assertEqual(self.db.obtener(self.envio()["noticia_id"])["revision_estado"], RevisionEstado.RECHAZADA.value)

    def test_cancelar_una_publicada_la_retira_de_la_web(self):
        self.mandar(CORRESPONSAL, TEXTO_LOCAL)
        self.cerrar()
        self.assertEqual(self.envio()["estado"], A.AUTORIZADA)
        self.mandar(ADMIN, "CANCELAR 1")
        self.assertIn("sale de la web", self.ultimo_a(ADMIN))
        self.assertEqual(self.db.obtener(self.envio()["noticia_id"])["revision_estado"], RevisionEstado.RECHAZADA.value)
        self.assertEqual(self.db.listar_portal("2000-01-01"), [])

    def test_alta_suspension_reactivacion_y_baja(self):
        self.mandar(ADMIN, "ALTA 388 400-1234 Carla Ruiz")
        numero = canonico("3884001234")
        self.assertEqual(self.almacen.corresponsal(numero)["estado"], "activo")
        self.assertIn("Carla Ruiz", self.ultimo_a(ADMIN))
        self.assertNotIn("4001234", self.ultimo_a(ADMIN))  # el número va enmascarado
        self.mandar(ADMIN, "SUSPENDER 3884001234")
        self.assertEqual(self.almacen.corresponsal(numero)["estado"], "suspendido")
        self.mandar(numero, TEXTO_LOCAL)
        self.assertIsNone(self.almacen.envio_abierto(numero))
        self.assertIn("suspendida", self.ultimo_a(numero))
        self.mandar(ADMIN, "REACTIVAR 3884001234")
        self.assertEqual(self.almacen.corresponsal(numero)["estado"], "activo")
        self.mandar(ADMIN, "BAJA 3884001234")
        self.assertEqual(self.almacen.corresponsal(numero)["estado"], "eliminado")
        self.mandar(ADMIN, "CORRESPONSALES")
        self.assertNotIn("Carla", self.ultimo_a(ADMIN))

    def test_un_corresponsal_no_puede_dar_ordenes(self):
        self.mandar(CORRESPONSAL, TEXTO_SENSIBLE)
        self.cerrar()
        self.mandar(CORRESPONSAL, "PUBLICAR 1")
        self.assertEqual(self.envio(1)["estado"], A.PENDIENTE)

    def test_ayuda_pendientes_y_estado(self):
        self.mandar(CORRESPONSAL, TEXTO_SENSIBLE)
        self.cerrar()
        self.mandar(ADMIN, "AYUDA")
        self.assertIn("PUBLICAR 12", self.ultimo_a(ADMIN))
        self.mandar(ADMIN, "pendientes")
        self.assertIn("N1", self.ultimo_a(ADMIN))
        self.mandar(ADMIN, "Estado")
        self.assertIn("pendiente: 1", self.ultimo_a(ADMIN))


class TestPrivacidadYSeguridad(BaseCorresponsales):
    def test_numero_desconocido_no_se_guarda_ni_se_responde(self):
        self.mandar(DESCONOCIDO, "Hola, quiero contar algo privado")
        self.assertEqual(self.almacen.mensajes_sin_procesar(), [])
        self.assertEqual(self.almacen._filas("SELECT * FROM mensajes"), [])
        self.assertIsNone(self.almacen.contacto(DESCONOCIDO))
        self.assertEqual(self.enviados_a(DESCONOCIDO), [])
        self.assertEqual(self.almacen.desconocidos("2026-12-31"), 1)

    def test_webhook_repetido_no_duplica(self):
        datos = _payload(CORRESPONSAL, "wamid.repetido", self.reloj(), texto=TEXTO_LOCAL)
        self.assertEqual(self.c.recibir(datos, "PNID"), 1)
        self.assertEqual(self.c.recibir(datos, "PNID"), 0)

    def test_otro_numero_de_la_cuenta_se_ignora(self):
        datos = _payload(CORRESPONSAL, "wamid.x", self.reloj(), texto=TEXTO_LOCAL)
        self.assertEqual(self.c.recibir(datos, "OTRO_PNID"), 0)

    def test_ventana_cerrada_deja_los_avisos_en_cola_hasta_que_escriba(self):
        self.abrir_ventana_admin()
        self.reloj.avanzar(hours=25)
        self.mandar(CORRESPONSAL, TEXTO_SENSIBLE)
        self.cerrar()
        enviados_antes = len(self.enviados_a(ADMIN))
        self.assertGreaterEqual(self.almacen.salida_pendiente_de(ADMIN, self.reloj()), 1)
        self.mandar(ADMIN, "hola")  # abre la ventana: llegan los avisos en cola
        self.assertGreater(len(self.enviados_a(ADMIN)), enviados_antes)
        self.assertTrue(any("VISTA PREVIA N1" in t for t in self.enviados_a(ADMIN)))

    def test_error_de_ventana_de_meta_no_pierde_el_aviso(self):
        self.abrir_ventana_admin()
        with patch.object(self.cliente, "enviar_texto", side_effect=ErrorWhatsApp("x", codigo=131047)):
            self.mandar(CORRESPONSAL, TEXTO_SENSIBLE)
            self.cerrar()
        self.assertGreaterEqual(self.almacen.salida_pendiente_de(ADMIN, self.reloj()), 1)

    def test_limite_de_envios_por_hora(self):
        self.abrir_ventana_admin()
        for i in range(7):
            self.mandar(CORRESPONSAL, f"{TEXTO_LOCAL} Dato {i}.")
            self.cerrar()
        self.assertEqual(len(self.almacen._filas("SELECT * FROM envios WHERE numero = ?", (CORRESPONSAL,))), 6)
        self.assertTrue(any("superó 6 envíos" in t for t in self.enviados_a(ADMIN)))


class TestWebhookHTTP(unittest.TestCase):
    def setUp(self):
        entorno = {"CORRESPONSALES_MODO": "simulacion", "WHATSAPP_APP_SECRET": "secreto",
                   "WHATSAPP_VERIFY_TOKEN": "verifica", "WHATSAPP_PHONE_NUMBER_ID": "PNID",
                   "CORRESPONSALES_ADMIN": ADMIN}
        self.contexto = Contexto(entorno)
        self.recibidos = []

        class Falso:
            def recibir(_, datos, pnid):
                self.recibidos.append(datos)
                return 1

        self.servidor = ThreadingHTTPServer(("127.0.0.1", 0), crear_handler(self.contexto, Falso(), threading.Event()))
        threading.Thread(target=self.servidor.serve_forever, daemon=True).start()
        self.puerto = self.servidor.server_address[1]

    def tearDown(self):
        self.servidor.shutdown()
        self.servidor.server_close()

    def _pedido(self, metodo, ruta, cuerpo=None, encabezados=None):
        conexion = http.client.HTTPConnection("127.0.0.1", self.puerto, timeout=5)
        conexion.request(metodo, ruta, body=cuerpo, headers=encabezados or {})
        respuesta = conexion.getresponse()
        return respuesta.status, respuesta.read()

    def test_verificacion_del_webhook(self):
        estado, cuerpo = self._pedido("GET", f"{RUTA_WEBHOOK}?hub.mode=subscribe&hub.verify_token=verifica&hub.challenge=123")
        self.assertEqual((estado, cuerpo), (200, b"123"))
        estado, _ = self._pedido("GET", f"{RUTA_WEBHOOK}?hub.mode=subscribe&hub.verify_token=otro&hub.challenge=123")
        self.assertEqual(estado, 403)

    def test_firma_obligatoria(self):
        cuerpo = json.dumps(_payload(CORRESPONSAL, "w1", INICIO, texto="hola")).encode()
        estado, _ = self._pedido("POST", RUTA_WEBHOOK, cuerpo, {"Content-Type": "application/json"})
        self.assertEqual(estado, 401)
        mala = {"X-Hub-Signature-256": "sha256=" + "0" * 64}
        self.assertEqual(self._pedido("POST", RUTA_WEBHOOK, cuerpo, mala)[0], 401)
        firma = "sha256=" + hmac.new(b"secreto", cuerpo, hashlib.sha256).hexdigest()
        estado, _ = self._pedido("POST", RUTA_WEBHOOK, cuerpo, {"X-Hub-Signature-256": firma})
        self.assertEqual(estado, 200)
        self.assertEqual(len(self.recibidos), 1)

    def test_otras_rutas_404(self):
        self.assertEqual(self._pedido("GET", "/")[0], 404)
        self.assertEqual(self._pedido("GET", "/whatsapp/salud")[0], 200)

    def test_modo_real_sin_variables_queda_apagado(self):
        self.assertEqual(Contexto({"CORRESPONSALES_MODO": "real"}).modo, "apagado")
        self.assertEqual(Contexto({}).modo, "apagado")


class TestPiezas(unittest.TestCase):
    def test_numeros_argentinos(self):
        for forma in ("+54 9 388 400-1234", "5493884001234", "543884001234", "3884001234", "54 388 15 4001234", "03884001234"):
            self.assertEqual(canonico(forma), "5493884001234", forma)
        self.assertEqual(enmascarado("5493884001234"), "…1234")

    def test_ordenes_estrictas(self):
        self.assertIsNone(interpretar("Cancelaron el corte de agua en el barrio"))
        self.assertIsNone(interpretar("Publicaron la lista de beneficiarios"))
        self.assertIsNone(interpretar("Alta temperatura en Libertador"))
        self.assertEqual(interpretar("publicar n7").envio_id, 7)
        self.assertEqual(interpretar("CANCELAR #3").envio_id, 3)
        orden = interpretar("Corregir 5 título: Nuevo")
        self.assertEqual((orden.envio_id, orden.titulo, orden.texto), (5, "Nuevo", None))

    def test_palabras_sensibles(self):
        lista = cargar_config()["palabras_revision_obligatoria"]
        self.assertIn("denuncio", palabras_sensibles("Un vecino denunció un robo", lista))
        self.assertEqual(palabras_sensibles("Pintaron la plaza del barrio", lista), [])

    def test_firma(self):
        self.assertFalse(firma_valida(b"x", "sha256=abc", None))
        firma = "sha256=" + hmac.new(b"s", b"x", hashlib.sha256).hexdigest()
        self.assertTrue(firma_valida(b"x", firma, "s"))

    def test_cliente_simulado_no_usa_la_red(self):
        def prohibido(*a, **k):
            raise AssertionError("no debe abrir conexiones")
        cliente = ClienteWhatsApp(token="t", phone_number_id="p", modo="simulacion", abrir=prohibido)
        cliente.enviar_texto("549", "hola")
        with self.assertRaises(ErrorWhatsApp):
            cliente.descargar_media("m", 10)


if __name__ == "__main__":
    unittest.main()


class TestPeriodoDePrueba(BaseCorresponsales):
    def test_sin_publicacion_automatica_todo_espera_a_la_direccion(self):
        self.c.publicacion_automatica = False
        self.mandar(CORRESPONSAL, TEXTO_LOCAL)
        self.cerrar()
        self.assertEqual(self.envio()["estado"], A.PENDIENTE)
        self.assertIn("período de prueba", self.envio()["motivo"])
        self.assertEqual(self.db.candidatas_portal("2000-01-01"), [])

    def test_contexto_publicacion_automatica_apagada_por_defecto(self):
        self.assertFalse(Contexto({}).publicacion_automatica)
        self.assertTrue(Contexto({"CORRESPONSALES_PUBLICACION_AUTOMATICA": "si"}).publicacion_automatica)


class TestAvisosTopeYAudios(BaseCorresponsales):
    def test_la_direccion_se_entera_al_recibir_una_automatica(self):
        self.abrir_ventana_admin()
        self.mandar(CORRESPONSAL, TEXTO_LOCAL)
        self.cerrar()
        self.assertIn("N1 recibida de Ana Gómez", self.ultimo_a(ADMIN))

    def test_si_la_automatica_no_puede_publicarse_queda_pendiente(self):
        with patch.object(self.c, "publicar", return_value="motivo de prueba"):
            self.mandar(CORRESPONSAL, TEXTO_LOCAL)
            self.cerrar()
        self.assertEqual(self.envio()["estado"], A.PENDIENTE)

    def test_tope_mensual_deja_los_avisos_en_cola(self):
        self.c.config["max_mensajes_salientes_mes"] = 1
        self.mandar(ADMIN, "ESTADO")
        self.mandar(ADMIN, "AYUDA")
        self.assertEqual(len(self.cliente.enviados_simulados), 1)
        self.assertEqual(len(self.almacen.salida_pendiente(self.reloj())), 1)

    def test_audio_transcripto_nunca_se_publica_solo(self):
        audio = Path(self.tmp.name) / "a.ogg"
        audio.write_bytes(b"x")
        self.c.transcriptor = lambda archivo: TEXTO_LOCAL
        with patch.object(self.c, "_descargar", lambda m, e: self.almacen.guardar_archivo_mensaje(m["wamid"], str(audio))):
            self.mandar(CORRESPONSAL, tipo="audio")
            self.cerrar()
        self.assertEqual(self.envio()["estado"], A.PENDIENTE)
        self.assertIn("transcripto", self.envio()["motivo"])
        self.assertIn("veinte árboles", self.db.obtener(self.envio()["noticia_id"])["texto_original"])


class TestConfigurar(unittest.TestCase):
    def test_guarda_sin_mostrar_secretos_y_genera_token(self):
        from motor_noticias.corresponsales.configurar import configurar, leer_env

        with tempfile.TemporaryDirectory() as tmp:
            ruta = Path(tmp) / "env"
            respuestas = iter(["123", "3880000001", "apagado", "", "n"])
            secretos = iter(["tok-secreto", "app-secreto"])
            with patch("builtins.print") as salida:
                configurar(ruta, pedir=lambda _: next(respuestas), pedir_secreto=lambda _: next(secretos))
            valores = leer_env(ruta)
            self.assertEqual(valores["CORRESPONSALES_ADMIN"], "5493880000001")
            self.assertEqual(valores["CORRESPONSALES_PUBLICACION_AUTOMATICA"], "no")
            self.assertTrue(valores["WHATSAPP_VERIFY_TOKEN"])
            self.assertNotIn("secreto", str(salida.call_args_list))
