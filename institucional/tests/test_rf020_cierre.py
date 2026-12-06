from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from io import StringIO
from threading import Barrier
from uuid import uuid4

from django.contrib.auth.models import Group
from django.core.management import call_command
from django.db import connection, connections
from django.db.migrations.executor import MigrationExecutor
from django.test import Client, TransactionTestCase
from django.urls import reverse
from django.utils import timezone

from institucional import services
from institucional.models import EventoDisciplinario, Sancion
from usuarios.models import Jugador, Usuario
from .base import BaseInstitucionalTest, rut


class CierreDisciplinaTest(BaseInstitucionalTest):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.comite)
        self.jugador = self.jugador_aprobado()
        self.nueva = reverse("institucional:sancion_nueva")
        self.datos = {"clave_envio": uuid4(), "jugador": self.jugador.pk, "fecha": timezone.localdate(),
                      "categoria_motivo": "CONDUCTA_ANTIDEPORTIVA", "motivo": "Incidente en entrenamiento"}

    def registrar(self):
        self.assertEqual(self.client.post(self.nueva, self.datos).status_code, 302)
        return Sancion.objects.get()

    def test_aviso_unico_bitacora_legible_y_anulacion_solo_con_fundamento(self):
        expediente = self.registrar()
        aviso = f"Expediente {expediente.folio} registrado correctamente."
        self.assertContains(self.client.post(self.nueva, self.datos, follow=True), aviso, count=1)
        self.assertNotContains(self.client.post(self.nueva, self.datos, follow=True), aviso)
        evento = expediente.eventos.get()
        valores = {c["campo"]: c["despues"] for c in evento.cambios}
        self.assertEqual(valores["Estado"], "Registrada")
        self.assertEqual(valores["Fecha"], expediente.fecha.strftime("%d/%m/%Y"))
        self.assertEqual(evento.despues["estado"], "REGISTRADA")
        url = reverse("institucional:sancion_anular", args=[expediente.pk])
        self.assertEqual([f.name for f in self.client.get(url).context["form"].visible_fields()], ["justificacion"])
        respuesta = self.client.post(url, {"revision": 1, "justificacion": "Error de identificación"})
        self.assertEqual(respuesta.status_code, 302)
        evento = expediente.eventos.get(accion="ANULADA")
        self.assertEqual(evento.justificacion, "Error de identificación")
        self.assertEqual(evento.actor, self.comite)

    def test_reenvio_confirmacion_y_otro_incidente(self):
        expediente = self.registrar()
        self.assertRedirects(self.client.post(self.nueva, self.datos), reverse("institucional:sancion_detalle", args=[expediente.pk]))
        distinto = {**self.datos, "clave_envio": uuid4(), "motivo": "Otro incidente en la tarde", "confirmar": "on"}
        respuesta = self.client.post(self.nueva, distinto)
        self.assertIn("confirmar", respuesta.context["form"].errors)
        self.assertEqual(EventoDisciplinario.objects.count(), 1)
        distinto["aviso"] = respuesta.context["form"]["aviso"].value()
        self.assertEqual(self.client.post(self.nueva, distinto).status_code, 302)
        self.assertEqual(self.client.post(self.nueva, distinto).status_code, 302)
        self.assertEqual(Sancion.objects.count(), 2)
        self.assertEqual(EventoDisciplinario.objects.count(), 2)
        self.assertNotEqual(*[s.folio for s in Sancion.objects.all()])

    def test_anulada_no_dispara_aviso_y_el_reenvio_sobrevive_a_la_correccion(self):
        s = self.registrar()
        services.corregir_sancion(usuario=self.comite, sancion_id=s.pk, revision=1, fecha=s.fecha,
                                  motivo="Motivo ya rectificado", justificacion="Nueva declaración")
        self.assertRedirects(self.client.post(self.nueva, self.datos), reverse("institucional:sancion_detalle", args=[s.pk]))
        services.anular_sancion(usuario=self.comite, sancion_id=s.pk, revision=2,
                                justificacion="Inscripción equivocada")
        self.assertEqual(self.client.post(self.nueva, {**self.datos, "clave_envio": uuid4()}).status_code, 302)
        self.assertEqual(Sancion.objects.count(), 2)
        self.assertEqual(EventoDisciplinario.objects.count(), 4)

    def test_no_reutiliza_clave_para_datos_distintos(self):
        self.registrar()
        respuesta = self.client.post(self.nueva, {**self.datos, "motivo": "Datos de otro incidente"})
        self.assertContains(respuesta, "ya fue utilizado")
        self.assertEqual(EventoDisciplinario.objects.count(), 1)

    def test_solicitudes_no_elegibles_e_ingreso_acreditado(self):
        solicitud = self.jugador.solicitudes_inscripcion.get()
        for estado in ("PENDIENTE", "EN_REVISION", "RECHAZADA"):
            solicitud.estado = estado
            solicitud.save(update_fields=["estado"])
            self.assertNotContains(self.client.get(self.nueva), self.jugador.rut)
            self.assertIn("jugador", self.client.post(self.nueva, self.datos).context["form"].errors)
        solicitud.estado = "APROBADA"
        solicitud.save(update_fields=["estado"])
        self.jugador.fecha_ingreso = timezone.localdate()
        self.jugador.save(update_fields=["fecha_ingreso"])
        respuesta = self.client.post(self.nueva, {**self.datos, "fecha": timezone.localdate() - timedelta(days=1)})
        self.assertIn("fecha", respuesta.context["form"].errors)
        self.assertFalse(EventoDisciplinario.objects.exists())

    def test_jugador_fijo_sin_cambios_y_resolucion_incompatible(self):
        s = self.registrar()
        url = reverse("institucional:sancion_corregir", args=[s.pk])
        datos = {"fecha": s.fecha, "categoria_motivo": s.categoria_motivo, "motivo": s.motivo, "justificacion": "Aclaración del Comité", "revision": 1}
        for cambios in ({}, {"jugador": s.jugador_id + 1, "motivo": "Otro motivo registrado"},
                        {"resolucion": "Resolución improcedente", "motivo": "Otro motivo registrado"}):
            self.assertTrue(self.client.post(url, {**datos, **cambios}).context["form"].non_field_errors())
        self.assertEqual(s.eventos.count(), 1)
        self.assertEqual(Sancion.objects.get().revision, 1)

    def test_cambiar_solo_formato_de_salto_de_linea_no_es_correccion(self):
        self.datos["motivo"] = "Primera línea\nSegunda línea"
        s = self.registrar()
        respuesta = self.client.post(reverse("institucional:sancion_corregir", args=[s.pk]), {
            "fecha": s.fecha, "categoria_motivo": s.categoria_motivo, "motivo": s.motivo.replace("\n", "\r\n"),
            "justificacion": "Solo cambia el formato", "revision": 1,
        })
        self.assertContains(respuesta, "Modifica al menos un dato")
        s.refresh_from_db()
        self.assertEqual(s.motivo, self.datos["motivo"])
        self.assertEqual(s.eventos.count(), 1)

    def test_resolucion_conservada_y_anulada_solo_consulta(self):
        s = self.registrar()
        services.resolver_sancion(usuario=self.comite, sancion_id=s.pk, revision=1, resolucion="Resolución de origen")
        s.refresh_from_db()
        fecha = s.resuelta_en
        services.anular_sancion(usuario=self.comite, sancion_id=s.pk, revision=2, justificacion="Error acreditado por el Comité")
        s.refresh_from_db()
        self.assertEqual(s.decision_anulacion, "Expediente anulado")
        self.assertEqual((s.resolucion, s.resuelta_en), ("Resolución de origen", fecha))
        detalle = reverse("institucional:sancion_detalle", args=[s.pk])
        for texto in (s.resolucion, s.decision_anulacion, "Error acreditado por el Comité"):
            self.assertContains(self.client.get(detalle), texto)
        for accion in ("corregir", "resolver", "anular"):
            for metodo in (self.client.get, self.client.post):
                self.assertRedirects(metodo(reverse("institucional:sancion_" + accion, args=[s.pk])), detalle)
        self.assertEqual(s.eventos.count(), 3)

    def test_acceso_directo_post_y_visitante_todas_las_rutas(self):
        s = self.registrar()
        entrenador = self.ajeno
        entrenador.groups.add(Group.objects.get_or_create(name="Entrenador")[0])
        for rol in (None, self.admin, entrenador, self.miembro, self.secretaria):
            self.client.logout()
            if rol:
                self.client.force_login(rol)
            for nombre in ("sanciones", "sancion_nueva", "sancion_detalle", "sancion_corregir", "sancion_resolver", "sancion_anular"):
                url = reverse("institucional:" + nombre, args=[] if nombre in ("sanciones", "sancion_nueva") else [s.pk])
                for metodo in (self.client.get, self.client.post):
                    respuesta = metodo(url, {"jugador": s.jugador_id, "revision": 1, "motivo": "Intento de modificación"})
                    self.assertEqual(respuesta.status_code, 403 if rol else 302)
                    self.assertNotIn(s.motivo.encode(), respuesta.content)
        self.assertEqual(s.eventos.count(), 1)

    def test_folio_fechas_retorno_y_orden(self):
        s = self.registrar()
        lista = reverse("institucional:sanciones")
        contexto = {"q": s.folio.lower(), "desde": s.fecha, "hasta": s.fecha, "pagina": 1}
        r = self.client.get(lista, contexto)
        self.assertEqual(list(r.context["sanciones"]), [s])
        detalle = reverse("institucional:sancion_detalle", args=[s.pk], query=contexto)
        self.assertContains(r, detalle.replace("&", "&amp;"))
        self.assertContains(self.client.get(detalle), reverse("institucional:sanciones", query=contexto).replace("&", "&amp;"))
        url = reverse("institucional:sancion_corregir", args=[s.pk], query=contexto)
        self.assertContains(self.client.get(url), detalle.replace("&", "&amp;"))
        self.assertRedirects(self.client.post(url, {"revision": 1, "fecha": s.fecha, "categoria_motivo": s.categoria_motivo, "motivo": "Nueva descripción del hecho", "justificacion": "Corrección documentada"}), detalle)
        r = self.client.get(lista, {"desde": "2025-01-01", "hasta": "2024-12-31"})
        self.assertIn("hasta", r.context["fechas"].errors)
        self.assertEqual(r.context["pagina"].paginator.count, 0)


class MigracionDisciplinaTest(TransactionTestCase):
    def test_separa_anulacion_heredada_y_preserva_bitacora_al_migrar_y_revertir(self):
        anterior = [("institucional", "0004_correlativo_normativa")]
        executor = MigrationExecutor(connection)
        finales = executor.loader.graph.leaf_nodes()
        self.addCleanup(lambda: MigrationExecutor(connection).migrate(finales))
        executor.migrate(anterior)
        apps = executor.loader.project_state(anterior).apps
        usuario = apps.get_model("usuarios", "Usuario").objects.create(rut=rut(24000100))
        jugador = apps.get_model("usuarios", "Jugador").objects.create(rut=rut(24000101), nombres="Caso",
            apellidos="Histórico", fecha_nacimiento="1990-01-01", rama="DAMAS", estado="INACTIVO")
        historico = apps.get_model("institucional", "Sancion").objects.create(jugador=jugador,
            fecha=timezone.localdate(), motivo="Incidente histórico", resolucion="Decisión heredada",
            estado="ANULADA", revision=3, creada_por=usuario, actualizada_por=usuario,
            resuelta_por=usuario, resuelta_en=timezone.now())
        eventos = apps.get_model("institucional", "EventoDisciplinario").objects
        eventos.create(sancion=historico, actor=usuario, accion="RESUELTA", despues={"resolucion": "Resolución original"})
        eventos.create(sancion=historico, actor=usuario, accion="ANULADA", antes={"resolucion": "Resolución original"},
                       despues={"resolucion": "Decisión heredada"}, justificacion="Fundamento histórico")
        fotos = list(eventos.order_by("pk").values())
        MigrationExecutor(connection).migrate(finales)
        nuevo = Sancion.objects.get(pk=historico.pk)
        self.assertEqual((nuevo.resolucion, nuevo.decision_anulacion), ("Resolución original", "Decisión heredada"))
        self.assertEqual(nuevo.anulada_en, historico.resuelta_en)
        self.assertEqual(list(nuevo.eventos.order_by("pk").values()), fotos)
        MigrationExecutor(connection).migrate(anterior)
        historico.refresh_from_db()
        self.assertEqual(historico.resolucion, "Decisión heredada")
        self.assertEqual(list(eventos.order_by("pk").values()), fotos)


class ConcurrenciaDisciplinaTest(TransactionTestCase):
    def setUp(self):
        call_command("configurar_institucional", stdout=StringIO())
        self.usuario = Usuario.objects.create_user(rut=rut(23000501))
        self.usuario.groups.add(Group.objects.get(name="Comité de Disciplina"))
        self.jugador = Jugador.objects.create(rut=rut(23000502), nombres="Ana", apellidos="Rojas", estado="ACTIVO",
            fecha_nacimiento="1998-02-05", rama="DAMAS")

    def carrera(self, tarea):
        barrera = Barrier(2)
        def trabajador():
            try:
                barrera.wait(timeout=10)
                return tarea()
            finally:
                connections.close_all()
        with ThreadPoolExecutor(max_workers=2) as equipo:
            futuros = [equipo.submit(trabajador) for _ in range(2)]
            return [f.result(timeout=20) for f in futuros]

    def test_mismo_post_concurrente_y_correcciones_en_conflicto(self):
        clientes = [Client(), Client()]
        for cliente in clientes:
            cliente.force_login(self.usuario)
        datos = {"jugador": self.jugador.pk, "clave_envio": uuid4(), "fecha": timezone.localdate(), "categoria_motivo": "CONDUCTA_ANTIDEPORTIVA", "motivo": "Mismo envío concurrente"}
        url = reverse("institucional:sancion_nueva")
        respuestas = self.carrera(lambda: clientes.pop().post(url, datos))
        self.assertEqual([r.status_code for r in respuestas], [302, 302])
        self.assertEqual(respuestas[0].url, respuestas[1].url)
        s = Sancion.objects.get()
        self.assertEqual(s.eventos.count(), 1)
        clientes = [Client(), Client()]
        for cliente in clientes:
            cliente.force_login(self.usuario)
        url = reverse("institucional:sancion_corregir", args=[s.pk])
        datos = {"revision": 1, "fecha": s.fecha, "categoria_motivo": s.categoria_motivo, "motivo": "Motivo rectificado", "justificacion": "Error de transcripción"}
        respuestas = self.carrera(lambda: clientes.pop().post(url, datos))
        self.assertEqual(sorted(r.status_code for r in respuestas), [200, 302])
        s.refresh_from_db()
        self.assertEqual(s.revision, 2)
        self.assertEqual(s.eventos.count(), 2)
