from datetime import date, timedelta
from unittest.mock import patch

from django.contrib.auth.models import Group
from django.urls import reverse
from django.utils import timezone

from usuarios.models import Auditoria, Jugador

from .models import Beca, Cuota
from .services import jugadores_con_cobertura_mensual
from .test_interfaz_rf013_rf014_rf024 import BaseInterfazFinanzas


class GestionBecasRF015Tests(BaseInterfazFinanzas):
    def setUp(self):
        self.client.force_login(self.tesorero)
        self.hoy = timezone.localdate()
        self.listado = reverse("finanzas:listar_becas")
        self.nueva = reverse("finanzas:crear_beca")
        self.buscador = reverse("finanzas:buscar_jugadores_beca")
        self.motivo = "Decisión registrada por Tesorería."

    def periodo(self, dias, **datos):
        return Beca.objects.create(jugador=self.jugador, fecha_inicio=self.hoy + timedelta(days=dias), **datos)

    def decidir(self, accion, beca, motivo=None, **opciones):
        return self.client.post(reverse(f"finanzas:{accion}_beca", args=[beca.pk]), {
            "motivo_finalizacion": self.motivo if motivo is None else motivo,
        }, **opciones)

    def test_listado_separa_estados_y_prioriza_decisiones(self):
        vencida = self.periodo(-220)
        proxima = self.periodo(-165)
        vigente = self.periodo(-20)
        programada = self.periodo(5)
        renovada = self.periodo(-400, estado=Beca.Estado.RENOVADA)
        legada = self.periodo(-500, estado=Beca.Estado.FINALIZADA)
        actual = self.client.get(self.listado)
        self.assertEqual([b.pk for b in actual.context["becas"]], [vencida.pk, proxima.pk, vigente.pk, programada.pk])
        historicas = self.client.get(self.listado, {"vista": "historial"})
        self.assertEqual([b.pk for b in historicas.context["becas"]], [renovada.pk, legada.pk])
        self.assertContains(historicas, "No registrado históricamente")
        filtro = self.client.get(self.listado, {"estado": "VENCIDA", "q": "Tomás Morales"})
        self.assertEqual([b.pk for b in filtro.context["becas"]], [vencida.pk])
        self.assertFalse(self.client.get(self.listado, {"q": "sin coincidencias"}).context["becas"])

    def test_paginacion_numerada_conserva_filtros_y_orden(self):
        for dia in range(40, 54):
            self.periodo(dia)
        parametros = {"q": "11.111.111-1", "estado": "PROGRAMADA", "orden": "termino"}
        primera = self.client.get(self.listado, parametros)
        self.assertEqual(len(primera.context["becas"]), 12)
        self.assertContains(primera, "pagina=2")
        segunda = self.client.get(self.listado, {**parametros, "pagina": 2})
        self.assertEqual(len(segunda.context["becas"]), 2)
        self.assertContains(segunda, "Mostrando 13–14")
        self.assertContains(segunda, "estado=PROGRAMADA")
        self.assertContains(segunda, "orden=termino")

    def test_buscador_muestra_antecedentes_y_superposicion(self):
        anterior = self.periodo(-10)
        self.periodo(-430, estado=Beca.Estado.RENOVADA)
        for consulta in ("Tomás Morales", "11.111.111-1", "111111111"):
            with self.subTest(consulta=consulta):
                r = self.client.get(self.buscador, {"q": consulta})
                self.assertEqual([j["id"] for j in r.json()["resultados"]], [self.jugador.pk])
                self.assertIn("no-store", r["Cache-Control"])
        datos = self.client.get(self.buscador, {"jugador": self.jugador.pk, "inicio": self.hoy}).json()
        self.assertEqual(datos["periodos"][0]["inicio"], anterior.fecha_inicio.isoformat())
        self.assertEqual(datos["historicos"], 1)
        self.assertEqual(datos["conflicto"]["termino"], anterior.fecha_termino.isoformat())
        self.assertEqual(self.client.get(self.buscador, {"inicio": "2026-02-30"}).json()["termino"], None)
        self.client.force_login(self.apoderada)
        self.assertEqual(self.client.get(self.buscador, {"q": "Tomás"}).status_code, 403)
        self.assertEqual(self.client.get(self.listado).status_code, 403)
        self.assertEqual(self.decidir("finalizar", anterior).status_code, 403)
        self.apoderada.groups.add(Group.objects.create(name="Administración"))
        self.assertEqual(self.client.get(self.buscador, {"q": "Tomás"}).status_code, 200)

    def test_alta_exige_motivo_y_reutiliza_fecha_efectiva_tras_finalizacion(self):
        anterior = self.periodo(-10, estado=Beca.Estado.FINALIZADA, fecha_finalizacion=self.hoy)
        datos = {"jugador": self.jugador.pk, "fecha_inicio": self.hoy.isoformat()}
        invalida = self.client.post(self.nueva, {**datos, "observaciones": "   "})
        self.assertTrue(invalida.context["form"].errors["observaciones"])
        superpuesta = self.client.post(self.nueva, {
            **datos, "fecha_inicio": (self.hoy - timedelta(days=1)).isoformat(), "observaciones": self.motivo,
        })
        self.assertContains(superpuesta, "se superpone")
        self.assertRedirects(self.client.post(self.nueva, {**datos, "observaciones": self.motivo}), self.listado)
        self.assertEqual(Beca.objects.exclude(pk=anterior.pk).get().observaciones, self.motivo)
        self.assertContains(self.client.post(self.nueva, {**datos, "observaciones": self.motivo}), "se superpone")

    def test_cancelacion_programada_no_cubre_ni_impide_una_nueva_beca(self):
        programada = self.periodo(1)
        self.decidir("finalizar", programada)
        programada.refresh_from_db()
        self.assertEqual(programada.estado, Beca.Estado.ACTIVA)
        respuesta = self.decidir("cancelar", programada, follow=True)
        self.assertContains(respuesta, "Cancelada antes de comenzar")
        programada.refresh_from_db()
        self.assertFalse(programada.vigente_en(programada.fecha_inicio))
        self.assertFalse(jugadores_con_cobertura_mensual(programada.fecha_inicio).get(pk=self.jugador.pk).tiene_beca_en_periodo)
        self.assertRedirects(self.client.post(self.nueva, {
            "jugador": self.jugador.pk, "fecha_inicio": programada.fecha_inicio, "observaciones": self.motivo,
        }), self.listado)

    def test_renovacion_preserva_motivo_original_y_es_repetible_sin_duplicar(self):
        anterior = self.periodo(-220, observaciones="Motivo original de otorgamiento")
        self.decidir("renovar", anterior, motivo="  ")
        self.assertEqual(Beca.objects.count(), 1)
        self.decidir("renovar", anterior)
        self.decidir("renovar", anterior)
        anterior.refresh_from_db()
        self.assertEqual(anterior.estado, Beca.Estado.RENOVADA)
        self.assertEqual(anterior.observaciones, "Motivo original de otorgamiento")
        nueva = Beca.objects.exclude(pk=anterior.pk).get()
        self.assertEqual(nueva.fecha_inicio, anterior.fecha_termino + timedelta(days=1))
        self.assertEqual(nueva.observaciones, self.motivo)
        self.assertEqual(Auditoria.objects.get(accion="BECA_RENOVADA").usuario, self.tesorero)

    def test_periodo_posterior_finalizado_bloquea_renovar_una_beca_antigua(self):
        anterior = self.periodo(-700)
        self.periodo(-200, estado=Beca.Estado.FINALIZADA, fecha_finalizacion=self.hoy - timedelta(days=100))
        self.assertContains(self.client.get(self.listado), "período posterior o incompatible")
        self.assertContains(self.decidir("renovar", anterior, follow=True), "No se puede renovar")
        anterior.refresh_from_db()
        self.assertEqual(anterior.estado, Beca.Estado.ACTIVA)

    def test_cierre_sin_renovacion_preserva_cobertura_del_mes_y_pagos(self):
        hoy = date(2026, 12, 20)
        anterior = Beca.objects.create(jugador=self.jugador, fecha_inicio=date(2026, 6, 16))
        pago = self.pago(3)
        cuenta = Cuota.objects.count()
        with patch("finanzas.views_becas.timezone.localdate", return_value=hoy):
            respuesta = self.decidir("cerrar", anterior, follow=True)
        self.assertContains(respuesta, "Cerrada sin renovación")
        self.assertEqual(Cuota.objects.count(), cuenta)
        pago.refresh_from_db()
        self.assertEqual(pago.cuota.estado, Cuota.Estado.PAGADA)
        anterior.refresh_from_db()
        self.assertTrue(anterior.vigente_en(anterior.fecha_termino))
        self.assertFalse(anterior.vigente_en(anterior.fecha_termino + timedelta(days=1)))
        self.assertTrue(jugadores_con_cobertura_mensual(hoy).get(pk=self.jugador.pk).tiene_beca_en_periodo)
