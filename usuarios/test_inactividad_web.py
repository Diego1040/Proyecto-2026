from datetime import date, timedelta
from unittest.mock import patch

from django.contrib.auth.models import Group, Permission
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from .models import Categoria, Jugador, PeriodoInactividad, SolicitudInscripcion, Usuario


class InactividadWebTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        grupo = Group.objects.create(name="Administración")
        call_command("configurar_inactividad")
        cls.admin = Usuario.objects.create_user(rut="11111111-1")
        cls.admin.groups.add(grupo)
        cls.lector = Usuario.objects.create_user(rut="22222222-2")
        cls.lector.user_permissions.add(Permission.objects.get(codename="view_periodoinactividad"))
        cls.jugador = Jugador.objects.create(rut="33333333-3", nombres="Alma", apellidos="Demo",
            fecha_nacimiento=date(2012, 1, 1), rama="DAMAS", estado="ACTIVO")
        cls.url = reverse("inactividad_jugador", args=[cls.jugador.pk])
        cls.lista = reverse("gestion_inactividad")

    def setUp(self):
        self.client.force_login(self.admin)
        self.alta = dict(accion="registrar", revision="0", motivo="LESION", fecha_inicio="2021-03-01", fecha_hasta="2021-03-15", observaciones="Receso de prueba")

    def test_panel_busqueda_y_ciclo_completo(self):
        self.assertContains(self.client.get(reverse("panel")), self.lista)
        for q in ("Alma Demo", "33.333.333-3"):
            self.assertContains(self.client.get(self.lista, {"q": q}), self.url)
        self.assertNotContains(self.client.get(self.lista, {"q": "Otro"}), self.url)
        self.assertRedirects(self.client.post(self.url, self.alta), self.url)
        periodo = PeriodoInactividad.objects.get()
        self.assertEqual(periodo.registrado_por, self.admin)
        self.jugador.refresh_from_db()
        self.assertEqual(self.jugador.estado, "INACTIVO")
        cierre = dict(accion="reincorporar", periodo=periodo.pk)
        self.assertRedirects(self.client.post(self.url, cierre), self.url)
        periodo.refresh_from_db()
        self.jugador.refresh_from_db()
        self.assertEqual((periodo.reactivado_por, periodo.fecha_reactivacion), (self.admin, timezone.localdate()))
        self.assertEqual(self.jugador.estado, "ACTIVO")
        ficha = self.client.get(self.url)
        self.assertContains(ficha, f'data-rf017-abrir="periodo-{periodo.pk}"')
        modal = ficha.content.decode().split(f'id="periodo-{periodo.pk}"', 1)[1].split("</dialog>", 1)[0]
        for texto in ("Lesión", "Finalizado", "Justificación", "Receso de prueba", "01/03/2021", "15/03/2021",
                      periodo.fecha_reactivacion.strftime("%d/%m/%Y"), "Registrado por", "Reincorporado por", "Cerrar"):
            self.assertIn(texto, modal)
        self.assertContains(self.client.post(self.url, cierre, follow=True), "El período cambió")
        with patch("usuarios.views_inactividad.timezone.localdate", return_value=periodo.fecha_reactivacion + timedelta(days=1)):
            self.assertContains(self.client.post(self.url, {**self.alta, "revision": periodo.pk}), "superpone")
        self.assertEqual(PeriodoInactividad.objects.count(), 1)

    def test_inicio_invalido_con_error_de_campo(self):
        respuesta = self.client.post(self.url, {**self.alta, "fecha_inicio": "1000-01-01"})
        self.assertIn("fecha_inicio", respuesta.context["form"].errors)
        self.assertFalse(PeriodoInactividad.objects.exists())

    def test_reincorporacion_usa_fecha_y_responsable_del_servidor(self):
        self.assertRedirects(self.client.post(self.url, self.alta), self.url)
        periodo = PeriodoInactividad.objects.get(jugador=self.jugador)
        ficha = self.client.get(self.url)
        self.assertContains(ficha, '<dialog class="tarjeta modal-beca" id="reincorporar-periodo"')
        self.assertContains(ficha, "Confirmar reincorporación")
        self.assertContains(ficha, f'<time datetime="{timezone.localdate():%Y-%m-%d}">')
        self.assertNotContains(ficha, 'name="fecha_reactivacion"')
        self.assertRedirects(self.client.post(self.url, {
            "accion": "reincorporar",
            "periodo": periodo.pk,
            "fecha_reactivacion": "3000-01-01",
            "reactivado_por": self.lector.pk,
        }), self.url)
        periodo.refresh_from_db()
        self.assertEqual(periodo.fecha_reactivacion, timezone.localdate())
        self.assertEqual(periodo.reactivado_por, self.admin)

    def test_consulta_no_concede_escritura_y_alta_no_concede_cierre(self):
        self.client.force_login(self.lector)
        self.assertContains(self.client.get(self.url), "Historial")
        self.assertEqual(self.client.post(self.url, self.alta).status_code, 403)
        self.lector.user_permissions.add(Permission.objects.get(codename="add_periodoinactividad"))
        self.assertEqual(self.client.post(self.url, self.alta).status_code, 403)
        self.assertFalse(PeriodoInactividad.objects.exists())
        self.lector.groups.add(Group.objects.get(name="Administración"))
        self.lector.groups.get(name="Administración").permissions.remove(Permission.objects.get(codename="change_periodoinactividad"))
        self.client.post(self.url, {**self.alta, "registrado_por": self.admin.pk})
        periodo = PeriodoInactividad.objects.get()
        self.assertEqual(periodo.registrado_por, self.lector)
        self.assertEqual(self.client.post(self.url, {"accion": "reincorporar", "periodo": periodo.pk,
                                                   "fecha_reactivacion": "2021-03-05"}).status_code, 403)

    def test_urls_directas_y_jugador_pendiente(self):
        self.client.logout()
        self.assertEqual(self.client.get(self.lista).status_code, 302)
        self.lector.user_permissions.clear()
        self.client.force_login(self.lector)
        self.assertEqual(self.client.get(self.lista).status_code, 403)
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.assertEqual(self.client.post(self.url, self.alta).status_code, 403)
        self.client.force_login(self.admin)
        Jugador.objects.filter(pk=self.jugador.pk).update(estado="PENDIENTE")
        self.assertNotContains(self.client.get(self.lista), self.url)
        self.assertEqual(self.client.post(self.url, self.alta).status_code, 404)

    def test_fechas_justificacion_y_superposicion(self):
        Jugador.objects.filter(pk=self.jugador.pk).update(fecha_ingreso=date(2021, 2, 1))
        form = self.client.get(self.url).context["form"]
        self.assertEqual(form.initial["fecha_inicio"], timezone.localdate())
        self.assertEqual(form.fields["fecha_inicio"].widget.attrs["min"], "2021-02-01")
        for campo, valor in (("observaciones", "          "), ("observaciones", " 123456789 "),
                             ("fecha_inicio", "2021-01-31"), ("fecha_inicio", timezone.localdate() + timedelta(days=1))):
            datos = {**self.alta, campo: valor}
            if campo == "fecha_inicio":
                fecha_prueba = date.fromisoformat(valor) if isinstance(valor, str) else valor
                datos["fecha_hasta"] = (fecha_prueba + timedelta(days=30)).isoformat()
            respuesta = self.client.post(self.url, datos)
            self.assertIn(campo, respuesta.context["form"].errors)
            self.assertEqual(respuesta.context["form"]["motivo"].value(), self.alta["motivo"])
        self.assertRedirects(self.client.post(self.url, {**self.alta, "observaciones":"  1234567890  "}), self.url)
        periodo = PeriodoInactividad.objects.get()
        self.assertEqual(periodo.observaciones, "1234567890")
        cierre = {"accion": "reincorporar", "periodo": periodo.pk, "fecha_reactivacion": "2021-03-01"}
        self.assertRedirects(self.client.post(self.url, cierre), self.url)
        r = self.client.post(self.url, {**self.alta, "revision":periodo.pk})
        primera_fecha = timezone.localdate() + timedelta(days=1)
        self.assertContains(r, primera_fecha.strftime("%d/%m/%Y"))
        self.assertEqual(r.context["form"].fields["fecha_inicio"].widget.attrs["min"], primera_fecha.isoformat())

    def test_excluye_solicitudes_y_conserva_historia_en_solo_consulta(self):
        self.assertEqual(self.client.post(self.url, self.alta).status_code, 302)
        solicitud = SolicitudInscripcion.objects.create(jugador=self.jugador, procedencia="INDEPENDIENTE")
        for estado in ("PENDIENTE", "EN_REVISION", "RECHAZADA"):
            solicitud.estado = estado
            solicitud.save(update_fields=["estado"])
            self.assertNotContains(self.client.get(self.lista), self.url)
            self.assertContains(self.client.get(self.lista, {"historicos":1}), self.url)
            self.assertNotContains(self.client.get(self.url), 'id="inactividad"')
            self.assertEqual(self.client.post(self.url, {"accion":"reincorporar", "periodo":1,
                                                       "fecha_reactivacion":"2021-03-02"}).status_code, 403)
        self.assertTrue(PeriodoInactividad.objects.filter(fecha_reactivacion__isnull=True).exists())

    def test_filtros_conteos_paginacion_y_retorno(self):
        categoria = Categoria.objects.create(nombre="U13 Damas", orden=1, rama="DAMAS")
        Jugador.objects.filter(pk=self.jugador.pk).update(categoria_actual=categoria)
        for i in range(16):
            numero = str(41000000 + i)
            dv = -sum(int(d)*(2+k%6) for k,d in enumerate(reversed(numero))) % 11
            Jugador.objects.create(rut=f"{numero}-{'0123456789K'[dv]}", nombres="Equipo", apellidos="Prueba",
                categoria_actual=categoria, fecha_nacimiento=date(2012,1,1), rama="DAMAS", estado="ACTIVO")
        self.client.post(self.url, self.alta)
        contexto = self.client.get(self.lista).context
        self.assertEqual((contexto["activos"], contexto["inactivos"], len(contexto["pagina"])), (16, 1, 15))
        filtrado = self.client.get(self.lista, {"categoria":categoria.pk, "estado":"INACTIVO", "motivo":"LESION"})
        self.assertEqual(list(filtrado.context["pagina"]), [self.jugador])
        self.assertEqual(self.client.get(self.lista, {"motivo":"OTRO"}).context["pagina"].paginator.count, 0)
        volver = self.lista + "?q=Equipo&estado=ACTIVO&page=2"
        segunda = self.client.get(volver)
        self.assertEqual(len(segunda.context["pagina"]), 1)
        url = reverse("inactividad_jugador", args=[segunda.context["pagina"][0].pk], query={"volver":volver})
        self.assertEqual(self.client.get(url).context["volver"], volver)
        self.assertEqual(self.client.get(self.url, {"volver":"//example.invalid"}).context["volver"], self.lista)

    def test_paginar_historial_y_conservar_responsables_ausentes(self):
        for dia in range(1, 14):
            periodo = PeriodoInactividad.objects.create(jugador=self.jugador, fecha_inicio=date(2020,1,dia), motivo="OTRO")
            periodo.fecha_reactivacion = periodo.fecha_inicio
            periodo.save()
        respuesta = self.client.get(self.url)
        pagina = respuesta.context["pagina"]
        self.assertEqual((len(pagina), pagina[0].fecha_inicio), (12, date(2020, 1, 13)))
        self.assertContains(respuesta, 'aria-label="Página 2"')
        self.assertContains(respuesta, "Reincorporación efectiva")
        ultima = self.client.get(self.url, {"page": 2})
        self.assertEqual(len(ultima.context["pagina"]), 1)
        self.assertContains(ultima, "Sin registro")
        self.assertContains(ultima, "Finalizado")

    def test_admin_tecnico_respeta_rol_y_canal_de_escritura(self):
        self.lector.is_staff = True
        self.lector.save(update_fields=["is_staff"])
        for codename in ("add_periodoinactividad", "change_periodoinactividad"):
            self.lector.user_permissions.add(Permission.objects.get(codename=codename))
        self.client.force_login(self.lector)
        alta_admin = reverse("admin:usuarios_periodoinactividad_add")
        self.assertEqual(self.client.post(alta_admin, self.alta).status_code, 403)
        self.assertEqual(self.client.post(self.url, self.alta).status_code, 403)
        self.admin.is_staff = True
        self.admin.save(update_fields=["is_staff"])
        self.client.force_login(self.admin)
        self.assertRedirects(self.client.get(alta_admin), self.lista)
        self.client.post(self.url, self.alta)
        periodo = PeriodoInactividad.objects.get()
        self.assertRedirects(self.client.get(reverse("admin:usuarios_periodoinactividad_change", args=[periodo.pk])), self.url)

    def test_consulta_catalogo_y_primer_dia_disponible(self):
        hoy = timezone.localdate()
        consulta = self.client.get(self.url)
        self.assertContains(consulta, 'method="post" hidden')
        motivos = dict(consulta.context["form"].fields["motivo"].choices)
        self.assertEqual(set(motivos) - {""}, {"LESION", "ENFERMEDAD", "ESTUDIOS", "VIAJE", "PERSONAL_FAMILIAR", "OTRO"})
        invalido = self.client.post(self.url, {**self.alta, "motivo":"RECESO_PERSONAL"})
        self.assertIn("motivo", invalido.context["form"].errors)
        self.assertNotContains(invalido, 'method="post" hidden')
        antiguo = PeriodoInactividad.objects.create(jugador=self.jugador, motivo="RECESO_PERSONAL", fecha_inicio=hoy)
        self.assertContains(self.client.get(self.url), "Receso personal")
        antiguo.fecha_reactivacion = hoy
        antiguo.save()
        consulta = self.client.get(self.url)
        self.assertNotContains(consulta, 'id="inactividad"')
        self.assertContains(consulta, (hoy + timedelta(days=1)).strftime("%d/%m/%Y"))
        self.assertNotContains(self.client.get(self.lista), "Limpiar filtros")
        combinacion = self.client.get(self.lista, {"estado":"ACTIVO","motivo":"VIAJE"})
        self.assertContains(combinacion, "Limpiar filtros")
        self.assertContains(combinacion, "corresponde a jugadores inactivos")
        self.assertEqual(combinacion.context["pagina"].paginator.count, 0)
