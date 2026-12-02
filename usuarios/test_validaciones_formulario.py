from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from . import test_inscripcion
from .forms import InscripcionJugadorForm
from .forms_mi_cuenta import MiCuentaForm
from .validators import validar_nombre_persona


class ValidarNombrePersonaTest(SimpleTestCase):
    def test_acepta_nombres_reales(self):
        for valor in ("Tomás", "María José", "Ñuñez", "O'Higgins", "Pérez-Cotapos", "Müller"):
            with self.subTest(valor=valor):
                self.assertEqual(validar_nombre_persona(valor), valor)

    def test_ordena_espacios(self):
        self.assertEqual(validar_nombre_persona("  María   José "), "María José")

    def test_rechaza_numeros_simbolos_y_largos(self):
        for valor in ("Tomás123", "asd@", "<b>", "x", "a" * 51):
            with self.subTest(valor=valor):
                with self.assertRaises(ValidationError):
                    validar_nombre_persona(valor)


class FormularioInscripcionTest(TestCase):
    datos_adulto = test_inscripcion.InscripcionPublicaSprint2Test.datos_adulto
    datos_menor = test_inscripcion.InscripcionPublicaSprint2Test.datos_menor

    @classmethod
    def setUpTestData(cls):
        call_command("cargar_categorias", temporada=test_inscripcion.TEMPORADA, verbosity=0)

    def test_sexo_obliga_a_elegir(self):
        html = str(InscripcionJugadorForm()["rama"])
        self.assertIn("Selecciona el sexo", html)
        self.assertIn("Femenino (rama Damas)", html)
        datos = self.datos_menor(rut="24360917-8")
        datos["rama"] = ""
        form = InscripcionJugadorForm(datos)
        self.assertFalse(form.is_valid())
        self.assertIn("rama", form.errors)

    def test_nombres_con_numeros_no_se_aceptan(self):
        for campo in ("nombres", "apellido_paterno", "apellido_materno", "nombres_apoderado", "apellido_paterno_apoderado"):
            with self.subTest(campo=campo):
                datos = self.datos_menor(rut="24360917-8")
                datos[campo] = "Juan123"
                form = InscripcionJugadorForm(datos)
                self.assertFalse(form.is_valid())
                self.assertIn(campo, form.errors)

    def test_campos_de_nombre_tienen_patron_en_el_navegador(self):
        form = InscripcionJugadorForm()
        for campo in ("nombres", "apellido_paterno", "apellido_materno", "nombres_apoderado"):
            self.assertIn("pattern=", str(form[campo]))

    def test_etiquetas_con_tilde(self):
        html = str(InscripcionJugadorForm())
        self.assertIn("Teléfono del apoderado", html)
        self.assertNotIn("Telefono del", html)

class MiCuentaCorreoObligatorioTest(TestCase):
    def setUp(self):
        self.usuario = get_user_model().objects.create_user(rut="12345678-5", password="Ayllu.Demo2026")

    def datos(self, **cambios):
        datos = {"first_name": "Felipe", "apellido_paterno": "Castillo", "apellido_materno": "Araya", "email": "felipe@example.com", "telefono": "912345678"}
        datos.update(cambios)
        return datos

    def test_correo_es_obligatorio(self):
        form = MiCuentaForm(self.datos(email=""), instance=self.usuario)
        self.assertFalse(form.is_valid())
        self.assertIn("recuperar tu contraseña", form.errors["email"][0])

    def test_telefono_es_obligatorio(self):
        for telefono in ("", "   "):
            with self.subTest(telefono=telefono):
                form = MiCuentaForm(self.datos(telefono=telefono), instance=self.usuario)
                self.assertFalse(form.is_valid())
                self.assertIn("telefono", form.errors)

    def test_nombre_con_numeros_no_se_acepta(self):
        form = MiCuentaForm(self.datos(first_name="Felipe2"), instance=self.usuario)
        self.assertFalse(form.is_valid())

    def test_datos_validos_se_guardan(self):
        form = MiCuentaForm(self.datos(), instance=self.usuario)
        self.assertTrue(form.is_valid(), form.errors)

    def test_correo_de_otra_cuenta_no_se_acepta(self):
        get_user_model().objects.create_user(rut="11111111-1", email="ocupado@example.com")
        form = MiCuentaForm(self.datos(email="OCUPADO@example.com"), instance=self.usuario)
        self.assertFalse(form.is_valid())
        self.assertIn("otra cuenta", form.errors["email"][0])

    def test_apellidos_separados_se_guardan_juntos(self):
        form = MiCuentaForm(self.datos(), instance=self.usuario)
        self.assertTrue(form.is_valid(), form.errors)
        form.save()
        self.usuario.refresh_from_db()
        self.assertEqual(self.usuario.last_name, "Castillo Araya")

    def test_apellidos_guardados_se_muestran_separados(self):
        self.usuario.last_name = "De la Fuente López"
        form = MiCuentaForm(instance=self.usuario)
        self.assertEqual(form.initial["apellido_paterno"], "De la Fuente")
        self.assertEqual(form.initial["apellido_materno"], "López")

class ApellidosSeparadosTest(TestCase):
    datos_adulto = test_inscripcion.InscripcionPublicaSprint2Test.datos_adulto
    datos_menor = test_inscripcion.InscripcionPublicaSprint2Test.datos_menor

    @classmethod
    def setUpTestData(cls):
        call_command("cargar_categorias", temporada=test_inscripcion.TEMPORADA, verbosity=0)

    def test_formulario_pide_paterno_y_materno(self):
        html = str(InscripcionJugadorForm())
        self.assertIn("Apellido paterno", html)
        self.assertIn("Apellido materno", html)
        self.assertIn("Apellido paterno del apoderado", html)

    def test_se_guardan_juntos_en_el_jugador_y_el_apoderado(self):
        datos = self.datos_menor(
            rut="24360917-8", apellido_paterno="Vergara", apellido_materno="Cortés",
            rut_apoderado="20347119-K", apellido_paterno_apoderado="Cortés",
            apellido_materno_apoderado="Lagos",
        )
        formulario = InscripcionJugadorForm(datos)
        self.assertTrue(formulario.is_valid(), formulario.errors)
        self.assertEqual(formulario.cleaned_data["apellidos"], "Vergara Cortés")
        self.assertEqual(formulario.cleaned_data["apellidos_apoderado"], "Cortés Lagos")

    def test_ambos_apellidos_son_obligatorios(self):
        for campo in ("apellido_paterno", "apellido_materno"):
            with self.subTest(campo=campo):
                form = InscripcionJugadorForm(self.datos_menor(rut="24360917-8", **{campo: ""}))
                self.assertFalse(form.is_valid())
                self.assertIn(campo, form.errors)
        form = InscripcionJugadorForm(self.datos_menor(rut="24360917-8", apellido_materno_apoderado=""))
        self.assertFalse(form.is_valid())
        self.assertIn("apellido_materno_apoderado", form.errors)

    def test_se_unen_en_un_solo_campo(self):
        form = InscripcionJugadorForm(self.datos_menor(rut="24360917-8"))
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["apellidos"], "Adulto Prueba")
        self.assertEqual(form.cleaned_data["apellidos_apoderado"], "Responsable Prueba")


class FechaNacimientoTest(TestCase):
    datos_adulto = test_inscripcion.InscripcionPublicaSprint2Test.datos_adulto
    datos_menor = test_inscripcion.InscripcionPublicaSprint2Test.datos_menor

    @classmethod
    def setUpTestData(cls):
        call_command("cargar_categorias", temporada=test_inscripcion.TEMPORADA, verbosity=0)

    def test_rechaza_fechas_imposibles(self):
        for fecha, texto in (("1000-10-02", "no puede superar los 60"), ("2025-01-01", "al menos 4")):
            with self.subTest(fecha=fecha):
                form = InscripcionJugadorForm(self.datos_menor(rut="24360917-8", fecha_nacimiento=fecha))
                self.assertFalse(form.is_valid())
                self.assertIn(texto, form.errors["fecha_nacimiento"][0])

    def test_navegador_recibe_rango(self):
        html = str(InscripcionJugadorForm()["fecha_nacimiento"])
        self.assertIn('min="', html)
        self.assertIn('max="', html)

class PesoTallaRangosTest(SimpleTestCase):
    """Criterio RF-001: números según su tipo. Rangos reales para jugadores de 4 a 60 años."""

    def errores(self, **datos):
        from .forms import InscripcionJugadorForm
        formulario = InscripcionJugadorForm(datos)
        formulario.is_valid()
        return formulario.errors

    def test_peso_fuera_de_rango_o_con_letras(self):
        for valor in ("1.03", "5", "151", "300", "abc", "58.55"):
            with self.subTest(valor=valor):
                self.assertIn("peso_kg", self.errores(peso_kg=valor))
        for valor in ("12", "58.5", "150"):
            with self.subTest(valor=valor):
                self.assertNotIn("peso_kg", self.errores(peso_kg=valor))

    def test_talla_fuera_de_rango_o_con_decimales(self):
        for valor in ("40", "89", "231", "165.5", "abc"):
            with self.subTest(valor=valor):
                self.assertIn("talla_cm", self.errores(talla_cm=valor))
        for valor in ("90", "165", "230"):
            with self.subTest(valor=valor):
                self.assertNotIn("talla_cm", self.errores(talla_cm=valor))

    def test_mensaje_claro(self):
        self.assertIn("entre 12 y 150 kg", str(self.errores(peso_kg="1.03")["peso_kg"]))


class ClubAnteriorRegistroAdultoTest(TestCase):
    def test_club_anterior_se_oculta_si_es_independiente(self):
        from django.urls import reverse
        html = self.client.get(reverse("registro_jugador_adulto")).content.decode()
        self.assertIn('id="bloque-club-anterior"', html)
        self.assertIn('procedencia.value === "OTRO_CLUB"', html)
