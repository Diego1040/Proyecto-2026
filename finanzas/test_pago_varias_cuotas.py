"""RF-012: pagar varias cuotas juntas en una sola operación de Webpay."""

from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth.models import Group
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from usuarios.models import Apoderado, ApoderadoJugador, Jugador, Usuario

from .models import Beca, Cuota, Pago

URL_WEBPAY = "https://webpay3gint.transbank.cl/webpayserver/init_transaction.cgi"


class BasePagoVariasCuotas(TestCase):
    def setUp(self):
        self.usuario = Usuario.objects.create_user(
            rut="12345678-5", password="PruebaSegura-2026"
        )
        apoderado = Apoderado.objects.create(
            usuario=self.usuario,
            rut="12345678-5",
            nombres="Valentina",
            apellidos="Morales Díaz",
            telefono="+56911111111",
            email="valentina@example.com",
        )
        self.tomas = self.crear_jugador("23100001-1", "Tomás")
        self.sofia = self.crear_jugador("23100002-K", "Sofía")
        for jugador in (self.tomas, self.sofia):
            ApoderadoJugador.objects.create(
                apoderado=apoderado,
                jugador=jugador,
                parentesco="Madre",
                activo=True,
                puede_gestionar=True,
                es_principal=True,
            )

        hoy = timezone.localdate()
        self.c_tomas_oct = self.crear_cuota(self.tomas, date(2026, 10, 1), hoy - timedelta(days=50), "20000")
        self.c_sofia_nov = self.crear_cuota(self.sofia, date(2026, 11, 1), hoy - timedelta(days=20), "15000")
        self.c_tomas_dic = self.crear_cuota(self.tomas, date(2026, 12, 1), hoy + timedelta(days=5), "20000")

        self.client.force_login(self.usuario)
        self.url = reverse("finanzas:iniciar_pago_varias")

    def crear_jugador(self, rut, nombres):
        return Jugador.objects.create(
            rut=rut,
            nombres=nombres,
            apellidos="Morales Díaz",
            fecha_nacimiento=date(2012, 5, 10),
            rama=Jugador.Rama.VARONES,
            estado=Jugador.Estado.ACTIVO,
            procedencia=Jugador.Procedencia.INDEPENDIENTE,
        )

    def crear_cuota(self, jugador, periodo, vencimiento, monto, estado=Cuota.Estado.PENDIENTE):
        return Cuota.objects.create(
            jugador=jugador,
            concepto="Mensualidad",
            periodo=periodo,
            monto=Decimal(monto),
            fecha_vencimiento=vencimiento,
            estado=estado,
        )

    def iniciar(self, obtener_transaccion, cuotas, token="token-grupo"):
        obtener_transaccion.return_value.create.return_value = {
            "token": token,
            "url": URL_WEBPAY,
        }
        return self.client.post(self.url, {"cuotas": [c.pk for c in cuotas]})

    def respuesta(self, principal, monto, estado="AUTHORIZED", codigo=0):
        return {
            "status": estado,
            "response_code": codigo,
            "amount": monto,
            "buy_order": principal.orden_compra,
            "session_id": principal.session_id,
            "transaction_date": "2026-12-05T22:11:52.245Z",
            "authorization_code": "777888",
            "payment_type_code": "VD",
            "installments_number": 0,
        }

    def todas(self):
        return [self.c_tomas_oct, self.c_sofia_nov, self.c_tomas_dic]


@patch("finanzas.views.obtener_transaccion_webpay")
class IniciarPagoVariasCuotasTests(BasePagoVariasCuotas):
    def test_crea_un_pago_por_cuota_y_cobra_el_total_en_una_transaccion(self, obtener):
        respuesta = self.iniciar(obtener, [self.c_tomas_dic, self.c_tomas_oct, self.c_sofia_nov])

        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "token-grupo")
        pagos = list(Pago.objects.order_by("pk"))
        self.assertEqual(len(pagos), 3)
        principal = pagos[0]
        # El principal es la cuota que vence primero.
        self.assertEqual(principal.cuota, self.c_tomas_oct)
        self.assertIsNone(principal.pago_principal)
        self.assertTrue(all(p.pago_principal == principal for p in pagos[1:]))
        self.assertTrue(all(p.token_ws == "token-grupo" for p in pagos))
        self.assertTrue(all(p.estado == Pago.Estado.INICIADO for p in pagos))
        self.assertEqual([p.monto for p in pagos], [Decimal("20000"), Decimal("15000"), Decimal("20000")])

        args = obtener.return_value.create.call_args.args
        self.assertEqual(args[0], principal.orden_compra)
        self.assertEqual(args[1], principal.session_id)
        self.assertEqual(args[2], 55000)
        obtener.return_value.create.assert_called_once()

    def test_una_sola_cuota_queda_como_pago_normal(self, obtener):
        self.iniciar(obtener, [self.c_sofia_nov])
        pago = Pago.objects.get()
        self.assertIsNone(pago.pago_principal)
        self.assertEqual(pago.pagos_de_la_transaccion(), [pago])
        self.assertEqual(obtener.return_value.create.call_args.args[2], 15000)

    def test_ids_repetidos_se_cuentan_una_vez(self, obtener):
        obtener.return_value.create.return_value = {"token": "t", "url": URL_WEBPAY}
        self.client.post(self.url, {"cuotas": [self.c_tomas_oct.pk, self.c_tomas_oct.pk]})
        self.assertEqual(Pago.objects.count(), 1)

    def test_seleccion_vacia_o_invalida_no_crea_pagos(self, obtener):
        for datos in ({}, {"cuotas": ["abc"]}, {"cuotas": ["-1"]}):
            respuesta = self.client.post(self.url, datos, follow=True)
            self.assertRedirects(respuesta, reverse("finanzas:mis_cuotas"))
        self.assertFalse(Pago.objects.exists())
        obtener.return_value.create.assert_not_called()

    def test_no_permite_mas_del_maximo(self, obtener):
        from . import views

        with patch.object(views, "MAXIMO_CUOTAS_POR_PAGO", 2):
            respuesta = self.client.post(self.url, {"cuotas": [c.pk for c in self.todas()]}, follow=True)
        self.assertContains(respuesta, "Puedes pagar hasta 2 cuotas")
        self.assertFalse(Pago.objects.exists())

    def test_cuota_de_otro_jugador_bloquea_todo(self, obtener):
        ajeno = Jugador.objects.create(
            rut="23100003-8", nombres="Ajeno", apellidos="Pérez",
            fecha_nacimiento=date(2012, 5, 10), rama=Jugador.Rama.VARONES,
            estado=Jugador.Estado.ACTIVO, procedencia=Jugador.Procedencia.INDEPENDIENTE,
        )
        cuota_ajena = self.crear_cuota(ajeno, date(2026, 10, 1), date(2026, 10, 10), "20000")
        respuesta = self.client.post(self.url, {"cuotas": [self.c_tomas_oct.pk, cuota_ajena.pk]}, follow=True)
        self.assertContains(respuesta, "No tienes autorización")
        self.assertFalse(Pago.objects.exists())

    def test_cuota_inexistente_bloquea_todo(self, obtener):
        respuesta = self.client.post(self.url, {"cuotas": [self.c_tomas_oct.pk, 999999]}, follow=True)
        self.assertContains(respuesta, "No tienes autorización")
        self.assertFalse(Pago.objects.exists())

    def test_cuota_ya_pagada_bloquea_todo(self, obtener):
        self.c_sofia_nov.estado = Cuota.Estado.PAGADA
        self.c_sofia_nov.save()
        respuesta = self.client.post(self.url, {"cuotas": [self.c_tomas_oct.pk, self.c_sofia_nov.pk]}, follow=True)
        self.assertContains(respuesta, "ya no está pendiente")
        self.assertFalse(Pago.objects.exists())

    def test_cuota_con_pago_en_curso_bloquea_todo(self, obtener):
        Pago.objects.create(cuota=self.c_sofia_nov, usuario=self.usuario, monto=Decimal("15000"), token_ws="otro")
        respuesta = self.client.post(self.url, {"cuotas": [self.c_tomas_oct.pk, self.c_sofia_nov.pk]}, follow=True)
        self.assertContains(respuesta, "tiene un pago en curso")
        self.assertEqual(Pago.objects.count(), 1)

    def test_si_webpay_falla_todos_quedan_en_error_y_las_cuotas_pendientes(self, obtener):
        obtener.return_value.create.side_effect = RuntimeError("caída")
        respuesta = self.client.post(self.url, {"cuotas": [c.pk for c in self.todas()]}, follow=True)
        self.assertContains(respuesta, "No se pudo iniciar el pago")
        self.assertEqual(set(Pago.objects.values_list("estado", flat=True)), {Pago.Estado.ERROR})
        self.assertFalse(Cuota.objects.exclude(estado=Cuota.Estado.PENDIENTE).exists())

    def test_url_de_webpay_invalida_se_rechaza(self, obtener):
        obtener.return_value.create.return_value = {"token": "t", "url": "https://sitio-falso.cl/"}
        self.client.post(self.url, {"cuotas": [c.pk for c in self.todas()]})
        self.assertEqual(set(Pago.objects.values_list("estado", flat=True)), {Pago.Estado.ERROR})

    def test_solo_acepta_post_y_usuario_con_sesion(self, obtener):
        self.assertEqual(self.client.get(self.url).status_code, 405)
        self.client.logout()
        respuesta = self.client.post(self.url, {"cuotas": [self.c_tomas_oct.pk]})
        self.assertEqual(respuesta.status_code, 302)
        self.assertIn(reverse("login"), respuesta["Location"])
        self.assertFalse(Pago.objects.exists())

    def test_pagar_una_cuota_del_grupo_por_separado_queda_bloqueado(self, obtener):
        self.iniciar(obtener, self.todas())
        respuesta = self.client.post(reverse("finanzas:iniciar_pago", args=[self.c_tomas_dic.pk]), follow=True)
        self.assertContains(respuesta, "Ya existe un intento de pago en curso")
        self.assertEqual(Pago.objects.count(), 3)


@patch("finanzas.views.obtener_transaccion_webpay")
class RetornoPagoVariasCuotasTests(BasePagoVariasCuotas):
    def preparar(self, obtener):
        self.iniciar(obtener, self.todas())
        return Pago.objects.get(pago_principal__isnull=True)

    def test_autorizado_confirma_todas_las_cuotas(self, obtener):
        principal = self.preparar(obtener)
        obtener.return_value.commit.return_value = self.respuesta(principal, 55000)

        respuesta = self.client.post(reverse("finanzas:retorno_webpay"), {"token_ws": "token-grupo"})

        self.assertContains(respuesta, "Se pagaron 3 cuotas")
        self.assertContains(respuesta, "Monto total: $55.000")
        for pago in Pago.objects.all():
            self.assertEqual(pago.estado, Pago.Estado.CONFIRMADO)
            self.assertEqual(pago.codigo_autorizacion, "777888")
            self.assertEqual(pago.tipo_pago_tarjeta, "VD")
            self.assertIsNotNone(pago.fecha_transaccion)
        self.assertFalse(Cuota.objects.exclude(estado=Cuota.Estado.PAGADA).exists())
        obtener.return_value.commit.assert_called_once_with("token-grupo")

    def test_retorno_repetido_no_confirma_dos_veces(self, obtener):
        principal = self.preparar(obtener)
        obtener.return_value.commit.return_value = self.respuesta(principal, 55000)
        self.client.post(reverse("finanzas:retorno_webpay"), {"token_ws": "token-grupo"})
        respuesta = self.client.post(reverse("finanzas:retorno_webpay"), {"token_ws": "token-grupo"})
        self.assertContains(respuesta, "Este pago ya fue confirmado")
        obtener.return_value.commit.assert_called_once()

    def test_monto_distinto_al_total_no_paga_ninguna(self, obtener):
        principal = self.preparar(obtener)
        # Webpay informa solo el monto de la primera cuota.
        obtener.return_value.commit.return_value = self.respuesta(principal, 20000)
        respuesta = self.client.post(reverse("finanzas:retorno_webpay"), {"token_ws": "token-grupo"})
        self.assertContains(respuesta, "no coincide")
        self.assertEqual(set(Pago.objects.values_list("estado", flat=True)), {Pago.Estado.ERROR})
        self.assertFalse(Cuota.objects.exclude(estado=Cuota.Estado.PENDIENTE).exists())

    def test_rechazado_deja_todas_pendientes(self, obtener):
        principal = self.preparar(obtener)
        obtener.return_value.commit.return_value = self.respuesta(principal, 55000, estado="FAILED", codigo=-1)
        respuesta = self.client.post(reverse("finanzas:retorno_webpay"), {"token_ws": "token-grupo"})
        self.assertContains(respuesta, "Las cuotas continúan pendientes")
        self.assertEqual(set(Pago.objects.values_list("estado", flat=True)), {Pago.Estado.RECHAZADO})
        self.assertFalse(Cuota.objects.exclude(estado=Cuota.Estado.PENDIENTE).exists())

    def test_cancelado_anula_todo_el_grupo(self, obtener):
        self.preparar(obtener)
        respuesta = self.client.post(reverse("finanzas:retorno_webpay"), {"TBK_TOKEN": "token-grupo"})
        self.assertContains(respuesta, "Las cuotas siguen pendientes")
        self.assertEqual(set(Pago.objects.values_list("estado", flat=True)), {Pago.Estado.ANULADO})
        # Tras cancelar, se puede volver a pagar.
        obtener.return_value.create.return_value = {"token": "token-2", "url": URL_WEBPAY}
        self.client.post(self.url, {"cuotas": [c.pk for c in self.todas()]})
        self.assertEqual(Pago.objects.filter(estado=Pago.Estado.INICIADO).count(), 3)

    def test_cuota_pagada_por_otro_medio_entretanto_no_paga_ninguna(self, obtener):
        principal = self.preparar(obtener)
        # Tesorería registró a mano una de las cuotas mientras se pagaba.
        Pago.objects.create(
            cuota=self.c_sofia_nov, usuario=self.usuario, monto=Decimal("15000"),
            estado=Pago.Estado.CONFIRMADO, medio_pago=Pago.MedioPago.EFECTIVO,
        )
        Cuota.objects.filter(pk=self.c_sofia_nov.pk).update(estado=Cuota.Estado.PAGADA)
        obtener.return_value.commit.return_value = self.respuesta(principal, 55000)

        respuesta = self.client.post(reverse("finanzas:retorno_webpay"), {"token_ws": "token-grupo"})

        self.assertContains(respuesta, "alguna de las cuotas tiene un estado incompatible")
        self.c_tomas_oct.refresh_from_db()
        self.c_tomas_dic.refresh_from_db()
        self.assertEqual(self.c_tomas_oct.estado, Cuota.Estado.PENDIENTE)
        self.assertEqual(self.c_tomas_dic.estado, Cuota.Estado.PENDIENTE)
        self.assertEqual(
            Pago.objects.filter(token_ws="token-grupo", estado=Pago.Estado.ERROR).count(), 3
        )

    def test_token_de_un_pago_secundario_no_se_usa_como_principal(self, obtener):
        principal = self.preparar(obtener)
        # Solo existe un principal con ese token: el retorno siempre usa ese.
        self.assertEqual(
            Pago.objects.filter(token_ws="token-grupo", pago_principal__isnull=True).get(), principal
        )

    def test_reanudar_grupo_vencido_lo_cierra_completo(self, obtener):
        principal = self.preparar(obtener)
        Pago.objects.update(creado_en=timezone.now() - timedelta(minutes=10))
        obtener.return_value.status.return_value = {
            "status": "INITIALIZED",
            "amount": 55000,
            "buy_order": principal.orden_compra,
            "session_id": principal.session_id,
        }
        respuesta = self.client.post(
            reverse("finanzas:reanudar_pago", args=[self.c_tomas_dic.pk]), follow=True
        )
        self.assertContains(respuesta, "El pago de 3 cuotas no se completó")
        self.assertEqual(set(Pago.objects.values_list("estado", flat=True)), {Pago.Estado.EXPIRADO})
        obtener.return_value.status.assert_called_once_with("token-grupo")
        obtener.return_value.create.assert_called_once()  # solo el inicio original

    def test_reanudar_grupo_reciente_no_lo_cierra(self, obtener):
        principal = self.preparar(obtener)
        obtener.return_value.status.return_value = {
            "status": "INITIALIZED",
            "amount": 55000,
            "buy_order": principal.orden_compra,
            "session_id": principal.session_id,
        }
        respuesta = self.client.post(
            reverse("finanzas:reanudar_pago", args=[self.c_sofia_nov.pk]), follow=True
        )
        self.assertContains(respuesta, "ventana")
        self.assertEqual(set(Pago.objects.values_list("estado", flat=True)), {Pago.Estado.INICIADO})

    def test_comprobante_indica_pago_conjunto(self, obtener):
        principal = self.preparar(obtener)
        obtener.return_value.commit.return_value = self.respuesta(principal, 55000)
        self.client.post(reverse("finanzas:retorno_webpay"), {"token_ws": "token-grupo"})
        secundario = Pago.objects.filter(pago_principal=principal).first()
        respuesta = self.client.get(reverse("finanzas:comprobante_pago", args=[secundario.pk]))
        self.assertContains(respuesta, "Con 2 cuotas más · total $55.000")
        self.assertContains(respuesta, "$55.000")


class PrivacidadComprobanteAgrupadoTests(BasePagoVariasCuotas):
    def test_roles_financieros_pueden_ver_comprobante_de_cuota_secundaria(self):
        principal = Pago.objects.create(
            cuota=self.c_sofia_nov, usuario=self.usuario, monto=self.c_sofia_nov.monto,
            estado=Pago.Estado.CONFIRMADO,
        )
        secundario = Pago.objects.create(
            cuota=self.c_tomas_oct, usuario=self.usuario, monto=self.c_tomas_oct.monto,
            estado=Pago.Estado.CONFIRMADO, pago_principal=principal,
        )
        urls = [reverse(f"finanzas:{ruta}", args=[secundario.pk])
                for ruta in ("comprobante_pago", "descargar_comprobante_pdf")]
        lector = Usuario.objects.create_user(rut="22222222-2")
        self.client.force_login(lector)
        for url in urls:
            self.assertEqual(self.client.get(url).status_code, 404)

        for nombre in ("Tesorería", "Administración"):
            lector.groups.set([Group.objects.get_or_create(name=nombre)[0]])
            with self.subTest(rol=nombre):
                self.assertEqual(self.client.get(urls[0]).context["pagos_grupo"], [principal, secundario])
                self.assertEqual(self.client.get(urls[1])["Content-Type"], "application/pdf")

    def test_comprobante_resume_solo_cuotas_autorizadas_aunque_se_revoque_la_principal(self):
        principal = Pago.objects.create(
            cuota=self.c_sofia_nov, usuario=self.usuario, monto=self.c_sofia_nov.monto,
            estado=Pago.Estado.CONFIRMADO,
        )
        visibles = [
            Pago.objects.create(
                cuota=cuota, usuario=self.usuario, monto=cuota.monto,
                estado=Pago.Estado.CONFIRMADO, pago_principal=principal,
            )
            for cuota in (self.c_tomas_oct, self.c_tomas_dic)
        ]
        comprobante = reverse("finanzas:comprobante_pago", args=[visibles[0].pk])
        self.assertContains(self.client.get(comprobante), "Con 2 cuotas más · total $55.000")

        ApoderadoJugador.objects.filter(jugador=self.sofia, apoderado__usuario=self.usuario).update(
            puede_gestionar=False,
        )
        respuesta = self.client.get(comprobante)
        self.assertContains(respuesta, "Con 1 cuota más · total $40.000 en cuotas visibles")
        self.assertNotContains(respuesta, "$55.000")
        self.assertNotContains(respuesta, "Sofía")
        self.assertEqual(respuesta.context["pagos_grupo"], visibles)
        for ruta in ("comprobante_pago", "descargar_comprobante_pdf"):
            url = reverse(f"finanzas:{ruta}", args=[principal.pk])
            self.assertEqual(self.client.get(url).status_code, 404)
        pdf = self.client.get(reverse("finanzas:descargar_comprobante_pdf", args=[visibles[0].pk]))
        self.assertEqual(pdf["Content-Type"], "application/pdf")
        self.assertEqual(principal.pagos_de_la_transaccion(), [principal, *visibles])

        ApoderadoJugador.objects.filter(jugador=self.tomas, apoderado__usuario=self.usuario).update(activo=False)
        self.assertEqual(self.client.get(comprobante).status_code, 404)


class PanelCuotasPorPagarTests(BasePagoVariasCuotas):
    def test_muestra_solo_pendientes_agrupadas_por_jugador(self):
        self.crear_cuota(self.sofia, date(2026, 9, 1), date(2026, 9, 10), "15000", estado=Cuota.Estado.PAGADA)
        respuesta = self.client.get(reverse("finanzas:mis_cuotas"))
        pagina = [c for g in respuesta.context["pagina_grupos_pendientes"] for c in g["pagina"]]
        # Primero todas las de Sofía y luego las de Tomás, cada una de la más
        # antigua a la más nueva.
        self.assertEqual(list(pagina), [self.c_sofia_nov, self.c_tomas_oct, self.c_tomas_dic])
        self.assertContains(respuesta, "1 cuota pendiente · $15.000")
        self.assertContains(respuesta, "2 cuotas pendientes · $40.000")
        self.assertContains(respuesta, 'data-marcar-jugador="%s"' % self.tomas.pk)
        self.assertContains(respuesta, "Marcar las cuotas de esta página de Tomás Morales Díaz")
        self.assertTrue(pagina[0].esta_vencida)
        self.assertTrue(pagina[1].esta_vencida)
        self.assertFalse(pagina[2].esta_vencida)
        self.assertContains(respuesta, "Cuotas por pagar")
        self.assertContains(respuesta, "Vencida · 50 días")
        self.assertNotContains(respuesta, "Pagar todas (")
        self.assertContains(respuesta, 'id="form-pagar-varias"')
        self.assertContains(respuesta, 'data-marcar-pagina')
        grupos_pendientes = respuesta.context["pagina_grupos_pendientes"]
        grupo_tomas = next(g for g in grupos_pendientes if g["jugador"].pk == self.tomas.pk)
        self.assertEqual(len(grupo_tomas["cuotas"]), 2)
        self.assertContains(respuesta, "Pagar seleccionadas con Webpay")
        self.assertEqual(respuesta.context["cantidad_vencidas"], 2)
        self.assertEqual(respuesta.context["cantidad_por_vencer"], 1)

    def test_historial_filtra_por_anio_y_jugador_sin_ocultar_deuda(self):
        antigua = self.crear_cuota(self.tomas, date(2025, 7, 1), date(2025, 7, 10), "20000")
        url = reverse("finanzas:mis_cuotas")
        actual = self.client.get(url, {"vista": "historial", "jugador": self.tomas.pk})
        self.assertNotIn(antigua, actual.context["cuotas"])
        todos = self.client.get(url, {"vista": "historial", "anio": "todos", "jugador": self.tomas.pk})
        self.assertIn(antigua, todos.context["cuotas"])
        self.assertNotIn(self.c_sofia_nov, todos.context["cuotas"])
        self.assertEqual(actual.context["deuda_vencida_total"], todos.context["deuda_vencida_total"])

    def test_pagina_doce_mensualidades_por_jugador(self):
        for mes in range(1, 12):
            self.crear_cuota(self.tomas, date(2025, mes, 1), date(2025, mes, 10), "20000")
        url = reverse("finanzas:mis_cuotas")
        for vista, prefijo, grupos in (("pagar", "pago", "pagina_grupos_pendientes"),
                                        ("historial", "hist", "pagina_jugadores")):
            params = {"vista": vista, "anio": "todos"}
            primera = self.client.get(url, params)
            tomas = next(g for g in primera.context[grupos] if g["jugador"] == self.tomas)
            self.assertEqual(len(tomas["pagina"]), 12)
            params[f"{prefijo}_{self.tomas.pk}"] = 2
            segunda = self.client.get(url, params)
            tomas = next(g for g in segunda.context[grupos] if g["jugador"] == self.tomas)
            self.assertEqual(len(tomas["pagina"]), 1)
            self.assertEqual(segunda.context[grupos].paginator.per_page, 12)

    def test_cuota_con_pago_en_curso_no_se_puede_marcar(self):
        Pago.objects.create(cuota=self.c_sofia_nov, usuario=self.usuario, monto=Decimal("15000"), token_ws="x")
        respuesta = self.client.get(reverse("finanzas:mis_cuotas"))
        self.assertContains(respuesta, "Revisar pago en curso")
        self.assertEqual(
            [c.pk for c in respuesta.context["cuotas_pagables"]],
            [self.c_tomas_oct.pk, self.c_tomas_dic.pk],
        )
        self.assertNotContains(respuesta, "Pagar todas (")
    def test_sin_cuotas_pendientes_no_muestra_el_panel(self):
        Cuota.objects.update(estado=Cuota.Estado.PAGADA)
        respuesta = self.client.get(reverse("finanzas:mis_cuotas"))
        self.assertContains(respuesta, "No tienes cuotas pendientes de pago.")
        self.assertNotContains(respuesta, 'id="form-pagar-varias"')


class FormatoMontoMorosidadTests(TestCase):
    def test_deuda_de_morosidad_usa_punto_de_miles(self):
        tesoreria = Usuario.objects.create_user(rut="17264391-4")
        tesoreria.groups.add(Group.objects.get_or_create(name="Tesorería")[0])
        jugador = Jugador.objects.create(
            rut="23814576-7", nombres="Joaquín", apellidos="Paredes Lillo",
            fecha_nacimiento=date(2011, 3, 3), rama=Jugador.Rama.VARONES,
            estado=Jugador.Estado.ACTIVO, procedencia=Jugador.Procedencia.INDEPENDIENTE,
        )
        hoy = timezone.localdate()
        for meses in (2, 3):
            Cuota.objects.create(
                jugador=jugador, concepto="Mensualidad",
                periodo=date(2025, meses, 1), monto=Decimal("15000"),
                fecha_vencimiento=hoy - timedelta(days=30 * meses),
                estado=Cuota.Estado.PENDIENTE,
            )
        self.client.force_login(tesoreria)
        respuesta = self.client.get(reverse("finanzas:morosidad_tesoreria"))
        self.assertContains(respuesta, "$30.000")
        self.assertNotContains(respuesta, "$30000")
        self.assertFalse(Beca.objects.exists())
