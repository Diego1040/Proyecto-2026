"""
Listados (revisión del 4 de diciembre): Solicitudes de inscripción y Gestión
de becas permiten buscar por nombre, apellido o RUT, y muestran 20 por página
conservando los filtros, igual que el resto de los listados del sistema.
"""
from datetime import date, timedelta

from django.contrib.auth.models import Group
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from finanzas.models import Beca

from .models import Categoria, Jugador, SolicitudInscripcion, Usuario


def crear_jugador(numero, nombres, apellidos):
    """RUT válido a partir de un número (módulo 11)."""
    s, m = 0, 2
    for d in reversed(str(numero)):
        s += int(d) * m
        m = 2 if m == 7 else m + 1
    dv = {11: "0", 10: "K"}.get(11 - s % 11, str(11 - s % 11))
    return Jugador.objects.create(
        rut=f"{numero}-{dv}", nombres=nombres, apellidos=apellidos,
        fecha_nacimiento=date(2012, 1, 1), rama=Categoria.Rama.VARONES,
        estado=Jugador.Estado.ACTIVO,
    )


class BusquedaSolicitudesYBecasTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = Usuario.objects.create_user(rut="15832469-5")
        cls.admin.groups.add(Group.objects.get_or_create(name="Administración")[0])
        cls.tomas = crear_jugador(24500001, "Tomás", "Vergara Soto")
        cls.ana = crear_jugador(24500002, "Ana", "Rojas Pérez")
        # 23 jugadores más para tener dos páginas
        cls.otros = [crear_jugador(24600000 + i, "Jugador", f"Prueba {i}") for i in range(23)]
        hoy = timezone.localdate()
        for j in [cls.tomas, cls.ana, *cls.otros]:
            SolicitudInscripcion.objects.create(jugador=j, procedencia=Jugador.Procedencia.INDEPENDIENTE, consentimiento=True)
            Beca.objects.create(jugador=j, fecha_inicio=hoy - timedelta(days=10))

    def setUp(self):
        self.client.force_login(self.admin)

    def test_solicitudes_busca_por_nombre_y_rut(self):
        url = reverse("solicitudes_administracion")
        respuesta = self.client.get(url, {"q": "vergara"})
        self.assertContains(respuesta, "Tomás Vergara Soto")
        self.assertNotContains(respuesta, "Ana Rojas")
        respuesta = self.client.get(url, {"q": self.ana.rut.replace("-", "")})
        self.assertContains(respuesta, "Ana Rojas")
        self.assertNotContains(respuesta, "Tomás Vergara")

    def test_solicitudes_pagina_de_20_conservando_filtros(self):
        url = reverse("solicitudes_administracion")
        respuesta = self.client.get(url)
        self.assertEqual(len(respuesta.context["solicitudes"]), 20)
        self.assertContains(respuesta, "Página 1 de 2")
        respuesta = self.client.get(url, {"estado": "PENDIENTE", "pagina": 2})
        self.assertEqual(len(respuesta.context["solicitudes"]), 5)
        self.assertContains(respuesta, "estado=PENDIENTE&amp;pagina=1")

    def test_becas_busca_y_pagina(self):
        url = reverse("finanzas:listar_becas")
        respuesta = self.client.get(url, {"q": "Rojas"})
        self.assertContains(respuesta, "Ana")
        self.assertNotContains(respuesta, "Vergara")
        respuesta = self.client.get(url)
        self.assertEqual(len(respuesta.context["becas"]), 20)
        self.assertContains(respuesta, "Página 1 de 2")
        respuesta = self.client.get(url, {"q": "zzz"})
        self.assertContains(respuesta, "No hay becas que coincidan con la búsqueda.")
