"""
RF-013 (revisión del 4 de diciembre):
- La búsqueda de Tesorería acepta nombre completo ("Tomas Vergara") y RUT.
- Si el pago manual tiene un error, se vuelve a la misma cuota con lo escrito
  y con los filtros que se estaban usando.
- El mensaje de éxito muestra el monto en formato chileno ($15.000).
"""
from datetime import date
from decimal import Decimal
from urllib.parse import parse_qs, urlparse

from django.contrib.auth.models import Group
from django.contrib.messages import get_messages
from django.test import TestCase
from django.urls import reverse

from usuarios.models import Jugador, Usuario

from .models import Cuota


class TesoreriaBusquedaYPagoTest(TestCase):
    def setUp(self):
        self.tesoreria = Usuario.objects.create_user(rut="17264391-4")
        self.tesoreria.groups.add(Group.objects.get_or_create(name="Tesorería")[0])
        self.tomas = Jugador.objects.create(
            rut="11111111-1", nombres="Tomas", apellidos="Vergara Soto",
            fecha_nacimiento=date(2012, 5, 10), rama=Jugador.Rama.VARONES,
            estado=Jugador.Estado.ACTIVO, procedencia=Jugador.Procedencia.INDEPENDIENTE,
        )
        ana = Jugador.objects.create(
            rut="22222222-2", nombres="Ana", apellidos="Rojas",
            fecha_nacimiento=date(2012, 5, 10), rama=Jugador.Rama.DAMAS,
            estado=Jugador.Estado.ACTIVO, procedencia=Jugador.Procedencia.INDEPENDIENTE,
        )
        self.cuota = Cuota.objects.create(
            jugador=self.tomas, concepto="Cuota de prueba", periodo=date(2026, 10, 1),
            monto=Decimal("15000"), fecha_vencimiento=date(2026, 10, 31), estado=Cuota.Estado.PENDIENTE,
        )
        Cuota.objects.create(
            jugador=ana, concepto="Cuota de prueba", periodo=date(2026, 10, 1),
            monto=Decimal("15000"), fecha_vencimiento=date(2026, 10, 31), estado=Cuota.Estado.PENDIENTE,
        )
        self.client.force_login(self.tesoreria)

    def test_busqueda_por_nombre_completo_y_rut(self):
        url = reverse("finanzas:tesoreria")
        respuesta = self.client.get(url, {"buscar": "Tomas Vergara"})
        self.assertContains(respuesta, "Tomas Vergara Soto")
        self.assertNotContains(respuesta, "Ana Rojas")
        respuesta = self.client.get(url, {"buscar": "222222222"})
        self.assertContains(respuesta, "Ana Rojas")
        self.assertNotContains(respuesta, "Tomas Vergara")

    def test_error_vuelve_a_la_cuota_con_lo_escrito_y_los_filtros(self):
        respuesta = self.client.post(
            reverse("finanzas:registrar_pago_manual", args=[self.cuota.pk]),
            {"medio_pago": "TRANSFERENCIA", "referencia": "", "volver_buscar": "Vergara"},
        )
        destino = urlparse(respuesta.url)
        consulta = parse_qs(destino.query)
        self.assertEqual(consulta["buscar"], ["Vergara"])
        self.assertEqual(consulta["abrir"], [str(self.cuota.pk)])
        self.assertEqual(consulta["medio"], ["TRANSFERENCIA"])
        self.assertEqual(destino.fragment, f"cuota-{self.cuota.pk}")
        pantalla = self.client.get(f"{destino.path}?{destino.query}")
        self.assertContains(pantalla, f'id="f{self.cuota.pk}" data-pago-manual')
        self.assertContains(pantalla, '<option value="TRANSFERENCIA" selected>')
        self.cuota.refresh_from_db()
        self.assertEqual(self.cuota.estado, Cuota.Estado.PENDIENTE)

    def test_exito_con_monto_en_formato_chileno(self):
        respuesta = self.client.post(
            reverse("finanzas:registrar_pago_manual", args=[self.cuota.pk]),
            {"medio_pago": "TRANSFERENCIA", "referencia": "TRX-1"},
        )
        mensajes = [str(m) for m in get_messages(respuesta.wsgi_request)]
        self.assertIn("Pago manual de $15.000 registrado correctamente.", mensajes)
