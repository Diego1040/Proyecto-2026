from datetime import date

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from usuarios.models import Apoderado, ApoderadoJugador, Categoria, Jugador

from .models import Asistencia, Entrenamiento
from .services import resumen_asistencia_mes


class DetalleAsistenciaApoderadoTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("cargar_categorias", verbosity=0)
        Usuario = get_user_model()
        u15 = Categoria.objects.get(nombre="U15 Varones")
        entrenador = Usuario.objects.create_user(rut="33333333-3", password="Ayllu.Demo2026")
        cls.cuenta = Usuario.objects.create_user(rut="16384715-9", password="Ayllu.Demo2026")
        apoderado = Apoderado.objects.create(
            usuario=cls.cuenta, rut="16384715-9", nombres="Valentina", apellidos="Morales",
            telefono="+56 9 8765 4321", email="apoderada@example.com",
        )
        cls.jugador = Jugador.objects.create(
            rut="22333444-K", nombres="Tomas", apellidos="Vergara",
            fecha_nacimiento=date(2012, 2, 1), rama=Categoria.Rama.VARONES,
            estado=Jugador.Estado.ACTIVO, categoria_actual=u15,
        )
        ApoderadoJugador.objects.create(apoderado=apoderado, jugador=cls.jugador, parentesco="Madre", es_principal=True)

        hoy = timezone.localdate()
        cls.inicio_mes = hoy.replace(day=1)
        for dia, nombre, estado in [(1, "Tiro libre", "PRESENTE"), (2, "Defensa zonal", "AUSENTE")]:
            entrenamiento = Entrenamiento.objects.create(
                categoria=u15, nombre=nombre, duracion=90,
                fecha=cls.inicio_mes.replace(day=dia), creado_por=entrenador,
            )
            Asistencia.objects.create(
                entrenamiento=entrenamiento, jugador=cls.jugador, estado=estado, registrado_por=entrenador,
            )

    def test_resumen_incluye_detalle_ordenado(self):
        resumen = resumen_asistencia_mes(self.jugador, hoy=self.inicio_mes.replace(day=15))
        self.assertEqual([d["entrenamiento"] for d in resumen["detalle"]], ["Defensa zonal", "Tiro libre"])
        self.assertEqual(resumen["detalle"][0]["estado_texto"], "Ausente")

    def test_apoderado_ve_el_detalle_de_su_pupilo(self):
        self.client.force_login(self.cuenta)
        respuesta = self.client.get(reverse("perfil_apoderado"))
        self.assertContains(respuesta, "Ver detalle por entrenamiento")
        self.assertContains(respuesta, "Defensa zonal")
        self.assertContains(respuesta, "Ausente")
        self.assertContains(respuesta, "Tiro libre")
