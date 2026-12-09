"""
RF-009: solo el entrenador de la categoría valida o rechaza un reporte de salud.
Un usuario que además es Administración puede ver todos los reportes, pero no
decidir sobre los de categorías que no dirige.
"""
from django.contrib.auth.models import Group
from django.urls import reverse
from django.utils import timezone
from django.test import TestCase

from usuarios.models import Usuario

from .models import PerfilEntrenador, ReporteLesion
from . import tests as base_tests


class PermisoValidarSaludTest(TestCase):
    # Datos de LesionTest: Tomás en U15 (de este entrenador) y Sofía en U13 (ajena)
    setUpTestData = classmethod(base_tests.LesionTest.setUpTestData.__func__)

    def setUp(self):
        self.mixto = Usuario.objects.create_user(rut="44444444-4")
        self.mixto.groups.add(Group.objects.get_or_create(name="Entrenador")[0])
        self.mixto.groups.add(Group.objects.get_or_create(name="Administración")[0])
        PerfilEntrenador.objects.create(usuario=self.mixto).categorias.add(self.u15)
        hoy = timezone.localdate()
        self.propio = ReporteLesion.objects.create(
            jugador=self.tomas, tipo=ReporteLesion.Tipo.values[0], descripcion="Reposo",
            fecha_inicio=hoy, reportado_por=self.mama,
        )
        self.ajeno = ReporteLesion.objects.create(
            jugador=self.sofia, tipo=ReporteLesion.Tipo.values[0], descripcion="Reposo",
            fecha_inicio=hoy, reportado_por=self.mama,
        )
        self.client.force_login(self.mixto)
        self.url = reverse("deportivo:revisar_lesiones")

    def test_ve_ambos_pero_solo_decide_sobre_su_categoria(self):
        respuesta = self.client.get(self.url)
        self.assertContains(respuesta, "Tomas")
        self.assertContains(respuesta, "Sofia")
        self.assertContains(respuesta, f'name="reporte_id" value="{self.propio.pk}"')
        self.assertNotContains(respuesta, f'name="reporte_id" value="{self.ajeno.pk}"')
        self.assertContains(respuesta, "Solo el entrenador de")

    def test_contador_salud_solo_cuenta_reportes_que_el_entrenador_puede_validar(self):
        indicador = 'aria-label="1 por revisar"'
        for usuario in (self.entrenador, self.mixto):
            with self.subTest(usuario=usuario.pk):
                self.client.force_login(usuario)
                self.assertContains(self.client.get(self.url), indicador)

        self.client.post(self.url, {"reporte_id": self.propio.pk, "decision": "VALIDADO"})
        self.assertNotContains(self.client.get(self.url), ' por revisar"')

        self.client.force_login(self.mama)
        panel = self.client.get(reverse("panel"))
        self.assertNotContains(panel, indicador)
        self.assertEqual(panel.context["reportes_salud_menu_total"], 0)

    def test_no_puede_validar_categoria_ajena_por_post(self):
        self.client.post(self.url, {"reporte_id": self.ajeno.pk, "decision": "VALIDADO"})
        self.ajeno.refresh_from_db()
        self.assertEqual(self.ajeno.estado, ReporteLesion.Estado.PENDIENTE)

    def test_si_valida_su_propia_categoria(self):
        self.client.post(self.url, {"reporte_id": self.propio.pk, "decision": "VALIDADO"})
        self.propio.refresh_from_db()
        self.assertEqual(self.propio.estado, ReporteLesion.Estado.VALIDADO)
