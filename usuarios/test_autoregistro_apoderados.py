import re
from urllib.parse import urlparse

from django.contrib.auth import get_user_model
from django.core import mail
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse

from .models import Apoderado, ApoderadoJugador, Jugador

Usuario = get_user_model()


@override_settings(MAILERS={"default": {"BACKEND": "django.core.mail.backends.locmem.EmailBackend"}})
class AutorregistroApoderadosTest(TestCase):
    def setUp(self):
        cache.clear()

    def datos(self, **cambios):
        datos = {
            "rut": "12345678-5",
            "nombres": "Patricia",
            "apellido_paterno": "Responsable",
            "apellido_materno": "Prueba",
            "telefono": "+56955556666",
            "email": "patricia@example.com",
        }
        datos.update(cambios)
        return datos

    def registrar(self, datos=None):
        return self.client.post(
            reverse("registro_apoderado"),
            datos or self.datos(),
        )

    def test_formulario_publico_se_muestra(self):
        respuesta = self.client.get(reverse("registro_apoderado"))
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "Crear cuenta de apoderado")
        self.assertContains(respuesta, 'name="rut"')

    def test_registro_crea_cuenta_inactiva_y_perfil_sin_inscribir_jugador(self):
        with self.captureOnCommitCallbacks(execute=True):
            respuesta = self.registrar()

        self.assertRedirects(respuesta, reverse("activacion_enviada"))
        cuenta = Usuario.objects.get(rut="12345678-5")
        apoderado = Apoderado.objects.get(rut="12345678-5")
        self.assertEqual(apoderado.usuario_id, cuenta.pk)
        self.assertEqual(cuenta.email, "patricia@example.com")
        self.assertFalse(cuenta.is_active)
        self.assertFalse(cuenta.has_usable_password())
        self.assertEqual(Jugador.objects.count(), 0)
        self.assertEqual(ApoderadoJugador.objects.count(), 0)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["patricia@example.com"])
        self.assertIn("crear tu contraseña", mail.outbox[0].body)

    def test_perfil_existente_con_datos_coincidentes_se_reutiliza(self):
        apoderado = Apoderado.objects.create(
            rut="12345678-5", nombres="Patricia",
            apellidos="Responsable Prueba",
            telefono="+56 9 5555 6666", email="patricia@example.com",
        )
        with self.captureOnCommitCallbacks(execute=True):
            respuesta = self.registrar()

        self.assertRedirects(respuesta, reverse("activacion_enviada"))
        apoderado.refresh_from_db()
        self.assertEqual(Apoderado.objects.filter(rut="12345678-5").count(), 1)
        self.assertIsNotNone(apoderado.usuario_id)
        self.assertEqual(apoderado.usuario.rut, "12345678-5")

    def test_perfil_existente_con_datos_distintos_no_se_vincula(self):
        apoderado = Apoderado.objects.create(
            rut="12345678-5", nombres="Patricia",
            apellidos="Responsable Prueba",
            telefono="+56 9 1111 2222", email="otro@example.com",
        )
        respuesta = self.registrar()
        self.assertEqual(respuesta.status_code, 200)
        self.assertTrue(respuesta.context["form"].non_field_errors())
        self.assertFalse(Usuario.objects.filter(rut="12345678-5").exists())
        apoderado.refresh_from_db()
        self.assertIsNone(apoderado.usuario_id)
        self.assertEqual(len(mail.outbox), 0)

    def test_rut_con_cuenta_existente_no_crea_una_segunda_cuenta(self):
        existente = Usuario.objects.create_user(
            rut="12345678-5", email="patricia@example.com",
            password="ClaveExistente123!", is_active=True,
        )
        respuesta = self.registrar()
        self.assertEqual(respuesta.status_code, 200)
        self.assertTrue(respuesta.context["form"].non_field_errors())
        self.assertEqual(Usuario.objects.filter(rut="12345678-5").count(), 1)
        existente.refresh_from_db()
        self.assertTrue(existente.is_active)

    def test_rut_invalido_no_crea_cuenta(self):
        respuesta = self.registrar(self.datos(rut="12345678-0"))
        self.assertEqual(respuesta.status_code, 200)
        self.assertIn("rut", respuesta.context["form"].errors)
        self.assertFalse(Usuario.objects.exists())

    def test_activacion_permite_ingresar_y_ver_panel_de_apoderado(self):
        with self.captureOnCommitCallbacks(execute=True):
            self.registrar()

        enlace = re.search(r"https?://\S+", mail.outbox[0].body).group(0)
        ruta = urlparse(enlace).path
        primer_paso = self.client.get(ruta)
        self.assertEqual(primer_paso.status_code, 302)
        formulario = self.client.get(primer_paso.url)
        self.assertContains(formulario, "Crear contraseña")

        clave = "CuentaApoderadoSegura123!"
        respuesta = self.client.post(primer_paso.url, {
            "new_password1": clave,
            "new_password2": clave,
        })
        self.assertRedirects(respuesta, reverse("activacion_completa"))

        cuenta = Usuario.objects.get(rut="12345678-5")
        self.assertTrue(cuenta.is_active)
        self.assertIsNotNone(cuenta.activado_en)
        self.assertTrue(cuenta.check_password(clave))

        login = self.client.post(reverse("login"), {
            "username": cuenta.rut, "password": clave,
        })
        self.assertRedirects(login, reverse("panel"))
        panel = self.client.get(reverse("panel"))
        self.assertContains(panel, "Apoderado")
        perfil = self.client.get(reverse("perfil_apoderado"))
        self.assertEqual(perfil.status_code, 200)
        self.assertContains(perfil, "No tienes jugadores vinculados")
        self.assertContains(perfil, reverse("agregar_jugador_apoderado"))

    def test_no_permite_publicar_cuenta_sin_token_csrf(self):
        from django.test import Client

        cliente = Client(enforce_csrf_checks=True)
        respuesta = cliente.post(reverse("registro_apoderado"), self.datos())
        self.assertEqual(respuesta.status_code, 403)
        self.assertFalse(Usuario.objects.exists())
