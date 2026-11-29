from datetime import date

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from usuarios.models import AlertaSalud, Apoderado, ApoderadoJugador, Categoria, Jugador

from .models import Entrenamiento, PerfilEntrenador


class EntrenadorVeSaludYContactoTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("cargar_categorias", verbosity=0)
        Usuario = get_user_model()
        cls.u15 = Categoria.objects.get(nombre="U15 Varones")
        cls.u13 = Categoria.objects.get(nombre="U13 Damas")

        cls.entrenador = Usuario.objects.create_user(rut="33333333-3", password="Ayllu.Demo2026")
        cls.entrenador.groups.add(Group.objects.get_or_create(name="Entrenador")[0])
        PerfilEntrenador.objects.create(usuario=cls.entrenador).categorias.add(cls.u15)

        cls.otro_entrenador = Usuario.objects.create_user(rut="44444444-4", password="Ayllu.Demo2026")
        cls.otro_entrenador.groups.add(Group.objects.get_or_create(name="Entrenador")[0])
        PerfilEntrenador.objects.create(usuario=cls.otro_entrenador).categorias.add(cls.u13)

        cls.tomas = Jugador.objects.create(
            rut="22333444-K", nombres="Tomas", apellidos="Vergara",
            fecha_nacimiento=date(2012, 2, 1), rama=Categoria.Rama.VARONES,
            estado=Jugador.Estado.ACTIVO, categoria_actual=cls.u15,
        )
        cls.lucas = Jugador.objects.create(
            rut="21987654-8", nombres="Lucas", apellidos="Rojas",
            fecha_nacimiento=date(2012, 5, 1), rama=Categoria.Rama.VARONES,
            estado=Jugador.Estado.ACTIVO, categoria_actual=cls.u15,
        )
        AlertaSalud.objects.create(
            jugador=cls.tomas, categoria="RESPIRATORIA", subcategoria="ASMA",
            tipo="Asma", descripcion="Lleva inhalador en el bolso.",
        )
        apoderada = Apoderado.objects.create(
            rut="16384715-9", nombres="Valentina", apellidos="Morales",
            telefono="+56 9 8765 4321", email="apoderada@example.com",
        )
        ApoderadoJugador.objects.create(
            apoderado=apoderada, jugador=cls.tomas, parentesco="Madre", es_principal=True,
        )
        cls.entrenamiento = Entrenamiento.objects.create(
            categoria=cls.u15, nombre="Técnico", duracion=90,
            fecha=timezone.localdate(), creado_por=cls.entrenador,
        )

    def url(self):
        return reverse("deportivo:tomar_asistencia", args=[self.entrenamiento.pk])

    def test_entrenador_ve_alerta_y_contacto_del_apoderado(self):
        self.client.force_login(self.entrenador)
        respuesta = self.client.get(self.url())
        self.assertContains(respuesta, "⚠ Asma")
        self.assertContains(respuesta, "Lleva inhalador en el bolso.")
        self.assertContains(respuesta, "Madre: Valentina Morales")
        self.assertContains(respuesta, 'href="tel:+56987654321"')

    def test_jugador_sin_datos_no_muestra_bloque(self):
        self.client.force_login(self.entrenador)
        respuesta = self.client.get(self.url())
        contenido = respuesta.content.decode()
        bloque_lucas = contenido[contenido.index("Lucas Rojas"):]
        bloque_lucas = bloque_lucas[:bloque_lucas.find('class="opciones"')]
        self.assertNotIn("⚠", bloque_lucas)

    def test_alerta_inactiva_no_se_muestra(self):
        AlertaSalud.objects.filter(jugador=self.tomas).update(activa=False)
        self.client.force_login(self.entrenador)
        respuesta = self.client.get(self.url())
        self.assertNotContains(respuesta, "⚠ Asma")

    def test_adulto_muestra_su_contacto_de_emergencia(self):
        adulto = Jugador.objects.create(
            rut="19876543-0", nombres="Diego", apellidos="Pino",
            fecha_nacimiento=date(2000, 1, 1), rama=Categoria.Rama.VARONES,
            estado=Jugador.Estado.ACTIVO, categoria_actual=self.u15,
            nombre_contacto_emergencia="Ana Pino", telefono_contacto_emergencia="+56 9 1111 2222",
        )
        self.client.force_login(self.entrenador)
        respuesta = self.client.get(self.url())
        self.assertContains(respuesta, "Contacto de emergencia: Ana Pino")
        adulto.delete()

    def test_entrenador_de_otra_categoria_no_ve_los_datos(self):
        self.client.force_login(self.otro_entrenador)
        respuesta = self.client.get(self.url())
        self.assertEqual(respuesta.status_code, 404)
