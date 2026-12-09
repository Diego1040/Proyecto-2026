from pathlib import Path

from django.test import SimpleTestCase


ROOT = Path(__file__).resolve().parents[1]


class AlertasVisualesRF011Tests(SimpleTestCase):
    def test_hoja_de_estilos_incluye_los_cuatro_estados(self):
        css = (ROOT / "static" / "css" / "alertas.css").read_text(encoding="utf-8")
        for estado in ("info", "success", "warning", "error"):
            with self.subTest(estado=estado):
                self.assertIn(f".avisos .aviso.{estado}", css)
                self.assertIn(f".avisos .aviso.{estado}::before", css)

    def test_hoja_de_estilos_contempla_alertas_contextuales_del_plan(self):
        css = (ROOT / "static" / "css" / "alertas.css").read_text(encoding="utf-8")
        for selector in (".sesion-club .cat-aviso", ".sesion-club .tarjeta.alerta-convocatoria",
                         ".sesion-club .alerta-salud", ".sesion-club .cuidado .alerta"):
            with self.subTest(selector=selector):
                self.assertIn(selector, css)

    def test_plantilla_base_carga_la_hoja_de_alertas(self):
        base = (ROOT / "templates" / "base.html").read_text(encoding="utf-8")
        self.assertIn("css/alertas.css", base)

    def test_alertas_contextuales_de_nuevas_nominas_tienen_severidad(self):
        plantilla = (ROOT / "deportivo" / "templates" / "deportivo" / "nueva_nomina.html").read_text(encoding="utf-8")
        self.assertIn("alerta-visual alerta-visual--error", plantilla)

    def test_alertas_independientes_de_asistencia_y_nominas_usan_estilos_contextuales(self):
        asistencia = (ROOT / "deportivo" / "templates" / "deportivo" / "tomar_asistencia.html").read_text(encoding="utf-8")
        nominas = (ROOT / "deportivo" / "templates" / "deportivo" / "nominas.html").read_text(encoding="utf-8")
        self.assertIn('class="alerta-visual alerta-visual--info"', asistencia)
        self.assertIn('class="alerta-visual alerta-visual--warning"', asistencia)
        self.assertIn('class="alerta-visual alerta-visual--warning"', nominas)
        self.assertNotIn('class="aviso info"', asistencia)
        self.assertNotIn('class="aviso warning"', asistencia)
        self.assertNotIn('class="aviso warning"', nominas)
