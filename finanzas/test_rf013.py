from calendar import monthrange
from datetime import date
from io import StringIO
from unittest.mock import patch

from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from usuarios.models import Jugador, Usuario
from .forms import CuotaForm
from .models import Cuota


class RF013ReglasCuotasTests(TestCase):
    def crear_jugador(self, rut, *, fecha_ingreso=None, estado=Jugador.Estado.ACTIVO):
        return Jugador.objects.create(
            rut=rut,
            nombres="Jugador",
            apellidos="RF013",
            fecha_nacimiento=date(2012, 5, 1),
            rama=Jugador.Rama.VARONES,
            estado=estado,
            fecha_ingreso=fecha_ingreso,
        )

    def periodo_anterior(self):
        hoy = timezone.localdate()
        if hoy.month == 1:
            return date(hoy.year - 1, 12, 1)
        return date(hoy.year, hoy.month - 1, 1)

    def test_generador_respeta_ingreso_y_rechazo_en_periodo_anterior(self):
        periodo = self.periodo_anterior()
        ingreso_temprano = self.crear_jugador("30111111-8", fecha_ingreso=date(2014, 1, 1))
        ingreso_posterior = self.crear_jugador(
            "30111112-6", fecha_ingreso=date(timezone.localdate().year, timezone.localdate().month, 1)
        )
        sin_fecha = self.crear_jugador("30111113-4")
        rechazado = self.crear_jugador(
            "30111114-2", fecha_ingreso=date(2014, 1, 1), estado=Jugador.Estado.RECHAZADO
        )

        call_command("generar_cuotas_mensuales", periodo=periodo.strftime("%Y-%m"), stdout=StringIO())

        self.assertTrue(Cuota.objects.filter(jugador=ingreso_temprano, periodo=periodo).exists())
        self.assertFalse(Cuota.objects.filter(jugador=ingreso_posterior, periodo=periodo).exists())
        self.assertFalse(Cuota.objects.filter(jugador=sin_fecha, periodo=periodo).exists())
        self.assertFalse(Cuota.objects.filter(jugador=rechazado, periodo=periodo).exists())

    def test_jugador_sin_fecha_ingreso_puede_generar_desde_mes_actual(self):
        hoy = timezone.localdate()
        periodo_actual = date(hoy.year, hoy.month, 1)
        jugador = self.crear_jugador("30111115-0")

        call_command("generar_cuotas_mensuales", periodo=periodo_actual.strftime("%Y-%m"), stdout=StringIO())

        self.assertTrue(Cuota.objects.filter(jugador=jugador, periodo=periodo_actual).exists())

    def test_simular_no_crea_cuotas_ni_envia_correos(self):
        hoy = timezone.localdate()
        periodo = date(hoy.year, hoy.month, 1)
        jugador = self.crear_jugador("30111116-9", fecha_ingreso=date(2014, 1, 1))

        with patch("finanzas.management.commands.generar_cuotas_mensuales.enviar_email_nueva_cuota") as enviar:
            salida = StringIO()
            call_command("generar_cuotas_mensuales", periodo=periodo.strftime("%Y-%m"), simular=True, stdout=salida)

        self.assertFalse(Cuota.objects.filter(jugador=jugador, periodo=periodo).exists())
        enviar.assert_not_called()
        self.assertIn("No se guardaron cuotas ni se enviaron correos.", salida.getvalue())

    def test_formulario_bloquea_periodo_anterior_a_ingreso(self):
        hoy = timezone.localdate()
        periodo = self.periodo_anterior()
        jugador = self.crear_jugador(
            "30111117-7", fecha_ingreso=date(hoy.year, hoy.month, 1)
        )
        datos = {
            "jugador": jugador.pk,
            "concepto": "Cuota de prueba",
            "periodo": periodo.strftime("%Y-%m"),
            "monto": "15000",
            "fecha_vencimiento": date(periodo.year, periodo.month, min(20, monthrange(periodo.year, periodo.month)[1])).isoformat(),
        }
        formulario = CuotaForm(data=datos)
        self.assertFalse(formulario.is_valid())
        self.assertIn("periodo", formulario.errors)

    def test_formulario_sin_fecha_ingreso_rechaza_historico_y_acepta_mes_actual(self):
        hoy = timezone.localdate()
        periodo_anterior = self.periodo_anterior()
        periodo_actual = date(hoy.year, hoy.month, 1)
        jugador = self.crear_jugador("30111118-5")

        datos = {
            "jugador": jugador.pk,
            "concepto": "Cuota de prueba",
            "periodo": periodo_anterior.strftime("%Y-%m"),
            "monto": "15000",
            "fecha_vencimiento": date(periodo_anterior.year, periodo_anterior.month, min(20, monthrange(periodo_anterior.year, periodo_anterior.month)[1])).isoformat(),
        }
        self.assertFalse(CuotaForm(data=datos).is_valid())
        datos["periodo"] = periodo_actual.strftime("%Y-%m")
        datos["fecha_vencimiento"] = date(periodo_actual.year, periodo_actual.month, min(20, monthrange(periodo_actual.year, periodo_actual.month)[1])).isoformat()
        self.assertTrue(CuotaForm(data=datos).is_valid())

    def test_modelo_impide_crear_cuota_para_rechazado(self):
        jugador = self.crear_jugador(
            "30111119-3", fecha_ingreso=date(2014, 1, 1), estado=Jugador.Estado.RECHAZADO
        )
        hoy = timezone.localdate()
        cuota = Cuota(
            jugador=jugador,
            periodo=date(hoy.year, hoy.month, 1),
            monto=15000,
            fecha_vencimiento=date(hoy.year, hoy.month, min(20, monthrange(hoy.year, hoy.month)[1])),
        )
        with self.assertRaises(ValidationError):
            cuota.full_clean()
