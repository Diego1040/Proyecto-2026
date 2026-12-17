"""Zip 14: confirmación y filtros de pagos (RF-013), estado de cuenta (RF-014)
y avisos de cobranza a apoderados con o sin cuenta (RF-024)."""
from datetime import date, timedelta
from decimal import Decimal
from uuid import uuid4

from django.urls import reverse
from django.utils import timezone

from usuarios.models import Apoderado, ApoderadoJugador

from .models import AvisoCobranza, Cuota, Pago
from .test_interfaz_rf013_rf014_rf024 import BaseInterfazFinanzas


class HistorialMovimientosTests(BaseInterfazFinanzas):
    def setUp(self):
        self.client.force_login(self.tesorero)
        self.url = reverse("finanzas:tesoreria")

    def test_pagina_trae_modal_de_confirmacion_del_pago_manual(self):
        self.cuota(3, estado=Cuota.Estado.PENDIENTE)
        pagina = self.client.get(self.url).content.decode()
        self.assertIn('id="modal-confirmar-pago"', pagina)
        self.assertIn("Confirmación de pago manual", pagina)
        self.assertIn('data-monto="$20.000"', pagina)

    def test_filtra_por_estado_del_pago(self):
        self.pago(3, estado=Pago.Estado.CONFIRMADO)
        anulado = self.pago(4, estado=Pago.Estado.ANULADO)
        respuesta = self.client.get(self.url, {"estado_mov": "ANULADO"})
        self.assertEqual([p.pk for p in respuesta.context["ultimos_pagos"]], [anulado.pk])

    def test_filtra_por_dia_del_pago(self):
        self.pago(3)
        abril = self.pago(4)
        respuesta = self.client.get(self.url, {"mov_desde": "2026-04-01", "mov_hasta": "2026-04-30"})
        self.assertEqual([p.pk for p in respuesta.context["ultimos_pagos"]], [abril.pk])

    def test_rango_invertido_se_informa_junto_al_campo_y_no_se_aplica(self):
        self.pago(3)
        respuesta = self.client.get(self.url, {"mov_desde": "2026-04-30", "mov_hasta": "2026-04-01"})
        self.assertContains(respuesta, "La fecha hasta no puede ser anterior a la fecha desde.")
        self.assertEqual(len(respuesta.context["ultimos_pagos"]), 0)

    def test_fecha_invalida_se_informa(self):
        respuesta = self.client.get(self.url, {"mov_desde": "2026-99-99"})
        self.assertContains(respuesta, "Ingresa una fecha válida.")

    def test_pagina_el_historial_y_conserva_los_filtros(self):
        for mes in range(1, 13):
            self.pago(mes)
        anterior = Cuota.objects.create(
            jugador=self.jugador, periodo=date(2025, 12, 1),
            fecha_vencimiento=date(2025, 12, 31), monto=20000, estado=Cuota.Estado.PAGADA,
        )
        Pago.objects.create(cuota=anterior, usuario=self.tesorero, monto=anterior.monto,
                            estado=Pago.Estado.CONFIRMADO)
        respuesta = self.client.get(self.url, {"estado_mov": "CONFIRMADO"})
        self.assertEqual(len(respuesta.context["ultimos_pagos"]), 12)
        self.assertContains(respuesta, "mov_page=2#movimientos")
        segunda = self.client.get(self.url, {"estado_mov": "CONFIRMADO", "mov_page": 2})
        self.assertEqual(len(segunda.context["ultimos_pagos"]), 1)


class EstadoCuentaTests(BaseInterfazFinanzas):
    def setUp(self):
        self.client.force_login(self.apoderada)

    def test_muestra_total_pagado_y_jugador_al_dia(self):
        self.pago(3)
        self.pago(4)
        respuesta = self.client.get(reverse("finanzas:mis_cuotas"), {"vista": "historial", "anio": "todos"})
        self.assertContains(respuesta, "Total pagado")
        self.assertContains(respuesta, "$40.000")
        self.assertContains(respuesta, "2 cuotas pagadas")
        self.assertContains(respuesta, "✓ Al día")

    def test_jugador_con_deuda_no_aparece_al_dia(self):
        Cuota.objects.create(
            jugador=self.jugador, concepto="Mensualidad", periodo=date(2026, 1, 1),
            monto=Decimal("20000"), fecha_vencimiento=date(2026, 1, 10), estado=Cuota.Estado.PENDIENTE,
        )
        respuesta = self.client.get(reverse("finanzas:mis_cuotas"), {"vista": "historial", "anio": "todos"})
        self.assertNotContains(respuesta, "✓ Al día")
        self.assertContains(respuesta, "1 vencida")

    def test_filtro_de_estado_solo_recorta_las_filas_del_historial(self):
        hoy = timezone.localdate()
        pagada = self.pago(3).cuota
        vencida = Cuota.objects.create(
            jugador=self.jugador, concepto="Cuota de prueba vencida", periodo=date(2026, 4, 1),
            monto=Decimal("17000"), fecha_vencimiento=hoy - timedelta(days=1),
            estado=Cuota.Estado.PENDIENTE,
        )
        por_vencer = Cuota.objects.create(
            jugador=self.jugador, concepto="Cuota de prueba por vencer", periodo=date(2026, 5, 1),
            monto=Decimal("13000"), fecha_vencimiento=hoy + timedelta(days=1),
            estado=Cuota.Estado.PENDIENTE,
        )
        for estado, cuota_visible in (
            ("PAGADA", pagada), ("VENCIDA", vencida), ("PENDIENTE", por_vencer),
        ):
            with self.subTest(estado=estado):
                respuesta = self.client.get(reverse("finanzas:mis_cuotas"), {"estado": estado})
                self.assertContains(respuesta, "3 cuotas registradas")
                self.assertContains(respuesta, "1 vencida")
                self.assertContains(respuesta, "1 por vencer")
                self.assertContains(respuesta, "Total sin pagar: $30.000")
                self.assertNotContains(respuesta, "✓ Al día")
                grupo = respuesta.context["pagina_jugadores"][0]
                self.assertEqual([cuota.pk for cuota in grupo["cuotas"]], [cuota_visible.pk])
                self.assertEqual(respuesta.context["deuda_vencida_total"], Decimal("17000"))
                self.assertEqual(respuesta.context["pendiente_por_vencer_total"], Decimal("13000"))
                self.assertEqual(respuesta.context["pagado_total"], Decimal("20000"))

    def test_comprobante_muestra_el_concepto_real_de_la_cuota(self):
        pago = self.pago(3)
        pago.cuota.concepto = "Matrícula 2026"
        pago.cuota.save(update_fields=["concepto"])
        respuesta = self.client.get(reverse("finanzas:comprobante_pago", args=[pago.pk]))
        self.assertContains(respuesta, "Matrícula 2026")

    def test_muestra_concepto_completo_en_el_historial_de_cuotas(self):
        pago = self.pago(3)
        concepto = "Mensualidad de Torneo"
        pago.cuota.concepto = concepto
        pago.cuota.save(update_fields=["concepto"])

        respuesta = self.client.get(
            reverse("finanzas:mis_cuotas"),
            {"estado": "PAGADA"},
        )
        self.assertContains(respuesta, concepto)

class AvisosApoderadoSinCuentaTests(BaseInterfazFinanzas):
    def setUp(self):
        self.client.force_login(self.tesorero)
        self.url = reverse("finanzas:cobranza_jugador", query={"jugador": self.jugador.pk})
        self.sin_cuenta = Apoderado.objects.create(
            rut="15473928-9", nombres="Claudia", apellidos="Rojas", telefono="+56991234567",
        )
        ApoderadoJugador.objects.create(
            apoderado=self.sin_cuenta, jugador=self.jugador, parentesco="Tía",
            es_principal=False, puede_gestionar=True, activo=True,
        )

    def datos(self, **extra):
        base = {
            "fecha_aviso": timezone.localdate().isoformat(), "medio": "WhatsApp",
            "detalle": "Recordatorio", "clave_registro": str(uuid4()),
        }
        base.update(extra)
        return base

    def test_ofrece_al_apoderado_sin_cuenta_con_su_telefono(self):
        respuesta = self.client.get(self.url)
        self.assertContains(respuesta, "Apoderado sin cuenta en Ayllu Basket")
        self.assertContains(respuesta, "Claudia Rojas · +56991234567")

    def test_registra_whatsapp_a_apoderado_sin_cuenta(self):
        respuesta = self.client.post(self.url, self.datos(apoderado_sin_cuenta=self.sin_cuenta.pk), follow=True)
        aviso = AvisoCobranza.objects.get()
        self.assertIsNone(aviso.usuario_destinatario)
        self.assertEqual(aviso.destinatario, "Claudia Rojas")
        self.assertContains(respuesta, "no tiene cuenta, así que no lo verá en Avisos de Tesorería")

    def test_correo_a_apoderado_sin_cuenta_se_rechaza_junto_al_campo(self):
        respuesta = self.client.post(self.url, self.datos(
            apoderado_sin_cuenta=self.sin_cuenta.pk, medio="Correo electrónico"))
        self.assertFormError(
            respuesta.context["form"], "medio",
            "Para avisar por correo, el destinatario necesita una cuenta activa en "
            "Ayllu Basket. Elige otro medio o un destinatario con cuenta.",
        )
        self.assertFalse(AvisoCobranza.objects.exists())

    def test_sin_destinatario_o_con_dos_se_rechaza(self):
        respuesta = self.client.post(self.url, self.datos())
        self.assertFormError(respuesta.context["form"], "usuario_destinatario", "Elige a quién se le avisó.")
        respuesta = self.client.post(self.url, self.datos(
            usuario_destinatario=self.apoderada.pk, apoderado_sin_cuenta=self.sin_cuenta.pk))
        self.assertFormError(
            respuesta.context["form"], "apoderado_sin_cuenta",
            "Elige un solo destinatario: con cuenta o sin cuenta.",
        )
        self.assertFalse(AvisoCobranza.objects.exists())

    def test_correo_a_cuenta_sin_correo_se_rechaza(self):
        apoderado = self.apoderada.apoderado
        apoderado.email = ""
        apoderado.save(update_fields=["email"])
        self.apoderada.email = ""
        self.apoderada.save(update_fields=["email"])
        respuesta = self.client.post(self.url, self.datos(
            usuario_destinatario=self.apoderada.pk, medio="Correo electrónico"))
        self.assertFormError(
            respuesta.context["form"], "medio",
            "Este destinatario no tiene correo registrado. Elige otro medio.",
        )
