"""
RF-007: "fechas y textos fuera de rango se rechazan".
El objetivo del entrenamiento debe tener un largo mínimo (por defecto 5 caracteres).
"""
from datetime import date, timedelta

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from usuarios.models import Categoria, Jugador

from .models import Entrenamiento, PerfilEntrenador


class ObjetivoMinimoTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("cargar_categorias", verbosity=0)
        cls.u15 = Categoria.objects.get(nombre="U15 Varones")
        cls.entrenador = get_user_model().objects.create_user(rut="33333333-3", password="Ayllu.Demo2026")
        cls.entrenador.groups.add(Group.objects.get_or_create(name="Entrenador")[0])
        PerfilEntrenador.objects.create(usuario=cls.entrenador).categorias.add(cls.u15)
        Jugador.objects.create(rut="23100013-5", nombres="Lucas", apellidos="Saavedra",
                               fecha_nacimiento=date(2012, 1, 1), rama=Categoria.Rama.VARONES,
                               estado=Jugador.Estado.ACTIVO, categoria_actual=cls.u15)

    def planificar(self, objetivo):
        self.client.force_login(self.entrenador)
        return self.client.post(reverse("deportivo:entrenamientos"), {
            "categoria_id": self.u15.pk, "tipo": "Técnico", "nombre": "Técnico",
            "fecha": (timezone.localdate() + timedelta(days=2)).isoformat(),
            "hora_inicio": "18:30", "duracion": 90, "objetivo": objetivo,
        }, follow=True)

    def test_objetivo_muy_corto_se_rechaza(self):
        for objetivo in ("x", "  ab  "):
            with self.subTest(objetivo=objetivo):
                respuesta = self.planificar(objetivo)
                self.assertContains(respuesta, "al menos 5 caracteres")
        self.assertFalse(Entrenamiento.objects.exists())

    def test_objetivo_con_largo_minimo_se_acepta(self):
        self.planificar("Pases")
        self.assertEqual(Entrenamiento.objects.count(), 1)

    def test_formulario_indica_el_minimo(self):
        self.client.force_login(self.entrenador)
        respuesta = self.client.get(reverse("deportivo:entrenamientos"))
        self.assertContains(respuesta, 'minlength="5"')
