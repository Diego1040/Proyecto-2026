from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase


class ModalInactivacionCuentaTemplateTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        ruta = Path(settings.BASE_DIR) / "templates" / "usuarios" / "gestion_usuarios_detalle.html"
        cls.plantilla = ruta.read_text(encoding="utf-8")

    def test_ambas_acciones_usan_modal_y_no_confirmacion_nativa(self):
        self.assertIn('id="modal-estado-cuenta"', self.plantilla)
        self.assertIn('value="{{ accion }}"', self.plantilla)
        self.assertNotIn('return confirm(', self.plantilla)

    def test_modal_tiene_acciones_accesibles_y_descripcion(self):
        self.assertIn('aria-labelledby="titulo-modal-estado"', self.plantilla)
        self.assertIn('aria-describedby="descripcion-modal-estado"', self.plantilla)
        self.assertIn('data-cancelar-modal-estado', self.plantilla)
        self.assertIn('Sus roles, perfiles e historial se conservarán.', self.plantilla)
        self.assertIn('La persona recuperará el acceso según sus roles y perfiles.', self.plantilla)

    def test_modal_reutiliza_validacion_del_formulario_y_bloquea_envio_repetido(self):
        self.assertIn('data-abrir-modal-estado', self.plantilla)
        self.assertIn('{% csrf_token %}', self.plantilla)
        self.assertIn('type="submit"', self.plantilla)
        self.assertIn('formulario.addEventListener("submit"', self.plantilla)
        self.assertIn('.disabled = true', self.plantilla)
