from datetime import date

from django.urls import reverse
from django.utils import timezone

from institucional import services
from institucional.models import Acta, DocumentoNormativo, Sancion
from .base import BaseInstitucionalTest


class FechasInstitucionalesTest(BaseInstitucionalTest):
    def test_acta_rechaza_reunion_futura_al_crear_y_editar(self):
        self.client.force_login(self.secretaria)
        datos = dict(codigo="A1", titulo="Histórica", fecha_reunion="3000-01-01", acuerdos="Acuerdo de la reunión")
        respuesta = self.client.post(reverse("institucional:acta_nueva"), datos)
        self.assertIn("fecha_reunion", respuesta.context["form"].errors)
        self.assertFalse(Acta.objects.exists())
        datos["fecha_reunion"] = "2014-01-01"
        self.assertEqual(self.client.post(reverse("institucional:acta_nueva"), datos).status_code, 302)
        version = Acta.objects.get().versiones.get()
        datos["fecha_reunion"] = "3000-01-01"
        respuesta = self.client.post(reverse("institucional:acta_editar", args=[version.pk]), datos)
        self.assertIn("fecha_reunion", respuesta.context["form"].errors)
        version.refresh_from_db()
        self.assertEqual(version.fecha_reunion, date(2014, 1, 1))

    def test_documento_historico_y_consistencia_de_vigencia(self):
        self.client.force_login(self.admin)
        datos = self.datos_documento(codigo="D1", tipo="REGLAMENTO", fecha_documento="1992-05-01", vigente_desde="1000-01-01")
        url = reverse("institucional:documento_nuevo")
        self.assertIn("vigente_desde", self.client.post(url, datos).context["form"].errors)
        self.assertFalse(DocumentoNormativo.objects.exists())
        datos["vigente_desde"] = "2014-01-01"
        self.assertIn("fecha_documento", self.client.post(url, datos).context["form"].errors)
        datos["fecha_documento"] = "2014-01-01"
        self.assertEqual(self.client.post(url, datos).status_code, 302)
        version = DocumentoNormativo.objects.get().versiones.get()
        url = reverse("institucional:documento_editar", args=[version.pk])
        for emision, vigencia, campo in (("1000-01-01", "2014-01-01", "fecha_documento"),
                                        ("2018-01-01", "2017-01-01", "vigente_desde"),
                                        ("2018-01-01", "3000-01-01", "vigente_desde")):
            with self.subTest(emision=emision, vigencia=vigencia):
                datos.update(fecha_documento=emision, vigente_desde=vigencia)
                self.assertIn(campo, self.client.post(url, datos).context["form"].errors)
        version.refresh_from_db()
        self.assertEqual(version.fecha_documento, date(2014, 1, 1))

    def test_sancion_rechaza_fecha_extrema_sin_crear_eventos(self):
        jugador = self.jugador_aprobado()
        self.client.force_login(self.comite)
        datos = dict(jugador=jugador.pk, fecha="1000-01-01", categoria_motivo="CONDUCTA_ANTIDEPORTIVA", motivo="Prueba de fecha extrema")
        respuesta = self.client.post(reverse("institucional:sancion_nueva"), datos)
        self.assertIn("fecha", respuesta.context["form"].errors)
        self.assertFalse(Sancion.objects.exists())
        sancion = services.registrar_sancion(usuario=self.comite, jugador=jugador, fecha=timezone.localdate(), categoria_motivo="CONDUCTA_ANTIDEPORTIVA", motivo="Registro inicial")
        datos.update(justificacion="Corrección", revision=sancion.revision)
        url = reverse("institucional:sancion_corregir", args=[sancion.pk])
        self.assertIn("fecha", self.client.post(url, datos).context["form"].errors)
        sancion.refresh_from_db()
        self.assertEqual(sancion.revision, 1)
        self.assertEqual(sancion.eventos.count(), 1)
