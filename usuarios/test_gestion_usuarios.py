from django.contrib.auth.models import Group, Permission
from django.test import TestCase
from django.urls import reverse

from .models import Usuario


class GestionUsuariosConsultaTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.administrador = Usuario.objects.create_user(
            rut="12345678-5",
            password="ClaveSegura.123",
            email="admin@ayllubasket.cl",
            first_name="Admin",
            last_name="Prueba",
        )
        cls.cuenta_inactiva = Usuario.objects.create_user(
            rut="20347119-K",
            password="ClaveSegura.123",
            email="inactiva@ayllubasket.cl",
            is_active=False,
        )
        cls.cuenta_sin_permiso = Usuario.objects.create_user(
            rut="11111111-1",
            password="ClaveSegura.123",
            email="sinpermiso@ayllubasket.cl",
        )
        cls.grupo_administracion = Group.objects.create(name="Administración")
        permiso = Permission.objects.get(
            content_type__app_label="usuarios",
            content_type__model="usuario",
            codename="view_usuario",
        )
        permiso_estado = Permission.objects.get(
            content_type__app_label="usuarios",
            content_type__model="usuario",
            codename="gestionar_estado_usuario",
        )
        cls.grupo_administracion.permissions.add(permiso, permiso_estado)
        cls.administrador.groups.add(cls.grupo_administracion)

    def test_usuario_no_autenticado_debe_iniciar_sesion(self):
        respuesta = self.client.get(reverse("gestion_usuarios"))
        self.assertEqual(respuesta.status_code, 302)

    def test_usuario_sin_permiso_no_puede_ver_el_listado(self):
        self.client.force_login(self.cuenta_sin_permiso)
        respuesta = self.client.get(reverse("gestion_usuarios"))
        self.assertEqual(respuesta.status_code, 403)

    def test_administracion_puede_ver_todas_las_cuentas(self):
        self.client.force_login(self.administrador)
        respuesta = self.client.get(reverse("gestion_usuarios"))
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "12345678-5")
        self.assertContains(respuesta, "20347119-K")
        self.assertContains(respuesta, "Sin perfil asociado")

    def test_busqueda_por_rut_filtra_las_cuentas(self):
        self.client.force_login(self.administrador)
        respuesta = self.client.get(
            reverse("gestion_usuarios"),
            {"q": "20347119-K"},
        )
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "20347119-K")
        self.assertNotContains(respuesta, "12345678-5")

    def test_filtro_de_estado_muestra_cuentas_inactivas(self):
        self.client.force_login(self.administrador)
        respuesta = self.client.get(
            reverse("gestion_usuarios"),
            {"estado": "inactiva"},
        )
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "20347119-K")
        self.assertNotContains(respuesta, "12345678-5")
        self.assertNotContains(respuesta, "11111111-1")

    def test_administracion_puede_consultar_detalle_sin_modificarlo(self):
        self.client.force_login(self.administrador)
        respuesta = self.client.get(
            reverse("detalle_usuario", args=[self.cuenta_inactiva.pk])
        )
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "20347119-K")
        self.assertContains(respuesta, "Inactiva")

    def test_administracion_puede_inactivar_cuenta_sin_eliminarla(self):
        cuenta = Usuario.objects.create_user(
            rut="22222222-2", password="ClaveSegura.123", is_active=True,
        )
        self.client.force_login(self.administrador)
        respuesta = self.client.post(
            reverse("cambiar_estado_usuario", args=[cuenta.pk]),
            {"accion": "inactivar"},
        )
        self.assertRedirects(respuesta, reverse("detalle_usuario", args=[cuenta.pk]))
        cuenta.refresh_from_db()
        self.assertFalse(cuenta.is_active)
        self.assertTrue(Usuario.objects.filter(pk=cuenta.pk).exists())

    def test_administracion_puede_reactivar_cuenta_con_contrasena_utilizable(self):
        self.client.force_login(self.administrador)
        respuesta = self.client.post(
            reverse("cambiar_estado_usuario", args=[self.cuenta_inactiva.pk]),
            {"accion": "reactivar"},
        )
        self.assertRedirects(
            respuesta, reverse("detalle_usuario", args=[self.cuenta_inactiva.pk])
        )
        self.cuenta_inactiva.refresh_from_db()
        self.assertTrue(self.cuenta_inactiva.is_active)

    def test_cuenta_pendiente_sin_contrasena_no_se_puede_reactivar(self):
        pendiente = Usuario.objects.create_user(
            rut="22222222-2", is_active=False,
        )
        self.client.force_login(self.administrador)
        self.client.post(
            reverse("cambiar_estado_usuario", args=[pendiente.pk]),
            {"accion": "reactivar"},
        )
        pendiente.refresh_from_db()
        self.assertFalse(pendiente.is_active)

    def test_administracion_no_puede_inactivar_su_propia_cuenta(self):
        self.client.force_login(self.administrador)
        self.client.post(
            reverse("cambiar_estado_usuario", args=[self.administrador.pk]),
            {"accion": "inactivar"},
        )
        self.administrador.refresh_from_db()
        self.assertTrue(self.administrador.is_active)

    def test_no_se_puede_inactivar_la_ultima_cuenta_de_administracion(self):
        superusuario = Usuario.objects.create_superuser(
            rut="22222222-2", password="ClaveSegura.123",
        )
        self.client.force_login(superusuario)
        respuesta = self.client.post(
            reverse("cambiar_estado_usuario", args=[self.administrador.pk]),
            {"accion": "inactivar"},
        )
        self.assertRedirects(
            respuesta, reverse("detalle_usuario", args=[self.administrador.pk])
        )
        self.administrador.refresh_from_db()
        self.assertTrue(self.administrador.is_active)

    def test_administracion_no_puede_inactivar_otra_cuenta_del_rol_administracion(self):
        otro_administrador = Usuario.objects.create_user(
            rut="22222222-2",
            password="ClaveSegura.123",
            is_active=True,
        )
        otro_administrador.groups.add(self.grupo_administracion)
        self.client.force_login(self.administrador)

        detalle = self.client.get(
            reverse("detalle_usuario", args=[otro_administrador.pk])
        )
        self.assertEqual(detalle.status_code, 200)
        self.assertContains(
            detalle,
            "No puedes inactivar una cuenta que tenga el rol Administración.",
        )
        self.assertNotContains(detalle, 'name="accion" value="inactivar"')

        respuesta = self.client.post(
            reverse("cambiar_estado_usuario", args=[otro_administrador.pk]),
            {"accion": "inactivar"},
            follow=True,
        )
        self.assertRedirects(
            respuesta,
            reverse("detalle_usuario", args=[otro_administrador.pk]),
        )
        self.assertContains(
            respuesta,
            "No puedes inactivar una cuenta que tenga el rol Administración.",
        )
        otro_administrador.refresh_from_db()
        self.assertTrue(otro_administrador.is_active)

    def test_usuario_sin_permiso_no_puede_cambiar_estado(self):
        self.client.force_login(self.cuenta_sin_permiso)
        respuesta = self.client.post(
            reverse("cambiar_estado_usuario", args=[self.cuenta_inactiva.pk]),
            {"accion": "reactivar"},
        )
        self.assertEqual(respuesta.status_code, 403)
        self.cuenta_inactiva.refresh_from_db()
        self.assertFalse(self.cuenta_inactiva.is_active)

    def test_cambiar_estado_rechaza_metodo_get(self):
        self.client.force_login(self.administrador)
        respuesta = self.client.get(
            reverse("cambiar_estado_usuario", args=[self.cuenta_inactiva.pk])
        )
        self.assertEqual(respuesta.status_code, 405)
