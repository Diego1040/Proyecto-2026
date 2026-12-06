from pathlib import Path
import re

from django.conf import settings
from django.test import SimpleTestCase


class ModalInactivacionCuentaTemplateTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        ruta = Path(settings.BASE_DIR) / "templates" / "usuarios" / "gestion_usuarios_detalle.html"
        cls.plantilla = ruta.read_text(encoding="utf-8")

    def test_formulario_de_inactivacion_usa_modal_y_no_confirmacion_nativa(self):
        self.assertIn('id="form-inactivar-cuenta"', self.plantilla)
        self.assertIn('data-modal-inactivacion', self.plantilla)
        self.assertNotRegex(
            self.plantilla,
            r'onsubmit\s*=\s*"return\s+confirm\([^"\n]*inactivar esta cuenta',
        )

    def test_modal_tiene_acciones_accesibles_y_descripcion(self):
        self.assertIn('aria-labelledby="modal-inactivacion-titulo"', self.plantilla)
        self.assertIn('aria-describedby="modal-inactivacion-descripcion"', self.plantilla)
        self.assertIn('data-cancelar-inactivacion', self.plantilla)
        self.assertIn('data-confirmar-inactivacion', self.plantilla)
        self.assertIn('No se eliminarán sus perfiles ni su historial.', self.plantilla)

    def test_modal_solo_intercepta_la_inactivacion(self):
        self.assertIn('name="accion" value="inactivar"', self.plantilla)
        self.assertIn('name="accion" value="reactivar"', self.plantilla)
        self.assertIn('onsubmit="return confirm(', self.plantilla)
        self.assertIn('data-abrir-modal-inactivacion', self.plantilla)
        self.assertIn('abrir.addEventListener("click"', self.plantilla)
        self.assertIn('confirmar.addEventListener("click"', self.plantilla)
        self.assertIn('form.requestSubmit()', self.plantilla)
        self.assertNotIn('event.preventDefault()', self.plantilla)
