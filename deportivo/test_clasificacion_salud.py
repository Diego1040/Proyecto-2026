from datetime import date

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase

from usuarios.models import (
    Apoderado, ApoderadoJugador, Jugador, CategoriaAlertaSalud,
    SubcategoriaAlertaSalud, TemporalidadAlertaSalud,
)
from .models import ReporteLesion
from .services import crear_reporte_lesion


class ClasificacionSaludReporteTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        Usuario = get_user_model()
        cls.usuario = Usuario.objects.create_user(
            rut="11111111-1",
            password="ClaveSegura!2026",
            email="apoderado@example.com",
        )
        cls.apoderado = Apoderado.objects.create(
            usuario=cls.usuario,
            rut="11111111-1",
            nombres="Apoderado",
            apellidos="Prueba",
            telefono="+56912345678",
            email="apoderado@example.com",
        )
        cls.jugador = Jugador.objects.create(
            rut="22222222-2",
            nombres="Jugador",
            apellidos="Prueba",
            fecha_nacimiento=date(2012, 5, 10),
            rama=Jugador.Rama.VARONES,
            estado=Jugador.Estado.ACTIVO,
        )
        ApoderadoJugador.objects.create(
            apoderado=cls.apoderado,
            jugador=cls.jugador,
            parentesco="Madre",
            es_principal=True,
            puede_gestionar=True,
            activo=True,
        )

    def crear_reporte(self, **cambios):
        datos = {
            "usuario": self.usuario,
            "jugador": self.jugador,
            "tipo": ReporteLesion.Tipo.LESION,
            "categoria_salud": CategoriaAlertaSalud.LESIONES,
            "subcategoria_salud": SubcategoriaAlertaSalud.MUSCULAR,
            "temporalidad_salud": TemporalidadAlertaSalud.CRONICA,
            "descripcion": "Evitar saltos de alto impacto.",
            "fecha_inicio": date.today(),
            "fecha_fin": None,
        }
        datos.update(cambios)
        return crear_reporte_lesion(**datos)

    def test_guarda_clasificacion_y_temporalidad(self):
        reporte = self.crear_reporte()
        self.assertEqual(reporte.categoria_salud, CategoriaAlertaSalud.LESIONES)
        self.assertEqual(reporte.subcategoria_salud, SubcategoriaAlertaSalud.MUSCULAR)
        self.assertEqual(reporte.temporalidad_salud, TemporalidadAlertaSalud.CRONICA)

    def test_rechaza_subcategoria_incompatible(self):
        with self.assertRaises(ValidationError):
            self.crear_reporte(
                categoria_salud=CategoriaAlertaSalud.RESPIRATORIA,
                subcategoria_salud=SubcategoriaAlertaSalud.MUSCULAR,
                temporalidad_salud="",
            )
        self.assertFalse(ReporteLesion.objects.exists())

    def test_rechaza_lesion_sin_temporalidad(self):
        with self.assertRaises(ValidationError):
            self.crear_reporte(temporalidad_salud="")
        self.assertFalse(ReporteLesion.objects.exists())
