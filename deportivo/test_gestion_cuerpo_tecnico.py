from datetime import timedelta

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core import mail
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from usuarios.models import Categoria
from .models import AsignacionCuerpoTecnico, InvitacionCuerpoTecnico, PerfilEntrenador

Usuario = get_user_model()


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class GestionCuerpoTecnicoTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("cargar_categorias", verbosity=0)
        cls.admin_group, _ = Group.objects.get_or_create(name="Administración")
        cls.trainer_group, _ = Group.objects.get_or_create(name="Entrenador")
        cls.u7 = Categoria.objects.get(nombre="U7 Mixto")
        cls.u9 = Categoria.objects.get(nombre="U9 Mixto")
        cls.u13v = Categoria.objects.get(nombre="U13 Varones")

    def setUp(self):
        self.admin = Usuario.objects.create_user(rut="33333333-3", password="Ayllu.Admin2026!")
        self.admin.groups.add(self.admin_group)
        self.client.force_login(self.admin)

    def test_formulario_creacion_muestra_campo_rut(self):
        respuesta = self.client.get(reverse("deportivo:crear_cuerpo_tecnico"))
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, 'name="rut"')
        self.assertContains(respuesta, "RUT")

    def payload(self, **changes):
        data = {
            "rut": "17888999-0",
            "first_name": "Joaquin",
            "last_name": "Entrenador",
            "email": "joaquin@example.com",
            "telefono": "+56 9 1234 5678",
            "categorias": [str(self.u7.pk), str(self.u9.pk)],
            f"funcion_{self.u7.pk}": "ENTRENADOR_PRINCIPAL",
            f"funcion_{self.u9.pk}": "ASISTENTE",
        }
        data.update(changes)
        return data

    def test_administracion_crea_cuenta_nueva_y_envia_invitacion(self):
        respuesta = self.client.post(reverse("deportivo:crear_cuerpo_tecnico"), self.payload())
        self.assertRedirects(respuesta, reverse("deportivo:cuerpo_tecnico"))
        usuario = Usuario.objects.get(rut="17888999-0")
        self.assertFalse(usuario.is_active)
        self.assertFalse(usuario.has_usable_password())
        self.assertTrue(usuario.groups.filter(name="Entrenador").exists())
        perfil = PerfilEntrenador.objects.get(usuario=usuario)
        self.assertSetEqual(set(perfil.categorias.values_list("pk", flat=True)), {self.u7.pk, self.u9.pk})
        self.assertEqual(perfil.asignaciones.filter(activa=True).count(), 2)
        self.assertEqual(len(mail.outbox), 1)
        self.assertTrue(InvitacionCuerpoTecnico.objects.filter(usuario=usuario).exists())

    def test_reutiliza_cuenta_por_rut_y_conserva_otros_roles_y_password(self):
        usuario = Usuario.objects.create_user(rut="17888999-0", password="Clave.Existente2026!")
        secretario, _ = Group.objects.get_or_create(name="Secretaría")
        usuario.groups.add(secretario)
        respuesta = self.client.post(reverse("deportivo:crear_cuerpo_tecnico"), self.payload())
        self.assertRedirects(respuesta, reverse("deportivo:cuerpo_tecnico"))
        usuario.refresh_from_db()
        self.assertEqual(Usuario.objects.filter(rut="17888999-0").count(), 1)
        self.assertTrue(usuario.check_password("Clave.Existente2026!"))
        self.assertTrue(usuario.groups.filter(name="Secretaría").exists())
        self.assertTrue(usuario.groups.filter(name="Entrenador").exists())
        self.assertTrue(usuario.is_active)
        self.assertFalse(InvitacionCuerpoTecnico.objects.filter(usuario=usuario).exists())
        self.assertEqual(len(mail.outbox), 0)

    def test_no_permite_crear_rut_duplicado_como_cuenta_independiente(self):
        usuario = Usuario.objects.create_user(rut="17888999-0", password="Clave.Existente2026!")
        self.client.post(reverse("deportivo:crear_cuerpo_tecnico"), self.payload())
        self.assertEqual(Usuario.objects.filter(rut=usuario.rut).count(), 1)

    def test_editar_asignaciones_conserva_historial_de_funcion(self):
        usuario = Usuario.objects.create_user(rut="17888999-0", password="Clave.Existente2026!")
        usuario.groups.add(self.trainer_group)
        perfil = PerfilEntrenador.objects.create(usuario=usuario)
        perfil.categorias.add(self.u7)
        antigua = AsignacionCuerpoTecnico.objects.create(
            perfil=perfil, categoria=self.u7,
            funcion=AsignacionCuerpoTecnico.Funcion.SIN_DEFINIR,
        )
        datos = {
            "rut": usuario.rut,
            "categorias": [str(self.u7.pk), str(self.u13v.pk)],
            f"funcion_{self.u7.pk}": "ENTRENADOR_PRINCIPAL",
            f"funcion_{self.u13v.pk}": "ASISTENTE",
        }
        respuesta = self.client.post(reverse("deportivo:editar_cuerpo_tecnico", args=[usuario.pk]), datos)
        self.assertRedirects(respuesta, reverse("deportivo:cuerpo_tecnico"))
        antigua.refresh_from_db()
        self.assertFalse(antigua.activa)
        self.assertIsNotNone(antigua.fecha_retiro)
        actuales = perfil.asignaciones.filter(activa=True)
        self.assertEqual(actuales.count(), 2)
        self.assertEqual(actuales.get(categoria=self.u7).funcion, "ENTRENADOR_PRINCIPAL")
        self.assertEqual(actuales.get(categoria=self.u13v).funcion, "ASISTENTE")

    def test_retirar_no_elimina_otros_roles_ni_historial(self):
        usuario = Usuario.objects.create_user(rut="17888999-0", password="Clave.Existente2026!")
        usuario.groups.add(self.trainer_group)
        secretary, _ = Group.objects.get_or_create(name="Secretaría")
        usuario.groups.add(secretary)
        perfil = PerfilEntrenador.objects.create(usuario=usuario)
        perfil.categorias.add(self.u7)
        asignacion = AsignacionCuerpoTecnico.objects.create(perfil=perfil, categoria=self.u7, funcion="ASISTENTE")
        respuesta = self.client.post(reverse("deportivo:retirar_cuerpo_tecnico", args=[usuario.pk]))
        self.assertRedirects(respuesta, reverse("deportivo:cuerpo_tecnico"))
        usuario.refresh_from_db()
        asignacion.refresh_from_db()
        self.assertTrue(usuario.is_active)
        self.assertTrue(usuario.groups.filter(name="Secretaría").exists())
        self.assertFalse(usuario.groups.filter(name="Entrenador").exists())
        self.assertFalse(asignacion.activa)
        self.assertEqual(AsignacionCuerpoTecnico.objects.filter(pk=asignacion.pk).count(), 1)

    def test_usuario_sin_administracion_no_gestiona_cuerpo_tecnico(self):
        otro = Usuario.objects.create_user(rut="44444444-4", password="Clave.Otro2026!")
        self.client.force_login(otro)
        respuesta = self.client.get(reverse("deportivo:cuerpo_tecnico"))
        self.assertEqual(respuesta.status_code, 302)
        self.assertEqual(respuesta["Location"], reverse("panel"))

    def test_invitacion_expirada_no_activa_la_cuenta(self):
        usuario = Usuario.objects.create_user(rut="17888999-0", password=None, is_active=False, email="joaquin@example.com")
        invitacion = InvitacionCuerpoTecnico.objects.create(
            usuario=usuario,
            creada_por=self.admin,
            expira_en=timezone.now() - timedelta(days=1),
        )
        from django.contrib.auth.tokens import default_token_generator
        from django.utils.encoding import force_bytes
        from django.utils.http import urlsafe_base64_encode
        uid = urlsafe_base64_encode(force_bytes(usuario.pk))
        token = default_token_generator.make_token(usuario)
        respuesta = self.client.get(reverse("deportivo:activar_cuenta_cuerpo_tecnico", kwargs={"uidb64": uid, "token": token}))
        self.assertContains(respuesta, "Invitación no disponible")
        usuario.refresh_from_db()
        invitacion.refresh_from_db()
        self.assertFalse(usuario.is_active)
        self.assertIsNone(invitacion.usada_en)

    def test_invitacion_valida_permite_activar_la_cuenta(self):
        usuario = Usuario.objects.create_user(rut="17888999-0", password=None, is_active=False, email="joaquin@example.com")
        usuario.groups.add(self.trainer_group)
        invitacion = InvitacionCuerpoTecnico.objects.create(
            usuario=usuario,
            creada_por=self.admin,
            expira_en=timezone.now() + timedelta(days=2),
        )
        from django.contrib.auth.tokens import default_token_generator
        from django.utils.encoding import force_bytes
        from django.utils.http import urlsafe_base64_encode
        uid = urlsafe_base64_encode(force_bytes(usuario.pk))
        token = default_token_generator.make_token(usuario)
        url = reverse("deportivo:activar_cuenta_cuerpo_tecnico", kwargs={"uidb64": uid, "token": token})
        respuesta = self.client.post(url, {"new_password1": "Ayllu.Fuerte2026!", "new_password2": "Ayllu.Fuerte2026!"})
        self.assertRedirects(respuesta, reverse("activacion_completa"))
        usuario.refresh_from_db()
        invitacion.refresh_from_db()
        self.assertTrue(usuario.is_active)
        self.assertTrue(usuario.check_password("Ayllu.Fuerte2026!"))
        self.assertIsNotNone(invitacion.usada_en)
