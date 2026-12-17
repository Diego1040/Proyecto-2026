import json
from unittest.mock import patch

from django.core.exceptions import PermissionDenied, ValidationError
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from institucional import services
from institucional.models import Acta, VersionActa
from usuarios.models import Auditoria

from .base import BaseInstitucionalTest, pdf


class ActasTest(BaseInstitucionalTest):
    def datos(self, **cambios):
        datos = {"titulo": "Reunión de octubre", "fecha_reunion": timezone.localdate(), "acuerdos": "Aprobar actividades del club.", "motivo_cambio": ""}
        datos.update(cambios)
        return datos

    def crear(self, archivo=None):
        return services.crear_acta(usuario=self.secretaria, codigo="2026-01", datos=self.datos(), archivo=archivo)

    def test_aviso_de_publicacion_y_consulta_de_pdf_desde_correccion(self):
        self.client.force_login(self.secretaria)
        v = self.crear()
        detalle = reverse("institucional:acta_detalle", args=[v.acta_id])
        self.assertContains(self.client.get(detalle), "Debes adjuntar un PDF antes de publicar")
        self.assertContains(self.client.get(detalle), "Adjuntar PDF</a>", count=1)
        services.editar_acta(usuario=self.secretaria, version_id=v.pk, archivo=pdf())
        services.publicar_acta(usuario=self.secretaria, version_id=v.pk)
        respuesta = self.client.get(reverse("institucional:acta_version_nueva", args=[v.acta_id]))
        visor = reverse("institucional:acta_visualizar", args=[v.pk])
        self.assertContains(respuesta, f'target="_blank" rel="noopener" href="{visor}"')
        self.assertNotContains(respuesta, reverse("institucional:acta_descargar", args=[v.pk]))
        b = services.nueva_version_acta(usuario=self.secretaria, acta_id=v.acta_id,
            datos=self.datos(titulo="Título rectificado", motivo_cambio="Rectificar el título"))
        html = self.client.get(detalle).content.decode()
        self.assertLess(html.index(f"<h2>{v.titulo}</h2>"), html.index(f"<h2>{b.titulo}</h2>"))

    def test_selector_pdf_en_alta_edicion_y_correccion(self):
        self.client.force_login(self.secretaria)
        version = self.crear(pdf())
        for url in (
            reverse("institucional:acta_nueva"),
            reverse("institucional:acta_editar", args=[version.pk]),
        ):
            with self.subTest(url=url):
                self.assertContains(self.client.get(url), "data-zona-pdf", count=1)
        services.publicar_acta(usuario=self.secretaria, version_id=version.pk)
        respuesta = self.client.get(reverse("institucional:acta_version_nueva", args=[version.acta_id]))
        self.assertContains(respuesta, "data-zona-pdf", count=1)
        self.assertContains(respuesta, "data-quitar-seleccion")

    def test_pdf_en_linea_aplica_el_mismo_acceso_a_borradores_e_historial(self):
        primera = self.crear(pdf())
        services.publicar_acta(usuario=self.secretaria, version_id=primera.pk)
        segunda = services.nueva_version_acta(usuario=self.secretaria, acta_id=primera.acta_id,
            datos=self.datos(titulo="Reunión revisada", motivo_cambio="Precisar los acuerdos"), conservar_pdf=True)
        url = lambda version: reverse("institucional:acta_visualizar", args=[version.pk])
        self.client.force_login(self.miembro)
        self.assertEqual(self.client.get(url(segunda)).status_code, 404)
        services.publicar_acta(usuario=self.secretaria, version_id=segunda.pk)
        for v in (primera, segunda):
            respuesta = self.client.get(url(v))
            self.assertEqual(respuesta.status_code, 200)
            self.assertIn("inline", respuesta["Content-Disposition"])
            respuesta.close()
        self.client.logout()
        self.assertEqual(self.client.get(url(primera)).status_code, 302)

    def test_fecha_inicial_y_textos_minimos_tras_recortar(self):
        self.client.force_login(self.secretaria)
        url = reverse("institucional:acta_nueva")
        self.assertEqual(self.client.get(url).context["form"]["fecha_reunion"].value(), timezone.localdate())
        for corto in ("   ", "   123456789   "):
            self.assertIn("acuerdos", self.client.post(url, self.datos(acuerdos=corto)).context["form"].errors)
            with self.assertRaises(ValidationError):
                services.crear_acta(usuario=self.secretaria, datos=self.datos(acuerdos=corto))
        v = self.crear(pdf())
        services.publicar_acta(usuario=self.secretaria, version_id=v.pk)
        with self.assertRaises(ValidationError):
            services.nueva_version_acta(usuario=self.secretaria, acta_id=v.acta_id,
                datos=self.datos(titulo="Título corregido", motivo_cambio="   Breve   "))

    def test_secretaria_crea_y_edita_sin_pdf_pero_publicar_requiere_adjunto(self):
        self.client.force_login(self.secretaria)
        datos = self.datos()
        datos["codigo"] = "2026-01"
        self.assertEqual(self.client.post(reverse("institucional:acta_nueva"), datos).status_code, 302)
        version = VersionActa.objects.get()
        services.editar_acta(usuario=self.secretaria, version_id=version.pk, datos=self.datos(acuerdos="Acuerdo revisado"))
        self.assertEqual(self.client.post(reverse("institucional:acta_publicar", args=[version.pk])).status_code, 302)
        version.refresh_from_db()
        self.assertEqual(version.estado, "BORRADOR")
        self.assertIsNone(version.publicado_por)
        self.assertEqual(version.acta.codigo, "ACT-001")
        self.assertFalse(version.archivo)
        registro = Auditoria.objects.get(accion="ACTA_BORRADOR_MODIFICADO")
        self.assertEqual(registro.detalle["campos_modificados"], ["acuerdos"])
        self.assertNotIn("acuerdos", registro.detalle["despues"])

    def test_administracion_y_superusuario_sin_secretaria_no_publican(self):
        version = self.crear()
        self.ajeno.is_staff = self.ajeno.is_superuser = True
        self.ajeno.save()
        for usuario in (self.admin, self.comite, self.miembro, self.ajeno):
            with self.subTest(usuario=usuario.pk):
                self.client.force_login(usuario)
                self.assertEqual(self.client.post(reverse("institucional:acta_publicar", args=[version.pk])).status_code, 403)
                with self.assertRaises(PermissionDenied):
                    services.publicar_acta(usuario=usuario, version_id=version.pk)

    def test_miembro_solo_consulta_publicadas_y_no_historial_de_borrador(self):
        version = self.crear(pdf("acta.pdf"))
        self.client.force_login(self.miembro)
        self.assertNotContains(self.client.get(reverse("institucional:actas")), version.titulo)
        self.assertEqual(self.client.get(reverse("institucional:acta_detalle", args=[version.acta_id])).status_code, 404)
        self.assertEqual(self.client.get(reverse("institucional:acta_descargar", args=[version.pk])).status_code, 404)
        services.publicar_acta(usuario=self.secretaria, version_id=version.pk)
        respuesta = self.client.get(reverse("institucional:acta_detalle", args=[version.acta_id]))
        self.assertContains(respuesta, version.acuerdos)
        self.assertNotContains(respuesta, "Historial de gestión")
        descarga = self.client.get(reverse("institucional:acta_descargar", args=[version.pk]))
        self.assertEqual(descarga.status_code, 200)
        self.assertIn("no-store", descarga["Cache-Control"])
        descarga.close()

    def test_correccion_crea_version_y_conserva_texto_y_pdf_originales(self):
        primera = self.crear(pdf("acta.pdf"))
        services.publicar_acta(usuario=self.secretaria, version_id=primera.pk)
        nombre = primera.archivo.name
        segunda = services.nueva_version_acta(usuario=self.secretaria, acta_id=primera.acta_id, conservar_pdf=True, datos=self.datos(acuerdos="Acuerdo corregido", motivo_cambio="Se corrigió una transcripción"))
        services.publicar_acta(usuario=self.secretaria, version_id=segunda.pk)
        primera.refresh_from_db()
        self.assertEqual(primera.acuerdos, "Aprobar actividades del club.")
        self.assertEqual(primera.archivo.name, nombre)
        self.assertTrue(primera.archivo.storage.exists(nombre))
        self.assertEqual(VersionActa.objects.filter(estado="PUBLICADA").count(), 2)
        self.client.force_login(self.miembro)
        respuesta = self.client.get(reverse("institucional:acta_detalle", args=[primera.acta_id]))
        self.assertContains(respuesta, "Acuerdo corregido")
        self.assertContains(respuesta, "Aprobar actividades del club.")

    def test_no_se_modifica_publicada_y_correccion_exige_motivo(self):
        version = self.crear(pdf())
        services.publicar_acta(usuario=self.secretaria, version_id=version.pk)
        with self.assertRaises(ValidationError):
            services.editar_acta(usuario=self.secretaria, version_id=version.pk, datos=self.datos())
        version.acuerdos = "Cambio silencioso"
        with self.assertRaises(ValidationError):
            version.save()
        with self.assertRaises(ValidationError):
            services.nueva_version_acta(usuario=self.secretaria, acta_id=version.acta_id, datos=self.datos())
        with self.assertRaises(ValidationError):
            version.delete()

    def test_usuario_sin_pertenencia_no_consulta_y_retiro_grupo_impide_publicar(self):
        version = self.crear()
        self.client.force_login(self.ajeno)
        self.assertEqual(self.client.get(reverse("institucional:actas")).status_code, 403)
        self.client.force_login(self.secretaria)
        self.secretaria.groups.clear()
        self.assertEqual(self.client.post(reverse("institucional:acta_publicar", args=[version.pk])).status_code, 403)

    def test_publicacion_requiere_post_csrf_y_no_duplica(self):
        version = self.crear(pdf())
        self.client.force_login(self.secretaria)
        url = reverse("institucional:acta_publicar", args=[version.pk])
        self.assertEqual(self.client.get(url).status_code, 405)
        cliente = Client(enforce_csrf_checks=True)
        cliente.force_login(self.secretaria)
        self.assertEqual(cliente.post(url).status_code, 403)
        services.publicar_acta(usuario=self.secretaria, version_id=version.pk)
        with self.assertRaises(ValidationError):
            services.publicar_acta(usuario=self.secretaria, version_id=version.pk)
        self.assertEqual(Auditoria.objects.filter(accion="ACTA_PUBLICADA").count(), 1)

    def test_error_auditoria_revierte_publicacion_y_creacion(self):
        version = self.crear(pdf())
        with patch("institucional.services.registrar_auditoria", side_effect=RuntimeError("Fallo")):
            with self.assertRaises(RuntimeError):
                services.publicar_acta(usuario=self.secretaria, version_id=version.pk)
        version.refresh_from_db()
        self.assertEqual(version.estado, "BORRADOR")
        with patch("institucional.services.registrar_auditoria", side_effect=RuntimeError("Fallo")):
            with self.assertRaises(RuntimeError):
                services.crear_acta(usuario=self.secretaria, codigo="2026-02", datos=self.datos(), archivo=pdf())
        self.assertEqual(Acta.objects.count(), 1)
        self.assertEqual(list(self.raiz.rglob("*.pdf")), [self.raiz / version.archivo.name])

    def test_pdf_adjunto_perdido_no_se_publica_como_si_estuviera_disponible(self):
        version = self.crear(pdf())
        version.archivo.storage.delete(version.archivo.name)
        with self.assertRaises(ValidationError):
            services.publicar_acta(usuario=self.secretaria, version_id=version.pk)
        version.refresh_from_db()
        self.assertEqual(version.estado, "BORRADOR")

    def test_auditoria_no_copia_textos_de_borrador_y_conserva_trazabilidad(self):
        previo = Auditoria.objects.create(usuario=self.admin, accion="REGISTRO_PREVIO", entidad="OtraEntidad", detalle={"conservar": "Auditoría existente"})
        inicial = "ACUERDO_RESERVADO_INICIAL_8941"
        corregido = "ACUERDO_RESERVADO_CORREGIDO_6273"
        datos = self.datos(titulo=f"Título reservado {inicial}", acuerdos=inicial, motivo_cambio=f"Detalle reservado {inicial}")
        version = services.crear_acta(usuario=self.secretaria, codigo="2026-PRIVADA", datos=datos)
        services.editar_acta(usuario=self.secretaria, version_id=version.pk, datos={**datos, "acuerdos": corregido})
        registros = Auditoria.objects.filter(entidad="VersionActa", entidad_id=version.pk)
        detalle = json.dumps(list(registros.values_list("detalle", flat=True)))
        self.assertNotIn(inicial, detalle)
        self.assertNotIn(corregido, detalle)
        cambio = registros.get(accion="ACTA_BORRADOR_MODIFICADO")
        self.assertEqual(cambio.detalle["version_id"], version.pk)
        self.assertEqual(cambio.detalle["despues"]["acta_id"], version.acta_id)
        self.assertEqual(cambio.detalle["despues"]["numero"], 1)
        self.assertEqual(cambio.detalle["campos_modificados"], ["acuerdos"])
        self.assertEqual(cambio.usuario, self.secretaria)
        self.assertEqual(cambio.detalle["antes"]["estado"], "BORRADOR")
        version.refresh_from_db()
        self.assertEqual(version.acuerdos, corregido)
        previo.refresh_from_db()
        self.assertEqual(previo.detalle, {"conservar": "Auditoría existente"})

    def test_publicacion_y_correccion_conservan_versiones_sin_copiar_acuerdos_en_auditoria(self):
        inicial = "ACUERDO_PUBLICADO_ORIGINAL_3851"
        correccion = "ACUERDO_PUBLICADO_CORREGIDO_9532"
        primera = services.crear_acta(usuario=self.secretaria, codigo="2026-HISTORIAL", archivo=pdf(), datos=self.datos(acuerdos=inicial))
        services.publicar_acta(usuario=self.secretaria, version_id=primera.pk)
        segunda = services.nueva_version_acta(usuario=self.secretaria, acta_id=primera.acta_id, conservar_pdf=True, datos=self.datos(acuerdos=correccion, motivo_cambio="Corrección de transcripción"))
        services.publicar_acta(usuario=self.secretaria, version_id=segunda.pk)
        registros = Auditoria.objects.filter(entidad="VersionActa", entidad_id__in=[primera.pk, segunda.pk])
        detalle = json.dumps(list(registros.values_list("detalle", flat=True)))
        self.assertNotIn(inicial, detalle)
        self.assertNotIn(correccion, detalle)
        self.assertEqual(registros.filter(accion="ACTA_PUBLICADA").count(), 2)
        self.assertEqual(VersionActa.objects.get(pk=primera.pk).acuerdos, inicial)
        self.assertEqual(VersionActa.objects.get(pk=segunda.pk).acuerdos, correccion)

    def test_fechas_limites_y_codigo_referencial_no_editable(self):
        from datetime import date, timedelta
        self.client.force_login(self.secretaria)
        url = reverse("institucional:acta_nueva")
        form = self.client.get(url).context["form"]
        self.assertNotIn("codigo", form.fields)
        self.assertEqual(form.fields["fecha_reunion"].widget.attrs["max"], timezone.localdate().isoformat())
        for fecha in (date(2013, 12, 31), timezone.localdate() + timedelta(days=1)):
            respuesta = self.client.post(url, self.datos(fecha_reunion=fecha))
            self.assertIn("fecha_reunion", respuesta.context["form"].errors)
        for fecha in (date(2014, 1, 1), timezone.localdate()):
            self.assertEqual(self.client.post(url, self.datos(fecha_reunion=fecha)).status_code, 302)

    def test_editar_sin_cambios_conserva_fecha_y_auditoria(self):
        v = self.crear()
        fecha = v.actualizada_en
        services.editar_acta(usuario=self.secretaria, version_id=v.pk, datos=self.datos(titulo=" Reunión de octubre "))
        v.refresh_from_db()
        self.assertEqual(v.actualizada_en, fecha)
        self.assertFalse(Auditoria.objects.filter(accion="ACTA_BORRADOR_MODIFICADO").exists())

    def test_saltos_de_linea_de_un_acta_historica_no_cuentan_como_cambio(self):
        v = self.crear(pdf())
        VersionActa.objects.filter(pk=v.pk).update(acuerdos="Punto uno\r\nPunto dos")
        datos = self.datos(acuerdos="Punto uno\nPunto dos")
        services.editar_acta(usuario=self.secretaria, version_id=v.pk, datos=datos)
        self.assertFalse(Auditoria.objects.filter(accion="ACTA_BORRADOR_MODIFICADO").exists())
        services.publicar_acta(usuario=self.secretaria, version_id=v.pk)
        with self.assertRaises(ValidationError):
            services.nueva_version_acta(usuario=self.secretaria, acta_id=v.acta_id, conservar_pdf=True,
                                        datos={**datos, "motivo_cambio": "Justificación sola"})

    def test_correccion_no_reutiliza_una_publicacion_que_cambio_desde_el_formulario(self):
        v = self.crear(pdf())
        services.publicar_acta(usuario=self.secretaria, version_id=v.pk)
        args = dict(usuario=self.secretaria, acta_id=v.acta_id, origen_id=v.pk, conservar_pdf=True)
        b = services.nueva_version_acta(**args, datos=self.datos(titulo="Precisión", motivo_cambio="Primera corrección"))
        services.publicar_acta(usuario=self.secretaria, version_id=b.pk)
        with self.assertRaises(ValidationError):
            services.nueva_version_acta(**args, datos=self.datos(titulo="Otro asunto", motivo_cambio="Formulario anterior"))
        self.assertFalse(VersionActa.objects.filter(estado="BORRADOR").exists())

    def test_descarte_confirmado_reserva_numero_y_cierra_accesos(self):
        v = self.crear(pdf())
        self.client.force_login(self.secretaria)
        url = reverse("institucional:acta_descartar", args=[v.pk])
        self.client.post(url)
        self.assertTrue(VersionActa.objects.filter(pk=v.pk).exists())
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(url, {"confirmar": "si"})
        self.assertFalse(v.archivo.storage.exists(v.archivo.name))
        self.assertEqual(self.client.get(reverse("institucional:acta_detalle", args=[v.acta_id])).status_code, 404)
        self.assertEqual(self.client.get(reverse("institucional:acta_version_nueva", args=[v.acta_id])).status_code, 404)
        self.assertEqual(self.crear().acta.codigo, "ACT-002")

    def test_correccion_requiere_cambio_real_al_crear_y_al_publicar(self):
        v = self.crear(pdf())
        services.publicar_acta(usuario=self.secretaria, version_id=v.pk)
        datos = self.datos(motivo_cambio="Precisión de redacción")
        args = dict(usuario=self.secretaria, acta_id=v.acta_id)
        for conservar in (True, False):
            with self.assertRaises(ValidationError):
                services.nueva_version_acta(**args, datos=datos, conservar_pdf=conservar)
        b = services.nueva_version_acta(**args, datos={**datos, "titulo": "Título revisado"}, conservar_pdf=True)
        services.editar_acta(usuario=self.secretaria, version_id=b.pk, datos=datos)
        with self.assertRaises(ValidationError):
            services.publicar_acta(usuario=self.secretaria, version_id=b.pk)
        with self.captureOnCommitCallbacks(execute=True):
            services.editar_acta(usuario=self.secretaria, version_id=b.pk, archivo=pdf("reemplazo.pdf"))
        services.publicar_acta(usuario=self.secretaria, version_id=b.pk)
        b.refresh_from_db()
        self.assertNotEqual(b.archivo.name, v.archivo.name)
        self.assertTrue(v.archivo.storage.exists(v.archivo.name))

    def test_adjunto_directo_quitar_y_descartar_correccion_preserva_original(self):
        self.client.force_login(self.secretaria)
        v = self.crear()
        url = reverse("institucional:acta_pdf", args=[v.pk])
        detalle = reverse("institucional:acta_detalle", args=[v.acta_id])
        bloqueo = 'disabled aria-describedby="motivo-bloqueo"'
        html = self.client.get(detalle).content.decode()
        self.assertLess(html.index('id="motivo-bloqueo"'), html.index('class="acciones-borrador"'))
        self.assertIn(bloqueo, html)
        self.client.post(url, {"archivo": pdf("vigente.pdf")})
        respuesta = self.client.get(detalle)
        self.assertNotContains(respuesta, 'id="motivo-bloqueo"')
        self.assertNotContains(respuesta, bloqueo)
        services.publicar_acta(usuario=self.secretaria, version_id=v.pk)
        v.refresh_from_db()
        self.assertEqual(self.client.post(url, {"accion": "quitar"}).status_code, 404)
        b = services.nueva_version_acta(usuario=self.secretaria, acta_id=v.acta_id, conservar_pdf=True,
                                        datos=self.datos(titulo="Corrección", motivo_cambio="Aclarar el título"))
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(reverse("institucional:acta_pdf", args=[b.pk]), {"accion": "quitar"})
        b.refresh_from_db()
        self.assertContains(self.client.get(detalle), bloqueo)
        self.assertFalse(b.archivo)
        self.assertTrue(v.archivo.storage.exists(v.archivo.name))
        self.client.post(reverse("institucional:acta_descartar", args=[b.pk]), {"confirmar": "si"})
        self.assertContains(self.client.get(reverse("institucional:acta_detalle", args=[v.acta_id])), "Borrador descartado")
        self.assertEqual(VersionActa.objects.get(acta_id=v.acta_id).pk, v.pk)

    def test_rutas_de_gestion_y_documento_de_correccion_reservados(self):
        v = self.crear(pdf())
        services.publicar_acta(usuario=self.secretaria, version_id=v.pk)
        b = services.nueva_version_acta(usuario=self.secretaria, acta_id=v.acta_id, archivo=pdf("privado.pdf"),
                                        datos=self.datos(titulo="Título reservado", motivo_cambio="Actualizar el PDF"))
        self.client.force_login(self.miembro)
        for nombre in ("acta_pdf", "acta_descartar", "acta_publicar", "acta_editar"):
            self.assertEqual(self.client.post(reverse("institucional:" + nombre, args=[b.pk])).status_code, 403)
        self.assertEqual(self.client.get(reverse("institucional:acta_descargar", args=[b.pk])).status_code, 404)
        for url in (reverse("institucional:actas"), reverse("institucional:acta_detalle", args=[v.acta_id])):
            respuesta = self.client.get(url)
            for oculto in (b.titulo, b.archivo_nombre, "Historial de gestión", "Editar borrador", "Corrección pendiente"):
                self.assertNotContains(respuesta, oculto)

    def test_filtros_una_fila_por_acta_pagina_y_retorno(self):
        from datetime import date
        self.client.force_login(self.secretaria)
        for i in range(13):
            services.crear_acta(usuario=self.secretaria, datos=self.datos(titulo=f"Jornada {i}", fecha_reunion=date(2020, 1, 2)))
        v = self.crear(pdf())
        services.publicar_acta(usuario=self.secretaria, version_id=v.pk)
        services.nueva_version_acta(usuario=self.secretaria, acta_id=v.acta_id,
                                    datos=self.datos(titulo="Borrador reservado", motivo_cambio="Ajustar el título"))
        url = reverse("institucional:actas")
        self.assertEqual(self.client.get(url).context["pagina"].paginator.count, 1)
        self.assertEqual(self.client.get(url, {"anio": ""}).context["pagina"].paginator.count, 14)
        for estado in ("vigente", "pendiente"):
            pagina = self.client.get(url, {"estado": estado, "q": v.acta.codigo}).context["pagina"]
            self.assertEqual([fila.pk for fila in pagina], [v.pk])
        params = {"anio": "2020", "orden": "-codigo", "q": "Jornada", "estado": "borrador", "desde": "2020-01-02", "hasta": "2020-01-02", "page": "2"}
        respuesta = self.client.get(url, params)
        pagina = respuesta.context["pagina"]
        self.assertEqual((pagina.paginator.count, len(pagina), pagina.number), (13, 1, 2))
        detalle = self.client.get(reverse("institucional:acta_detalle", args=[pagina[0].acta_id]), params)
        self.assertContains(detalle, "anio=2020&amp;orden=-codigo&amp;q=Jornada&amp;estado=borrador&amp;desde=2020-01-02&amp;hasta=2020-01-02&amp;page=2")
        self.assertIn("hasta", self.client.get(url, {"desde":"2020-02-01", "hasta":"2020-01-01"}).context["filtros"].errors)

    def test_orden_numerico_y_titulo_en_ambas_direcciones(self):
        self.client.force_login(self.secretaria)
        primero = self.crear()
        segundo = services.crear_acta(usuario=self.secretaria, datos=self.datos(titulo="Acuerdos"))
        Acta.objects.filter(pk=primero.acta_id).update(codigo="ACT-999")
        Acta.objects.filter(pk=segundo.acta_id).update(codigo="ACT-1000")
        for orden, esperado in (("codigo", primero), ("-codigo", segundo),
                                ("titulo", segundo), ("-titulo", primero)):
            with self.subTest(orden=orden):
                respuesta = self.client.get(reverse("institucional:actas"), {"orden": orden})
                self.assertEqual(respuesta.context["pagina"][0].pk, esperado.pk)
