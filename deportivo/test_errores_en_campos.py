"""
Observación del profe sobre usabilidad en Entrenamientos:
- Sin los avisos del navegador ("Completa este campo"): el servidor valida y
  muestra cada error debajo de su campo, en español.
- Al editar con un error no se pierde lo escrito.
- Botón visible para volver a Entrenamientos.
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


class ErroresEnCamposTest(TestCase):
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

    def setUp(self):
        self.client.force_login(self.entrenador)

    def test_formularios_sin_validacion_del_navegador(self):
        respuesta = self.client.get(reverse("deportivo:entrenamientos"))
        self.assertContains(respuesta, "novalidate")
        # La duración no deja escribir letras ni más de 3 dígitos
        self.assertContains(respuesta, "this.value.slice(0,3)")

    def test_crear_vacio_muestra_cada_error_bajo_su_campo(self):
        respuesta = self.client.post(reverse("deportivo:entrenamientos"),
                                     {"categoria_id": self.u15.pk}, follow=True)
        self.assertContains(respuesta, "Revisa los campos marcados")
        for mensaje in ("Elige el tipo de entrenamiento", "Indica una hora de inicio válida",
                        "Escribe el objetivo del entrenamiento"):
            self.assertContains(respuesta, f'<span class="yerro">{mensaje}', msg_prefix=mensaje)
        self.assertFalse(Entrenamiento.objects.exists())

    def test_editar_con_error_conserva_lo_escrito(self):
        e = Entrenamiento.objects.create(
            categoria=self.u15, nombre="Táctico", duracion=90, objetivo="Defensa en zona",
            fecha=timezone.localdate() + timedelta(days=2), hora_inicio=time(18, 30),
            creado_por=self.entrenador, responsable=self.entrenador,
        )
        ayer = (timezone.localdate() - timedelta(days=1)).isoformat()
        respuesta = self.client.post(reverse("deportivo:editar_planificacion", args=[e.pk]), {
            "tipo": "Táctico", "fecha": ayer, "hora_inicio": "18:30",
            "duracion": 90, "objetivo": "Cambio que no se debe perder",
        })
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, '<span class="yerro">No se puede planificar un entrenamiento en una fecha pasada.')
        self.assertContains(respuesta, f'value="{ayer}"')
        self.assertContains(respuesta, "Cambio que no se debe perder")
        e.refresh_from_db()
        self.assertEqual(e.objetivo, "Defensa en zona")

    def test_editar_tiene_boton_para_volver(self):
        e = Entrenamiento.objects.create(
            categoria=self.u15, nombre="Táctico", duracion=90, objetivo="Defensa en zona",
            fecha=timezone.localdate() + timedelta(days=2), hora_inicio=time(18, 30),
            creado_por=self.entrenador, responsable=self.entrenador,
        )
        respuesta = self.client.get(reverse("deportivo:editar_planificacion", args=[e.pk]))
        self.assertContains(respuesta, "Volver a entrenamientos")
