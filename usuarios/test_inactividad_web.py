from datetime import date

from django.contrib.auth.models import Group, Permission
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from .models import Jugador, PeriodoInactividad, Usuario


class InactividadWebTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        grupo = Group.objects.create(name="Administración")
        call_command("configurar_inactividad")
        cls.admin = Usuario.objects.create_user(rut="11111111-1")
        cls.admin.groups.add(grupo)
        cls.lector = Usuario.objects.create_user(rut="22222222-2")
        cls.lector.user_permissions.add(Permission.objects.get(codename="view_periodoinactividad"))
        cls.jugador = Jugador.objects.create(rut="33333333-3", nombres="Alma", apellidos="Demo",
            fecha_nacimiento=date(2012, 1, 1), rama="DAMAS", estado="ACTIVO")
        cls.url = reverse("inactividad_jugador", args=[cls.jugador.pk])
        cls.lista = reverse("gestion_inactividad")

    def setUp(self):
        self.client.force_login(self.admin)
        self.alta = dict(accion="registrar", motivo="LESION", fecha_inicio="2021-03-01", observaciones="Receso de prueba")

    def test_panel_busqueda_y_ciclo_completo(self):
        self.assertContains(self.client.get(reverse("panel")), self.lista)
        for q in ("Alma Demo", "33.333.333-3"):
            self.assertContains(self.client.get(self.lista, {"q": q}), self.url)
        self.assertNotContains(self.client.get(self.lista, {"q": "Otro"}), self.url)
        self.assertRedirects(self.client.post(self.url, self.alta), self.url)
        periodo = PeriodoInactividad.objects.get()
        self.assertEqual(periodo.registrado_por, self.admin)
        self.jugador.refresh_from_db()
        self.assertEqual(self.jugador.estado, "INACTIVO")
        cierre = dict(accion="reincorporar", periodo=periodo.pk, fecha_reactivacion="2021-03-04")
        self.assertRedirects(self.client.post(self.url, cierre), self.url)
        periodo.refresh_from_db()
        self.jugador.refresh_from_db()
        self.assertEqual((periodo.reactivado_por, periodo.fecha_reactivacion), (self.admin, date(2021, 3, 4)))
        self.assertEqual(self.jugador.estado, "ACTIVO")
        self.assertContains(self.client.get(self.url), "Receso de prueba")
        self.assertContains(self.client.post(self.url, cierre), "El período cambió")
        self.assertContains(self.client.post(self.url, self.alta), "superpone")
        self.assertEqual(PeriodoInactividad.objects.count(), 1)

    def test_fechas_invalidas_con_error_de_campo(self):
        respuesta = self.client.post(self.url, {**self.alta, "fecha_inicio": "1000-01-01"})
        self.assertIn("fecha_inicio", respuesta.context["form"].errors)
        self.assertFalse(PeriodoInactividad.objects.exists())
        self.client.post(self.url, self.alta)
        periodo = PeriodoInactividad.objects.get()
        for fecha in ("2021-02-28", "3000-01-01"):
            respuesta = self.client.post(self.url, {"accion": "reincorporar", "periodo": periodo.pk, "fecha_reactivacion": fecha})
            self.assertIn("fecha_reactivacion", respuesta.context["form"].errors)
        periodo.refresh_from_db()
        self.assertIsNone(periodo.fecha_reactivacion)

    def test_consulta_no_concede_escritura_y_alta_no_concede_cierre(self):
        self.client.force_login(self.lector)
        self.assertContains(self.client.get(self.url), "Historial")
        self.assertEqual(self.client.post(self.url, self.alta).status_code, 403)
        self.lector.user_permissions.add(Permission.objects.get(codename="add_periodoinactividad"))
        self.client.post(self.url, {**self.alta, "registrado_por": self.admin.pk})
        periodo = PeriodoInactividad.objects.get()
        self.assertEqual(periodo.registrado_por, self.lector)
        self.assertEqual(self.client.post(self.url, {"accion": "reincorporar", "periodo": periodo.pk,
                                                   "fecha_reactivacion": "2021-03-05"}).status_code, 403)

    def test_urls_directas_y_jugador_pendiente(self):
        self.client.logout()
        self.assertEqual(self.client.get(self.lista).status_code, 302)
        self.lector.user_permissions.clear()
        self.client.force_login(self.lector)
        self.assertEqual(self.client.get(self.lista).status_code, 403)
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.assertEqual(self.client.post(self.url, self.alta).status_code, 403)
        self.client.force_login(self.admin)
        Jugador.objects.filter(pk=self.jugador.pk).update(estado="PENDIENTE")
        self.assertNotContains(self.client.get(self.lista), self.url)
        self.assertEqual(self.client.post(self.url, self.alta).status_code, 404)
