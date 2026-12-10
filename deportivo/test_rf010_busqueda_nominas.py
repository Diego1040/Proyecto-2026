"""RF-010: buscador, filtros, orden y paginación en nóminas (observación docente)."""
from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth.models import Group
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from finanzas.models import Cuota
from usuarios.models import AlertaSalud, Categoria, Jugador, Usuario

from .models import Nomina, PerfilEntrenador, ReporteLesion
from .services import candidatos_nomina


class NuevaNominaBusquedaTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("cargar_categorias", verbosity=0)
        cls.u15 = Categoria.objects.get(nombre="U15 Varones")
        cls.entrenador = Usuario.objects.create_user(rut="33333333-3")
        cls.entrenador.groups.add(Group.objects.get_or_create(name="Entrenador")[0])
        PerfilEntrenador.objects.create(usuario=cls.entrenador).categorias.add(cls.u15)
        cls.jugadores = [
            Jugador.objects.create(
                rut=rut, nombres=nombre, apellidos=apellidos,
                fecha_nacimiento=date(2011, 3, 1), rama=Categoria.Rama.VARONES,
                estado=Jugador.Estado.ACTIVO, categoria_actual=cls.u15,
            )
            for rut, nombre, apellidos in (
                ("11111111-1", "Joaquín", "Paredes Lillo"),
                ("22222222-2", "Matías", "Fuentes Rojas"),
                ("44444444-4", "Agustín", "Lagos Vera"),
            )
        ]
        hoy = timezone.localdate()
        cls.moroso = cls.jugadores[0]
        for meses in (1, 2):
            Cuota.objects.create(
                jugador=cls.moroso, concepto="Mensualidad",
                periodo=date(2025, meses, 1), monto=Decimal("20000"),
                fecha_vencimiento=hoy - timedelta(days=30 * meses),
                estado=Cuota.Estado.PENDIENTE,
            )

    def setUp(self):
        self.client.force_login(self.entrenador)
        self.url = reverse("deportivo:nueva_nomina")

    def test_muestra_buscador_filtros_orden_y_paginas(self):
        respuesta = self.client.get(self.url, {"categoria": self.u15.pk})
        for texto in (
            'id="buscar-jugador"', "Nombre, apellido o RUT",
            'id="filtro-asistencia"', "Alta (75% o más)", "Sin registros",
            'id="orden-jugadores"', "Mayor asistencia",
            'id="solo-alertas"', "Solo con alerta de salud",
            'id="paginas-jugadores"', "Seleccionar todos los resultados",
            "Completar con los primeros resultados", "Quitar selección", "Limpiar filtros",
        ):
            self.assertContains(respuesta, texto)
        self.assertContains(respuesta, "var POR_PAGINA = 12;")
        self.assertContains(respuesta, "0 de 2 seleccionados")
        self.assertContains(respuesta, 'id="generar-nomina" type="submit" aria-describedby="contador" disabled')

    def test_limite_de_seleccion_usa_todos_los_disponibles_con_tope_de_doce(self):
        for i, dv in enumerate("K864209753753"):
            Jugador.objects.create(
                rut=f"23000{i:03}-{dv}", nombres=f"Jugador {i}", apellidos="Prueba",
                fecha_nacimiento=date(2011, 3, 1), rama=Categoria.Rama.VARONES,
                estado=Jugador.Estado.ACTIVO, categoria_actual=self.u15,
            )
        respuesta = self.client.get(self.url, {"categoria": self.u15.pk})
        self.assertEqual(respuesta.context["total_disponibles"], 15)
        self.assertEqual(respuesta.context["limite_seleccion"], 12)
        self.assertEqual(respuesta.context["por_pagina_jugadores"], 12)

    def test_cada_jugador_trae_los_datos_para_buscar_y_filtrar(self):
        respuesta = self.client.get(self.url, {"categoria": self.u15.pk})
        self.assertContains(respuesta, 'data-nombre="Fuentes Rojas, Matías"')
        self.assertContains(respuesta, 'data-rut="22222222-2"')
        # Sin registros de asistencia se marca con -1 (filtro "Sin registros").
        self.assertContains(respuesta, 'data-asistencia="-1"')

    def test_no_disponible_por_deuda_no_revela_el_detalle_financiero(self):
        # El entrenador sabe que el jugador no está habilitado, pero no cuánto debe.
        candidato = next(c for c in candidatos_nomina(self.u15) if c["jugador"] == self.moroso)
        self.assertTrue(candidato["bloqueado_morosidad"])
        respuesta = self.client.get(self.url, {"categoria": self.u15.pk})
        self.assertContains(respuesta, "No habilitado para nómina")
        self.assertNotContains(respuesta, "cuotas vencidas")
        self.assertNotContains(respuesta, "$40.000")

    def test_jugador_con_muchas_restricciones_se_muestra_ordenado(self):
        jugador = self.jugadores[1]
        hoy = timezone.localdate()
        for i in range(5):
            descripcion = f"Restricción número {i}"
            ReporteLesion.objects.create(
                jugador=jugador, tipo=ReporteLesion.Tipo.LESION, descripcion=descripcion,
                fecha_inicio=hoy - timedelta(days=i + 1), fecha_fin=None,
                estado=ReporteLesion.Estado.VALIDADO, reportado_por=self.entrenador,
            )
            AlertaSalud.objects.create(
                jugador=jugador, tipo="Lesión", categoria="LESIONES",
                subcategoria="MUSCULAR", descripcion=descripcion,
            )
        respuesta = self.client.get(self.url, {"categoria": self.u15.pk})
        # Dos restricciones a la vista y el resto en "Ver 3 restricciones más".
        self.assertContains(respuesta, "Ver 3 restricciones más")
        # Las 5 alertas "Muscular" se muestran como una sola etiqueta.
        candidato = next(c for c in respuesta.context["candidatos"] if c["jugador"] == jugador)
        self.assertEqual(len(candidato["alertas"]), 5)
        self.assertEqual([a["titulo"] for a in candidato["alertas_unicas"]], ["Muscular"])
        self.assertIn("Restricción número 4", candidato["alertas_unicas"][0]["detalle"])

    def test_la_seleccion_sigue_enviandose_completa(self):
        # Paginar y filtrar solo oculta filas: todas las casillas siguen en el formulario.
        respuesta = self.client.get(self.url, {"categoria": self.u15.pk})
        for jugador in self.jugadores[1:]:
            self.assertContains(respuesta, f'name="jugadores" value="{jugador.pk}"')


class ListadoNominasPaginacionTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("cargar_categorias", verbosity=0)
        cls.u15 = Categoria.objects.get(nombre="U15 Varones")
        cls.entrenador = Usuario.objects.create_user(rut="33333333-3")
        cls.entrenador.groups.add(Group.objects.get_or_create(name="Entrenador")[0])
        PerfilEntrenador.objects.create(usuario=cls.entrenador).categorias.add(cls.u15)
        for i in range(65):
            Nomina.objects.create(
                categoria=cls.u15, titulo=f"Ayllu vs Rival {i}",
                fecha=timezone.localdate() - timedelta(days=i), creado_por=cls.entrenador,
            )

    def setUp(self):
        self.client.force_login(self.entrenador)

    def test_paginas_numeradas_conservan_los_filtros(self):
        respuesta = self.client.get(reverse("deportivo:nominas"), {"categoria": self.u15.pk, "pagina": 2})
        self.assertContains(respuesta, "Mostrando 21–40 · Página 2 de 4 · 65 registros")
        self.assertContains(respuesta, '<span class="btn chico" aria-current="page">2</span>', html=True)
        for numero in (1, 3, 4):
            self.assertContains(respuesta, f"categoria={self.u15.pk}&amp;pagina={numero}")
        self.assertContains(respuesta, "← Anterior")
        self.assertContains(respuesta, "Siguiente →")

    def test_con_muchas_paginas_se_abrevian_con_puntos(self):
        for i in range(65, 200):
            Nomina.objects.create(
                categoria=self.u15, titulo=f"Ayllu vs Rival {i}",
                fecha=timezone.localdate() - timedelta(days=i), creado_por=self.entrenador,
            )
        respuesta = self.client.get(reverse("deportivo:nominas"), {"pagina": 5})
        self.assertContains(respuesta, "Página 5 de 10")
        self.assertContains(respuesta, "…")
        self.assertContains(respuesta, "pagina=10")
        self.assertNotContains(respuesta, 'aria-label="Página 9"')
