"""
Usabilidad (revisión del 4 de diciembre):
- Los formularios del módulo deportivo se envían una sola vez (sin registros
  duplicados por doble clic). Usan el mismo diálogo que Institucional.
- Las acciones que no se pueden deshacer piden confirmación:
  generar una nómina y validar o rechazar un reporte de salud.
"""
from datetime import date

from django.contrib.auth.models import Group
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from deportivo.models import PerfilEntrenador, ReporteLesion
from usuarios.models import Categoria, Jugador, Usuario


class ConfirmacionYEnvioUnicoTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("cargar_categorias", verbosity=0)
        cls.categoria = Categoria.objects.get(nombre="U15 Varones")
        cls.entrenador = Usuario.objects.create_user(rut="33333333-3")
        cls.entrenador.groups.add(Group.objects.get_or_create(name="Entrenador")[0])
        PerfilEntrenador.objects.create(usuario=cls.entrenador).categorias.add(cls.categoria)
        cls.jugador = Jugador.objects.create(
            nombres="Lucas", apellidos="Saavedra", rut="23100013-5", estado=Jugador.Estado.ACTIVO,
            rama=Categoria.Rama.VARONES, categoria_actual=cls.categoria, fecha_nacimiento=date(2012, 1, 1),
        )

    def setUp(self):
        self.client.force_login(self.entrenador)

    def test_formularios_cargan_el_dialogo_y_el_envio_unico(self):
        for nombre in ("entrenamientos", "calendario", "nueva_nomina", "revisar_lesiones"):
            with self.subTest(pantalla=nombre):
                respuesta = self.client.get(reverse(f"deportivo:{nombre}"))
                self.assertContains(respuesta, "data-dialogo-confirmar")
                self.assertContains(respuesta, "institucional/confirmacion.js")

    def test_generar_nomina_pide_confirmacion(self):
        respuesta = self.client.get(reverse("deportivo:nueva_nomina"), {"categoria": self.categoria.pk})
        self.assertContains(respuesta, 'data-titulo="Generar nómina"')

    def test_revisar_reporte_pide_confirmacion(self):
        ReporteLesion.objects.create(
            jugador=self.jugador, tipo=ReporteLesion.Tipo.values[0], descripcion="Reposo",
            fecha_inicio=date.today(), reportado_por=self.entrenador,
        )
        respuesta = self.client.get(reverse("deportivo:revisar_lesiones"))
        self.assertContains(respuesta, 'data-titulo="Confirmar revisión"')
