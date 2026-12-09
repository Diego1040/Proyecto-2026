"""Pruebas para la alerta de morosidad en el panel del apoderado."""
from datetime import date, timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from finanzas.models import Beca, Cuota
from usuarios.models import Apoderado, ApoderadoJugador, Jugador


class PanelAlertasMorosidadTests(TestCase):
    def setUp(self):
        Usuario = get_user_model()
        self.usuario_apoderado = Usuario.objects.create_user(
            rut="22000000-1",
            password="PruebaSegura-2026",
            first_name="Ana",
            last_name="Apoderada",
        )
        self.apoderado = Apoderado.objects.create(
            usuario=self.usuario_apoderado,
            rut=self.usuario_apoderado.rut,
            nombres="Ana",
            apellidos="Apoderada",
            telefono="+56911111111",
        )
        self.jugador = self.crear_jugador("23000000-K", "Tomas", "Menor")
        self.vinculo = ApoderadoJugador.objects.create(
            apoderado=self.apoderado,
            jugador=self.jugador,
            parentesco="Madre",
            activo=True,
            puede_gestionar=True,
            es_principal=True,
        )
        self.client.force_login(self.usuario_apoderado)

    def crear_jugador(self, rut, nombres, apellidos):
        return Jugador.objects.create(
            rut=rut,
            nombres=nombres,
            apellidos=apellidos,
            fecha_nacimiento=date(2012, 5, 10),
            rama=Jugador.Rama.VARONES,
            estado=Jugador.Estado.ACTIVO,
            procedencia=Jugador.Procedencia.INDEPENDIENTE,
        )

    def crear_cuotas_vencidas(self, jugador, cantidad=2):
        periodos = [date(2025, 1, 1), date(2025, 2, 1)]
        for periodo in periodos[:cantidad]:
            Cuota.objects.create(
                jugador=jugador,
                concepto="Mensualidad",
                periodo=periodo,
                monto=15000,
                fecha_vencimiento=periodo.replace(day=10),
                estado=Cuota.Estado.PENDIENTE,
            )

    def test_apoderado_ve_alerta_y_acceso_a_mis_cuotas(self):
        self.crear_cuotas_vencidas(self.jugador)
        respuesta = self.client.get(reverse("panel"))
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "Cuotas vencidas que requieren atención")
        self.assertContains(respuesta, "Tomas Menor")
        self.assertContains(respuesta, "2 mensualidades vencidas")
        self.assertContains(respuesta, reverse("finanzas:mis_cuotas"))

    def test_no_revela_morosidad_de_jugadores_no_vinculados(self):
        self.crear_cuotas_vencidas(self.jugador)
        ajeno = self.crear_jugador("23000001-8", "Jugador", "Ajeno")
        self.crear_cuotas_vencidas(ajeno)
        respuesta = self.client.get(reverse("panel"))
        self.assertContains(respuesta, "Tomas Menor")
        self.assertNotContains(respuesta, "Jugador Ajeno")

    def test_una_cuota_vencida_no_muestra_alerta(self):
        self.crear_cuotas_vencidas(self.jugador, cantidad=1)
        respuesta = self.client.get(reverse("panel"))
        self.assertNotContains(respuesta, "Atención: cuotas vencidas")

    def test_beca_vigente_exime_de_la_alerta(self):
        self.crear_cuotas_vencidas(self.jugador)
        Beca.objects.create(
            jugador=self.jugador,
            fecha_inicio=timezone.localdate() - timedelta(days=30),
        )
        respuesta = self.client.get(reverse("panel"))
        self.assertNotContains(respuesta, "Atención: cuotas vencidas")

    def test_vinculo_inactivo_no_permite_ver_alerta(self):
        self.crear_cuotas_vencidas(self.jugador)
        self.vinculo.activo = False
        self.vinculo.save(update_fields=["activo"])
        respuesta = self.client.get(reverse("panel"))
        self.assertNotContains(respuesta, "Atención: cuotas vencidas")

    def test_vinculo_sin_permiso_de_gestion_no_permite_ver_alerta(self):
        self.crear_cuotas_vencidas(self.jugador)
        self.vinculo.puede_gestionar = False
        self.vinculo.save(update_fields=["puede_gestionar"])
        respuesta = self.client.get(reverse("panel"))
        self.assertNotContains(respuesta, "Atención: cuotas vencidas")
