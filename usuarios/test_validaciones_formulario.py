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
        for campo in ("nombres", "apellidos", "nombres_apoderado", "apellidos_apoderado"):
            with self.subTest(campo=campo):
                datos = self.datos_menor(rut="24360917-8")
                datos[campo] = "Juan123"
                form = InscripcionJugadorForm(datos)
                self.assertFalse(form.is_valid())
                self.assertIn(campo, form.errors)

    def test_campos_de_nombre_tienen_patron_en_el_navegador(self):
        form = InscripcionJugadorForm()
        for campo in ("nombres", "apellidos", "nombres_apoderado"):
            self.assertIn("pattern=", str(form[campo]))

    def test_etiquetas_con_tilde(self):
        respuesta = self.client.get(reverse("inscripcion"))
        self.assertContains(respuesta, "Teléfono del apoderado")
        self.assertNotContains(respuesta, "Telefono del")


class MiCuentaCorreoObligatorioTest(TestCase):
    def setUp(self):
        self.usuario = get_user_model().objects.create_user(rut="12345678-5", password="Ayllu.Demo2026")

    def datos(self, **cambios):
        datos = {"first_name": "Felipe", "last_name": "Castillo", "email": "felipe@example.com", "telefono": ""}
        datos.update(cambios)
        return datos

    def test_correo_es_obligatorio(self):
        form = MiCuentaForm(self.datos(email=""), instance=self.usuario)
        self.assertFalse(form.is_valid())
        self.assertIn("recuperar tu contraseña", form.errors["email"][0])

    def test_nombre_con_numeros_no_se_acepta(self):
        form = MiCuentaForm(self.datos(first_name="Felipe2"), instance=self.usuario)
        self.assertFalse(form.is_valid())

    def test_datos_validos_se_guardan(self):
        form = MiCuentaForm(self.datos(), instance=self.usuario)
        self.assertTrue(form.is_valid(), form.errors)