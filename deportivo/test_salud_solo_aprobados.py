"""
RF-009: la apoderada solo puede reportar salud de jugadores aprobados por el club.
Un jugador pendiente o rechazado no aparece en el formulario ni se acepta por POST.
"""
from datetime import date

from django.test import TestCase
from django.urls import reverse

from usuarios.models import ApoderadoJugador, Categoria, Jugador

from .models import ReporteLesion
from . import tests as base_tests


class SaludSoloJugadoresAprobadosTest(TestCase):
    # Reutiliza los datos de LesionTest (mamá, Tomás activo, entrenadores).
    setUpTestData = classmethod(base_tests.LesionTest.setUpTestData.__func__)
    datos = base_tests.LesionTest.datos

    def setUp(self):
        # Martín: solicitud enviada por la misma mamá, todavía sin aprobar.
        self.martin = Jugador.objects.create(
            rut="24500004-9", nombres="Martin", apellidos="Vergara",
            fecha_nacimiento=date(2012, 3, 3), rama=Categoria.Rama.VARONES,
            estado=Jugador.Estado.PENDIENTE, categoria_actual=self.u15,
        )
        ApoderadoJugador.objects.create(
            apoderado=self.mama.apoderado, jugador=self.martin, parentesco="MADRE",
        )
        self.client.force_login(self.mama)
        self.url = reverse("deportivo:mis_lesiones")

    def test_pendiente_no_aparece_en_el_formulario(self):
        respuesta = self.client.get(self.url)
        self.assertContains(respuesta, "Tomas")
        self.assertNotContains(respuesta, "Martin")

    def test_pendiente_no_se_acepta_por_post(self):
        self.client.post(self.url, self.datos(jugador_id=self.martin.pk))
        self.assertFalse(ReporteLesion.objects.filter(jugador=self.martin).exists())

    def test_inactivo_si_puede_reportar(self):
        # Un jugador en receso o lesionado sigue siendo del club.
        self.tomas.estado = Jugador.Estado.INACTIVO
        self.tomas.save(update_fields=["estado"])
        self.client.post(self.url, self.datos())
        self.assertTrue(ReporteLesion.objects.filter(jugador=self.tomas).exists())
