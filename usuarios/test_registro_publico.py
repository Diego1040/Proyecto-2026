import re
from urllib.parse import urlparse

from django.contrib.auth.models import Group
from django.core import mail
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse

from .models import Apoderado, Jugador, SolicitudInscripcion, Usuario
from .services import aprobar_solicitud_inscripcion, marcar_solicitud_en_revision


@override_settings(MAILERS={"default": {"BACKEND": "django.core.mail.backends.locmem.EmailBackend"}})
class RegistroPublicoTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("cargar_categorias", temporada=2026, verbosity=0)
        cls.administracion = Usuario.objects.create_user(
            rut="20347119-K", password="ClaveAdministrativa123!",
        )
        cls.administracion.groups.add(Group.objects.get_or_create(name="Administración")[0])

    def setUp(self):
        mail.outbox.clear()

    def datos_adulto(self, **cambios):
        datos = {
            "rut": "11111111-1",
            "nombres": "Alex",
            "apellido_paterno": "Adulto",
            "apellido_materno": "Prueba",
            "fecha_nacimiento": "1990-03-10",
            "rama": Jugador.Rama.VARONES,
            "telefono": "+56911112222",
            "email": "alex@example.com",
            "nombre_contacto_emergencia": "Contacto Emergencia",
            "telefono_contacto_emergencia": "+56933334444",
            "procedencia": Jugador.Procedencia.INDEPENDIENTE,
            "club_anterior": "",
            "peso_kg": "80",
            "talla_cm": "182",
            "tiene_alerta_salud": "NO",
            "alerta_tipo": "",
            "alerta_subtipo": "",
            "alerta_temporalidad": "",
            "alerta_descripcion": "",
            "observaciones": "Inscripción de adulto",
            "consentimiento": "on",
        }
        datos.update(cambios)
        return datos

    def test_portal_publico_muestra_las_dos_opciones(self):
        respuesta = self.client.get(reverse("registro_publico"))
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "Crear cuenta de apoderado")
        self.assertContains(respuesta, "Inscribirme como jugador adulto")
        self.assertContains(respuesta, reverse("registro_apoderado"))
        self.assertContains(respuesta, reverse("registro_jugador_adulto"))

    def test_ruta_antigua_de_inscripcion_no_acepta_post_anonimo(self):
        respuesta = self.client.post(reverse("inscripcion"), self.datos_adulto())
        self.assertRedirects(respuesta, reverse("registro_publico"))
        self.assertFalse(Jugador.objects.exists())
        self.assertFalse(SolicitudInscripcion.objects.exists())
        self.assertFalse(Usuario.objects.exclude(pk=self.administracion.pk).exists())

    def test_jugador_adulto_crea_cuenta_pendiente_y_solicitud_sin_apoderado(self):
        with self.captureOnCommitCallbacks(execute=True):
            respuesta = self.client.post(reverse("registro_jugador_adulto"), self.datos_adulto())
        self.assertRedirects(respuesta, reverse("registro_jugador_adulto_enviado"))

        cuenta = Usuario.objects.get(rut="11111111-1")
        jugador = Jugador.objects.get(rut="11111111-1")
        solicitud = SolicitudInscripcion.objects.get(jugador=jugador)
        self.assertEqual(jugador.usuario_id, cuenta.pk)
        self.assertEqual(solicitud.solicitante_id, cuenta.pk)
        self.assertEqual(solicitud.estado, SolicitudInscripcion.Estado.PENDIENTE)
        self.assertEqual(jugador.estado, Jugador.Estado.PENDIENTE)
        self.assertEqual(jugador.vinculos_apoderados.count(), 0)
        self.assertFalse(cuenta.is_active)
        self.assertFalse(cuenta.has_usable_password())
        self.assertEqual(cuenta.email, "alex@example.com")
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["alex@example.com"])

    def test_menor_de_18_no_puede_usar_registro_de_jugador_adulto(self):
        respuesta = self.client.post(
            reverse("registro_jugador_adulto"),
            self.datos_adulto(fecha_nacimiento="2012-03-10"),
        )
        self.assertEqual(respuesta.status_code, 200)
        self.assertIn("fecha_nacimiento", respuesta.context["form"].errors)
        self.assertFalse(Jugador.objects.exists())
        self.assertFalse(SolicitudInscripcion.objects.exists())
        self.assertFalse(Usuario.objects.exclude(pk=self.administracion.pk).exists())

    def test_post_jugadora_adulta_sin_categoria_vigente_no_crea_cuenta_ni_solicitud(self):
        respuesta = self.client.post(
            reverse("registro_jugador_adulto"), self.datos_adulto(rama=Jugador.Rama.DAMAS),
        )
        self.assertContains(respuesta, "No hay una categoría femenina vigente compatible")
        self.assertFalse(Jugador.objects.exists())
        self.assertFalse(SolicitudInscripcion.objects.exists())
        self.assertFalse(Usuario.objects.exclude(pk=self.administracion.pk).exists())
        self.assertEqual(mail.outbox, [])

    def test_rut_que_ya_tiene_cuenta_no_crea_duplicado(self):
        existente = Usuario.objects.create_user(
            rut="11111111-1", email="alex@example.com", password="ClaveExistente123!",
        )
        respuesta = self.client.post(reverse("registro_jugador_adulto"), self.datos_adulto())
        self.assertEqual(respuesta.status_code, 200)
        self.assertTrue(respuesta.context["form"].non_field_errors())
        self.assertEqual(Usuario.objects.filter(rut="11111111-1").count(), 1)
        self.assertFalse(Jugador.objects.exists())
        existente.refresh_from_db()
        self.assertTrue(existente.is_active)

    def test_aprobacion_administrativa_habilita_activacion_del_jugador_adulto(self):
        self.client.post(reverse("registro_jugador_adulto"), self.datos_adulto())
        solicitud = SolicitudInscripcion.objects.get()
        cuenta = Usuario.objects.get(rut="11111111-1")
        self.client.force_login(self.administracion)
        self.client.post(reverse("solicitud_iniciar_revision", args=[solicitud.pk]))
        mail.outbox.clear()
        with self.captureOnCommitCallbacks(execute=True):
            respuesta = self.client.post(
                reverse("solicitud_aprobar", args=[solicitud.pk]),
                {"decision": "APROBAR"},
            )
        self.assertRedirects(respuesta, reverse("solicitud_detalle", args=[solicitud.pk]))
        solicitud.refresh_from_db()
        cuenta.refresh_from_db()
        self.assertEqual(solicitud.estado, SolicitudInscripcion.Estado.APROBADA)
        self.assertEqual(solicitud.usuario_autorizado_id, cuenta.pk)
        self.assertFalse(cuenta.is_active)
        self.assertFalse(cuenta.has_usable_password())
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("activar tu cuenta", mail.outbox[0].body.lower())
        self.assertIn("/activar-cuenta/", mail.outbox[0].body)

    def test_usuario_autenticado_no_puede_abrir_el_portal_para_crear_otra_cuenta(self):
        self.client.force_login(self.administracion)
        respuesta = self.client.get(reverse("registro_publico"))
        self.assertRedirects(respuesta, reverse("panel"))
