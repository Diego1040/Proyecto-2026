from datetime import date, timedelta

from django.contrib.auth.models import Group
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from usuarios.models import Jugador, Usuario
from .models import Beca


class FinalizacionBecaRF015Tests(TestCase):
    def setUp(self):
        self.tesorero = Usuario.objects.create_user(
            rut="22222222-2",
            password="PruebaSegura-2026",
        )
        grupo, _ = Group.objects.get_or_create(name="Tesorería")
        self.tesorero.groups.add(grupo)
        self.client.force_login(self.tesorero)

        self.jugador = Jugador.objects.create(
            rut="11111111-1",
            nombres="Jugador",
            apellidos="Prueba Beca",
            fecha_nacimiento=date(2012, 5, 10),
            rama=Jugador.Rama.VARONES,
            estado=Jugador.Estado.ACTIVO,
            fecha_ingreso=date(2020, 1, 1),
        )
        self.beca = Beca.objects.create(
            jugador=self.jugador,
            fecha_inicio=timezone.localdate() - timedelta(days=20),
        )
        self.url = reverse("finanzas:finalizar_beca", args=[self.beca.pk])

    def test_no_finaliza_sin_motivo_suficiente(self):
        respuesta = self.client.post(self.url, {"motivo_finalizacion": "   "}, follow=True)
        self.beca.refresh_from_db()
        self.assertEqual(self.beca.estado, Beca.Estado.ACTIVA)
        self.assertIsNone(self.beca.fecha_finalizacion)
        self.assertIsNone(self.beca.finalizada_por_id)
        self.assertEqual(self.beca.motivo_finalizacion, "")
        self.assertContains(respuesta, "motivo de al menos 10 caracteres")

    def test_finalizacion_guarda_motivo_fecha_y_responsable(self):
        motivo = "Finaliza por solicitud formal del apoderado."
        respuesta = self.client.post(self.url, {"motivo_finalizacion": motivo}, follow=True)
        self.beca.refresh_from_db()
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(self.beca.estado, Beca.Estado.FINALIZADA)
        self.assertEqual(self.beca.fecha_finalizacion, timezone.localdate())
        self.assertEqual(self.beca.motivo_finalizacion, motivo)
        self.assertEqual(self.beca.finalizada_por_id, self.tesorero.pk)

    def test_listado_muestra_datos_de_finalizacion(self):
        self.client.post(
            self.url,
            {"motivo_finalizacion": "Finaliza por solicitud formal del apoderado."},
        )
        respuesta = self.client.get(reverse("finanzas:listar_becas"), {"vista": "historial"})
        self.assertContains(respuesta, "Finalizada anticipadamente")
        self.assertContains(respuesta, "<dt>Responsable</dt>", html=True)
        self.assertContains(respuesta, "Ver detalle")
        self.assertContains(respuesta, "Finaliza por solicitud formal del apoderado.")

    def test_solo_se_acepta_post(self):
        respuesta = self.client.get(self.url)
        self.assertEqual(respuesta.status_code, 405)
        self.beca.refresh_from_db()
        self.assertEqual(self.beca.estado, Beca.Estado.ACTIVA)

    def test_modal_finalizacion_beca_se_muestra_en_el_listado(self):
        respuesta = self.client.get(reverse("finanzas:listar_becas"))
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "<dialog", html=False)
        self.assertContains(respuesta, f'data-abrir-beca="beca-{self.beca.pk}-finalizar"')
        self.assertContains(respuesta, "Motivo de finalización")
        self.assertContains(respuesta, "Cancelar")
        self.assertContains(respuesta, "Confirmar finalización")
