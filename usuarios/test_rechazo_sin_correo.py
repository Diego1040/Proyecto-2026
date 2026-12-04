"""
RF-004: al rechazar se exige un motivo y se envía la notificación. Si no hay
un correo válido a quién notificar, Administración ve un aviso para contactar
al apoderado por otro medio (antes se mostraba "Solicitud rechazada." sin más).
"""
from datetime import date

from django.contrib.auth.models import Group
from django.contrib.messages import get_messages
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from .models import Apoderado, ApoderadoJugador, Categoria, Jugador, SolicitudInscripcion, Usuario
from .services import marcar_solicitud_en_revision
from .views import AVISO_RECHAZO_SIN_CORREO


class RechazoSinCorreoTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("cargar_categorias", temporada=2026, verbosity=0)
        cls.administracion = Usuario.objects.create_user(rut="20347119-K")
        cls.administracion.groups.add(Group.objects.get_or_create(name="Administración")[0])

    def solicitud(self, correo_apoderado):
        jugador = Jugador.objects.create(
            rut="22222222-2", nombres="Jugador", apellidos="En revisión",
            fecha_nacimiento=date(2012, 3, 10), rama=Jugador.Rama.VARONES,
            categoria_actual=Categoria.objects.get(nombre="U15 Varones"),
            procedencia=Jugador.Procedencia.INDEPENDIENTE,
        )
        apoderado = Apoderado.objects.create(
            rut="12345678-5", nombres="Patricia", apellidos="Responsable",
            telefono="+56955556666", email=correo_apoderado,
        )
        ApoderadoJugador.objects.create(
            apoderado=apoderado, jugador=jugador, parentesco="MADRE",
            es_principal=True, puede_gestionar=True,
        )
        solicitud = SolicitudInscripcion.objects.create(
            jugador=jugador, procedencia=Jugador.Procedencia.INDEPENDIENTE, consentimiento=True,
        )
        marcar_solicitud_en_revision(solicitud=solicitud, usuario=self.administracion)
        return solicitud

    def rechazar(self, solicitud):
        self.client.force_login(self.administracion)
        respuesta = self.client.post(
            reverse("solicitud_resolver", args=[solicitud.pk]),
            {"decision": "RECHAZAR", "motivo": "Antecedentes incompletos"},
        )
        solicitud.refresh_from_db()
        self.assertEqual(solicitud.estado, SolicitudInscripcion.Estado.RECHAZADA)
        return [str(m) for m in get_messages(respuesta.wsgi_request)]

    def test_sin_correo_avisa_que_no_se_pudo_notificar(self):
        mensajes = self.rechazar(self.solicitud(correo_apoderado=""))
        self.assertIn(AVISO_RECHAZO_SIN_CORREO, mensajes)

    def test_con_correo_confirma_el_envio(self):
        mensajes = self.rechazar(self.solicitud(correo_apoderado="patricia@example.com"))
        self.assertIn("Solicitud rechazada. Se envió el motivo por correo.", mensajes)
