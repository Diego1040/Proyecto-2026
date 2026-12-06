from datetime import timedelta

from django.contrib.auth.models import Group, Permission
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from .models import Jugador, PeriodoInactividad, Usuario


class RF017InactivacionDesdeCuentaTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = Usuario.objects.create_user(
            rut="12345678-5", password="ClaveSegura.123", first_name="Admin", last_name="Prueba"
        )
        grupo = Group.objects.create(name="Administración")
        permisos = Permission.objects.filter(
            content_type__app_label="usuarios",
            codename__in=("view_usuario", "gestionar_estado_usuario"),
        )
        grupo.permissions.add(*permisos)
        cls.admin.groups.add(grupo)

    def setUp(self):
        self.client.force_login(self.admin)
        hoy = timezone.localdate()
        self.cuenta = Usuario.objects.create_user(
            rut="22222222-2", password="ClaveSegura.123", first_name="Jugador", last_name="Prueba"
        )
        self.jugador = Jugador.objects.create(
            usuario=self.cuenta,
            rut="22222222-2",
            nombres="Jugador",
            apellidos="Prueba",
            fecha_nacimiento=hoy.replace(year=hoy.year - 12),
            rama=Jugador.Rama.DAMAS,
            estado=Jugador.Estado.ACTIVO,
        )
        self.url = reverse("cambiar_estado_usuario", args=[self.cuenta.pk])
        self.detalle = reverse("detalle_usuario", args=[self.cuenta.pk])
        self.hoy = hoy
        self.datos = {
            "accion": "inactivar",
            "motivo": PeriodoInactividad.Motivo.LESION,
            "fecha_inicio": hoy.isoformat(),
            "fecha_hasta": (hoy + timedelta(days=30)).isoformat(),
        }

    def test_modal_de_detalle_muestra_desde_hasta_y_motivo_para_jugador(self):
        respuesta = self.client.get(self.detalle)
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "Hasta (fecha estimada)")
        self.assertContains(respuesta, "Motivo de la inactividad")
        self.assertContains(respuesta, 'name="fecha_inicio"')

    def test_inhabilitar_cuenta_crea_periodo_y_pasa_jugador_a_inactivo(self):
        respuesta = self.client.post(self.url, self.datos)
        self.assertRedirects(respuesta, self.detalle)
        self.cuenta.refresh_from_db()
        self.jugador.refresh_from_db()
        periodo = PeriodoInactividad.objects.get(jugador=self.jugador)
        self.assertFalse(self.cuenta.is_active)
        self.assertEqual(self.jugador.estado, Jugador.Estado.INACTIVO)
        self.assertEqual(periodo.fecha_inicio, self.hoy)
        self.assertEqual(periodo.fecha_hasta, self.hoy + timedelta(days=30))
        self.assertEqual(periodo.registrado_por, self.admin)
        self.assertIsNone(periodo.fecha_reactivacion)

    def test_fecha_hasta_anterior_al_inicio_no_inhabilita_ni_crea_periodo(self):
        datos = {**self.datos, "fecha_hasta": (self.hoy - timedelta(days=1)).isoformat()}
        self.client.post(self.url, datos)
        self.cuenta.refresh_from_db()
        self.assertTrue(self.cuenta.is_active)
        self.assertFalse(PeriodoInactividad.objects.filter(jugador=self.jugador).exists())

    def test_reactivar_cuenta_cierra_periodo_y_reanuda_estado_del_jugador(self):
        PeriodoInactividad.objects.create(
            jugador=self.jugador,
            motivo=PeriodoInactividad.Motivo.LESION,
            fecha_inicio=self.hoy - timedelta(days=5),
            fecha_hasta=self.hoy + timedelta(days=30),
            registrado_por=self.admin,
        )
        self.cuenta.is_active = False
        self.cuenta.save(update_fields=["is_active", "updated_at"])
        respuesta = self.client.post(self.url, {"accion": "reactivar"})
        self.assertRedirects(respuesta, self.detalle)
        self.cuenta.refresh_from_db()
        self.jugador.refresh_from_db()
        periodo = PeriodoInactividad.objects.get(jugador=self.jugador)
        self.assertTrue(self.cuenta.is_active)
        self.assertEqual(self.jugador.estado, Jugador.Estado.ACTIVO)
        self.assertEqual(periodo.fecha_reactivacion, self.hoy)
        self.assertEqual(periodo.reactivado_por, self.admin)

    def test_cuenta_sin_perfil_jugador_conserva_inactivacion_simple(self):
        self.jugador.delete()
        respuesta = self.client.post(self.url, {"accion": "inactivar"})
        self.assertRedirects(respuesta, self.detalle)
        self.cuenta.refresh_from_db()
        self.assertFalse(self.cuenta.is_active)
        self.assertFalse(PeriodoInactividad.objects.exists())