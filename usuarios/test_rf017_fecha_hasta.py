from datetime import date

from django.contrib.auth.models import Group
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from finanzas.services import jugadores_con_cobertura_mensual
from .models import Jugador, PeriodoInactividad, Usuario


class RF017FechaHastaTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        grupo = Group.objects.create(name="Administración")
        call_command("configurar_inactividad", verbosity=0)
        cls.admin = Usuario.objects.create_user(rut="11111111-1")
        cls.admin.groups.add(grupo)
        cls.jugador = Jugador.objects.create(
            rut="22222222-2", nombres="Jugador", apellidos="RF017",
            fecha_nacimiento=date(2012, 1, 1), rama=Jugador.Rama.DAMAS,
            estado=Jugador.Estado.ACTIVO,
        )
        cls.url = reverse("inactividad_jugador", args=[cls.jugador.pk])

    def setUp(self):
        self.client.force_login(self.admin)
        self.alta = {
            "accion": "registrar", "revision": "0", "motivo": "LESION",
            "fecha_inicio": "2026-06-06", "fecha_hasta": "2026-06-15",
            "observaciones": "Inactividad de prueba RF017",
        }

    def test_guarda_fecha_hasta_y_no_reactiva_automaticamente_ni_reanuda_cobro(self):
        respuesta = self.client.post(self.url, self.alta)
        self.assertRedirects(respuesta, self.url)
        periodo = PeriodoInactividad.objects.get(jugador=self.jugador)
        self.assertEqual(periodo.fecha_hasta, date(2026, 6, 15))
        self.jugador.refresh_from_db()
        self.assertEqual(self.jugador.estado, Jugador.Estado.INACTIVO)

        # La fecha estimada ya pasó, pero el período sigue abierto y congela cuotas.
        cobertura = jugadores_con_cobertura_mensual(date(2026, 7, 1)).get(pk=self.jugador.pk)
        self.assertTrue(cobertura.tiene_inactividad_en_periodo)

        respuesta = self.client.post(self.url, {
            "accion": "reincorporar", "periodo": periodo.pk,
            "fecha_reactivacion": "2026-06-16",
        })
        self.assertRedirects(respuesta, self.url)
        self.jugador.refresh_from_db()
        periodo.refresh_from_db()
        self.assertEqual(self.jugador.estado, Jugador.Estado.ACTIVO)
        self.assertEqual(periodo.fecha_hasta, date(2026, 6, 15))
        cobertura = jugadores_con_cobertura_mensual(date(2026, 7, 1)).get(pk=self.jugador.pk)
        self.assertFalse(cobertura.tiene_inactividad_en_periodo)

    def test_rechaza_fecha_hasta_anterior_al_inicio(self):
        respuesta = self.client.post(self.url, {**self.alta, "fecha_hasta": "2026-06-05"})
        self.assertIn("fecha_hasta", respuesta.context["form"].errors)
        self.assertFalse(PeriodoInactividad.objects.filter(jugador=self.jugador).exists())

    def test_fecha_hasta_se_muestra_en_la_ficha(self):
        self.client.post(self.url, self.alta)
        respuesta = self.client.get(self.url)
        self.assertContains(respuesta, "Fecha hasta (estimada)")
        self.assertContains(respuesta, "15/06/2026")
