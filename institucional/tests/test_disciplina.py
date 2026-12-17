from unittest.mock import patch
from uuid import uuid4

from django.contrib import admin
from django.contrib.auth.models import Permission
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from deportivo.models import Asistencia, Nomina, NominaJugador, ReporteLesion
from finanzas.models import Beca, Cuota, Pago
from institucional import services
from institucional.forms import SancionNuevaForm
from institucional.models import EventoDisciplinario, Sancion
from usuarios.models import Auditoria, Jugador, PeriodoInactividad

from .base import BaseInstitucionalTest, rut


class DisciplinaTest(BaseInstitucionalTest):
    def setUp(self):
        super().setUp()
        self.jugador = self.jugador_aprobado()

    def registrar(self):
        return services.registrar_sancion(usuario=self.comite, jugador=self.jugador, fecha=timezone.localdate(), categoria_motivo="CONDUCTA_ANTIDEPORTIVA", motivo="Motivo reservado del expediente")

    def test_comite_registra_desde_interfaz_y_consulta_sin_alterar_bitacora(self):
        self.client.force_login(self.comite)
        respuesta = self.client.post(reverse("institucional:sancion_nueva"), {"clave_envio": uuid4(), "jugador": self.jugador.pk, "fecha": timezone.localdate(), "categoria_motivo": "CONDUCTA_ANTIDEPORTIVA", "motivo": "Motivo reservado del expediente"})
        self.assertEqual(respuesta.status_code, 302)
        sancion = Sancion.objects.get()
        self.assertEqual(sancion.estado, "REGISTRADA")
        self.assertEqual(sancion.creada_por, self.comite)
        detalle = self.client.get(reverse("institucional:sancion_detalle", args=[sancion.pk]))
        self.assertContains(detalle, "Motivo reservado del expediente")
        self.assertContains(detalle, "Bitácora privada")
        self.assertIn("no-store", detalle["Cache-Control"])
        self.assertEqual(list(sancion.eventos.values_list("accion", flat=True)), ["REGISTRADA"])
        self.assertFalse(Auditoria.objects.filter(entidad__in=["Sancion", "EventoDisciplinario"]).exists())

    def test_nadie_fuera_del_comite_accede_por_urls_directas(self):
        sancion = self.registrar()
        self.ajeno.is_staff = self.ajeno.is_superuser = True
        self.ajeno.save()
        self.ajeno.user_permissions.add(Permission.objects.get(content_type__app_label="institucional", codename="view_sancion"))
        self.assertTrue(self.ajeno.has_perm("institucional.view_sancion"))
        for usuario in (self.admin, self.secretaria, self.miembro, self.ajeno):
            self.client.force_login(usuario)
            for nombre, args in (("sanciones", []), ("sancion_nueva", []), ("sancion_detalle", [sancion.pk]), ("sancion_corregir", [sancion.pk]), ("sancion_resolver", [sancion.pk]), ("sancion_anular", [sancion.pk])):
                with self.subTest(usuario=usuario.pk, ruta=nombre):
                    respuesta = self.client.get(reverse(f"institucional:{nombre}", args=args))
                    self.assertEqual(respuesta.status_code, 403)
                    self.assertNotContains(respuesta, sancion.motivo, status_code=403)
            with self.assertRaises(PermissionDenied):
                services.consultar_sancion(usuario=usuario, sancion_id=sancion.pk)
        self.assertEqual(sancion.eventos.count(), 1)

    def test_anonimo_inactivo_y_grupo_retirado_no_acceden(self):
        self.assertEqual(self.client.get(reverse("institucional:sanciones")).status_code, 302)
        self.comite.is_active = False
        self.comite.save()
        self.client.force_login(self.comite)
        self.assertEqual(self.client.get(reverse("institucional:sanciones")).status_code, 302)
        self.comite.is_active = True
        self.comite.save()
        self.client.force_login(self.comite)
        self.comite.groups.clear()
        self.assertEqual(self.client.get(reverse("institucional:sanciones")).status_code, 403)

    def test_correccion_exige_justificacion_y_guarda_antes_despues(self):
        sancion = self.registrar()
        datos = {"usuario": self.comite, "sancion_id": sancion.pk, "revision": 1, "jugador": self.jugador, "fecha": sancion.fecha, "motivo": "Motivo corregido", "resolucion": ""}
        with self.assertRaises(ValidationError):
            services.corregir_sancion(**datos, justificacion=" ")
        services.corregir_sancion(**datos, justificacion="Corrección de transcripción")
        evento = sancion.eventos.get(accion="CORREGIDA")
        self.assertEqual(evento.antes["motivo"], "Motivo reservado del expediente")
        self.assertEqual(evento.despues["motivo"], "Motivo corregido")
        self.assertEqual(evento.actor, self.comite)
        self.assertEqual(evento.justificacion, "Corrección de transcripción")

    def test_resolucion_obligatoria_y_responsable_registrado(self):
        sancion = self.registrar()
        with self.assertRaises(ValidationError):
            services.resolver_sancion(usuario=self.comite, sancion_id=sancion.pk, revision=1, resolucion=" ")
        resultado = services.resolver_sancion(usuario=self.comite, sancion_id=sancion.pk, revision=1, resolucion="Resolución del Comité")
        self.assertEqual(resultado.estado, "RESUELTA")
        self.assertEqual(resultado.resuelta_por, self.comite)
        self.assertIsNotNone(resultado.resuelta_en)
        self.assertTrue(resultado.eventos.filter(accion="RESUELTA").exists())

    def test_anulacion_cierra_con_resolucion_y_justificacion_y_conserva_historial(self):
        sancion = self.registrar()
        for motivo in ("Error", ""):
            with self.assertRaises(ValidationError):
                services.anular_sancion(usuario=self.comite, sancion_id=sancion.pk, revision=1, justificacion=motivo)
        anulada = services.anular_sancion(usuario=self.comite, sancion_id=sancion.pk, revision=1, justificacion="Registro duplicado")
        self.assertEqual(anulada.estado, "ANULADA")
        self.assertEqual(anulada.eventos.count(), 2)
        with self.assertRaises(ValidationError):
            services.resolver_sancion(usuario=self.comite, sancion_id=sancion.pk, revision=2, resolucion="Otra")
        with self.assertRaises(ValidationError):
            anulada.delete()

    def test_resuelta_puede_corregirse_con_trazabilidad_sin_borrar_resolucion(self):
        sancion = self.registrar()
        services.resolver_sancion(usuario=self.comite, sancion_id=sancion.pk, revision=1, resolucion="Acuerdo inicial")
        datos = {"usuario": self.comite, "sancion_id": sancion.pk, "revision": 2, "jugador": self.jugador, "fecha": sancion.fecha, "motivo": sancion.motivo, "justificacion": "Aclaración del acuerdo"}
        with self.assertRaises(ValidationError):
            services.corregir_sancion(**datos, resolucion="")
        resultado = services.corregir_sancion(**datos, resolucion="Acuerdo aclarado")
        self.assertEqual(resultado.estado, "RESUELTA")
        evento = resultado.eventos.get(accion="CORREGIDA")
        self.assertEqual(evento.antes["resolucion"], "Acuerdo inicial")

    def test_revision_obsoleta_no_pierde_cambios_ni_crea_eventos(self):
        sancion = self.registrar()
        services.resolver_sancion(usuario=self.comite, sancion_id=sancion.pk, revision=1, resolucion="Acuerdo vigente")
        with self.assertRaises(ValidationError):
            services.anular_sancion(usuario=self.comite, sancion_id=sancion.pk, revision=1, justificacion="Error documental")
        sancion.refresh_from_db()
        self.assertEqual(sancion.resolucion, "Acuerdo vigente")
        self.assertEqual(sancion.eventos.count(), 2)

    def test_fallo_bitacora_revierte_creacion_y_resolucion(self):
        with patch("institucional.services.EventoDisciplinario.objects.create", side_effect=RuntimeError("Fallo")):
            with self.assertRaises(RuntimeError):
                self.registrar()
        self.assertFalse(Sancion.objects.exists())
        sancion = self.registrar()
        with patch("institucional.services.EventoDisciplinario.objects.create", side_effect=RuntimeError("Fallo")):
            with self.assertRaises(RuntimeError):
                services.resolver_sancion(usuario=self.comite, sancion_id=sancion.pk, revision=1, resolucion="Acuerdo disciplinario")
        sancion.refresh_from_db()
        self.assertEqual(sancion.estado, "REGISTRADA")
        self.assertEqual(sancion.revision, 1)
        self.assertEqual(sancion.eventos.count(), 1)

    def test_bitacora_inmutable_y_sin_exposicion_en_django_admin(self):
        sancion = self.registrar()
        evento = sancion.eventos.get()
        evento.justificacion = "Cambio silencioso"
        with self.assertRaises(ValidationError):
            evento.save()
        with self.assertRaises(ValidationError):
            evento.delete()
        self.assertNotIn(Sancion, admin.site._registry)
        self.assertNotIn(EventoDisciplinario, admin.site._registry)
        self.assertNotIn(sancion.motivo, str(sancion))

    def test_sancion_sobre_inactivo_no_modifica_otras_historias(self):
        PeriodoInactividad.objects.create(jugador=self.jugador, motivo="LESION", fecha_inicio=timezone.localdate())
        modelos = (Jugador, PeriodoInactividad, Cuota, Pago, Beca, Asistencia, Nomina, NominaJugador, ReporteLesion)
        antes = {modelo: list(modelo.objects.order_by("pk").values()) for modelo in modelos}
        with patch("finanzas.services.jugador_bloqueado_por_morosidad", side_effect=AssertionError("No corresponde")):
            sancion = self.registrar()
            services.resolver_sancion(usuario=self.comite, sancion_id=sancion.pk, revision=1, resolucion="Sin efectos automáticos")
        for modelo in modelos:
            self.assertEqual(list(modelo.objects.order_by("pk").values()), antes[modelo], modelo.__name__)
        self.assertFalse(Auditoria.objects.exists())

    def test_formularios_de_cierre_y_correccion_y_csrf(self):
        sancion = self.registrar()
        self.client.force_login(self.comite)
        for nombre in ("sancion_corregir", "sancion_resolver", "sancion_anular"):
            self.assertEqual(self.client.get(reverse(f"institucional:{nombre}", args=[sancion.pk])).status_code, 200)
        cliente = Client(enforce_csrf_checks=True)
        cliente.force_login(self.comite)
        url = reverse("institucional:sancion_resolver", args=[sancion.pk])
        self.assertEqual(cliente.post(url, {"revision": 1, "resolucion": "Resolución formal del Comité"}).status_code, 403)
        self.assertEqual(self.client.post(url, {"revision": 1, "resolucion": "Resolución formal del Comité"}).status_code, 302)
        sancion.refresh_from_db()
        self.assertEqual(sancion.estado, "RESUELTA")

    def test_texto_se_escapa_y_no_aparece_en_panel_ajeno(self):
        sancion = services.registrar_sancion(usuario=self.comite, jugador=self.jugador, fecha=timezone.localdate(), categoria_motivo="CONDUCTA_ANTIDEPORTIVA", motivo="<script>alert('confidencial')</script>")
        self.client.force_login(self.comite)
        detalle = self.client.get(reverse("institucional:sancion_detalle", args=[sancion.pk]))
        self.assertNotContains(detalle, "<script>")
        self.assertContains(detalle, "&lt;script&gt;")
        self.client.force_login(self.admin)
        self.assertNotContains(self.client.get(reverse("panel")), "confidencial")

    def test_modales_de_cierre_y_presentacion_de_la_bitacora(self):
        sancion = self.registrar()
        self.client.force_login(self.comite)
        detalle = reverse("institucional:sancion_detalle", args=[sancion.pk])
        resolver = reverse("institucional:sancion_resolver", args=[sancion.pk])
        anular = reverse("institucional:sancion_anular", args=[sancion.pk])
        respuesta = self.client.get(detalle, {"pagina": "2"})
        self.assertContains(respuesta, 'id="modal-resolver"')
        self.assertContains(respuesta, 'id="modal-anular"')
        self.assertContains(respuesta, f'action="{resolver}?pagina=2"')
        self.assertContains(respuesta, "Estos datos corresponden a la creación del expediente.")
        self.assertNotContains(respuesta, ">Antes</th>")

        datos = {"revision": 1, "desde_modal": "1"}
        errores = self.client.post(resolver, {**datos, "resolucion": "Breve"})
        self.assertContains(errores, 'aria-describedby="consecuencia-resolver" data-reabrir')
        self.assertIn("resolucion", errores.context["form_resolver"].errors)
        self.assertEqual(sancion.eventos.count(), 1)
        self.assertRedirects(
            self.client.post(resolver, {**datos, "resolucion": "Resolución formal del Comité"}),
            detalle,
        )
        respuesta = self.client.get(detalle)
        self.assertNotContains(respuesta, 'id="modal-resolver"')
        self.assertContains(respuesta, 'id="modal-anular"')
        self.assertRedirects(
            self.client.post(anular, {**datos, "revision": 2, "justificacion": "Duplicidad del registro"}),
            detalle,
        )
        respuesta = self.client.get(detalle)
        self.assertNotContains(respuesta, 'id="modal-anular"')
        self.assertContains(respuesta, ">Antes</th>", count=2)
        eventos = list(respuesta.context["eventos"])
        self.assertEqual([evento.accion for evento in eventos], ["ANULADA", "RESUELTA", "REGISTRADA"])
        self.assertEqual({cambio["campo"] for cambio in eventos[0].cambios}, {"Estado", "Decisión de anulación"})
        self.assertEqual({cambio["campo"] for cambio in eventos[1].cambios}, {"Estado", "Resolución"})
        self.assertIn(("Estado", "Registrada"), eventos[2].datos_originales)

    def test_selector_incluye_aprobado_temporalmente_inactivo_sin_modificarlo(self):
        PeriodoInactividad.objects.create(jugador=self.jugador, motivo="RECESO_PERSONAL", fecha_inicio=timezone.localdate())
        self.jugador.refresh_from_db()
        antes = list(Jugador.objects.values())
        self.assertEqual(self.jugador.estado, "INACTIVO")
        self.assertTrue(SancionNuevaForm().fields["jugador"].queryset.filter(pk=self.jugador.pk).exists())
        self.assertEqual(list(Jugador.objects.values()), antes)

    def test_selector_historico_se_conserva_hasta_confirmar_politica_de_pertenencia(self):
        historico = Jugador.objects.create(rut=rut(23000001), nombres="Histórico", apellidos="Sin solicitud", fecha_nacimiento=self.jugador.fecha_nacimiento, rama="VARONES", estado="INACTIVO")
        self.assertFalse(historico.solicitudes_inscripcion.filter(estado="APROBADA").exists())
        self.assertTrue(SancionNuevaForm().fields["jugador"].queryset.filter(pk=historico.pk).exists())

    def test_no_permite_registrar_expediente_para_jugador_rechazado(self):
        self.jugador.estado = Jugador.Estado.RECHAZADO
        self.jugador.save(update_fields=["estado"])
        with self.assertRaises(ValidationError):
            self.registrar()
        self.assertFalse(Sancion.objects.exists())
        self.assertFalse(SancionNuevaForm().fields["jugador"].queryset.filter(pk=self.jugador.pk).exists())

    def test_motivos_justificaciones_y_resoluciones_requieren_diez_caracteres(self):
        with self.assertRaises(ValidationError):
            services.registrar_sancion(usuario=self.comite, jugador=self.jugador,
                                       fecha=timezone.localdate(), categoria_motivo="CONDUCTA_ANTIDEPORTIVA", motivo="x")
        sancion = self.registrar()
        with self.assertRaises(ValidationError):
            services.corregir_sancion(usuario=self.comite, sancion_id=sancion.pk, revision=1,
                                      jugador=self.jugador, fecha=sancion.fecha,
                                      motivo=sancion.motivo, resolucion="",
                                      justificacion="x")
        with self.assertRaises(ValidationError):
            services.resolver_sancion(usuario=self.comite, sancion_id=sancion.pk,
                                      revision=1, resolucion="x")
        with self.assertRaises(ValidationError):
            services.anular_sancion(usuario=self.comite, sancion_id=sancion.pk,
                                    revision=1, justificacion="x")
    def test_lista_filtra_por_nombre_rut_estado_y_pagina_de_doce(self):
        for numero in range(21):
            services.registrar_sancion(
                usuario=self.comite, jugador=self.jugador, fecha=timezone.localdate(),
                categoria_motivo="CONDUCTA_ANTIDEPORTIVA", motivo=f"Motivo disciplinario de prueba {numero:02d}", confirmar=True,
            )
        self.client.force_login(self.comite)
        url = reverse("institucional:sanciones")

        primera = self.client.get(url, {"q": "Deportista"})
        self.assertEqual(primera.status_code, 200)
        self.assertEqual(primera.context["pagina"].paginator.count, 21)
        self.assertEqual(len(primera.context["pagina"].object_list), 12)
        self.assertTrue(primera.context["pagina"].has_next())
        self.assertIn("q=Deportista", primera.context["parametros"])
        self.assertContains(primera, "Registrar expediente")

        segunda = self.client.get(url, {"q": "Deportista", "pagina": "2"})
        self.assertEqual(len(segunda.context["pagina"].object_list), 9)
        self.assertEqual(segunda.context["pagina"].number, 2)
        ascendente = self.client.get(url, {"orden": "folio", "categoria": "CONDUCTA_ANTIDEPORTIVA"})
        descendente = self.client.get(url, {"orden": "-folio"})
        self.assertEqual(ascendente.context["sanciones"][0].pk, Sancion.objects.earliest("pk").pk)
        self.assertEqual(descendente.context["sanciones"][0].pk, Sancion.objects.latest("pk").pk)
        self.assertContains(ascendente, 'aria-sort="ascending"')
        historico = Sancion.objects.earliest("pk")
        Sancion.objects.filter(pk=historico.pk).update(categoria_motivo="")
        sin_clasificar = self.client.get(url, {"categoria": "historica"})
        self.assertEqual(list(sin_clasificar.context["sanciones"]), [historico])


        por_rut = self.client.get(url, {"q": self.jugador.rut})
        self.assertEqual(por_rut.context["pagina"].paginator.count, 21)

        primera_sancion = Sancion.objects.order_by("pk").first()
        services.resolver_sancion(usuario=self.comite, sancion_id=primera_sancion.pk,
                                  revision=primera_sancion.revision,
                                  resolucion="Resolución disciplinaria debidamente registrada")
        por_estado = self.client.get(url, {"estado": Sancion.Estado.RESUELTA})
        self.assertEqual(por_estado.context["pagina"].paginator.count, 1)

