"""
Nueva nómina: las categorías sin jugadores activos aparecen marcadas
"(sin jugadores)" y no se pueden elegir, igual que al planificar entrenamientos.
"""
from datetime import date

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from usuarios.models import Categoria, Jugador

from .models import PerfilEntrenador


class NominaCategoriasSinJugadoresTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("cargar_categorias", verbosity=0)
        cls.u15 = Categoria.objects.get(nombre="U15 Varones")
        cls.u7 = Categoria.objects.get(nombre="U7 Mixto")
        cls.entrenador = get_user_model().objects.create_user(rut="33333333-3", password="Ayllu.Demo2026")
        cls.entrenador.groups.add(Group.objects.get_or_create(name="Entrenador")[0])
        PerfilEntrenador.objects.create(usuario=cls.entrenador).categorias.add(cls.u15, cls.u7)
        Jugador.objects.create(rut="23100013-5", nombres="Lucas", apellidos="Saavedra",
                               fecha_nacimiento=date(2012, 1, 1), rama=Categoria.Rama.VARONES,
                               estado=Jugador.Estado.ACTIVO, categoria_actual=cls.u15)

    def test_categoria_sin_jugadores_aparece_deshabilitada(self):
        self.client.force_login(self.entrenador)
        respuesta = self.client.get(reverse("deportivo:nueva_nomina"))
        self.assertContains(respuesta, f'<option value="{self.u7.pk}" disabled>{self.u7} (sin jugadores)</option>', html=True)
        self.assertContains(respuesta, f'<option value="{self.u15.pk}">{self.u15}</option>', html=True)
