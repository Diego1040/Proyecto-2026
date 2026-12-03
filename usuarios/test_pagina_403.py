"""
Observación 17 del profe: la pantalla de "sin acceso" debe estar en español
y permitir volver al panel, en vez del "403 Forbidden" de Django.
"""
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase
from django.urls import reverse


class Pagina403Test(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.entrenador = get_user_model().objects.create_user(rut="33333333-3", password="Ayllu.Demo2026")
        cls.entrenador.groups.add(Group.objects.get_or_create(name="Entrenador")[0])

    def test_sin_acceso_muestra_pagina_en_espanol(self):
        self.client.force_login(self.entrenador)
        for nombre in ("gestion_usuarios", "gestion_inactividad"):
            with self.subTest(pantalla=nombre):
                respuesta = self.client.get(reverse(nombre))
                self.assertEqual(respuesta.status_code, 403)
                self.assertContains(respuesta, "No tienes acceso a esta sección", status_code=403)
                self.assertContains(respuesta, reverse("panel"), status_code=403)
                self.assertNotContains(respuesta, "Forbidden", status_code=403)
