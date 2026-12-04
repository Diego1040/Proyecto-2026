from datetime import timedelta
from unittest.mock import patch

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from institucional import services
from institucional.models import DocumentoNormativo, VersionDocumentoNormativo
from usuarios.models import Auditoria

from .base import BaseInstitucionalTest, pdf


class NormativaTest(BaseInstitucionalTest):
    def crear(self, archivo=True):
        return services.crear_documento(usuario=self.admin, codigo="REG-01", tipo="REGLAMENTO", datos=self.datos_documento(), archivo=pdf() if archivo else None)

    def test_administracion_sin_staff_crea_borrador_desde_formulario(self):
        self.client.force_login(self.admin)
        datos = self.datos_documento()
        datos.update(codigo="REG-01", tipo="REGLAMENTO", archivo=pdf())
        respuesta = self.client.post(reverse("institucional:documento_nuevo"), datos)
        self.assertEqual(respuesta.status_code, 302)
        self.assertEqual(VersionDocumentoNormativo.objects.get().estado, "BORRADOR")
        self.assertFalse(self.admin.is_staff)

    def test_justificacion_corta_con_espacios_no_abre_version(self):
        vigente = self.crear()
        services.publicar_documento(usuario=self.admin, version_id=vigente.pk)
        with self.assertRaises(ValidationError):
            services.nueva_version_documento(usuario=self.admin, documento_id=vigente.documento_id,
                datos=self.datos_documento(titulo="Nueva edición", motivo_cambio="   Revisión   "))
        self.assertEqual(vigente.documento.versiones.count(), 1)

    def test_accion_pdf_exclusiva_y_confirmacion_de_reutilizacion(self):
        self.client.force_login(self.admin)
        v = self.crear()
        services.publicar_documento(usuario=self.admin, version_id=v.pk)
        url = reverse("institucional:documento_version_nueva", args=[v.documento_id])
        datos = self.datos_documento(titulo="Normativa revisada", motivo_cambio="Revisión del Comité")
        for opcion, extras in (("reutilizar", {}), ("adjuntar", {}), ("sin_pdf", {"archivo": pdf()}),
                               ("actual", {}), ("quitar", {})):
            with self.subTest(opcion=opcion):
                respuesta = self.client.post(url, {**datos, "accion_pdf": opcion, **extras})
                self.assertTrue(respuesta.context["form"].errors)
                self.assertEqual(v.documento.versiones.count(), 1)
        respuesta = self.client.post(url, {**datos, "accion_pdf": "reutilizar", "conservar_pdf": "on"})
        self.assertEqual(respuesta.status_code, 302)
        b = v.documento.versiones.get(estado="BORRADOR")
        self.assertEqual(b.archivo.name, v.archivo.name)
        self.assertEqual(self.client.post(url, {**datos, "accion_pdf": "sin_pdf"}).status_code, 200)
        self.assertEqual(v.documento.versiones.count(), 2)

    def test_borrador_oculto_a_miembro_incluso_descarga_directa(self):
        version = self.crear()
        self.client.force_login(self.miembro)
        self.assertNotContains(self.client.get(reverse("institucional:documentos")), version.titulo)
        for nombre, pk in (("documento_detalle", version.documento_id), ("documento_descargar", version.pk)):
            self.assertEqual(self.client.get(reverse(f"institucional:{nombre}", args=[pk])).status_code, 404)

    def test_publica_y_muestra_fecha_version_vigencia_y_descarga_privada(self):
        version = self.crear()
        services.publicar_documento(usuario=self.admin, version_id=version.pk)
        self.client.force_login(self.miembro)
        respuesta = self.client.get(reverse("institucional:documento_detalle", args=[version.documento_id]))
        for texto in ("Reglamento del club", "V1", "Vigente desde", timezone.localdate().strftime("%d/%m/%Y")):
            self.assertContains(respuesta, texto)
        descarga = self.client.get(reverse("institucional:documento_descargar", args=[version.pk]))
        self.assertEqual(descarga.status_code, 200)
        self.assertTrue(b"".join(descarga.streaming_content).startswith(b"%PDF-"))
        self.assertIn("attachment", descarga["Content-Disposition"])
        self.assertIn("no-store", descarga["Cache-Control"])
        self.assertEqual(descarga["X-Content-Type-Options"], "nosniff")

    def test_segunda_publicacion_conserva_primera_y_una_sola_vigente(self):
        primera = self.crear()
        services.publicar_documento(usuario=self.admin, version_id=primera.pk)
        with primera.archivo.open("rb") as archivo:
            contenido = archivo.read()
        segunda = services.nueva_version_documento(usuario=self.admin, documento_id=primera.documento_id, datos=self.datos_documento(version="2.0", motivo_cambio="Actualización aprobada"), archivo=pdf())
        services.publicar_documento(usuario=self.admin, version_id=segunda.pk)
        primera.refresh_from_db()
        self.assertEqual(primera.estado, "HISTORICA")
        with primera.archivo.open("rb") as archivo:
            self.assertEqual(archivo.read(), contenido)
        self.assertEqual(VersionDocumentoNormativo.objects.filter(estado="VIGENTE").count(), 1)
        self.assertTrue(Auditoria.objects.filter(accion="NORMATIVA_VIGENCIA_FINALIZADA", entidad_id=primera.pk).exists())
        self.client.force_login(self.miembro)
        self.assertEqual(self.client.get(reverse("institucional:documento_descargar", args=[primera.pk])).status_code, 404)
        self.client.force_login(self.admin)
        descarga = self.client.get(reverse("institucional:documento_descargar", args=[primera.pk]))
        self.assertEqual(descarga.status_code, 200)
        descarga.close()

    def test_publicada_no_se_edita_ni_se_borra(self):
        version = self.crear()
        services.publicar_documento(usuario=self.admin, version_id=version.pk)
        with self.assertRaises(ValidationError):
            services.editar_documento(usuario=self.admin, version_id=version.pk, datos=self.datos_documento(titulo="Otro"))
        version.titulo = "Otro"
        with self.assertRaises(ValidationError):
            version.save()
        with self.assertRaises(ValidationError):
            version.delete()

    def test_pdf_obligatorio_y_publicacion_futura_rechazada(self):
        version = self.crear(archivo=False)
        with self.assertRaises(ValidationError):
            services.publicar_documento(usuario=self.admin, version_id=version.pk)
        services.editar_documento(usuario=self.admin, version_id=version.pk, datos=self.datos_documento(vigente_desde=timezone.localdate() + timedelta(days=1)), archivo=pdf())
        with self.assertRaises(ValidationError):
            services.publicar_documento(usuario=self.admin, version_id=version.pk)

    def test_modificar_borrador_auditado_y_sin_duplicar_al_republicar(self):
        version = self.crear()
        services.editar_documento(usuario=self.admin, version_id=version.pk, datos=self.datos_documento(titulo="Texto revisado"))
        registro = Auditoria.objects.get(accion="NORMATIVA_BORRADOR_MODIFICADO")
        self.assertEqual(registro.detalle["antes"]["titulo"], "Reglamento del club")
        self.assertEqual(registro.detalle["despues"]["titulo"], "Texto revisado")
        services.publicar_documento(usuario=self.admin, version_id=version.pk)
        with self.assertRaises(ValidationError):
            services.publicar_documento(usuario=self.admin, version_id=version.pk)
        self.assertEqual(Auditoria.objects.filter(accion="NORMATIVA_PUBLICADA").count(), 1)

    def test_roles_y_superusuario_sin_grupo_no_gestionan(self):
        for usuario in (self.secretaria, self.comite, self.miembro, self.ajeno):
            with self.subTest(usuario=usuario.pk):
                self.client.force_login(usuario)
                self.assertEqual(self.client.get(reverse("institucional:documento_nuevo")).status_code, 403)
                with self.assertRaises(PermissionDenied):
                    services.crear_documento(usuario=usuario, codigo="X", tipo="REGLAMENTO", datos=self.datos_documento())
        self.ajeno.is_staff = self.ajeno.is_superuser = True
        self.ajeno.save()
        self.client.force_login(self.ajeno)
        self.assertEqual(self.client.get(reverse("institucional:documentos")).status_code, 200)
        self.assertEqual(self.client.get(reverse("institucional:documento_nuevo")).status_code, 403)

    def test_anonimo_inactivo_y_grupo_retirado(self):
        self.assertEqual(self.client.get(reverse("institucional:documentos")).status_code, 200)
        self.miembro.is_active = False
        self.miembro.save()
        self.client.force_login(self.miembro)
        self.assertEqual(self.client.get(reverse("institucional:documentos")).status_code, 200)
        self.client.force_login(self.admin)
        self.admin.groups.clear()
        self.assertEqual(self.client.get(reverse("institucional:documento_nuevo")).status_code, 403)

    def test_publicar_solo_post_y_con_csrf(self):
        version = self.crear()
        self.client.force_login(self.admin)
        url = reverse("institucional:documento_publicar", args=[version.pk])
        self.assertEqual(self.client.get(url).status_code, 405)
        cliente = Client(enforce_csrf_checks=True)
        cliente.force_login(self.admin)
        self.assertEqual(cliente.post(url).status_code, 403)

    def test_error_auditoria_revierte_bd_y_archivo_nuevo(self):
        with patch("institucional.services.registrar_auditoria", side_effect=RuntimeError("Fallo")):
            with self.assertRaises(RuntimeError):
                self.crear()
        self.assertFalse(DocumentoNormativo.objects.exists())
        self.assertFalse(VersionDocumentoNormativo.objects.exists())
        self.assertEqual(list(self.raiz.rglob("*.pdf")), [])

    def test_nueva_version_exige_justificacion_y_no_admite_dos_borradores(self):
        version = self.crear()
        with self.assertRaises(ValidationError):
            services.nueva_version_documento(usuario=self.admin, documento_id=version.documento_id, datos=self.datos_documento(version="2"))
        services.publicar_documento(usuario=self.admin, version_id=version.pk)
        with self.assertRaises(ValidationError):
            services.nueva_version_documento(usuario=self.admin, documento_id=version.documento_id, datos=self.datos_documento(version="2"))

    def test_restriccion_de_base_impide_dos_versiones_vigentes(self):
        version = self.crear()
        services.publicar_documento(usuario=self.admin, version_id=version.pk)
        with self.assertRaises(IntegrityError), transaction.atomic():
            VersionDocumentoNormativo.objects.create(documento=version.documento, numero=2, version="2", titulo="Otro", fecha_documento=version.fecha_documento, vigente_desde=version.vigente_desde, estado="VIGENTE", creada_por=self.admin, publicado_por=self.admin, publicado_en=timezone.now())

    def test_archivo_perdido_impide_publicar_y_archivo_alterado_no_se_descarga(self):
        version = self.crear()
        version.archivo.storage.delete(version.archivo.name)
        with self.assertRaises(ValidationError):
            services.publicar_documento(usuario=self.admin, version_id=version.pk)
        services.editar_documento(usuario=self.admin, version_id=version.pk, datos=self.datos_documento(), archivo=pdf())
        services.publicar_documento(usuario=self.admin, version_id=version.pk)
        version.refresh_from_db()
        with version.archivo.storage.open(version.archivo.name, "wb") as archivo:
            # Sigue siendo un PDF válido; la huella detecta el cambio de bytes.
            archivo.write(pdf().read() + b"\n% modificado fuera de la aplicacion\n")
        self.client.force_login(self.miembro)
        self.assertEqual(self.client.get(reverse("institucional:documento_descargar", args=[version.pk])).status_code, 404)

    def test_codigo_general_reservado_y_version_independiente_de_etiquetas_antiguas(self):
        v = self.crear()
        self.assertEqual((v.documento.codigo, v.numero, v.version), ("NOR-001", 1, "1"))
        services.descartar_documento(usuario=self.admin, version_id=v.pk)
        v = services.crear_documento(usuario=self.admin, tipo="PROTOCOLO", datos=self.datos_documento(), archivo=pdf())
        self.assertEqual(v.documento.codigo, "NOR-002")
        # Una etiqueta manual histórica podía coincidir con el próximo número.
        VersionDocumentoNormativo.objects.filter(pk=v.pk).update(version="2")
        services.publicar_documento(usuario=self.admin, version_id=v.pk)
        b = services.nueva_version_documento(usuario=self.admin, documento_id=v.documento_id,
                                            datos=self.datos_documento(titulo="Nueva edición", motivo_cambio="Revisión del documento"))
        self.assertEqual((b.numero, b.version, b.documento.codigo), (2, "2", "NOR-002"))
        self.assertEqual(VersionDocumentoNormativo.objects.get(pk=v.pk).version, "2")

    def test_sin_cambios_no_actualiza_fecha_ni_auditoria(self):
        v = self.crear()
        services.editar_documento(usuario=self.admin, version_id=v.pk, datos=self.datos_documento(version="inventada"))
        despues = VersionDocumentoNormativo.objects.get(pk=v.pk)
        self.assertEqual(despues.actualizada_en, v.actualizada_en)
        self.assertEqual(despues.version, "1")
        self.assertFalse(Auditoria.objects.filter(accion="NORMATIVA_BORRADOR_MODIFICADO").exists())

    def test_justificacion_y_reutilizacion_no_bastan_para_actualizar(self):
        v = self.crear()
        services.publicar_documento(usuario=self.admin, version_id=v.pk)
        args = dict(usuario=self.admin, documento_id=v.documento_id, conservar_pdf=True)
        datos = self.datos_documento(motivo_cambio="Precisar el texto")
        with self.assertRaises(ValidationError):
            services.nueva_version_documento(**args, datos=datos)
        b = services.nueva_version_documento(**args, datos={**datos, "titulo": "Precisión"})
        services.editar_documento(usuario=self.admin, version_id=b.pk, datos=datos)
        with self.assertRaises(ValidationError):
            services.publicar_documento(usuario=self.admin, version_id=b.pk)
        with self.captureOnCommitCallbacks(execute=True):
            services.editar_documento(usuario=self.admin, version_id=b.pk, archivo=pdf("nuevo.pdf"))
        services.publicar_documento(usuario=self.admin, version_id=b.pk)
        self.assertTrue(v.archivo.storage.exists(v.archivo.name))

    def test_cambio_de_visibilidad_reconfirma_pdf_y_reserva_historia(self):
        v = self.crear()
        services.publicar_documento(usuario=self.admin, version_id=v.pk)
        datos = self.datos_documento(titulo="Reglas revisadas", motivo_cambio="Difundir la revisión")
        b = services.nueva_version_documento(usuario=self.admin, documento_id=v.documento_id, datos=datos, conservar_pdf=True)
        args = dict(usuario=self.admin, version_id=b.pk, datos={**datos, "visibilidad": "PUBLICO"})
        with self.assertRaises(ValidationError):
            services.editar_documento(**args)
        services.editar_documento(**args, conservar_pdf=True)
        url = lambda version: reverse("institucional:documento_visualizar", args=[version.pk])
        self.assertEqual(self.client.get(url(b)).status_code, 404)
        services.publicar_documento(usuario=self.admin, version_id=b.pk)
        self.assertEqual(self.client.get(url(v)).status_code, 404)
        respuesta = self.client.get(url(b))
        self.assertEqual(respuesta.status_code, 200)
        self.assertIn("inline", respuesta["Content-Disposition"])
        self.assertIn("no-store", respuesta["Cache-Control"])
        self.assertTrue(b"".join(respuesta.streaming_content).startswith(b"%PDF-"))
        interna = services.nueva_version_documento(usuario=self.admin, documento_id=v.documento_id,
                                                    datos=datos, conservar_pdf=True)
        services.publicar_documento(usuario=self.admin, version_id=interna.pk)
        for version in (v, b, interna):
            for nombre in ("documento_visualizar", "documento_descargar"):
                self.assertEqual(self.client.get(reverse("institucional:" + nombre, args=[version.pk])).status_code, 404)

    def test_pdf_directo_descarte_y_permisos(self):
        v = self.crear()
        services.publicar_documento(usuario=self.admin, version_id=v.pk)
        b = services.nueva_version_documento(usuario=self.admin, documento_id=v.documento_id, conservar_pdf=True,
                                            datos=self.datos_documento(titulo="Nuevo título", motivo_cambio="Corrección"))
        self.client.force_login(self.miembro)
        for nombre in ("documento_editar", "documento_pdf", "documento_descartar", "documento_publicar"):
            self.assertEqual(self.client.post(reverse("institucional:" + nombre, args=[b.pk])).status_code, 403)
        self.client.force_login(self.admin)
        url = reverse("institucional:documento_pdf", args=[b.pk])
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(url, {"accion": "quitar"})
        b.refresh_from_db()
        self.assertFalse(b.archivo)
        self.assertTrue(v.archivo.storage.exists(v.archivo.name))
        self.client.post(url, {"archivo": pdf("revision.pdf")})
        b.refresh_from_db()
        self.assertEqual(b.archivo_nombre, "revision.pdf")
        descarte = reverse("institucional:documento_descartar", args=[b.pk])
        self.client.post(descarte)
        self.assertTrue(VersionDocumentoNormativo.objects.filter(pk=b.pk).exists())
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(descarte, {"confirmar": "si"})
        self.assertFalse(b.archivo.storage.exists(b.archivo.name))
        self.assertTrue(v.archivo.storage.exists(v.archivo.name))
        self.assertContains(self.client.get(reverse("institucional:documento_detalle", args=[v.documento_id])), "Borrador descartado")

    def test_una_fila_filtros_por_rol_y_retorno_a_la_segunda_pagina(self):
        self.client.force_login(self.admin)
        for i in range(9):
            services.crear_documento(usuario=self.admin, tipo="PROTOCOLO", datos=self.datos_documento(titulo=f"Taller {i}"))
        url = reverse("institucional:documentos")
        filtros = {"q": "Taller", "tipo": "PROTOCOLO", "estado": "BORRADOR", "visibilidad": "INTERNO", "page": 2}
        pagina = self.client.get(url, filtros).context["pagina"]
        self.assertEqual((pagina.paginator.count, len(pagina), pagina.number), (9, 1, 2))
        detalle = self.client.get(reverse("institucional:documento_detalle", args=[pagina[0].documento_id]), filtros)
        self.assertContains(detalle, "q=Taller&amp;tipo=PROTOCOLO&amp;estado=BORRADOR&amp;visibilidad=INTERNO&amp;page=2")
        v = self.crear()
        services.publicar_documento(usuario=self.admin, version_id=v.pk)
        services.nueva_version_documento(usuario=self.admin, documento_id=v.documento_id,
                                         datos=self.datos_documento(visibilidad="PUBLICO", motivo_cambio="Difundir el reglamento"))
        seleccion = self.client.get(url, {"q": v.documento.codigo, "estado": "PENDIENTE"}).context["pagina"]
        self.assertEqual([fila.pk for fila in seleccion], [v.pk])
        self.client.force_login(self.miembro)
        respuesta = self.client.get(url)
        self.assertEqual(respuesta.context["pagina"].paginator.count, 1)
        self.assertNotIn("estado", respuesta.context["filtros"].fields)
        self.client.logout()
        respuesta = self.client.get(url)
        self.assertEqual(respuesta.context["pagina"].paginator.count, 0)
        self.assertNotIn("visibilidad", respuesta.context["filtros"].fields)
