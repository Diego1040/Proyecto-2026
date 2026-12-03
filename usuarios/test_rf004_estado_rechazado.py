from datetime import date

from django.test import TestCase

from finanzas.forms import CuotaForm, SeleccionJugadorCobranzaForm
from institucional.forms import SancionCorreccionForm, SancionNuevaForm
from usuarios.models import Jugador


class RF004EstadoRechazadoSelectoresTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.rechazado = Jugador.objects.create(
            rut="11111111-1",
            nombres="Jugador",
            apellidos="Rechazado",
            fecha_nacimiento=date(2012, 1, 1),
            rama=Jugador.Rama.DAMAS,
            estado=Jugador.Estado.RECHAZADO,
        )
        cls.inactivo = Jugador.objects.create(
            rut="22222222-2",
            nombres="Jugador",
            apellidos="Inactivo",
            fecha_nacimiento=date(2012, 1, 1),
            rama=Jugador.Rama.DAMAS,
            estado=Jugador.Estado.INACTIVO,
        )

    def assert_rechazado_excluido_y_inactivo_conservado(self, formulario):
        queryset = formulario.fields["jugador"].queryset
        self.assertFalse(queryset.filter(pk=self.rechazado.pk).exists())
        self.assertTrue(queryset.filter(pk=self.inactivo.pk).exists())

    def test_tesoreria_no_selecciona_rechazados_para_cobranza_ni_cuotas(self):
        self.assert_rechazado_excluido_y_inactivo_conservado(
            SeleccionJugadorCobranzaForm()
        )
        self.assert_rechazado_excluido_y_inactivo_conservado(CuotaForm())

    def test_url_de_cobranza_no_acepta_id_de_jugador_rechazado(self):
        formulario = SeleccionJugadorCobranzaForm(
            {"jugador": str(self.rechazado.pk)}
        )
        self.assertFalse(formulario.is_valid())

    def test_comite_no_selecciona_rechazados_para_abrir_expediente(self):
        self.assert_rechazado_excluido_y_inactivo_conservado(
            SancionNuevaForm()
        )

    def test_comite_puede_corregir_expediente_historico_de_jugador_rechazado(self):
        formulario = SancionCorreccionForm(
            initial={"jugador": self.rechazado}
        )
        self.assertTrue(
            formulario.fields["jugador"].queryset.filter(
                pk=self.rechazado.pk
            ).exists()
        )
