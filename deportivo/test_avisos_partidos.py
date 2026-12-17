from django.test import TestCase
from django.urls import reverse

from usuarios.models import ApoderadoJugador, Jugador

from . import tests as base_tests
from .avisos import crear_avisos_partido
from .models import AvisoPartido, Evento


class AvisosPartidosTest(TestCase):
    setUpTestData = classmethod(base_tests.CalendarioTest.setUpTestData.__func__)
    datos = base_tests.CalendarioTest.datos
    evento = base_tests.CalendarioTest.evento

    def publicar(self, **cambios):
        self.client.force_login(self.secretaria)
        url = reverse("deportivo:calendario")
        self.assertRedirects(self.client.post(url, self.datos(**cambios)), url)
        return Evento.objects.latest("pk")

    def test_aviso_unico_con_dos_jugadores_y_datos_del_partido(self):
        jugador = Jugador.objects.get(categoria_actual=self.u15)
        segundo = Jugador.objects.create(
            rut="23000000-K", nombres="Felipe", apellidos="Vergara",
            fecha_nacimiento=jugador.fecha_nacimiento, rama=jugador.rama,
            estado=Jugador.Estado.ACTIVO, categoria_actual=self.u15,
        )
        ApoderadoJugador.objects.create(apoderado=self.mama.apoderado, jugador=segundo, parentesco="MADRE")
        evento = self.publicar()
        crear_avisos_partido(evento)
        aviso = AvisoPartido.objects.get()
        self.assertEqual(aviso.destinatario, self.mama)

        self.client.force_login(self.mama)
        panel = self.client.get(reverse("panel"))
        for texto in (
            "Avisos deportivos", evento.titulo, "U15 Varones", "Tomas Vergara",
            "Felipe Vergara", evento.fecha.strftime("%d/%m/%Y"), "11:00",
            evento.lugar, "Partido publicado", "La convocatoria oficial se gestiona por separado",
            'aria-label="1 aviso deportivo sin leer"',
        ):
            self.assertContains(panel, texto)
        url = panel.context["avisos_deportivos"][0].url_calendario
        self.assertContains(self.client.get(url), evento.titulo)

    def test_no_genera_avisos_historicos_ni_de_otras_categorias_o_tipos(self):
        anterior = self.evento(self.u15, titulo="Publicado anteriormente")
        self.publicar(titulo="Partido de otra categoría", categoria_id=self.u13.pk)
        self.publicar(titulo="Viaje", tipo=Evento.Tipo.VIAJE)
        self.publicar(titulo="Partido general", categoria_id="")
        self.assertFalse(AvisoPartido.objects.exists())
        self.client.force_login(self.mama)
        self.assertNotContains(self.client.get(reverse("panel")), anterior.titulo)

    def test_lectura_por_post_persiste_y_solo_el_destinatario_puede_marcar(self):
        self.publicar()
        aviso = AvisoPartido.objects.get()
        url = reverse("deportivo:marcar_aviso_partido_leido", args=[aviso.pk])
        self.client.force_login(self.otro)
        self.assertEqual(self.client.post(url).status_code, 404)
        self.client.force_login(self.mama)
        self.assertEqual(self.client.get(url).status_code, 405)
        self.assertRedirects(self.client.post(url), reverse("panel"))
        aviso.refresh_from_db()
        leido_en = aviso.leido_en
        self.assertIsNotNone(leido_en)

        self.client.logout()
        self.client.force_login(self.mama)
        self.assertNotContains(self.client.get(reverse("panel")), aviso.evento.titulo)
        self.assertNotContains(self.client.get(reverse("deportivo:calendario")), "aviso deportivo sin leer")
        self.assertRedirects(self.client.post(url), reverse("panel"))
        aviso.refresh_from_db()
        self.assertEqual(aviso.leido_en, leido_en)

    def test_si_pierde_la_autorizacion_el_aviso_no_se_muestra_ni_se_puede_marcar(self):
        self.publicar()
        aviso = AvisoPartido.objects.get()
        ApoderadoJugador.objects.filter(apoderado=self.mama.apoderado).update(activo=False)
        self.client.force_login(self.mama)
        self.assertNotContains(self.client.get(reverse("panel")), aviso.evento.titulo)
        calendario = reverse("deportivo:calendario", query={"categoria": self.u15.pk})
        self.assertNotContains(self.client.get(calendario), aviso.evento.titulo)
        self.assertEqual(
            self.client.post(reverse("deportivo:marcar_aviso_partido_leido", args=[aviso.pk])).status_code,
            404,
        )

    def test_editar_hora_conserva_el_aviso_y_cambiar_categoria_lo_retira(self):
        evento = self.publicar()
        aviso = AvisoPartido.objects.get()
        url = reverse("deportivo:editar_evento", args=[evento.pk])
        self.assertEqual(self.client.post(url, self.datos(hora="12:30")).status_code, 302)
        self.assertTrue(AvisoPartido.objects.filter(pk=aviso.pk).exists())
        self.assertEqual(self.client.post(url, self.datos(categoria_id=self.u13.pk)).status_code, 302)
        self.assertFalse(AvisoPartido.objects.filter(evento=evento).exists())

    def test_eliminar_el_partido_retiro_el_aviso(self):
        evento = self.publicar()
        self.assertTrue(AvisoPartido.objects.filter(evento=evento).exists())
        self.client.post(reverse("deportivo:eliminar_evento", args=[evento.pk]))
        self.assertFalse(AvisoPartido.objects.exists())
