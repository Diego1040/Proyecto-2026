from django.test import TestCase

from .forms import InscripcionJugadorForm


class ClasificacionSaludInscripcionTests(TestCase):
    def datos_validos(self, **cambios):
        datos = {
            "nombres": "Camila",
            "apellido_paterno": "Deportista",
            "apellido_materno": "Prueba",
            "rut": "22222222-2",
            "fecha_nacimiento": "1990-05-10",
            "rama": "DAMAS",
            "procedencia": "INDEPENDIENTE",
            "club_anterior": "",
            "peso_kg": "",
            "talla_cm": "",
            "parentesco": "MADRE",
            "telefono": "+56912345678",
            "email": "camila@example.com",
            "nombre_contacto_emergencia": "Contacto",
            "telefono_contacto_emergencia": "+56987654321",
            "rut_apoderado": "",
            "nombres_apoderado": "",
            "apellido_paterno_apoderado": "",
            "telefono_apoderado": "",
            "email_apoderado": "",
            "tiene_alerta_salud": "SI",
            "alerta_tipo": "LESIONES",
            "alerta_subtipo": "MUSCULAR",
            "alerta_temporalidad": "CRONICA",
            "alerta_descripcion": "Evitar saltos de alto impacto.",
            "observaciones": "",
            "consentimiento": "on",
        }
        datos.update(cambios)
        return datos

    def test_lesion_exige_temporalidad(self):
        formulario = InscripcionJugadorForm(self.datos_validos(alerta_temporalidad=""))
        self.assertFalse(formulario.is_valid())
        self.assertIn("alerta_temporalidad", formulario.errors)

    def test_subcategoria_debe_corresponder_a_categoria(self):
        formulario = InscripcionJugadorForm(self.datos_validos(
            alerta_tipo="RESPIRATORIA",
            alerta_subtipo="MUSCULAR",
            alerta_temporalidad="",
        ))
        self.assertFalse(formulario.is_valid())
        self.assertIn("alerta_subtipo", formulario.errors)

    def test_categoria_no_lesional_no_exige_temporalidad(self):
        formulario = InscripcionJugadorForm(self.datos_validos(
            alerta_tipo="RESPIRATORIA",
            alerta_subtipo="ASMA",
            alerta_temporalidad="",
        ))
        self.assertTrue(formulario.is_valid(), formulario.errors)
        self.assertEqual(formulario.cleaned_data["alerta_temporalidad"], "")

    def test_no_alerta_limpia_campos_de_clasificacion(self):
        formulario = InscripcionJugadorForm(self.datos_validos(
            tiene_alerta_salud="NO",
            alerta_tipo="valor-ignorado",
            alerta_subtipo="valor-ignorado",
            alerta_temporalidad="valor-ignorado",
            alerta_descripcion="dato que debe ignorarse",
        ))
        self.assertTrue(formulario.is_valid(), formulario.errors)
        self.assertEqual(formulario.cleaned_data["alerta_tipo"], "")
        self.assertEqual(formulario.cleaned_data["alerta_subtipo"], "")
        self.assertEqual(formulario.cleaned_data["alerta_temporalidad"], "")
        self.assertEqual(formulario.cleaned_data["alerta_descripcion"], "")