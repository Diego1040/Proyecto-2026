"""
Revisión del equipo (2 de diciembre): el historial de "Salud y restricciones"
se ve agrupado por jugador (desplegable), con una línea compacta por reporte,
ordenado por importancia (pendiente → vigente → terminada → rechazado)
y el detalle (descripción, comentario) solo al abrirlo.
"""
from datetime import timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from usuarios.models import ApoderadoJugador

from . import tests as base_tests
from .models import ReporteLesion
from .services import situacion_reporte


class HistorialAgrupadoTest(TestCase):
    setUpTestData = classmethod(base_tests.LesionTest.setUpTestData.__func__)
    reporte = base_tests.LesionTest.reporte

    def setUp(self):
        self.hoy = timezone.localdate()
        self.url = reverse("deportivo:mis_lesiones")

    def test_situacion_de_cada_reporte(self):
        h = self.hoy
        casos = [
            (dict(estado=ReporteLesion.Estado.PENDIENTE), "pendiente"),
            (dict(estado=ReporteLesion.Estado.VALIDADO, fecha_inicio=h, fecha_fin=h + timedelta(days=3)), "vigente"),
            (dict(estado=ReporteLesion.Estado.VALIDADO, fecha_inicio=h - timedelta(days=9), fecha_fin=h - timedelta(days=2)), "terminada"),
            (dict(estado=ReporteLesion.Estado.RECHAZADO), "rechazado"),
        ]
        for cambios, esperado in casos:
            with self.subTest(esperado=esperado):
                self.assertEqual(situacion_reporte(self.reporte(**cambios), h)[0], esperado)

    def test_agrupa_por_jugador_y_ordena_por_importancia(self):
        apoderada = ApoderadoJugador.objects.get(jugador=self.tomas).apoderado
        ApoderadoJugador.objects.create(apoderado=apoderada, jugador=self.sofia, parentesco="MADRE", es_principal=True)
        h = self.hoy
        self.reporte(descripcion="Terminada vieja", estado=ReporteLesion.Estado.VALIDADO,
                     fecha_inicio=h - timedelta(days=20), fecha_fin=h - timedelta(days=10))
        self.reporte(descripcion="Esperando revision", estado=ReporteLesion.Estado.PENDIENTE)
        self.reporte(descripcion="Sigue vigente", estado=ReporteLesion.Estado.VALIDADO,
                     fecha_inicio=h, fecha_fin=h + timedelta(days=5))
        self.reporte(jugador=self.sofia, descripcion="Asma de Sofia", estado=ReporteLesion.Estado.VALIDADO,
                     fecha_inicio=h, fecha_fin=h + timedelta(days=5))
        self.client.force_login(self.mama)
        html = self.client.get(self.url, {"vista": "historial"}).content.decode()
        self.assertEqual(html.count('class="tarjeta grupo-jugador"'), 2)
        # Dentro de Tomás: pendiente, luego vigente, luego terminada
        self.assertLess(html.index("Esperando revision"), html.index("Sigue vigente"))
        self.assertLess(html.index("Sigue vigente"), html.index("Terminada vieja"))
        self.assertIn("1 pendiente", html)
        self.assertIn("Pendiente de revisión", html)
        self.assertIn(">Terminada<", html)
        # Sin filtro los grupos parten cerrados; filtrando un jugador, abierto
        self.assertNotIn('grupo-jugador" open', html)
        filtrado = self.client.get(self.url, {"vista": "historial", "jugador": self.sofia.pk}).content.decode()
        self.assertIn('grupo-jugador" open', filtrado)
        self.assertIn("Asma de Sofia", filtrado)
        self.assertNotIn("Sigue vigente", filtrado)

    def test_sin_fecha_de_termino_lo_dice(self):
        self.reporte(estado=ReporteLesion.Estado.VALIDADO, fecha_fin=None)
        self.client.force_login(self.mama)
        self.assertContains(self.client.get(self.url, {"vista": "historial"}), "sin término")
