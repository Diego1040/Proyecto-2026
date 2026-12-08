from pathlib import Path

from django.test import SimpleTestCase


class AlertaMorosidadDescartableTest(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        raiz = Path(__file__).resolve().parents[1]
        cls.plantilla = (raiz / "finanzas/templates/finanzas/mis_cuotas.html").read_text(encoding="utf-8")
        cls.css = (raiz / "static/css/alertas.css").read_text(encoding="utf-8")

    def test_alerta_incluye_boton_de_cierre_accesible(self):
        self.assertIn('data-alerta-descartable', self.plantilla)
        self.assertIn('data-cerrar-alerta', self.plantilla)
        self.assertIn('type="button"', self.plantilla)
        self.assertIn('aria-label="Cerrar aviso"', self.plantilla)

    def test_cierre_solo_elimina_el_elemento_del_dom(self):
        self.assertIn('botonCerrar.addEventListener("click", () => alerta.remove())', self.plantilla)
        self.assertNotIn('localStorage', self.plantilla)
        self.assertNotIn('sessionStorage', self.plantilla)

    def test_boton_tiene_estilos_visibles_y_foco_accesible(self):
        self.assertIn('.alerta-convocatoria__cerrar', self.css)
        self.assertIn('.alerta-convocatoria__cerrar:focus-visible', self.css)
