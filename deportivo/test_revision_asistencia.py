"""
Revisión RF por RF (2 de diciembre), conexiones de la asistencia:
- Una inasistencia JUSTIFICADA (licencia validada) no baja el % de asistencia,
  ni para la nómina ni para lo que ve el apoderado.
- El apoderado ve el motivo de cada justificación y el mismo criterio de % que la nómina.
- Lista ya cerrada: dice "solo lectura" y el listado dice "Ver lista".
- "Registrado por" se muestra una vez arriba, no repetido en cada jugador.
"""
from datetime import date, timedelta

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from usuarios.models import Apoderado, ApoderadoJugador, Categoria, Jugador

from .models import Asistencia, Entrenamiento, PerfilEntrenador
from .services import asistencia_reciente, candidatos_nomina, resumen_asistencia_mes


@override_settings(AYLLU_ASISTENCIA_MINIMA_NOMINA=50)
class RevisionAsistenciaTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("cargar_categorias", verbosity=0)
        Usuario = get_user_model()
        cls.u15 = Categoria.objects.get(nombre="U15 Varones")
        cls.entrenador = Usuario.objects.create_user(rut="33333333-3", password="Ayllu.Demo2026",
                                                     first_name="Felipe", last_name="Castillo")
        cls.entrenador.groups.add(Group.objects.get_or_create(name="Entrenador")[0])
        PerfilEntrenador.objects.create(usuario=cls.entrenador).categorias.add(cls.u15)
        cls.cuenta = Usuario.objects.create_user(rut="16384715-9", password="Ayllu.Demo2026")
        apoderado = Apoderado.objects.create(
            usuario=cls.cuenta, rut="16384715-9", nombres="Valentina", apellidos="Morales",
            telefono="+56 9 8765 4321", email="apoderada@example.com",
        )
        cls.jugador = Jugador.objects.create(
            rut="22333444-K", nombres="Tomas", apellidos="Vergara",
            fecha_nacimiento=date(2012, 2, 1), rama=Categoria.Rama.VARONES,
            estado=Jugador.Estado.ACTIVO, categoria_actual=cls.u15,
        )
        ApoderadoJugador.objects.create(apoderado=apoderado, jugador=cls.jugador, parentesco="Madre", es_principal=True)

    def setUp(self):
        self.hoy = timezone.localdate()

    def lista(self, dias_atras, estado, justificacion="", nombre="Técnico"):
        e = Entrenamiento.objects.create(categoria=self.u15, nombre=nombre, duracion=90,
                                         fecha=self.hoy - timedelta(days=dias_atras), creado_por=self.entrenador)
        Asistencia.objects.create(entrenamiento=e, jugador=self.jugador, estado=estado,
                                  justificacion=justificacion, registrado_por=self.entrenador)
        return e

    def test_justificadas_no_bajan_el_porcentaje_de_la_nomina(self):
        # Vino 1 vez y estuvo 3 con licencia: antes quedaba en 25% y bloqueado
        self.lista(2, "PRESENTE")
        for d in (5, 8, 11):
            self.lista(d, "JUSTIFICADO", "Licencia médica")
        self.assertEqual(asistencia_reciente(self.jugador), 100)
        candidato = next(c for c in candidatos_nomina(self.u15) if c["jugador"] == self.jugador)
        self.assertTrue(candidato["disponible"])

    def test_ausencias_sin_justificar_si_cuentan(self):
        self.lista(2, "PRESENTE")
        self.lista(5, "AUSENTE")
        self.lista(8, "AUSENTE")
        self.assertEqual(asistencia_reciente(self.jugador), 33)

    def test_solo_justificadas_queda_sin_porcentaje(self):
        self.lista(2, "JUSTIFICADO", "Licencia médica")
        self.assertIsNone(asistencia_reciente(self.jugador))

    def test_apoderado_porcentaje_igual_criterio_que_la_nomina(self):
        self.lista(0, "PRESENTE", nombre="Defensa zonal")
        self.lista(0, "JUSTIFICADO", "Licencia médica: esguince de tobillo")
        resumen = resumen_asistencia_mes(self.jugador)
        self.assertEqual(resumen["porcentaje"], 100)
        self.client.force_login(self.cuenta)
        respuesta = self.client.get(reverse("perfil_apoderado"))
        self.assertContains(respuesta, "Defensa zonal")
        self.assertContains(respuesta, "Licencia médica: esguince de tobillo")
        self.assertContains(respuesta, "no bajan el porcentaje")
        self.assertContains(respuesta, "1 de 2")

    def test_solo_justificadas_lo_explica(self):
        self.lista(0, "JUSTIFICADO", "Licencia médica")
        self.client.force_login(self.cuenta)
        respuesta = self.client.get(reverse("perfil_apoderado"))
        self.assertContains(respuesta, "solo inasistencias justificadas")

    def test_alta_y_edicion_comparten_controles_y_justificacion(self):
        e = self.lista(0, "JUSTIFICADO", "Viaje familiar")
        nueva = Entrenamiento.objects.create(
            categoria=self.u15, nombre="Sesión nueva", duracion=60,
            fecha=self.hoy, creado_por=self.entrenador,
        )
        self.client.force_login(self.entrenador)
        for sesion, accion in ((nueva, "Guardar asistencia"), (e, "Guardar cambios de la lista")):
            with self.subTest(sesion=sesion.pk):
                respuesta = self.client.get(reverse("deportivo:tomar_asistencia", args=[sesion.pk]))
                self.assertContains(respuesta, 'class="identificacion"')
                self.assertContains(respuesta, 'class="opciones" role="radiogroup"')
                self.assertContains(respuesta, 'class="campo justif"')
                self.assertContains(respuesta, accion)
                self.assertContains(respuesta, 'data-cuenta="JUSTIFICADO"')
        self.assertContains(respuesta, 'value="Viaje familiar"')

    def test_lista_cerrada_es_solo_lectura_y_registrado_por_una_vez(self):
        otro = Jugador.objects.create(
            rut="23100001-1", nombres="Lucas", apellidos="Saavedra",
            fecha_nacimiento=date(2012, 3, 1), rama=Categoria.Rama.VARONES,
            estado=Jugador.Estado.ACTIVO, categoria_actual=self.u15,
        )
        e = self.lista(10, "PRESENTE")
        Asistencia.objects.create(entrenamiento=e, jugador=otro, estado="PRESENTE", registrado_por=self.entrenador)
        self.client.force_login(self.entrenador)
        respuesta = self.client.get(reverse("deportivo:tomar_asistencia", args=[e.pk]))
        self.assertContains(respuesta, "Lista (solo lectura)")
        self.assertContains(respuesta, "Guardada por Felipe Castillo", count=1)
        self.assertNotContains(respuesta, "Registrado por")
        listado = self.client.get(reverse("deportivo:entrenamientos"))
        self.assertContains(listado, ">Ver lista</a>")
        self.assertContains(listado, "2/2 presentes")
