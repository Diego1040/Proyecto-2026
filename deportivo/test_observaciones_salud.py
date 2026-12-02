"""
Observaciones del profe (1 de diciembre) sobre "Salud y restricciones":
- Separar "Reportar" del "Historial".
- Historial con filtros y paginación.
- "Hasta" no puede ser antes de "Desde"; límites de fecha en el formulario; fechas en español.
"""
from datetime import timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from .models import ReporteLesion
from . import tests as base_tests


class SaludObservacionesTest(TestCase):
    # Reutiliza los datos de LesionTest (mamá, Tomás, Sofía, entrenadores)
    # sin volver a correr sus tests.
    setUpTestData = classmethod(base_tests.LesionTest.setUpTestData.__func__)
    datos = base_tests.LesionTest.datos
    reporte = base_tests.LesionTest.reporte

    def test_reportar_e_historial_estan_separados(self):
        self.reporte(descripcion="Esguince de tobillo")
        self.client.force_login(self.mama)
        url = reverse("deportivo:mis_lesiones")
        reportar = self.client.get(url)
        self.assertContains(reportar, "Enviar reporte")
        self.assertNotContains(reportar, "Esguince de tobillo")
        historial = self.client.get(url, {"vista": "historial"})
        self.assertContains(historial, "Esguince de tobillo")
        self.assertNotContains(historial, "Enviar reporte")
        self.assertContains(historial, "Historial (1)")

    def test_despues_de_reportar_va_al_historial(self):
        self.client.force_login(self.mama)
        url = reverse("deportivo:mis_lesiones")
        respuesta = self.client.post(url, self.datos(), follow=True)
        self.assertRedirects(respuesta, f"{url}?vista=historial")
        self.assertContains(respuesta, "Reporte enviado")

    def test_historial_filtra_por_estado_y_pagina(self):
        for i in range(22):
            self.reporte(descripcion=f"Reporte {i:02d}")
        self.reporte(descripcion="Ya validado", estado=ReporteLesion.Estado.VALIDADO)
        self.client.force_login(self.mama)
        url = reverse("deportivo:mis_lesiones")
        validados = self.client.get(url, {"vista": "historial", "estado": "VALIDADO"})
        self.assertContains(validados, "Ya validado")
        self.assertNotContains(validados, "Reporte 00")
        pagina1 = self.client.get(url, {"vista": "historial"})
        self.assertContains(pagina1, "Página 1 de 2")
        pagina2 = self.client.get(url, {"vista": "historial", "pagina": 2})
        self.assertContains(pagina2, "Página 2 de 2")
        # Valores inventados no rompen la página
        for params in ({"estado": "x"}, {"jugador": "abc"}, {"pagina": "999"}):
            with self.subTest(params=params):
                self.assertEqual(self.client.get(url, {"vista": "historial", **params}).status_code, 200)

    def test_formulario_trae_limites_de_fecha(self):
        self.client.force_login(self.mama)
        respuesta = self.client.get(reverse("deportivo:mis_lesiones"))
        hoy = timezone.localdate()
        self.assertContains(respuesta, f'min="{(hoy - timedelta(days=365)).isoformat()}"')
        self.assertContains(respuesta, f'max="{(hoy + timedelta(days=30)).isoformat()}"')
        self.assertContains(respuesta, 'Intl.DateTimeFormat("es-CL"')

    def test_hasta_antes_de_desde_se_rechaza(self):
        self.client.force_login(self.mama)
        hoy = timezone.localdate()
        self.client.post(reverse("deportivo:mis_lesiones"), self.datos(
            fecha_inicio=hoy.isoformat(), fecha_fin=(hoy - timedelta(days=1)).isoformat()))
        self.client.post(reverse("deportivo:mis_lesiones"), self.datos(
            fecha_inicio=hoy.isoformat(), fecha_fin=(hoy + timedelta(days=400)).isoformat()))
        self.assertFalse(ReporteLesion.objects.exists())


class HastaObligatorioTest(TestCase):
    """Sin fecha de término una restricción quedaría vigente para siempre."""
    setUpTestData = classmethod(base_tests.LesionTest.setUpTestData.__func__)
    datos = base_tests.LesionTest.datos

    def test_sin_hasta_se_rechaza(self):
        self.client.force_login(self.mama)
        datos = self.datos()
        datos["fecha_fin"] = ""
        respuesta = self.client.post(reverse("deportivo:mis_lesiones"), datos)
        self.assertFalse(ReporteLesion.objects.exists())
        self.assertContains(respuesta, "Indica hasta cuándo aplica")

    def test_cronica_sin_termino_es_alerta_no_restriccion(self):
        from usuarios.models import CategoriaAlertaSalud, SubcategoriaAlertaSalud, TemporalidadAlertaSalud
        from .services import restricciones_vigentes
        cronica = ReporteLesion.objects.create(
            jugador=self.tomas, tipo=ReporteLesion.Tipo.RESTRICCION, descripcion="Tendinitis crónica",
            fecha_inicio=timezone.localdate() - timedelta(days=60), fecha_fin=None,
            estado=ReporteLesion.Estado.VALIDADO, reportado_por=self.mama,
            categoria_salud=CategoriaAlertaSalud.LESIONES, subcategoria_salud=SubcategoriaAlertaSalud.MUSCULAR,
            temporalidad_salud=TemporalidadAlertaSalud.CRONICA,
        )
        self.assertNotIn(self.tomas.pk, restricciones_vigentes([self.tomas]))
        cronica.fecha_fin = timezone.localdate() + timedelta(days=3)
        cronica.save()
        self.assertIn(self.tomas.pk, restricciones_vigentes([self.tomas]))
