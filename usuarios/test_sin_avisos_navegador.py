"""
Usabilidad (revisión del 4 de diciembre): estos formularios muestran los
mensajes del sistema, en español y junto al campo, en vez del aviso del
navegador ("Completa este campo"). Observación del profe del 1 de diciembre.
"""
import re

from django.template.loader import get_template
from django.test import SimpleTestCase

FORMULARIOS = [
    # (plantilla, texto que identifica el formulario)
    ("usuarios/solicitud_detalle.html", 'id="form-resolver-solicitud"'),
    ("finanzas/crear_beca.html", 'method="post"'),
    ("finanzas/crear_cuota.html", 'class="tarjeta pad"'),
    ("usuarios/importacion_jugadores.html", 'class="tarjeta hu19-carga"'),
    ("institucional/miembros.html", 'method="post"'),
    ("finanzas/cobranza_jugador.html", 'class="tarjeta pad"'),
    ("usuarios/importacion_jugadores.html", "importacion_jugadores_confirmar"),
]


def etiqueta_form(fuente, marca):
    """Devuelve la etiqueta <form ...> completa que contiene la marca."""
    for etiqueta in re.findall(r"<form\b[^>]*>", fuente, re.S):
        if marca in etiqueta:
            return etiqueta
    return ""


class SinAvisosDelNavegadorTest(SimpleTestCase):
    def test_formularios_usan_mensajes_del_sistema(self):
        for plantilla, marca in FORMULARIOS:
            with self.subTest(plantilla=plantilla):
                fuente = get_template(plantilla).template.source
                etiqueta = etiqueta_form(fuente, marca)
                self.assertTrue(etiqueta, f"No se encontró el formulario en {plantilla}")
                self.assertIn("novalidate", etiqueta)

    def test_rechazo_sin_motivo_se_avisa_junto_al_campo(self):
        fuente = get_template("usuarios/solicitud_detalle.html").template.source
        self.assertIn("Indica el motivo del rechazo.", fuente)
        self.assertIn("Elige si apruebas o rechazas la solicitud.", fuente)

    def test_textos_de_cuotas_en_singular_y_plural(self):
        for plantilla in ("finanzas/mis_cuotas.html", "finanzas/pagos.html"):
            with self.subTest(plantilla=plantilla):
                fuente = get_template(plantilla).template.source
                self.assertNotIn("}} cuotas registradas", fuente)
                self.assertIn("registrada{{ grupo.cuotas|length|pluralize }}", fuente)
