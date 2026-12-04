"""
RF-012: un intento de Webpay que quedó INICIADO sin token (nunca llegó al
formulario de pago, por ejemplo si el servidor se detuvo a mitad) no deja la
cuota trabada: pasados unos minutos se marca EXPIRADO y se puede registrar
un pago externo o volver a pagar. Un intento reciente se sigue respetando.
"""
from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth.models import Group
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from usuarios.models import Jugador, Usuario

from .models import Cuota, Pago


class IntentoSinTokenTest(TestCase):
    def setUp(self):
        self.tesoreria = Usuario.objects.create_user(rut="17264391-4")
        self.tesoreria.groups.add(Group.objects.get_or_create(name="Tesorería")[0])
        jugador = Jugador.objects.create(
            rut="11111111-1", nombres="Tomas", apellidos="Vergara",
            fecha_nacimiento=date(2012, 5, 10), rama=Jugador.Rama.VARONES,
            estado=Jugador.Estado.ACTIVO, procedencia=Jugador.Procedencia.INDEPENDIENTE,
        )
        self.cuota = Cuota.objects.create(
            jugador=jugador, concepto="Cuota de prueba", periodo=date(2026, 10, 1),
            monto=Decimal("15000"), fecha_vencimiento=date(2026, 10, 31),
            estado=Cuota.Estado.PENDIENTE,
        )
        self.client.force_login(self.tesoreria)
        self.url = reverse("finanzas:registrar_pago_manual", args=[self.cuota.pk])

    def intento_sin_token(self, minutos):
        pago = Pago.objects.create(cuota=self.cuota, usuario=self.tesoreria, monto=self.cuota.monto)
        Pago.objects.filter(pk=pago.pk).update(creado_en=timezone.now() - timedelta(minutes=minutos))
        return pago

    def test_intento_antiguo_sin_token_no_bloquea_el_pago_manual(self):
        trabado = self.intento_sin_token(minutos=10)
        self.client.post(self.url, {"medio_pago": "EFECTIVO", "referencia": ""})
        trabado.refresh_from_db()
        self.cuota.refresh_from_db()
        self.assertEqual(trabado.estado, Pago.Estado.EXPIRADO)
        self.assertEqual(self.cuota.estado, Cuota.Estado.PAGADA)

    def test_intento_reciente_sigue_bloqueando(self):
        reciente = self.intento_sin_token(minutos=1)
        self.client.post(self.url, {"medio_pago": "EFECTIVO", "referencia": ""})
        reciente.refresh_from_db()
        self.cuota.refresh_from_db()
        self.assertEqual(reciente.estado, Pago.Estado.INICIADO)
        self.assertEqual(self.cuota.estado, Cuota.Estado.PENDIENTE)
