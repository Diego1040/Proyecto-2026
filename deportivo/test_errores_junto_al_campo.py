"""
Usabilidad (revisión del 4 de diciembre): en Calendario, Salud y restricciones
y Nueva nómina cada error se muestra debajo de su campo, igual que en la
planificación de entrenamientos. Arriba queda solo un aviso general.
"""
from django.urls import reverse
from django.test import TestCase

from .models import Evento, Nomina, ReporteLesion
from .services import LUGARES_PARTIDO
from . import tests as base_tests


def junto_al_campo(mensaje):
    return f'<span class="yerro">{mensaje}</span>'


class ErroresJuntoAlCampoTest(TestCase):
    # Reutiliza los datos de LesionTest (entrenador de U15, mamá de Tomás).
    setUpTestData = classmethod(base_tests.LesionTest.setUpTestData.__func__)
    datos_salud = base_tests.LesionTest.datos

    def test_calendario_muestra_cada_error_en_su_campo(self):
        self.client.force_login(self.entrenador)
        respuesta = self.client.post(reverse("deportivo:calendario"), {"tipo": "PARTIDO", "lugar_tipo": ""})
        self.assertContains(respuesta, junto_al_campo("El título es obligatorio."))
        self.assertContains(respuesta, junto_al_campo("La fecha es obligatoria."))
        self.assertContains(respuesta, junto_al_campo("La hora es obligatoria."))
        # Sin categoría, al entrenador se le pide elegirla (no se habla de Administración)
        self.assertContains(respuesta, junto_al_campo("Elige la categoría del evento."))
        self.assertNotContains(respuesta, "Solo Administración puede publicar")
        # El lugar se informa una sola vez
        self.assertContains(respuesta, "Elige el lugar del partido de la lista", count=1)
        self.assertNotContains(respuesta, "El lugar es obligatorio.")
        self.assertFalse(Evento.objects.exists())

    def test_salud_muestra_cada_error_en_su_campo(self):
        self.client.force_login(self.mama)
        respuesta = self.client.post(
            reverse("deportivo:mis_lesiones"),
            self.datos_salud(descripcion="", fecha_fin=""),
        )
        self.assertContains(respuesta, junto_al_campo("Indica las precauciones necesarias para el cuidado deportivo."))
        self.assertContains(respuesta, 'class="yerro">Indica hasta cuándo aplica')
        self.assertFalse(ReporteLesion.objects.exists())

    def test_nomina_muestra_cada_error_en_su_campo(self):
        self.client.force_login(self.entrenador)
        respuesta = self.client.post(reverse("deportivo:nueva_nomina"), {
            "categoria": self.u15.pk, "titulo": "", "lugar_tipo": LUGARES_PARTIDO[0],
        })
        self.assertContains(respuesta, junto_al_campo("Escribe el partido o rival de la nómina."))
        self.assertContains(respuesta, junto_al_campo("Indica la fecha del partido."))
        self.assertContains(respuesta, junto_al_campo("Selecciona al menos un jugador."))
        self.assertFalse(Nomina.objects.exists())
