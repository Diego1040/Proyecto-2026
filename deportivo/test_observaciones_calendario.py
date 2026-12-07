"""
Revisión de Bryan (RF-011 y RF-022), siguiendo el criterio del profe:
H11-01 no publicar con hora ya pasada · H11-02 confirmar antes de eliminar ·
H11-03 no perder lo escrito si hay error · H11-04 filtros, páginas y Volver ·
H11-05 editar un evento · H11-06 campos obligatorios claros · H22-01 conservar filtros.
"""
from datetime import datetime, time, timedelta
from unittest import mock

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from usuarios.models import Auditoria

from . import tests as base_tests
from .models import Evento, Nomina
from .services import LUGAR_OTRO, LUGARES_PARTIDO


class CalendarioObservacionesTest(TestCase):
    # Reutiliza los datos del CalendarioTest existente sin volver a correr sus tests
    setUpTestData = classmethod(base_tests.CalendarioTest.setUpTestData.__func__)
    evento = base_tests.CalendarioTest.evento
    datos = base_tests.CalendarioTest.datos

    def setUp(self):
        self.url = reverse("deportivo:calendario")

    # H11-01
    def test_no_publica_hoy_con_hora_pasada(self):
        hoy = timezone.localdate()
        a_las_20 = timezone.make_aware(datetime.combine(hoy, time(20, 0)))
        self.client.force_login(self.entrenador)
        with mock.patch("deportivo.services.timezone.localtime", return_value=a_las_20), \
             mock.patch("deportivo.services.timezone.localdate", return_value=hoy):
            respuesta = self.client.post(self.url, self.datos(fecha=hoy.isoformat(), hora="10:00"))
            self.assertFalse(Evento.objects.exists())
            self.assertContains(respuesta, "Esa hora de hoy ya pasó")
            self.client.post(self.url, self.datos(fecha=hoy.isoformat(), hora="21:00"))
        self.assertTrue(Evento.objects.exists())

    # H11-02
    def test_eliminar_pide_confirmacion(self):
        evento = self.evento(self.u15, titulo="Partido a confirmar")
        Evento.objects.filter(pk=evento.pk).update(creado_por=self.entrenador)
        self.client.force_login(self.entrenador)
        url = reverse("deportivo:eliminar_evento", args=[evento.pk])
        confirmar = self.client.get(url)
        self.assertContains(confirmar, "¿Eliminar este evento?")
        self.assertContains(confirmar, "Partido a confirmar")
        self.assertContains(confirmar, 'data-titulo="Eliminar evento" data-destructiva')
        self.assertContains(confirmar, "data-dialogo-confirmar")
        self.assertTrue(Evento.objects.filter(pk=evento.pk).exists())
        self.client.post(url)
        self.assertFalse(Evento.objects.filter(pk=evento.pk).exists())

    def test_no_puede_eliminar_ni_editar_evento_ajeno(self):
        ajeno = self.evento(self.u15, titulo="De Administración")
        self.client.force_login(self.entrenador)
        self.client.post(reverse("deportivo:eliminar_evento", args=[ajeno.pk]))
        self.client.post(reverse("deportivo:editar_evento", args=[ajeno.pk]), self.datos(titulo="Cambiado"))
        ajeno.refresh_from_db()
        self.assertEqual(ajeno.titulo, "De Administración")

    # H11-03
    def test_error_conserva_lo_escrito(self):
        self.client.force_login(self.entrenador)
        lejana = (timezone.localdate() + timedelta(days=400)).isoformat()
        respuesta = self.client.post(self.url, self.datos(fecha=lejana, titulo="Final regional", lugar="Cancha Tucapel"))
        self.assertFalse(Evento.objects.exists())
        self.assertContains(respuesta, "como máximo con un año de anticipación")
        self.assertContains(respuesta, 'value="Final regional"')
        self.assertContains(respuesta, 'value="Cancha Tucapel"')
        self.assertContains(respuesta, "<details class=\"desplegable\" open>")

    # H11-04
    def test_filtros_por_tipo_y_periodo_y_paginacion(self):
        hoy = timezone.localdate()
        for i in range(20):
            self.evento(self.u15, dias=i + 1, titulo=f"Partido {i:02d}")
        viaje = self.evento(self.u15, dias=3, titulo="Viaje a Iquique")
        Evento.objects.filter(pk=viaje.pk).update(tipo=Evento.Tipo.VIAJE)
        self.client.force_login(self.secretaria)
        respuesta = self.client.get(self.url, {"tipo": "VIAJE"})
        self.assertEqual([e["titulo"] for e in respuesta.context["entradas"]], ["Viaje a Iquique"])
        self.assertContains(respuesta, f'href="{self.url}">Limpiar filtros</a>')
        respuesta = self.client.get(self.url, {"desde": (hoy + timedelta(days=5)).isoformat(),
                                               "hasta": (hoy + timedelta(days=6)).isoformat()})
        self.assertEqual([e["titulo"] for e in respuesta.context["entradas"]], ["Partido 04", "Partido 05"])
        pagina1 = self.client.get(self.url)
        self.assertEqual(len(pagina1.context["entradas"]), 20)
        self.assertContains(pagina1, "Página 1 de 2")
        self.assertNotContains(pagina1, "← Volver a mi panel")
        for params in ({"tipo": "x"}, {"desde": "abc"}, {"hasta": "3000-99-01"}, {"pagina": "999"}):
            with self.subTest(params=params):
                self.assertEqual(self.client.get(self.url, params).status_code, 200)

    # H11-05
    def test_editar_evento_propio_y_queda_en_auditoria(self):
        self.client.force_login(self.entrenador)
        self.client.post(self.url, self.datos(titulo="Ayllu vs Arica"))
        evento = Evento.objects.get()
        url = reverse("deportivo:editar_evento", args=[evento.pk])
        formulario = self.client.get(url)
        self.assertContains(formulario, 'value="Ayllu vs Arica"')
        self.assertContains(formulario, 'data-titulo="Guardar cambios del evento"')
        self.assertContains(formulario, "data-dialogo-confirmar")
        self.client.post(url, self.datos(titulo="Ayllu vs Arica (cambio de hora)", hora="12:30",
                                         lugar_tipo=LUGAR_OTRO, lugar_otro="Cancha Tucapel"))
        evento.refresh_from_db()
        self.assertEqual(evento.titulo, "Ayllu vs Arica (cambio de hora)")
        self.assertEqual(evento.lugar, "Cancha Tucapel")
        self.assertTrue(Auditoria.objects.filter(accion="EVENTO_EDITADO", entidad_id=evento.pk).exists())
        # Una edición inválida no cambia nada y conserva lo escrito
        respuesta = self.client.post(url, self.datos(titulo="", hora="12:30"))
        evento.refresh_from_db()
        self.assertEqual(evento.titulo, "Ayllu vs Arica (cambio de hora)")
        self.assertContains(respuesta, "El título es obligatorio")

    def test_edicion_sin_cambios_rechaza_post_sin_crear_auditoria(self):
        self.client.force_login(self.entrenador)
        descripcion = "Primera indicación.\nSegunda indicación."
        self.client.post(self.url, self.datos(descripcion=descripcion))
        evento = Evento.objects.get()
        Nomina.objects.create(evento=evento, categoria=self.u15, titulo=evento.titulo,
                              fecha=evento.fecha, creado_por=self.entrenador)
        url = reverse("deportivo:editar_evento", args=[evento.pk])
        mismos_datos = self.datos(titulo=f"  {evento.titulo}  ", descripcion=descripcion.replace("\n", "\r\n"))
        with mock.patch.object(Evento, "save", autospec=True) as guardar:
            respuesta = self.client.post(url, mismos_datos)
        guardar.assert_not_called()
        self.assertContains(respuesta, "Todavía no hay cambios para guardar.")
        self.assertContains(respuesta, "Este evento tiene 1 nómina asociada.")
        self.assertFalse(Auditoria.objects.filter(accion="EVENTO_EDITADO", entidad_id=evento.pk).exists())

        self.assertRedirects(self.client.post(url, {**mismos_datos, "descripcion": "Descripción nueva."}), self.url)
        evento.refresh_from_db()
        self.assertEqual(evento.descripcion, "Descripción nueva.")
        self.assertEqual(evento.nominas.count(), 1)
        self.assertEqual(Auditoria.objects.filter(accion="EVENTO_EDITADO", entidad_id=evento.pk).count(), 1)

    # H11-06 y lugar estandarizado
    def test_formulario_marca_obligatorios_y_lugar_estandarizado(self):
        self.client.force_login(self.entrenador)
        respuesta = self.client.get(self.url)
        self.assertContains(respuesta, "Título *")
        self.assertContains(respuesta, "Completa los campos obligatorios para publicar.")
        self.assertContains(respuesta, 'data-titulo="Publicar evento"')
        self.assertContains(respuesta, "data-dialogo-confirmar")
        self.assertContains(respuesta, f'<option value="{LUGARES_PARTIDO[0]}"')
        self.client.post(self.url, self.datos(lugar_tipo=LUGAR_OTRO, lugar_otro=""))
        self.assertFalse(Evento.objects.exists())


class HistorialNominasVolverTest(TestCase):
    setUpTestData = classmethod(base_tests.NominaTest.setUpTestData.__func__)

    # H22-01
    def test_volver_del_detalle_conserva_filtros(self):
        entrenador = next(u for u in (getattr(self, n, None) for n in ("entrenador", "felipe")) if u)
        categoria = next(c for c in (getattr(self, n, None) for n in ("u15", "categoria")) if c)
        nomina = Nomina.objects.create(categoria=categoria, titulo="Ayllu vs Arica",
                                       fecha=timezone.localdate(), creado_por=entrenador)
        self.client.force_login(entrenador)
        filtros = {"categoria": categoria.pk, "desde": "2026-01-01", "q": "Arica"}
        listado = self.client.get(reverse("deportivo:nominas"), filtros)
        self.assertContains(listado, f"{reverse('deportivo:ver_nomina', args=[nomina.pk])}?categoria=")
        detalle = self.client.get(reverse("deportivo:ver_nomina", args=[nomina.pk]), {**filtros, "next": "https://malo.com"})
        self.assertContains(detalle, f"{reverse('deportivo:nominas')}?categoria={categoria.pk}&amp;desde=2026-01-01&amp;q=Arica")
        self.assertNotContains(detalle, "malo.com")


class PaginacionListadosTest(TestCase):
    """El profe pidió listas con 20 registros por página en todo el sistema."""
    setUpTestData = classmethod(base_tests.NominaTest.setUpTestData.__func__)

    def test_historial_de_nominas_muestra_20_por_pagina(self):
        entrenador = next(u for u in (getattr(self, n, None) for n in ("entrenador", "felipe")) if u)
        categoria = next(c for c in (getattr(self, n, None) for n in ("u15", "categoria")) if c)
        for i in range(25):
            Nomina.objects.create(categoria=categoria, titulo=f"Partido {i:02d}",
                                  fecha=timezone.localdate(), creado_por=entrenador)
        self.client.force_login(entrenador)
        url = reverse("deportivo:nominas")
        pagina1 = self.client.get(url, {"categoria": categoria.pk})
        self.assertEqual(len(pagina1.context["nominas"]), 20)
        self.assertContains(pagina1, "Página 1 de 2 · 25 registros")
        self.assertContains(pagina1, f"categoria={categoria.pk}&amp;pagina=2")
        pagina2 = self.client.get(url, {"categoria": categoria.pk, "pagina": 2})
        self.assertEqual(len(pagina2.context["nominas"]), 5)
