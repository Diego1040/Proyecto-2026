from uuid import uuid4

from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from institucional import services
from institucional.forms import SancionCorreccionForm, SancionNuevaForm
from institucional.models import Sancion
from .base import BaseInstitucionalTest


class CatalogoMotivosSancionTest(BaseInstitucionalTest):
    def setUp(self):
        super().setUp()
        self.jugador = self.jugador_aprobado()
        self.client.force_login(self.comite)

    def datos(self, **cambios):
        datos = {
            "clave_envio": str(uuid4()),
            "jugador": self.jugador.pk,
            "fecha": timezone.localdate().isoformat(),
            "categoria_motivo": Sancion.CategoriaMotivo.CONDUCTA_ANTIDEPORTIVA,
            "motivo": "Descripción documentada del incidente disciplinario",
        }
        datos.update(cambios)
        return datos

    def registrar(self, **cambios):
        respuesta = self.client.post(reverse("institucional:sancion_nueva"), self.datos(**cambios))
        self.assertEqual(respuesta.status_code, 302)
        return Sancion.objects.get()

    def test_formulario_expone_las_ocho_categorias_y_exige_seleccion(self):
        form = SancionNuevaForm()
        choices = dict(form.fields["categoria_motivo"].choices)
        self.assertEqual(set(choices) - {""}, set(Sancion.CategoriaMotivo.values))
        self.assertTrue(form.fields["categoria_motivo"].required)
        self.assertTrue(form.fields["motivo"].required)

    def test_otra_exige_descripcion_y_se_guarda_con_categoria(self):
        respuesta = self.client.post(reverse("institucional:sancion_nueva"), self.datos(
            categoria_motivo=Sancion.CategoriaMotivo.OTRO, motivo="Descripción específica del motivo no catalogado"))
        self.assertEqual(respuesta.status_code, 302)
        sancion = Sancion.objects.get()
        self.assertEqual(sancion.categoria_motivo, Sancion.CategoriaMotivo.OTRO)
        self.assertEqual(sancion.motivo, "Descripción específica del motivo no catalogado")
        evento = sancion.eventos.get(accion="REGISTRADA")
        self.assertEqual(evento.despues["categoria_motivo"], Sancion.CategoriaMotivo.OTRO)
        self.assertEqual(evento.despues["motivo"], sancion.motivo)

        respuesta = self.client.post(reverse("institucional:sancion_nueva"), self.datos(
            categoria_motivo=Sancion.CategoriaMotivo.OTRO, motivo=""))
        self.assertEqual(respuesta.status_code, 200)
        self.assertIn("motivo", respuesta.context["form"].errors)
        self.assertEqual(Sancion.objects.count(), 1)

    def test_categoria_ausente_o_manipulada_se_rechaza_en_formulario(self):
        datos = self.datos()
        datos.pop("categoria_motivo")
        respuesta = self.client.post(reverse("institucional:sancion_nueva"), datos)
        self.assertEqual(respuesta.status_code, 200)
        self.assertIn("categoria_motivo", respuesta.context["form"].errors)

        respuesta = self.client.post(reverse("institucional:sancion_nueva"), self.datos(categoria_motivo="CATEGORIA_INVENTADA"))
        self.assertEqual(respuesta.status_code, 200)
        self.assertIn("categoria_motivo", respuesta.context["form"].errors)
        self.assertFalse(Sancion.objects.exists())

    def test_servicio_rechaza_categoria_invalida(self):
        with self.assertRaises(ValidationError):
            services.registrar_sancion_con_resultado(
                usuario=self.comite, jugador=self.jugador, fecha=timezone.localdate(),
                categoria_motivo="CATEGORIA_INVENTADA", motivo="Descripción suficientemente larga del incidente",
            )
        self.assertFalse(Sancion.objects.exists())

    def test_correccion_registra_categoria_antes_y_despues_en_bitacora(self):
        sancion = self.registrar()
        services.corregir_sancion(
            usuario=self.comite, sancion_id=sancion.pk, revision=sancion.revision,
            fecha=sancion.fecha, categoria_motivo=Sancion.CategoriaMotivo.AGRESION_FISICA,
            motivo="Descripción corregida del incidente disciplinario",
            justificacion="Se reclasifica tras revisar los antecedentes",
        )
        sancion.refresh_from_db()
        self.assertEqual(sancion.categoria_motivo, Sancion.CategoriaMotivo.AGRESION_FISICA)
        evento = sancion.eventos.get(accion="CORREGIDA")
        self.assertEqual(evento.antes["categoria_motivo"], Sancion.CategoriaMotivo.CONDUCTA_ANTIDEPORTIVA)
        self.assertEqual(evento.despues["categoria_motivo"], Sancion.CategoriaMotivo.AGRESION_FISICA)
        cambios = {cambio["campo"]: cambio for cambio in evento.cambios}
        self.assertEqual(cambios["Categoría del motivo"]["antes"], "Conducta antideportiva")
        self.assertEqual(cambios["Categoría del motivo"]["despues"], "Agresión física")

    def test_expediente_historico_sin_categoria_se_conserva_y_se_identifica(self):
        sancion = self.registrar()
        Sancion.objects.filter(pk=sancion.pk).update(categoria_motivo="")
        respuesta = self.client.get(reverse("institucional:sancion_detalle", args=[sancion.pk]))
        self.assertContains(respuesta, "Sin clasificación histórica")
        self.assertContains(respuesta, sancion.motivo)

    def test_correccion_historica_puede_asignar_categoria_sin_perder_descripcion(self):
        sancion = self.registrar()
        Sancion.objects.filter(pk=sancion.pk).update(categoria_motivo="")
        sancion.refresh_from_db()
        form = SancionCorreccionForm(
            data={
                "fecha": sancion.fecha.isoformat(),
                "categoria_motivo": Sancion.CategoriaMotivo.INCUMPLIMIENTO_NORMAS,
                "motivo": sancion.motivo,
                "justificacion": "Se clasifica el expediente histórico con antecedentes",
                "revision": sancion.revision,
            },
            expediente=sancion,
        )
        self.assertTrue(form.is_valid(), form.errors)
