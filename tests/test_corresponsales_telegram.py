"""Bot de Telegram de corresponsales: base temporal, redactor de prueba y
cliente simulado. Nada sale a Telegram ni a la web."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from motor_noticias.corresponsales import almacen as A
from motor_noticias.corresponsales.servicio_telegram import configurar, construir
from motor_noticias.corresponsales.telegram import ClienteTelegram, leer_mensaje
from motor_noticias.db import Database
from motor_noticias.redaccion.mock import RedactorMock
from tests.test_corresponsales import INICIO, TEXTO_LOCAL, Reloj

MODULO = "motor_noticias.corresponsales.servicio_telegram"
ADMIN = "5493880000001"
USUARIO_ADMIN, USUARIO_CORR, EXTRANO = 1001, 2002, 9009


class BaseTelegram(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.parches = [
            patch(f"{MODULO}.RUTA_ALMACEN", base / "tg.db"),
            patch(f"{MODULO}.DATA", base),
            patch(f"{MODULO}.Database", lambda _: Database(base / "noticias.db")),
            patch(f"{MODULO}.crear_transcriptor", lambda: None),
            patch("motor_noticias.corresponsales.nucleo.generar_agenda"),
            patch("motor_noticias.ingreso_manual.generar_agenda"),
        ]
        for p in self.parches:
            p.start()
        self.cliente = ClienteTelegram(token=None, modo="simulacion")
        self.canal = construir({"CORRESPONSALES_ADMIN": ADMIN}, self.cliente, "bot_prueba", redactor=RedactorMock())
        self.c = self.canal.nucleo
        self.c.reloj = self.reloj = Reloj(INICIO)
        self.c.verificar_enlace = lambda n: None
        self.almacen = self.c.almacen
        self._n = 0

    def tearDown(self):
        for p in self.parches:
            p.stop()
        self.c.db.close()
        self.almacen.close()
        self.tmp.cleanup()

    def mandar(self, usuario, texto=None, **extra):
        self._n += 1
        mensaje = {"message_id": self._n, "date": int(self.reloj().timestamp()),
                   "chat": {"id": usuario, "type": "private"}, "from": {"id": usuario}, **extra}
        if texto is not None:
            mensaje["text"] = texto
        self.canal.procesar_update({"update_id": self._n, "message": mensaje})
        self.c.ciclo()

    def cerrar(self):
        self.reloj.avanzar(seconds=self.c.config["segundos_agrupacion"] + 1)
        self.c.ciclo()

    def recibidos(self, usuario):
        return [m["texto"] for m in self.cliente.enviados_simulados if m["a"] == str(usuario)]

    def codigo_de(self, texto):
        return texto.split("?start=")[1].split()[0]

    def vincular_admin(self):
        enlace = self.c.invitar(ADMIN, "administrador")
        self.mandar(USUARIO_ADMIN, f"/start {self.codigo_de(enlace)}")

    def invitar_corresponsal(self):
        self.vincular_admin()
        self.mandar(USUARIO_ADMIN, "ALTA 3880000002 Ana Gómez")
        return self.codigo_de(self.recibidos(USUARIO_ADMIN)[-1])


class TestInvitaciones(BaseTelegram):
    def test_alta_entrega_enlace_de_un_solo_uso(self):
        codigo = self.invitar_corresponsal()
        self.mandar(USUARIO_CORR, f"/start {codigo}")
        self.assertIn("registrado como corresponsal", self.recibidos(USUARIO_CORR)[-1])
        self.mandar(EXTRANO, f"/start {codigo}")
        self.assertIn("ya se usó o venció", self.recibidos(EXTRANO)[-1])
        self.assertIsNone(self.almacen.numero_vinculado(str(EXTRANO)))

    def test_enlace_vencido_no_sirve(self):
        codigo = self.invitar_corresponsal()
        self.reloj.avanzar(hours=49)
        self.mandar(USUARIO_CORR, f"/start {codigo}")
        self.assertIsNone(self.almacen.numero_vinculado(str(USUARIO_CORR)))

    def test_invitar_de_nuevo_anula_el_anterior(self):
        viejo = self.invitar_corresponsal()
        self.mandar(USUARIO_ADMIN, "INVITAR 3880000002")
        self.mandar(USUARIO_CORR, f"/start {viejo}")
        self.assertIsNone(self.almacen.numero_vinculado(str(USUARIO_CORR)))

    def test_si_la_direccion_abre_el_enlace_ajeno_no_se_gasta(self):
        codigo = self.invitar_corresponsal()
        self.mandar(USUARIO_ADMIN, f"/start {codigo}")
        self.mandar(USUARIO_CORR, f"/start {codigo}")
        self.assertEqual(self.almacen.numero_vinculado(str(USUARIO_CORR)), "5493880000002")

    def test_baja_desconecta_y_desconocidos_no_dejan_contenido(self):
        self.mandar(USUARIO_CORR, f"/start {self.invitar_corresponsal()}")
        self.mandar(USUARIO_ADMIN, "BAJA 3880000002")
        self.mandar(USUARIO_CORR, TEXTO_LOCAL)
        self.mandar(EXTRANO, "PUBLICAR 1")
        self.assertIsNone(self.almacen.numero_vinculado(str(USUARIO_CORR)))
        self.assertEqual(self.almacen._filas("SELECT * FROM mensajes WHERE texto = ?", (TEXTO_LOCAL,)), [])
        self.assertEqual(self.recibidos(EXTRANO), [])


class TestCircuito(BaseTelegram):
    def test_noticia_pendiente_por_defecto_y_publicar_con_comando(self):
        self.mandar(USUARIO_CORR, f"/start {self.invitar_corresponsal()}")
        self.mandar(USUARIO_CORR, TEXTO_LOCAL)
        self.cerrar()
        self.assertEqual(self.almacen.envio(1)["estado"], A.PENDIENTE)
        self.assertIn("VISTA PREVIA N1", self.recibidos(USUARIO_ADMIN)[-1])
        self.mandar(USUARIO_ADMIN, "/publicar 1")
        self.assertEqual(self.almacen.envio(1)["estado"], A.AUTORIZADA)

    def test_automatica_se_activa_desde_el_celular_y_persiste(self):
        codigo = self.invitar_corresponsal()
        self.mandar(USUARIO_ADMIN, "AUTOMATICA SI")
        self.assertEqual(self.almacen.ajuste("publicacion_automatica"), "si")
        self.mandar(USUARIO_CORR, f"/start {codigo}")
        self.mandar(USUARIO_CORR, TEXTO_LOCAL)
        self.cerrar()
        self.assertEqual(self.almacen.envio(1)["estado"], A.AUTORIZADA)

    def test_avisos_sin_ventana_de_24_horas(self):
        self.vincular_admin()
        self.reloj.avanzar(days=30)
        self.c._avisar_admin("aviso tardío")
        self.c.ciclo()
        self.assertEqual(self.recibidos(USUARIO_ADMIN)[-1], "aviso tardío")


class TestPiezas(unittest.TestCase):
    def test_tipos_de_mensaje(self):
        base = {"message_id": 1, "date": 0}
        foto = leer_mensaje({**base, "photo": [{"file_id": "a", "file_size": 1}, {"file_id": "b", "file_size": 9}]}, "5")
        self.assertEqual((foto.tipo, foto.media_id), ("image", "b"))
        self.assertEqual(leer_mensaje({**base, "voice": {"file_id": "v"}}, "5").tipo, "audio")
        self.assertEqual(leer_mensaje({**base, "video_note": {"file_id": "v"}}, "5").tipo, "video")
        como_archivo = leer_mensaje({**base, "document": {"file_id": "d", "mime_type": "image/png"}}, "5")
        self.assertEqual(como_archivo.tipo, "image")
        self.assertTrue(leer_mensaje({**base, "text": "x", "forward_origin": {}, "forward_date": 1}, "5").reenviado)
        self.assertIsNone(leer_mensaje({**base, "sticker": {}}, "5"))

    def test_configurar_verifica_el_token_y_no_lo_muestra(self):
        class Falso:
            def llamar(self, *a, **k):
                return {"username": "bot_prueba"}

        with tempfile.TemporaryDirectory() as tmp, patch(f"{MODULO}.RUTA_ALMACEN", Path(tmp) / "tg.db"), \
                patch(f"{MODULO}.DATA", Path(tmp)), patch("builtins.print") as salida:
            ruta = Path(tmp) / "env"
            configurar(ruta, pedir=lambda _: "3880000001", pedir_secreto=lambda _: "123:secreto",
                       crear_cliente=lambda t: Falso())
            self.assertIn("TELEGRAM_TOKEN=123:secreto", ruta.read_text(encoding="utf-8"))
            self.assertNotIn("secreto", str(salida.call_args_list))
            self.assertIn("https://t.me/bot_prueba?start=", str(salida.call_args_list))


if __name__ == "__main__":
    unittest.main()
