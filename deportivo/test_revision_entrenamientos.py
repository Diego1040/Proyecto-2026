"""
Revisión del equipo (2 de diciembre):
- No se puede planificar en una categoría sin jugadores activos
  (no habría a quién pasar lista). Editar uno existente sí se permite.
- Un entrenamiento antiguo sin lista no muestra "Pasar lista" si ya pasó el plazo;
  Administración sí puede.
"""
from datetime import date, time, timedelta

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from usuarios.models import Categoria, Jugador

from .models import Entrenamiento, PerfilEntrenador


class RevisionEntrenamientosTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("cargar_categorias", verbosity=0)
        Usuario = get_user_model()
        cls.u15 = Categoria.objects.get(nombre="U15 Varones")
        cls.vacia = Categoria.objects.get(nombre="U13 Damas")
        cls.entrenador = Usuario.objects.create_user(rut="33333333-3", password="Ayllu.Demo2026")
        cls.entrenador.groups.add(Group.objects.get_or_create(name="Entrenador")[0])
        PerfilEntrenador.objects.create(usuario=cls.entrenador).categorias.add(cls.u15, cls.vacia)
        cls.admin = Usuario.objects.create_user(rut="22222222-2", password="Ayllu.Demo2026")
        cls.admin.groups.add(Group.objects.get_or_create(name="Administración")[0])
        Jugador.objects.create(rut="23100013-5", nombres="Lucas", apellidos="Saavedra",
                               fecha_nacimiento=date(2012, 1, 1), rama=Categoria.Rama.VARONES,
                               estado=Jugador.Estado.ACTIVO, categoria_actual=cls.u15)

    def datos(self, categoria):
        return {"categoria_id": categoria.pk, "tipo": "Técnico", "nombre": "Técnico",
                "fecha": (timezone.localdate() + timedelta(days=2)).isoformat(),
                "hora_inicio": "18:30", "duracion": 90, "objetivo": "Bote y pase"}

    def test_no_planifica_en_categoria_sin_jugadores(self):
        self.client.force_login(self.entrenador)
        url = reverse("deportivo:entrenamientos")
        respuesta = self.client.post(url, self.datos(self.vacia), follow=True)
        self.assertFalse(Entrenamiento.objects.exists())
        self.assertContains(respuesta, "todavía no tiene jugadores activos")
        self.client.post(url, self.datos(self.u15))
        self.assertEqual(Entrenamiento.objects.count(), 1)

    def test_selector_marca_categorias_sin_jugadores(self):
        self.client.force_login(self.entrenador)
        respuesta = self.client.get(reverse("deportivo:entrenamientos"))
        self.assertContains(respuesta, f'<option value="{self.vacia.pk}" disabled>{self.vacia} (sin jugadores)</option>', html=True)

    def test_antiguo_sin_lista_no_ofrece_pasar_lista_al_entrenador(self):
        viejo = Entrenamiento.objects.create(categoria=self.u15, nombre="Técnico", duracion=90,
                                             fecha=timezone.localdate() - timedelta(days=5),
                                             hora_inicio=time(18, 30), creado_por=self.entrenador)
        url_lista = reverse("deportivo:tomar_asistencia", args=[viejo.pk])
        self.client.force_login(self.entrenador)
        listado = self.client.get(reverse("deportivo:entrenamientos"))
        self.assertNotContains(listado, f'href="{url_lista}"')
        self.assertContains(listado, "Sin lista")
        self.client.force_login(self.admin)
        self.assertContains(self.client.get(reverse("deportivo:entrenamientos")), f'href="{url_lista}"')
