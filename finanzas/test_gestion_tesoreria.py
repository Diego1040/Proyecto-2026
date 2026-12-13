from datetime import date, datetime, timedelta
from unittest.mock import patch

from django.contrib.auth.models import Group
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from usuarios.models import Jugador, PeriodoInactividad, Usuario

from .models import Beca, Cuota, Pago, sumar_meses


class GestionTesoreriaTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.tesorero = Usuario.objects.create_user(rut="12345678-5")
        cls.tesorero.groups.add(Group.objects.create(name="Tesorería"))
        cls.otro = Usuario.objects.create_user(rut="22222222-2")
        cls.jugador = cls.crear_jugador(0)

    @staticmethod
    def crear_jugador(indice):
        numero = str(16100000 + indice)
        digito = 11 - sum(int(n) * (2 + i % 6) for i, n in enumerate(reversed(numero))) % 11
        return Jugador.objects.create(
            rut=f"{numero}-{'0' if digito == 11 else 'K' if digito == 10 else digito}",
            nombres="Alex", apellidos=f"Prueba {indice:02d}",
            fecha_nacimiento=date(2010, 1, 1), fecha_ingreso=date(2020, 1, 1),
            rama=Jugador.Rama.VARONES, estado=Jugador.Estado.ACTIVO,
        )

    def setUp(self):
        self.client.force_login(self.tesorero)
        self.panel = reverse("finanzas:tesoreria")
        self.consulta = reverse("finanzas:consultar_cuota")
        self.hoy = timezone.localdate()
        self.mes = self.hoy.replace(day=1)

    def cuota(self, mes, *, jugador=None, monto=1000, estado=Cuota.Estado.PENDIENTE, vence=None):
        return Cuota.objects.create(
            jugador=jugador or self.jugador, periodo=mes, monto=monto,
            fecha_vencimiento=vence or mes, estado=estado,
        )

    def test_paginas_de_jugadores_y_cuotas_con_totales_independientes(self):
        for indice in range(1, 13):
            self.cuota(sumar_meses(self.mes, -2), jugador=self.crear_jugador(indice))
        for i in range(1, 13):
            self.cuota(sumar_meses(self.mes, -i))
        pagada = self.cuota(sumar_meses(self.mes, -13), estado=Cuota.Estado.PAGADA)
        primera = self.client.get(self.panel)
        grupos = primera.context["pagina_jugadores"]
        self.assertEqual((len(grupos), grupos.paginator.count), (12, 13))
        grupo = grupos[0]
        self.assertEqual(grupo["jugador"], self.jugador)
        self.assertEqual((len(grupo["cuotas"]), grupo["total"], grupo["monto_pendiente"]), (12, 13, 12000))
        self.assertContains(primera, "cuotas_page=2#jugador-")
        self.assertContains(primera, 'name="jugadores-tesoreria"', count=12)
        self.assertContains(primera, "Se muestran 12 de 13 cuotas registradas")
        historica = self.client.get(self.panel, {"jugador_cuotas": self.jugador.pk, "cuotas_page": 2})
        self.assertEqual(list(historica.context["pagina_jugadores"][0]["cuotas"]), [pagada])
        self.assertTrue(historica.context["pagina_jugadores"][0]["abierto"])
        self.assertContains(historica, "Se muestra 1 de 13 cuotas registradas")
        self.assertEqual(len(self.client.get(self.panel, {"page": 2}).context["pagina_jugadores"]), 1)

        filtrada = self.client.get(self.panel, {"buscar": "16.100.000-0", "estado": "PAGADA", "orden": "deuda"})
        self.assertEqual(filtrada.context["total_cuotas_filtradas"], 1)
        self.assertEqual(filtrada.context["pagina_jugadores"][0]["vencidas"], 12)
        self.assertEqual(filtrada.context["deuda"], primera.context["deuda"])
        self.assertEqual(primera.context["deuda"]["monto_vencido"], 24000)

    def test_orden_de_cuotas_por_estado_vencimiento_y_fecha_de_pago(self):
        meses = [sumar_meses(self.mes, -i) for i in range(1, 8)]
        vencida_antigua = self.cuota(meses[0], vence=self.hoy - timedelta(days=10))
        vencida_reciente = self.cuota(meses[1], vence=self.hoy - timedelta(days=1))
        pendiente_lejana = self.cuota(meses[2], vence=self.hoy + timedelta(days=15))
        pendiente_proxima = self.cuota(meses[3], vence=self.hoy)
        pagada_antigua = self.cuota(meses[4], estado=Cuota.Estado.PAGADA)
        pagada_reciente = self.cuota(meses[5], estado=Cuota.Estado.PAGADA)
        anulada = self.cuota(meses[6], estado=Cuota.Estado.ANULADA)
        for cuota, dias in ((pagada_antigua, 2), (pagada_reciente, 1)):
            Pago.objects.create(
                cuota=cuota, usuario=self.tesorero, monto=cuota.monto, estado=Pago.Estado.CONFIRMADO,
                fecha_transaccion=timezone.now() - timedelta(days=dias),
            )

        respuesta = self.client.get(self.panel)
        self.assertEqual(list(respuesta.context["pagina_jugadores"][0]["cuotas"]), [
            vencida_antigua, vencida_reciente, pendiente_proxima, pendiente_lejana,
            pagada_reciente, pagada_antigua, anulada,
        ])

    def test_detalle_comparte_modal_y_conserva_intentos_y_comprobantes(self):
        cuota = self.cuota(self.mes, estado=Cuota.Estado.PAGADA)
        rechazado = Pago.objects.create(
            cuota=cuota, usuario=self.tesorero, monto=cuota.monto, estado=Pago.Estado.RECHAZADO,
        )
        confirmado = Pago.objects.create(
            cuota=cuota, usuario=self.tesorero, monto=cuota.monto, estado=Pago.Estado.CONFIRMADO,
            medio_pago=Pago.MedioPago.TRANSFERENCIA, referencia="TRX-PRUEBA", fecha_transaccion=timezone.now(),
        )
        respuesta = self.client.get(self.panel, {"vista": "movimientos"})
        self.assertContains(respuesta, 'id="modal-detalle-tesoreria"', count=1)
        self.assertContains(respuesta, f'data-detalle="detalle-cuota-{cuota.pk}"', count=1)
        self.assertContains(respuesta, f'data-detalle="detalle-pago-{rechazado.pk}"')
        contenido_cuota = respuesta.content.decode().split(f'id="detalle-cuota-{cuota.pk}"', 1)[1].split("</template>", 1)[0]
        self.assertIn(rechazado.orden_compra, contenido_cuota)
        self.assertIn("TRX-PRUEBA", contenido_cuota)
        self.assertIn("Responsable", contenido_cuota)
        self.assertIn("Fecha de pago", contenido_cuota)
        self.assertIn(reverse("finanzas:comprobante_pago", args=[confirmado.pk]), contenido_cuota)
        self.assertNotIn(reverse("finanzas:comprobante_pago", args=[rechazado.pk]), contenido_cuota)
        self.assertNotContains(respuesta, "Movimientos de la cuota")

    def test_recaudacion_por_fecha_efectiva_y_transacciones_agrupadas(self):
        mes_pago = sumar_meses(self.mes, -8)
        fecha = timezone.make_aware(datetime.combine(mes_pago, datetime.min.time()))
        pagos = []
        for i, monto in enumerate((1000, 2000, 3000, 4000)):
            cuota = self.cuota(sumar_meses(mes_pago, -i), monto=monto)
            pagos.append(Pago.objects.create(
                cuota=cuota, usuario=self.tesorero, monto=monto, fecha_transaccion=fecha,
                estado=Pago.Estado.RECHAZADO if i == 3 else Pago.Estado.CONFIRMADO,
                medio_pago=Pago.MedioPago.POS if i == 2 else Pago.MedioPago.WEBPAY,
                pago_principal=pagos[0] if i == 1 else None,
            ))
        self.cuota(self.mes, monto=500, vence=self.hoy + timedelta(days=10))
        contexto = self.client.get(self.panel, {"mes": mes_pago.strftime("%Y-%m"), "vista": "movimientos"}).context
        resumen = contexto["recaudacion"]
        self.assertEqual(
            tuple(resumen[k] for k in ("monto_total", "cuotas", "webpay", "manuales", "monto_webpay", "monto_manual")),
            (6000, 3, 1, 1, 3000, 3000),
        )
        self.assertEqual(len(contexto["serie_recaudacion"]), 6)
        self.assertEqual(contexto["deuda"]["monto_por_vencer"], 500)
        movimientos = self.client.get(self.panel, {"buscar_mov": "Alex Prueba", "estado_mov": "RECHAZADO"})
        self.assertEqual(list(movimientos.context["pagina_movimientos"]), [pagos[-1]])
        self.assertEqual(movimientos.context["vista"], "movimientos")

    def test_pago_manual_valida_referencia_medio_y_duplicados(self):
        cuota = self.cuota(self.mes)
        pago_url = reverse("finanzas:registrar_pago_manual", args=[cuota.pk])
        for medio, referencia in (("TRANSFERENCIA", " "), ("WEBPAY", "prueba")):
            self.client.post(pago_url, {"medio_pago": medio, "referencia": referencia})
        self.assertFalse(Pago.objects.exists())
        for _ in range(2):
            self.client.post(pago_url, {"medio_pago": "POS"})
        pago = Pago.objects.get()
        self.assertEqual((pago.medio_pago, pago.referencia, pago.usuario), ("POS", "", self.tesorero))
        cuota.refresh_from_db()
        self.assertEqual(cuota.estado, Cuota.Estado.PAGADA)

    def test_consulta_y_creacion_usan_reglas_reales_del_periodo(self):
        self.cuota(date(2025, 1, 1))
        Beca.objects.create(jugador=self.jugador, fecha_inicio=date(2025, 2, 1))
        receso = PeriodoInactividad.objects.create(
            jugador=self.jugador, motivo="RECESO_PERSONAL", fecha_inicio=date(2025, 9, 1),
        )
        receso.fecha_reactivacion = date(2025, 10, 1)
        receso.save()
        casos = {"2025-01": "Ya existe", "2025-02": "Una beca cubre", "2025-09": "congelada por inactividad"}
        for periodo, mensaje in casos.items():
            respuesta = self.client.get(self.consulta, {"jugador": self.jugador.pk, "periodo": periodo})
            self.assertIn(mensaje, " ".join(respuesta.json()["errores"]))
        libre = self.client.get(self.consulta, {"jugador": self.jugador.pk, "periodo": "2024-02"}).json()
        self.assertEqual((libre["errores"], libre["vencimiento"], libre["ultima_cuota"]), ([], "2024-02-29", "2025-01-01"))
        self.assertEqual(self.client.get(self.consulta, {"q": "16.100.000-0"}).json()["resultados"][0]["id"], self.jugador.pk)
        with patch("finanzas.views.enviar_email_nueva_cuota") as notificar:
            respuesta = self.client.post(reverse("finanzas:crear_cuota"), {
                "jugador": self.jugador.pk, "periodo": "2024-02", "concepto": "Cuota mensual",
                "monto": 725, "fecha_vencimiento": "2024-02-20",
            })
        self.assertRedirects(respuesta, self.panel, fetch_redirect_response=False)
        cuota = Cuota.objects.get(periodo=date(2024, 2, 1))
        self.assertEqual((cuota.concepto, cuota.monto, cuota.fecha_vencimiento), ("Cuota mensual", 725, date(2024, 2, 20)))
        notificar.assert_called_once_with(cuota)

    def test_permisos_del_panel_consulta_y_pago(self):
        cuota = self.cuota(self.mes)
        self.client.force_login(self.otro)
        for url in (self.panel, self.consulta, reverse("finanzas:crear_cuota")):
            self.assertEqual(self.client.get(url).status_code, 403)
        pago_url = reverse("finanzas:registrar_pago_manual", args=[cuota.pk])
        self.assertEqual(self.client.post(pago_url, {"medio_pago": "EFECTIVO"}).status_code, 403)
        self.assertFalse(Pago.objects.exists())
