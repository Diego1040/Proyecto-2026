"""RF-022: al volver desde una nómina se conservan los filtros y la página del historial."""
from django.contrib.auth.models import Group
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from usuarios.models import Categoria, Usuario

from .models import Nomina, PerfilEntrenador


class VolverConPaginaTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("cargar_categorias", verbosity=0)
        cls.u15 = Categoria.objects.get(nombre="U15 Varones")
        cls.entrenador = Usuario.objects.create_user(rut="33333333-3")
        cls.entrenador.groups.add(Group.objects.get_or_create(name="Entrenador")[0])
        PerfilEntrenador.objects.create(usuario=cls.entrenador).categorias.add(cls.u15)
        for i in range(25):
            Nomina.objects.create(categoria=cls.u15, titulo=f"Partido {i}", fecha=timezone.localdate(), creado_por=cls.entrenador)

    def setUp(self):
        self.client.force_login(self.entrenador)

    def test_ver_detalle_lleva_la_pagina_y_volver_la_conserva(self):
        listado = self.client.get(reverse("deportivo:nominas"), {"categoria": self.u15.pk, "pagina": 2})
        self.assertContains(listado, f"categoria={self.u15.pk}&amp;pagina=2")
        nomina = Nomina.objects.order_by("pk").first()
        detalle = self.client.get(reverse("deportivo:ver_nomina", args=[nomina.pk]), {"categoria": self.u15.pk, "pagina": 2})
        self.assertContains(detalle, f"?categoria={self.u15.pk}&amp;pagina=2")
