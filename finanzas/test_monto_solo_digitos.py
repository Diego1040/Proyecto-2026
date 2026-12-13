from datetime import date
from pathlib import Path

from django.contrib.auth.models import Group
from django.contrib.staticfiles import finders
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from usuarios.models import Jugador, Usuario

from .forms import MONTO_MAXIMO_CUOTA
from .models import Cuota


class MontoSoloDigitosTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.tesorero = Usuario.objects.create_user(rut="12345678-5")
        cls.tesorero.groups.add(Group.objects.create(name="Tesorería"))
        cls.jugador = Jugador.objects.create(
            rut="11111111-1", nombres="Jugador", apellidos="Prueba",
            fecha_nacimiento=date(2010, 5, 1), rama="VARONES", estado="ACTIVO",
            fecha_ingreso=date(2014, 1, 1),
        )

    def setUp(self):
        self.client.force_login(self.tesorero)
        self.url = reverse("finanzas:crear_cuota")
        self.periodo = timezone.localdate().strftime("%Y-%m")

    def enviar(self, monto):
        return self.client.post(self.url, {
            "jugador": self.jugador.pk, "concepto": "Cuota mensual", "periodo": self.periodo,
            "monto": monto, "fecha_vencimiento": self.periodo + "-20",
        })

    def test_tope_es_200000(self):
        self.assertEqual(MONTO_MAXIMO_CUOTA, 200000)

    def test_rechaza_notacion_cientifica_puntos_y_signos(self):
        for monto in ("5e5", "1e3", "1E3", "15.000", "15,000", "+15000", "-15000", "15000.5"):
            with self.subTest(monto=monto):
                respuesta = self.enviar(monto)
                self.assertEqual(respuesta.status_code, 200)
                self.assertContains(respuesta, "Ingresa el monto solo con números, sin puntos ni letras.")
        self.assertFalse(Cuota.objects.exists())

    def test_rechaza_monto_sobre_el_tope(self):
        respuesta = self.enviar("200001")
        self.assertContains(respuesta, "El monto no puede superar $200.000.")
        self.assertFalse(Cuota.objects.exists())

    def test_acepta_monto_en_el_tope(self):
        respuesta = self.enviar("200000")
        self.assertRedirects(respuesta, reverse("finanzas:tesoreria"))
        self.assertEqual(Cuota.objects.get().monto, 200000)

    def test_pagina_bloquea_caracteres_no_numericos(self):
        pagina = self.client.get(self.url).content.decode()
        self.assertIn('max="200000"', pagina)
        self.assertIn('js/crear-cuota.js', pagina)
        script = Path(finders.find("js/crear-cuota.js")).read_text(encoding="utf-8")
        self.assertIn('monto.addEventListener("keydown"', script)
        self.assertIn('monto.addEventListener("paste"', script)
