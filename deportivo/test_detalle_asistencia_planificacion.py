"""Pruebas del detalle histórico de asistencia dentro de la planificación."""
from datetime import date, timedelta

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from usuarios.models import Categoria, Jugador

from .models import Asistencia, Entrenamiento, PerfilEntrenador


class DetalleAsistenciaPlanificacionTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("cargar_categorias", verbosity=0)
        Usuario = get_user_model()
        cls.categoria = Categoria.objects.get(nombre="U15 Varones")
        cls.entrenador = Usuario.objects.create_user(
            rut="33333333-3", password="Ayllu.Demo2026",
            first_name="Felipe", last_name="Castillo",
        )
        cls.entrenador.groups.add(Group.objects.get_or_create(name="Entrenador")[0])
        PerfilEntrenador.objects.create(usuario=cls.entrenador).categorias.add(cls.categoria)
        cls.jugadores = [
            Jugador.objects.create(
                rut=rut, nombres=nombres, apellidos=apellidos,
                fecha_nacimiento=date(2012, 1, indice + 1),
                rama=Categoria.Rama.VARONES,
                estado=Jugador.Estado.ACTIVO, categoria_actual=cls.categoria,
            )
            for indice, (rut, nombres, apellidos) in enumerate([
                ("23100021-6", "Lucas", "Saavedra"),
                ("23100022-4", "Mateo", "Rojas"),
                ("23100023-2", "Sofia", "Mamani"),
            ])
        ]

    def crear_entrenamiento(self):
        return Entrenamiento.objects.create(
            categoria=self.categoria,
            nombre="Entrenamiento Técnico",
            duracion=90,
            fecha=timezone.localdate() - timedelta(days=5),
            hora_inicio="15:00",
            objetivo="Trabajo de defensa y transición",
            responsable=self.entrenador,
            creado_por=self.entrenador,
        )

    def abrir_detalle(self, entrenamiento):
        self.client.force_login(self.entrenador)
        return self.client.get(reverse("deportivo:editar_planificacion", args=[entrenamiento.pk]))

    def test_detalle_muestra_jugadores_estados_y_justificacion(self):
        entrenamiento = self.crear_entrenamiento()
        Asistencia.objects.create(
            entrenamiento=entrenamiento, jugador=self.jugadores[0],
            estado=Asistencia.Estado.PRESENTE, registrado_por=self.entrenador,
        )
        Asistencia.objects.create(
            entrenamiento=entrenamiento, jugador=self.jugadores[1],
            estado=Asistencia.Estado.AUSENTE, registrado_por=self.entrenador,
        )
        Asistencia.objects.create(
            entrenamiento=entrenamiento, jugador=self.jugadores[2],
            estado=Asistencia.Estado.JUSTIFICADO,
            justificacion="Licencia médica: reposo deportivo",
            registrado_por=self.entrenador,
        )

        respuesta = self.abrir_detalle(entrenamiento)

        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "Asistencia del entrenamiento")
        self.assertContains(respuesta, "Lucas Saavedra")
        self.assertContains(respuesta, "Mateo Rojas")
        self.assertContains(respuesta, "Sofia Mamani")
        self.assertContains(respuesta, "Presente")
        self.assertContains(respuesta, "Ausente")
        self.assertContains(respuesta, "Justificado")
        self.assertContains(respuesta, "Licencia médica: reposo deportivo")
        self.assertContains(respuesta, "Registrados:")
        self.assertContains(respuesta, "Felipe Castillo")
        self.assertEqual(respuesta.context["resumen_asistencia"], {
            "total": 3, "presentes": 1, "ausentes": 1, "justificados": 1,
        })

    def test_detalle_informa_cuando_no_se_registro_asistencia(self):
        entrenamiento = self.crear_entrenamiento()

        respuesta = self.abrir_detalle(entrenamiento)

        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "No se registró asistencia para este entrenamiento")
        self.assertFalse(respuesta.context["tiene_asistencia"])
        self.assertEqual(respuesta.context["asistencias"], [])

    def test_asistencia_se_muestra_solo_lectura_sin_formulario_de_edicion(self):
        entrenamiento = self.crear_entrenamiento()
        Asistencia.objects.create(
            entrenamiento=entrenamiento, jugador=self.jugadores[0],
            estado=Asistencia.Estado.PRESENTE, registrado_por=self.entrenador,
        )

        respuesta = self.abrir_detalle(entrenamiento)

        self.assertContains(respuesta, "Registro histórico de solo lectura")
        self.assertNotContains(respuesta, 'name="estado_')
        self.assertNotContains(respuesta, 'name="justificacion_')

    def test_entrenamiento_pasado_muestra_planificacion_como_datos(self):
        entrenamiento = self.crear_entrenamiento()

        respuesta = self.abrir_detalle(entrenamiento)

        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "Datos de la planificación")
        self.assertContains(respuesta, "Entrenamiento finalizado")
        self.assertContains(respuesta, "Entrenamiento Técnico")
        self.assertContains(respuesta, "Felipe Castillo")
        self.assertContains(respuesta, entrenamiento.fecha.strftime("%d/%m/%Y"))
        self.assertContains(respuesta, "15:00")
        self.assertContains(respuesta, "90 minutos")
        self.assertContains(respuesta, "Trabajo de defensa y transición")
        self.assertNotContains(respuesta, 'name="fecha"')
        self.assertNotContains(respuesta, 'name="hora_inicio"')
        self.assertNotContains(respuesta, 'name="duracion"')
        self.assertNotContains(respuesta, 'name="objetivo"')
