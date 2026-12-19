from datetime import timedelta
from unittest.mock import Mock, patch

from django.contrib.auth.models import Group, Permission
from django.core.exceptions import ValidationError
from django.db import transaction
from django.test import RequestFactory, TestCase
from django.urls import reverse
from django.utils import timezone

from .models import Jugador, PeriodoInactividad, Usuario
from .views_gestion_usuarios import _aplicar_estado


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

    def _cambiar_estado(self, datos):
        # La operación deportiva se conserva, aunque la ruta de F.1 ya no
        # permite gestionarla para una cuenta que solo tiene ficha de jugador.
        solicitud = RequestFactory().post(self.url, datos)
        solicitud.user = self.admin
        solicitud._messages = Mock()
        with transaction.atomic():
            _aplicar_estado(solicitud, self.cuenta, datos["accion"])

    def test_cuenta_de_jugador_no_es_accesible_en_gestion_institucional(self):
        self.assertEqual(self.client.get(self.detalle).status_code, 404)
        self.assertEqual(self.client.post(self.url, self.datos).status_code, 404)
        self.cuenta.refresh_from_db()
        self.assertTrue(self.cuenta.is_active)
        self.assertFalse(PeriodoInactividad.objects.filter(jugador=self.jugador).exists())

    def test_inhabilitar_cuenta_crea_periodo_y_pasa_jugador_a_inactivo(self):
        self._cambiar_estado(self.datos)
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
        with self.assertRaises(ValidationError):
            self._cambiar_estado(datos)
        self.cuenta.refresh_from_db()
        self.assertTrue(self.cuenta.is_active)
        self.assertFalse(PeriodoInactividad.objects.filter(jugador=self.jugador).exists())

    def test_reactivar_cuenta_cierra_periodo_y_reanuda_estado_del_jugador(self):
        self._cambiar_estado(self.datos)
        self._cambiar_estado({"accion": "reactivar"})
        self.cuenta.refresh_from_db()
        self.jugador.refresh_from_db()
        periodo = PeriodoInactividad.objects.get(jugador=self.jugador)
        self.assertTrue(self.cuenta.is_active)
        self.assertEqual(self.jugador.estado, Jugador.Estado.ACTIVO)
        self.assertEqual(periodo.fecha_reactivacion, self.hoy)
        self.assertEqual(periodo.reactivado_por, self.admin)

    def test_reactivar_cuenta_no_cierra_periodo_abierto_desde_gestion_deportiva(self):
        periodo = PeriodoInactividad.objects.create(
            jugador=self.jugador,
            motivo=PeriodoInactividad.Motivo.LESION,
            fecha_inicio=self.hoy - timedelta(days=5),
            fecha_hasta=self.hoy + timedelta(days=30),
            registrado_por=self.admin,
        )
        self.cuenta.is_active = False
        self.cuenta.save(update_fields=["is_active", "updated_at"])
        self._cambiar_estado({"accion": "reactivar"})
        self.cuenta.refresh_from_db()
        self.jugador.refresh_from_db()
        periodo.refresh_from_db()
        self.assertTrue(self.cuenta.is_active)
        self.assertEqual(self.jugador.estado, Jugador.Estado.INACTIVO)
        self.assertIsNone(periodo.fecha_reactivacion)

    def test_periodo_historico_creado_desde_cuenta_conserva_reactivacion(self):
        periodo = PeriodoInactividad.objects.create(
            jugador=self.jugador, motivo=PeriodoInactividad.Motivo.VIAJE, fecha_inicio=self.hoy,
            registrado_por=self.admin, observaciones="Inactividad registrada desde el detalle de cuenta.",
        )
        self.cuenta.is_active = False
        self.cuenta.save(update_fields=["is_active", "updated_at"])
        self._cambiar_estado({"accion": "reactivar"})
        periodo.refresh_from_db()
        self.assertEqual(periodo.fecha_reactivacion, self.hoy)

    def test_fallo_de_auditoria_revierte_periodo_y_estado_deportivo(self):
        with patch("usuarios.views_gestion_usuarios.registrar_auditoria", side_effect=RuntimeError("Prueba")):
            with self.assertRaises(RuntimeError):
                self._cambiar_estado(self.datos)
        self.cuenta.refresh_from_db()
        self.jugador.refresh_from_db()
        self.assertTrue(self.cuenta.is_active)
        self.assertEqual(self.jugador.estado, Jugador.Estado.ACTIVO)
        self.assertFalse(PeriodoInactividad.objects.filter(jugador=self.jugador).exists())

    def test_cuenta_sin_perfil_jugador_conserva_inactivacion_simple(self):
        self.jugador.delete()
        self.cuenta.groups.add(Group.objects.create(name="Secretaría"))
        respuesta = self.client.post(self.url, {"accion": "inactivar"})
        self.assertRedirects(respuesta, self.detalle)
        self.cuenta.refresh_from_db()
        self.assertFalse(self.cuenta.is_active)
        self.assertFalse(PeriodoInactividad.objects.exists())
