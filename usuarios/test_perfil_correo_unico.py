"""
RF-005: en "Mi perfil" del apoderado no se puede guardar un correo que ya
pertenece a otra cuenta (igual que en "Mis datos personales").
"""
from django.test import TestCase
from django.urls import reverse

from .models import Apoderado, Usuario


class CorreoUnicoPerfilApoderadoTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.otro = Usuario.objects.create_user(rut="11111111-1", email="ocupado@example.com")
        cls.mama = Usuario.objects.create_user(rut="12345678-5", email="mama@example.com")
        cls.apoderado = Apoderado.objects.create(
            usuario=cls.mama, rut="12345678-5", nombres="Patricia", apellidos="Vergara",
            telefono="+56911111111", email="mama@example.com",
        )

    def setUp(self):
        self.client.force_login(self.mama)
        self.url = reverse("perfil_apoderado")

    def test_rechaza_correo_de_otra_cuenta(self):
        respuesta = self.client.post(self.url, {"telefono": "+56911111111", "email": "OCUPADO@example.com"})
        self.assertContains(respuesta, "Este correo ya está registrado en otra cuenta.")
        self.assertEqual(Usuario.objects.filter(email__iexact="ocupado@example.com").count(), 1)
        self.apoderado.refresh_from_db()
        self.assertEqual(self.apoderado.email, "mama@example.com")

    def test_acepta_su_propio_correo_y_uno_nuevo(self):
        respuesta = self.client.post(self.url, {"telefono": "+56911111111", "email": "mama@example.com"})
        self.assertEqual(respuesta.status_code, 302)
        self.client.post(self.url, {"telefono": "+56911111111", "email": "nuevo@example.com"})
        self.mama.refresh_from_db()
        self.assertEqual(self.mama.email, "nuevo@example.com")
