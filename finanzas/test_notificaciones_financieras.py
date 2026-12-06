from datetime import date
from io import StringIO
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth.models import Group
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from usuarios.models import Apoderado, ApoderadoJugador, Jugador, Usuario
from .models import (
    AvisoCobranza, Cuota, NotificacionFinanciera, CorreoFinanzasVerificado,
)
from .services import enviar_email_nueva_cuota


class NotificacionesFinancierasTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.tesorero = Usuario.objects.create_user(
            rut="12345678-5", first_name="Tesorería", email="tesoreria@example.com"
        )
        cls.tesorero.groups.add(Group.objects.create(name="Tesorería"))
        cls.apoderado_usuario = Usuario.objects.create_user(
            rut="22222222-2", first_name="Apoderada", last_name="Prueba",
            email="",
        )
        cls.apoderado = Apoderado.objects.create(
            usuario=cls.apoderado_usuario,
            rut=cls.apoderado_usuario.rut,
            nombres="Apoderada",
            apellidos="Prueba",
            telefono="999999999",
            email="apoderada@example.com",
        )
        CorreoFinanzasVerificado.objects.create(
            usuario=cls.apoderado_usuario,
            correo="apoderada@example.com",
            verificado_por=cls.tesorero,
        )
        cls.jugador = Jugador.objects.create(
            rut="11111111-1", nombres="Jugador", apellidos="Prueba",
            fecha_nacimiento=date(2012, 5, 1), rama="VARONES", estado="ACTIVO",
            fecha_ingreso=date(2014, 1, 1),
        )
        ApoderadoJugador.objects.create(
            apoderado=cls.apoderado, jugador=cls.jugador, parentesco="Madre",
            es_principal=True, puede_gestionar=True, activo=True,
        )

    def setUp(self):
        self.client.force_login(self.tesorero)

    @override_settings(MAILERS={"default": {"BACKEND": "django.core.mail.backends.smtp.EmailBackend"}})
    @patch("finanzas.services.send_mail", return_value=1)
    def test_generador_mensual_envia_correo_solo_a_la_cuota_nueva(self, enviar):
        salida = StringIO()
        call_command("generar_cuotas_mensuales", periodo="2025-11", stdout=salida)
        call_command("generar_cuotas_mensuales", periodo="2025-11", stdout=StringIO())

        self.assertEqual(Cuota.objects.filter(jugador=self.jugador).count(), 1)
        self.assertEqual(enviar.call_count, 1)
        notificacion = NotificacionFinanciera.objects.get()
        self.assertEqual(notificacion.estado, NotificacionFinanciera.Estado.ENVIADO)
        self.assertEqual(notificacion.destinatario_email, "apoderada@example.com")
        self.assertIn("Cuotas creadas: 1", salida.getvalue())

    @override_settings(MAILERS={"default": {"BACKEND": "django.core.mail.backends.smtp.EmailBackend"}})
    @patch("finanzas.services.send_mail", return_value=1)
    def test_creacion_manual_se_conserva_y_envia_correo(self, enviar):
        respuesta = self.client.post(reverse("finanzas:crear_cuota"), {
            "jugador": self.jugador.pk,
            "concepto": "Cuota creada manualmente",
            "periodo": "2025-12",
            "monto": "18000",
            "fecha_vencimiento": "2025-12-20",
        })
        self.assertEqual(respuesta.status_code, 302)
        cuota = Cuota.objects.get(jugador=self.jugador)
        self.assertEqual(cuota.monto, 18000)
        self.assertEqual(enviar.call_count, 1)
        self.assertEqual(
            NotificacionFinanciera.objects.get(cuota=cuota).tipo,
            NotificacionFinanciera.Tipo.NUEVA_CUOTA,
        )

    @override_settings(MAILERS={"default": {"BACKEND": "django.core.mail.backends.smtp.EmailBackend"}})
    @patch("finanzas.services.send_mail", return_value=1)
    def test_aviso_de_cobranza_por_correo_envia_correo(self, enviar):
        # RF-024: solo el medio "Correo electrónico" envía un correo.
        url = reverse("finanzas:cobranza_jugador", query={"jugador": self.jugador.pk})
        respuesta = self.client.post(url, {
            "fecha_aviso": timezone.localdate().isoformat(),
            "medio": "Correo electrónico",
            "usuario_destinatario": self.apoderado_usuario.pk,
            "detalle": "Se informó la deuda pendiente.",
            "clave_registro": str(uuid4()),
        })
        self.assertEqual(respuesta.status_code, 302)
        aviso = AvisoCobranza.objects.get(jugador=self.jugador)
        self.assertEqual(aviso.usuario_destinatario, self.apoderado_usuario)
        self.assertTrue(enviar.called)
        registro = NotificacionFinanciera.objects.get(aviso_cobranza=aviso)
        self.assertEqual(registro.estado, NotificacionFinanciera.Estado.ENVIADO)
        self.assertEqual(registro.destinatario_email, "apoderada@example.com")

    @override_settings(MAILERS={"default": {"BACKEND": "django.core.mail.backends.smtp.EmailBackend"}})
    @patch("finanzas.services.send_mail", return_value=1)
    def test_creacion_manual_no_se_pierde_si_no_hay_correo_registrado(self, enviar):
        self.apoderado.email = ""
        self.apoderado.save(update_fields=["email"])
        respuesta = self.client.post(reverse("finanzas:crear_cuota"), {
            "jugador": self.jugador.pk,
            "concepto": "Cuota de prueba",
            "periodo": "2026-01",
            "monto": "15000",
            "fecha_vencimiento": "2026-01-20",
        })
        self.assertEqual(respuesta.status_code, 302)
        self.assertTrue(Cuota.objects.filter(jugador=self.jugador).exists())
        registro = NotificacionFinanciera.objects.get()
        self.assertEqual(registro.estado, NotificacionFinanciera.Estado.SIN_DESTINATARIO)
        enviar.assert_not_called()

    @override_settings(MAILERS={"default": {"BACKEND": "django.core.mail.backends.smtp.EmailBackend"}})
    @patch("finanzas.services.send_mail", return_value=1)
    def test_recordatorio_previo_no_se_duplica_en_ejecuciones_diarias(self, enviar):
        hoy = date(2026, 11, 1)
        cuota = Cuota.objects.create(
            jugador=self.jugador, periodo=date(2026, 11, 1), monto=15000,
            fecha_vencimiento=date(2026, 11, 6), estado=Cuota.Estado.PENDIENTE,
        )
        with patch("finanzas.management.commands.procesar_recordatorios_cuotas.timezone.localdate", return_value=hoy):
            primera_salida = StringIO()
            segunda_salida = StringIO()
            call_command("procesar_recordatorios_cuotas", stdout=primera_salida)
            call_command("procesar_recordatorios_cuotas", stdout=segunda_salida)
        self.assertEqual(enviar.call_count, 1)
        self.assertIn("Recordatorios previos enviados: 1", primera_salida.getvalue())
        self.assertIn("Recordatorios previos enviados: 0", segunda_salida.getvalue())
        self.assertTrue(NotificacionFinanciera.objects.filter(
            cuota=cuota,
            tipo=NotificacionFinanciera.Tipo.RECORDATORIO_PREVIO,
            estado=NotificacionFinanciera.Estado.ENVIADO,
        ).exists())

    @patch("finanzas.services.send_mail", side_effect=RuntimeError("SMTP no disponible"))
    def test_error_smtp_queda_registrado_sin_revertir_la_cuota(self, enviar):
        cuota = Cuota.objects.create(
            jugador=self.jugador, periodo=date(2026, 2, 1), monto=15000,
            fecha_vencimiento=date(2026, 2, 10),
        )
        registro = enviar_email_nueva_cuota(cuota)
        cuota.refresh_from_db()
        self.assertEqual(cuota.estado, Cuota.Estado.PENDIENTE)
        self.assertEqual(registro.estado, NotificacionFinanciera.Estado.ERROR)
        self.assertIn("SMTP no disponible", registro.error)

    def test_generador_anticipa_el_mes_siguiente_y_vencimiento_es_dia_uno(self):
        with patch(
            "finanzas.management.commands.generar_cuotas_mensuales.timezone.localdate",
            return_value=date(2026, 11, 23),
        ), patch("finanzas.services.send_mail", return_value=1):
            call_command(
                "generar_cuotas_mensuales",
                proximo_mes=True,
                stdout=StringIO(),
            )

        cuota = Cuota.objects.get(jugador=self.jugador)
        self.assertEqual(cuota.periodo, date(2026, 12, 1))
        self.assertEqual(cuota.fecha_vencimiento, date(2026, 12, 1))
        self.assertEqual(cuota.monto, 15000)

    @override_settings(MAILERS={"default": {"BACKEND": "django.core.mail.backends.smtp.EmailBackend"}})
    @patch("finanzas.services.send_mail", return_value=1)
    def test_correo_con_formato_valido_pero_no_verificado_no_se_envia(self, enviar):
        CorreoFinanzasVerificado.objects.filter(
            usuario=self.apoderado_usuario,
            correo="apoderada@example.com",
        ).delete()
        self.apoderado.email = "familia-ficticia@example.test"
        self.apoderado.save(update_fields=["email"])
        cuota = Cuota.objects.create(
            jugador=self.jugador, periodo=date(2026, 3, 1), monto=15000,
            fecha_vencimiento=date(2026, 3, 1),
        )
        registro = enviar_email_nueva_cuota(cuota)
        self.assertEqual(registro.estado, NotificacionFinanciera.Estado.NO_VERIFICADO)
        self.assertEqual(registro.destinatario_email, "familia-ficticia@example.test")
        enviar.assert_not_called()

    @override_settings(MAILERS={"default": {"BACKEND": "django.core.mail.backends.smtp.EmailBackend"}})
    @patch("finanzas.services.send_mail", side_effect=RuntimeError("SMTP no disponible"))
    def test_reintento_fallido_no_se_repite_dos_veces_el_mismo_dia(self, enviar):
        cuota = Cuota.objects.create(
            jugador=self.jugador, periodo=date(2026, 4, 1), monto=15000,
            fecha_vencimiento=date(2026, 4, 6),
        )
        with patch("finanzas.services.timezone.now", return_value=timezone.make_aware(
            timezone.datetime(2026, 4, 1, 8, 0)
        )):
            registro = enviar_email_nueva_cuota(cuota)
            self.assertEqual(registro.estado, NotificacionFinanciera.Estado.ERROR)
            from finanzas.services import reintentar_emails_finanzas
            reintentar_emails_finanzas()
        self.assertEqual(enviar.call_count, 1)
