"""RF-013, RF-014, RF-023 y RF-024: presentación de pagos y medios de aviso."""
from datetime import date
from decimal import Decimal
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth.models import Group
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from usuarios.models import Apoderado, ApoderadoJugador, Jugador, Usuario

from .models import AvisoCobranza, CorreoFinanzasVerificado, Cuota, NotificacionFinanciera, Pago

SMTP = {"default": {"BACKEND": "django.core.mail.backends.smtp.EmailBackend"}}


class BaseInterfazFinanzas(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.tesorero = Usuario.objects.create_user(
            rut="12345678-5", first_name="Patricio", last_name="Muñoz", email="tesoreria@example.com"
        )
        cls.tesorero.groups.add(Group.objects.create(name="Tesorería"))
        cls.apoderada = Usuario.objects.create_user(
            rut="22222222-2", first_name="Valentina", last_name="Morales"
        )
        apoderado = Apoderado.objects.create(
            usuario=cls.apoderada, rut=cls.apoderada.rut, nombres="Valentina",
            apellidos="Morales", telefono="999999999", email="apoderada@example.com",
        )
        CorreoFinanzasVerificado.objects.create(
            usuario=cls.apoderada, correo="apoderada@example.com", verificado_por=cls.tesorero,
        )
        cls.jugador = Jugador.objects.create(
            rut="11111111-1", nombres="Tomás", apellidos="Morales",
            fecha_nacimiento=date(2012, 5, 1), rama="VARONES", estado="ACTIVO",
        )
        ApoderadoJugador.objects.create(
            apoderado=apoderado, jugador=cls.jugador, parentesco="Madre",
            es_principal=True, puede_gestionar=True, activo=True,
        )

    def cuota(self, mes, estado=Cuota.Estado.PAGADA):
        return Cuota.objects.create(
            jugador=self.jugador, concepto="Mensualidad", periodo=date(2026, mes, 1),
            monto=Decimal("20000"), fecha_vencimiento=date(2026, mes, 10), estado=estado,
        )

    def pago(self, mes, **extra):
        cuota = self.cuota(mes)
        datos = {"usuario": self.tesorero, "monto": cuota.monto, "estado": Pago.Estado.CONFIRMADO,
                 "fecha_transaccion": timezone.make_aware(timezone.datetime(2026, mes, 8, 18, 30))}
        datos.update(extra)
        return Pago.objects.create(cuota=cuota, **datos)


class AvisosCobranzaPorMedioTests(BaseInterfazFinanzas):
    def setUp(self):
        self.client.force_login(self.tesorero)
        self.url = reverse("finanzas:cobranza_jugador", query={"jugador": self.jugador.pk})

    def avisar(self, medio):
        return self.client.post(self.url, {
            "fecha_aviso": timezone.localdate().isoformat(),
            "medio": medio,
            "usuario_destinatario": self.apoderada.pk,
            "detalle": "Recordatorio de cuotas vencidas",
            "clave_registro": str(uuid4()),
        }, follow=True)

    @override_settings(MAILERS=SMTP)
    @patch("finanzas.services.send_mail", return_value=1)
    def test_whatsapp_llamada_y_presencial_solo_registran_sin_correo(self, enviar):
        for medio in ("WhatsApp", "Llamada telefónica", "Comunicación presencial"):
            respuesta = self.avisar(medio)
            self.assertContains(respuesta, "no se envió correo")
        enviar.assert_not_called()
        self.assertEqual(AvisoCobranza.objects.count(), 3)
        self.assertFalse(NotificacionFinanciera.objects.exists())
        self.assertContains(self.client.get(self.url + "&vista=historial"), "Sin correo (solo registro)", count=3)

    @override_settings(MAILERS=SMTP)
    @patch("finanzas.services.send_mail", return_value=1)
    def test_correo_electronico_envia_y_el_historial_lo_indica(self, enviar):
        respuesta = self.avisar("Correo electrónico")
        enviar.assert_called_once()
        self.assertContains(respuesta, "aceptó el envío a apoderada@example.com")
        self.assertContains(self.client.get(self.url + "&vista=historial"), "Aceptado por el servidor SMTP; entrega no confirmada")

    def test_formulario_explica_que_medio_envia_correo(self):
        respuesta = self.client.get(self.url)
        self.assertContains(respuesta, "data-ayuda-medio")
        self.assertContains(respuesta, "Registrar aviso</button>")


class MovimientosTesoreriaTests(BaseInterfazFinanzas):
    def setUp(self):
        self.client.force_login(self.tesorero)
        self.transferencia = self.pago(9, medio_pago=Pago.MedioPago.TRANSFERENCIA, referencia="TRX-884512")
        self.efectivo = self.pago(10, medio_pago=Pago.MedioPago.EFECTIVO)
        self.webpay = self.pago(
            8, medio_pago=Pago.MedioPago.WEBPAY, usuario=self.apoderada,
            tipo_pago_tarjeta="VC", cuotas_tarjeta=3, codigo_autorizacion="5541",
        )

    def test_tabla_muestra_fecha_del_pago_medio_detalle_y_quien_registro(self):
        respuesta = self.client.get(reverse("finanzas:tesoreria"))
        self.assertContains(respuesta, "Medio y detalle")
        self.assertContains(respuesta, "08/09/2026 18:30")
        self.assertContains(respuesta, "N° TRX-884512")
        self.assertContains(respuesta, "Crédito en cuotas · 3 cuotas · Aut. 5541")
        self.assertContains(respuesta, "Registro manual")
        self.assertContains(respuesta, "Pago en línea")
        self.assertContains(respuesta, self.efectivo.orden_compra[:10])

    def test_filtro_por_medio_de_pago_y_conserva_los_otros_filtros(self):
        url = reverse("finanzas:tesoreria")
        respuesta = self.client.get(url, {"medio_mov": "EFECTIVO", "buscar": "Tomás"})
        pagos = list(respuesta.context["ultimos_pagos"])
        self.assertEqual(pagos, [self.efectivo])
        self.assertContains(respuesta, '<input type="hidden" name="buscar" value="Tomás">', html=True)
        # Un medio desconocido se ignora.
        todos = self.client.get(url, {"medio_mov": "BITCOIN"})
        self.assertEqual(len(todos.context["ultimos_pagos"]), 3)
        self.assertEqual(todos.context["filtro_medio"], "")


class HistorialMisCuotasTests(BaseInterfazFinanzas):
    def setUp(self):
        self.client.force_login(self.apoderada)

    def test_historial_en_tabla_con_medio_detalle_y_comprobante(self):
        transferencia = self.pago(9, medio_pago=Pago.MedioPago.TRANSFERENCIA, referencia="TRX-884512")
        self.pago(10, medio_pago=Pago.MedioPago.EFECTIVO)
        self.cuota(12, estado=Cuota.Estado.PENDIENTE)
        respuesta = self.client.get(reverse("finanzas:mis_cuotas"), {"vista": "historial", "anio": "todos"})
        self.assertContains(respuesta, "Pagado el")
        self.assertContains(respuesta, "N° TRX-884512")
        self.assertContains(respuesta, "Pagado en Tesorería")
        self.assertContains(respuesta, reverse("finanzas:comprobante_pago", args=[transferencia.pk]))
        self.assertContains(respuesta, 'Págala en la pestaña Cuotas por pagar.', html=False)
