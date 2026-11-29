import re
from datetime import date, timedelta

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from usuarios.models import Categoria, Jugador

from .models import Nomina, PerfilEntrenador

RUTS = ["23100001-1", "23100002-K", "23100003-8", "23100004-6", "23100005-4", "23100006-2"]


class MinimoJugadoresNominaTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("cargar_categorias", verbosity=0)
        cls.u15 = Categoria.objects.get(nombre="U15 Varones")
        cls.entrenador = get_user_model().objects.create_user(rut="33333333-3", password="Ayllu.Demo2026")
        cls.entrenador.groups.add(Group.objects.get_or_create(name="Entrenador")[0])
        PerfilEntrenador.objects.create(usuario=cls.entrenador).categorias.add(cls.u15)
        cls.jugadores = [
            Jugador.objects.create(
                rut=rut, nombres=f"Jugador{i}", apellidos="Prueba",
                fecha_nacimiento=date(2012, 1, i + 1), rama=Categoria.Rama.VARONES,
                estado=Jugador.Estado.ACTIVO, categoria_actual=cls.u15,
            )
            for i, rut in enumerate(RUTS)
        ]

    def enviar(self, cantidad):
        self.client.force_login(self.entrenador)
        return self.client.post(reverse("deportivo:nueva_nomina"), {
            "categoria": self.u15.pk,
            "titulo": "Ayllu vs Arica",
            "fecha": (timezone.localdate() + timedelta(days=3)).isoformat(),
            "lugar": "Gimnasio Epicentro",
            "jugadores": [j.pk for j in self.jugadores[:cantidad]],
        }, follow=True)

    def test_con_menos_de_5_no_se_genera(self):
        respuesta = self.enviar(4)
        self.assertContains(respuesta, "al menos 5 jugadores")
        self.assertFalse(Nomina.objects.exists())

    def test_si_hay_error_se_conservan_los_datos(self):
        respuesta = self.enviar(2)
        self.assertContains(respuesta, 'value="Ayllu vs Arica"')
        self.assertContains(respuesta, 'value="Gimnasio Epicentro"')
        marcados = re.findall(r"\bchecked\s*>", respuesta.content.decode())
        self.assertEqual(len(marcados), 2)

    def test_con_5_si_se_genera(self):
        self.enviar(5)
        self.assertEqual(Nomina.objects.get().integrantes.count(), 5)

    def test_formulario_muestra_minimo_y_maximo(self):
        self.client.force_login(self.entrenador)
        respuesta = self.client.get(reverse("deportivo:nueva_nomina"), {"categoria": self.u15.pk})
        self.assertContains(respuesta, "Mínimo 5 y máximo 12 jugadores.")

    @override_settings(AYLLU_MIN_JUGADORES_NOMINA=3)
    def test_minimo_se_puede_cambiar_en_settings(self):
        self.enviar(3)
        self.assertTrue(Nomina.objects.exists())