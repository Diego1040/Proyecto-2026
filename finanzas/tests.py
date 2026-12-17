from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth.models import Group
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from usuarios.models import (
    Apoderado,
    ApoderadoJugador,
    Jugador,
    Usuario,
)

from .models import AvisoCobranza, Beca, Cuota, Pago
from .services import obtener_resumen_morosidad


class HU11WebpayTests(TestCase):

    def setUp(self):
        self.usuario = Usuario.objects.create_user(
            rut="12345678-5",
            password="PruebaSegura-2026",
        )

        self.apoderado = Apoderado.objects.create(
            usuario=self.usuario,
            rut="12345678-5",
            nombres="Isidora",
            apellidos="Prueba",
            telefono="+56911111111",
            email="isidora@example.com",
        )

        self.jugador = Jugador.objects.create(
            rut="11111111-1",
            nombres="Tomas",
            apellidos="Vergara",
            fecha_nacimiento=date(2012, 5, 10),
            rama=Jugador.Rama.VARONES,
            estado=Jugador.Estado.ACTIVO,
            procedencia=Jugador.Procedencia.INDEPENDIENTE,
        )

        ApoderadoJugador.objects.create(
            apoderado=self.apoderado,
            jugador=self.jugador,
            parentesco="Madre",
            activo=True,
            puede_gestionar=True,
            es_principal=True,
        )

        self.cuota = Cuota.objects.create(
            jugador=self.jugador,
            concepto="Cuota de prueba",
            periodo=date(2026, 10, 1),
            monto=Decimal("15000"),
            fecha_vencimiento=date(2026, 10, 31),
            estado=Cuota.Estado.PENDIENTE,
        )

        self.client.force_login(self.usuario)

    def crear_pago(self, estado=Pago.Estado.INICIADO):
        return Pago.objects.create(
            cuota=self.cuota,
            usuario=self.usuario,
            monto=self.cuota.monto,
            token_ws="token-prueba",
            estado=estado,
        )

    def respuesta_webpay(
        self,
        pago,
        estado="AUTHORIZED",
        codigo=0,
    ):
        return {
            "status": estado,
            "response_code": codigo,
            "amount": int(pago.monto),
            "buy_order": pago.orden_compra,
            "session_id": pago.session_id,
            "transaction_date": "2026-10-11T22:11:52.245Z",
            "authorization_code": "123456",
        }

    def test_detalle_por_cuota_en_tesoreria_respeta_los_accesos(self):
        pago = self.crear_pago(Pago.Estado.CONFIRMADO)
        pago.codigo_autorizacion = "AUT-PRUEBA"
        pago.save(update_fields=["codigo_autorizacion"])
        panel = reverse("finanzas:tesoreria")
        recibo = reverse("finanzas:comprobante_pago", args=[pago.pk])
        self.assertContains(self.client.get(recibo), pago.codigo_autorizacion)
        self.assertEqual(self.client.get(panel).status_code, 403)

        tesorero = Usuario.objects.create_user(rut="22222222-2")
        tesorero.groups.add(Group.objects.create(name="Tesorería"))
        self.client.force_login(tesorero)
        respuesta = self.client.get(panel)
        self.assertContains(respuesta, pago.orden_compra)
        self.assertContains(respuesta, pago.codigo_autorizacion)
        self.assertNotContains(respuesta, pago.token_ws)
        self.assertContains(self.client.get(recibo), pago.codigo_autorizacion)

    def test_comprobante_html_y_pdf_exigen_rol_financiero_o_vinculo_autorizado(self):
        confirmado = self.crear_pago(Pago.Estado.CONFIRMADO)
        rechazado = self.crear_pago(Pago.Estado.RECHAZADO)
        tesorero = Usuario.objects.create_user(rut="22222222-2")
        tesorero.groups.add(Group.objects.create(name="Tesorería"))
        administrador = Usuario.objects.create_user(rut="33333333-3")
        administrador.groups.add(Group.objects.create(name="Administración"))
        otro = Usuario.objects.create_user(rut="44444444-4", is_staff=True)
        adulto = Usuario.objects.create_user(rut=self.jugador.rut)
        self.jugador.usuario = adulto
        self.jugador.fecha_nacimiento = date(2000, 1, 1)
        self.jugador.save(update_fields=["usuario", "fecha_nacimiento"])

        for usuario, codigo in ((tesorero, 200), (administrador, 200), (self.usuario, 200),
                                (adulto, 200), (otro, 404)):
            with self.subTest(usuario=usuario.pk):
                self.client.force_login(usuario)
                for ruta in ("comprobante_pago", "descargar_comprobante_pdf"):
                    respuesta = self.client.get(reverse(f"finanzas:{ruta}", args=[confirmado.pk]))
                    self.assertEqual(respuesta.status_code, codigo)
                    if codigo == 200 and ruta == "descargar_comprobante_pdf":
                        self.assertEqual(respuesta["Content-Type"], "application/pdf")
                    self.assertEqual(self.client.get(reverse(f"finanzas:{ruta}", args=[rechazado.pk])).status_code, 404)

    # PRUEBA 1: el importe enviado por el navegador no modifica la cuota.

    @patch("finanzas.views.obtener_transaccion_webpay")
    def test_iniciar_pago_crea_intento_y_usa_monto_de_cuota(
        self, obtener_transaccion
    ):
        obtener_transaccion.return_value.create.return_value = {
            "token": "token-nuevo",
            "url": (
                "https://webpay3gint.transbank.cl/"
                "webpayserver/init_transaction.cgi"
            ),
        }

        response = self.client.post(
            reverse(
                "finanzas:iniciar_pago",
                args=[self.cuota.pk],
            ),
            {"monto": "1"},
        )

        self.assertEqual(response.status_code, 200)

        pago = Pago.objects.get(cuota=self.cuota)

        self.assertEqual(pago.monto, Decimal("15000"))
        self.assertEqual(pago.token_ws, "token-nuevo")
        self.assertEqual(pago.estado, Pago.Estado.INICIADO)

        obtener_transaccion.return_value.create.assert_called_once()

    # PRUEBA 2: un pago autorizado confirma el pago y la cuota.

    @patch("finanzas.views.obtener_transaccion_webpay")
    def test_retorno_autorizado_confirma_pago_y_cuota(
        self, obtener_transaccion
    ):
        pago = self.crear_pago()

        obtener_transaccion.return_value.commit.return_value = (
            self.respuesta_webpay(pago)
        )

        response = self.client.post(
            reverse("finanzas:retorno_webpay"),
            {"token_ws": pago.token_ws},
        )

        pago.refresh_from_db()
        self.cuota.refresh_from_db()

        self.assertEqual(response.status_code, 200)
        self.assertEqual(pago.estado, Pago.Estado.CONFIRMADO)
        self.assertEqual(self.cuota.estado, Cuota.Estado.PAGADA)
        self.assertEqual(pago.codigo_respuesta, 0)

    @patch("finanzas.views.obtener_transaccion_webpay")
    def test_retorno_guarda_tipo_de_tarjeta_y_cuotas(self, obtener_transaccion):
        pago = self.crear_pago()
        respuesta = self.respuesta_webpay(pago)
        respuesta.update(payment_type_code="VC", installments_number=3)
        obtener_transaccion.return_value.commit.return_value = respuesta
        self.client.post(reverse("finanzas:retorno_webpay"), {"token_ws": pago.token_ws})
        pago.refresh_from_db()
        self.assertEqual(pago.tipo_pago_tarjeta, "VC")
        self.assertEqual(pago.cuotas_tarjeta, 3)
        self.assertEqual(pago.detalle_tarjeta, "Crédito en cuotas · 3 cuotas")
        recibo = self.client.get(reverse("finanzas:comprobante_pago", args=[pago.pk]))
        self.assertContains(recibo, "Crédito en cuotas · 3 cuotas")
        pago.tipo_pago_tarjeta = "SI"
        self.assertEqual(pago.detalle_tarjeta, "3 cuotas sin interés")

    # PRUEBA 3: un pago rechazado deja la cuota pendiente.

    @patch("finanzas.views.obtener_transaccion_webpay")
    def test_retorno_rechazado_deja_cuota_pendiente(
        self, obtener_transaccion
    ):
        pago = self.crear_pago()

        obtener_transaccion.return_value.commit.return_value = (
            self.respuesta_webpay(
                pago,
                estado="FAILED",
                codigo=-1,
            )
        )

        self.client.post(
            reverse("finanzas:retorno_webpay"),
            {"token_ws": pago.token_ws},
        )

        pago.refresh_from_db()
        self.cuota.refresh_from_db()

        self.assertEqual(pago.estado, Pago.Estado.RECHAZADO)
        self.assertEqual(self.cuota.estado, Cuota.Estado.PENDIENTE)

    # PRUEBA 4: un retorno repetido no vuelve a confirmar el pago.

    @patch("finanzas.views.obtener_transaccion_webpay")
    def test_retorno_repetido_no_confirma_dos_veces(
        self, obtener_transaccion
    ):
        pago = self.crear_pago(
            estado=Pago.Estado.CONFIRMADO,
        )

        self.cuota.estado = Cuota.Estado.PAGADA
        self.cuota.save(
            update_fields=["estado", "actualizado_en"]
        )

        response = self.client.post(
            reverse("finanzas:retorno_webpay"),
            {"token_ws": pago.token_ws},
        )

        self.assertEqual(response.status_code, 200)
        obtener_transaccion.return_value.commit.assert_not_called()

        self.assertEqual(
            Pago.objects.filter(
                cuota=self.cuota,
                estado=Pago.Estado.CONFIRMADO,
            ).count(),
            1,
        )

    # PRUEBA 5: otro usuario no puede iniciar un pago ajeno.

    def test_usuario_no_autorizado_no_puede_iniciar_pago(self):
        otro_usuario = Usuario.objects.create_user(
            rut="22222222-2",
            password="OtraClaveSegura-2026",
        )

        self.client.force_login(otro_usuario)

        response = self.client.post(
            reverse(
                "finanzas:iniciar_pago",
                args=[self.cuota.pk],
            )
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            Pago.objects.filter(cuota=self.cuota).count(),
            0,
        )
        self.assertEqual(
            self.cuota.estado,
            Cuota.Estado.PENDIENTE,
        )

    # PRUEBA 6: una cancelación deja la cuota pendiente.

    def test_cancelacion_deja_cuota_pendiente(self):
        pago = self.crear_pago()

        response = self.client.post(
            reverse("finanzas:retorno_webpay"),
            {"TBK_TOKEN": pago.token_ws},
        )

        pago.refresh_from_db()
        self.cuota.refresh_from_db()

        self.assertEqual(response.status_code, 200)
        self.assertEqual(pago.estado, Pago.Estado.ANULADO)
        self.assertEqual(
            self.cuota.estado,
            Cuota.Estado.PENDIENTE,
        )

    # PRUEBA 7: un intento reciente no reutiliza automáticamente el token.

    @patch("finanzas.views.obtener_transaccion_webpay")
    def test_reanudar_pago_reciente_no_reutiliza_el_token(
        self, obtener_transaccion
    ):
        pago = self.crear_pago()

        obtener_transaccion.return_value.status.return_value = {
            "status": "INITIALIZED",
            "response_code": None,
            "amount": int(pago.monto),
            "buy_order": pago.orden_compra,
            "session_id": pago.session_id,
        }

        response = self.client.post(
            reverse(
                "finanzas:reanudar_pago",
                args=[self.cuota.pk],
            )
        )

        pago.refresh_from_db()

        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            pago.estado,
            Pago.Estado.INICIADO,
        )
        self.assertEqual(
            Pago.objects.filter(cuota=self.cuota).count(),
            1,
        )
        obtener_transaccion.return_value.create.assert_not_called()

    # PRUEBA 8: un intento antiguo genera una nueva orden y token.

    @patch("finanzas.views.obtener_transaccion_webpay")
    def test_reanudar_pago_expirado_crea_un_nuevo_intento(
        self, obtener_transaccion
    ):
        # 1. Crear el intento de pago original.
        pago_anterior = self.crear_pago()

        # Simular que el intento se inició hace seis minutos.
        pago_anterior.creado_en = (
    timezone.now() - timedelta(minutes=6)
)
        pago_anterior.save(update_fields=["creado_en"])
        pago_anterior.refresh_from_db()

        self.assertGreaterEqual(
    timezone.now() - pago_anterior.creado_en,
    timedelta(minutes=5),
    "La prueba debe preparar un intento de pago de al menos cinco minutos.",
)

        # 2. Simular la consulta del estado en Transbank.
        obtener_transaccion.return_value.status.return_value = {
            "status": "INITIALIZED",
            "response_code": None,
            "amount": int(pago_anterior.monto),
            "buy_order": pago_anterior.orden_compra,
            "session_id": pago_anterior.session_id,
        }

        # 3. Simular la creación de una nueva transacción.
        obtener_transaccion.return_value.create.return_value = {
            "token": "token-renovado-prueba",
            "url": (
                "https://webpay3gint.transbank.cl/"
                "webpayserver/init_transaction.cgi"
            ),
        }

        # 4. Solicitar la reanudación mediante la vista de Django.
        response = self.client.post(
            reverse(
                "finanzas:reanudar_pago",
                args=[self.cuota.pk],
            )
        )

        # 5. Consultar los registros guardados en la base de pruebas.
        pago_anterior.refresh_from_db()

        pagos_registrados = list(
            Pago.objects.filter(cuota=self.cuota).values_list(
                "id",
                "estado",
                "creado_en",
            )
        )

        mensajes = list(
            getattr(response.wsgi_request, "_messages", [])
        )

        # 6. Comprobar que se conserva el intento anterior
        # y que se crea uno nuevo.
        self.assertEqual(
            len(pagos_registrados),
            2,
            msg=(
                "Se esperaba conservar el intento anterior y crear otro. "
                f"HTTP={response.status_code}; "
                f"URL={getattr(response, 'url', None)}; "
                f"pagos={pagos_registrados}; "
                f"mensajes={[str(m) for m in mensajes]}"
            ),
        )

        # 7. Recuperar el nuevo intento.
        nuevo_pago = Pago.objects.exclude(
            pk=pago_anterior.pk
        ).get(cuota=self.cuota)

        self.cuota.refresh_from_db()

        # 8. Verificar el resultado.
        self.assertEqual(response.status_code, 200)

        self.assertEqual(
            pago_anterior.estado,
            Pago.Estado.EXPIRADO,
        )

        self.assertEqual(
            nuevo_pago.estado,
            Pago.Estado.INICIADO,
        )

        self.assertEqual(
            nuevo_pago.token_ws,
            "token-renovado-prueba",
        )

        self.assertNotEqual(
            nuevo_pago.orden_compra,
            pago_anterior.orden_compra,
        )

        self.assertEqual(
            self.cuota.estado,
            Cuota.Estado.PENDIENTE,
        )

        obtener_transaccion.return_value.status.assert_called_once_with(
            pago_anterior.token_ws
        )

        obtener_transaccion.return_value.create.assert_called_once()



class ResumenMorosidadTests(TestCase):

    def crear_jugador(self, rut, nombres):
        return Jugador.objects.create(
            rut=rut,
            nombres=nombres,
            apellidos="Prueba",
            fecha_nacimiento=date(2012, 5, 10),
            rama=Jugador.Rama.VARONES,
            estado=Jugador.Estado.ACTIVO,
        )

    def crear_cuotas_vencidas(self, jugador, periodos):
        for periodo in periodos:
            Cuota.objects.create(
                jugador=jugador,
                concepto="Mensualidad",
                periodo=periodo,
                monto=Decimal("15000"),
                fecha_vencimiento=periodo.replace(day=10),
                estado=Cuota.Estado.PENDIENTE,
            )

    def test_lista_morosos_y_excluye_beca_vigente(self):
        hoy = timezone.localdate()

        moroso = self.crear_jugador("22333444-K", "Jugador Uno")
        becado = self.crear_jugador("22333445-8", "Jugador Dos")
        un_mes = self.crear_jugador("22333446-6", "Jugador Tres")

        periodos = [
            date(2025, 1, 1),
            date(2025, 2, 1),
        ]

        self.crear_cuotas_vencidas(moroso, periodos)
        self.crear_cuotas_vencidas(becado, periodos)
        self.crear_cuotas_vencidas(un_mes, periodos[:1])

        Beca.objects.create(
            jugador=becado,
            fecha_inicio=hoy - timedelta(days=30),
        )

        resultado = obtener_resumen_morosidad(fecha=hoy)

        self.assertEqual(len(resultado), 1)
        self.assertEqual(resultado[0]["jugador"].pk, moroso.pk)
        self.assertEqual(resultado[0]["meses_impagos"], 2)
        self.assertEqual(resultado[0]["deuda_vencida"], Decimal("30000"))

    def test_beca_vencida_no_excluye_del_listado(self):
        hoy = timezone.localdate()
        jugador = self.crear_jugador("22333447-4", "Jugador Cuatro")

        self.crear_cuotas_vencidas(
            jugador,
            [date(2025, 1, 1), date(2025, 2, 1)],
        )

        Beca.objects.create(
            jugador=jugador,
            fecha_inicio=hoy - timedelta(days=220),
        )

        resultado = obtener_resumen_morosidad(fecha=hoy)

        self.assertEqual(len(resultado), 1)
        self.assertEqual(resultado[0]["jugador"].pk, jugador.pk)

class FiltrosCuotasTesoreriaTests(TestCase):
    def setUp(self):
        self.tesorero = Usuario.objects.create_user(
            rut="22222222-2",
            password="PruebaSegura-2026",
        )
        self.tesorero.groups.add(Group.objects.create(name="Tesorería"))
        self.client.force_login(self.tesorero)

        self.jugador = Jugador.objects.create(
            rut="23333444-8",
            nombres="Tomas",
            apellidos="Vergara",
            fecha_nacimiento=date(2012, 5, 10),
            rama=Jugador.Rama.VARONES,
            estado=Jugador.Estado.ACTIVO,
            procedencia=Jugador.Procedencia.INDEPENDIENTE,
        )

        hoy = timezone.localdate()
        mes_actual = hoy.replace(day=1)
        mes_anterior = (mes_actual - timedelta(days=1)).replace(day=1)
        mes_anterior_2 = (mes_anterior - timedelta(days=1)).replace(day=1)

        self.cuota_octubre = self.crear_cuota(
            mes_anterior_2,
            Cuota.Estado.PAGADA,
            mes_anterior_2.replace(day=28),
        )
        self.cuota_noviembre = self.crear_cuota(
            mes_anterior,
            Cuota.Estado.PENDIENTE,
            hoy - timedelta(days=1),
        )
        self.cuota_diciembre = self.crear_cuota(
            mes_actual,
            Cuota.Estado.PENDIENTE,
            hoy + timedelta(days=10),
        )

    def crear_cuota(self, periodo, estado, fecha_vencimiento):
        return Cuota.objects.create(
            jugador=self.jugador,
            concepto="Mensualidad",
            periodo=periodo,
            monto=Decimal("15000"),
            fecha_vencimiento=fecha_vencimiento,
            estado=estado,
        )

    def obtener_ids(self, respuesta):
        return {
            cuota.pk
            for grupo in respuesta.context["pagina_jugadores"]
            for cuota in grupo["cuotas"]
        }

    def test_filtra_cuotas_por_estado_calculado(self):
        pendientes = self.client.get(
            reverse("finanzas:tesoreria"),
            {"estado": "PENDIENTE"},
        )
        vencidas = self.client.get(
            reverse("finanzas:tesoreria"),
            {"estado": "VENCIDA"},
        )

        self.assertEqual(pendientes.status_code, 200)
        self.assertEqual(
            self.obtener_ids(pendientes),
            {self.cuota_diciembre.pk},
        )
        self.assertEqual(pendientes.context["filtro_estado"], "PENDIENTE")

        self.assertEqual(vencidas.status_code, 200)
        self.assertEqual(
            self.obtener_ids(vencidas),
            {self.cuota_noviembre.pk},
        )
        self.assertEqual(vencidas.context["filtro_estado"], "VENCIDA")
        self.assertContains(vencidas, "Vencida")
        self.assertEqual(
            vencidas.context["pagina_jugadores"].paginator.per_page,
            12,
        )

    def test_combina_busqueda_de_jugador_y_periodo(self):
        periodo = self.cuota_octubre.periodo.strftime("%Y-%m")
        respuesta = self.client.get(
            reverse("finanzas:tesoreria"),
            {"buscar": "Tomas", "periodo": periodo},
        )

        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(
            self.obtener_ids(respuesta),
            {self.cuota_octubre.pk},
        )
        self.assertEqual(respuesta.context["filtro_periodo"], periodo)
        self.assertContains(respuesta, f"buscar=Tomas&amp;periodo={periodo}")

    def test_ignora_valores_de_filtro_no_validos(self):
        respuesta = self.client.get(
            reverse("finanzas:tesoreria"),
            {"estado": "INVENTADO", "periodo": "2026-99"},
        )

        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(
            self.obtener_ids(respuesta),
            {
                self.cuota_octubre.pk,
                self.cuota_noviembre.pk,
                self.cuota_diciembre.pk,
            },
        )
        self.assertEqual(respuesta.context["filtro_estado"], "")
        self.assertEqual(respuesta.context["filtro_periodo"], "")




class AvisosCobranzaSeleccionTests(TestCase):
    def setUp(self):
        self.tesorero = Usuario.objects.create_user(
            rut="22222222-2",
            password="PruebaSegura-2026",
        )
        self.tesorero.groups.add(Group.objects.create(name="Tesorería"))
        self.client.force_login(self.tesorero)

        self.jugador = Jugador.objects.create(
            rut="23333444-8",
            nombres="Tomas",
            apellidos="Vergara",
            fecha_nacimiento=date(2012, 5, 10),
            rama=Jugador.Rama.VARONES,
            estado=Jugador.Estado.ACTIVO,
            procedencia=Jugador.Procedencia.INDEPENDIENTE,
        )

        self.apoderado_principal = self.crear_apoderado(
            "23333445-6", "Ana", "Principal"
        )
        self.apoderado_secundario = self.crear_apoderado(
            "23333446-4", "Luis", "Secundario"
        )
        ApoderadoJugador.objects.create(
            apoderado=self.apoderado_principal["perfil"],
            jugador=self.jugador,
            parentesco="Madre",
            activo=True,
            puede_gestionar=True,
            es_principal=True,
        )
        ApoderadoJugador.objects.create(
            apoderado=self.apoderado_secundario["perfil"],
            jugador=self.jugador,
            parentesco="Padre",
            activo=True,
            puede_gestionar=True,
            es_principal=False,
        )

    def crear_apoderado(self, rut, nombres, apellidos):
        usuario = Usuario.objects.create_user(
            rut=rut,
            password="PruebaSegura-2026",
        )
        perfil = Apoderado.objects.create(
            usuario=usuario,
            rut=rut,
            nombres=nombres,
            apellidos=apellidos,
            telefono="+56911111111",
            email="",
        )
        return {"usuario": usuario, "perfil": perfil}

    def url_cobranza(self, jugador=None):
        jugador = jugador or self.jugador
        return (
            f"{reverse('finanzas:cobranza_jugador')}?jugador={jugador.pk}"
        )

    def datos_aviso(self, destinatario, medio="WhatsApp"):
        return {
            "clave_registro": str(uuid4()),
            "fecha_aviso": timezone.localdate().isoformat(),
            "usuario_destinatario": str(destinatario.pk),
            "medio": medio,
            "detalle": "Se informó el estado de la mensualidad.",
        }

    def test_muestra_destinatarios_autorizados_y_medios_disponibles(self):
        respuesta = self.client.get(self.url_cobranza())

        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "Selecciona una cuenta")
        self.assertContains(respuesta, "Ana Principal")
        self.assertContains(respuesta, "Luis Secundario")
        self.assertContains(respuesta, "Llamada telefónica")
        self.assertContains(respuesta, "WhatsApp")
        self.assertContains(respuesta, "Correo electrónico")
        self.assertContains(respuesta, "Mensaje SMS")
        self.assertContains(respuesta, "Comunicación presencial")

    def test_registra_aviso_para_el_apoderado_seleccionado(self):
        destinatario = self.apoderado_secundario["usuario"]
        respuesta = self.client.post(
            self.url_cobranza(),
            self.datos_aviso(destinatario, medio="WhatsApp"),
        )

        self.assertEqual(respuesta.status_code, 302)
        aviso = AvisoCobranza.objects.get(jugador=self.jugador)
        self.assertEqual(aviso.usuario_destinatario, destinatario)
        self.assertEqual(aviso.destinatario, "Luis Secundario")
        self.assertEqual(aviso.medio, "WhatsApp")
        self.assertEqual(aviso.responsable, self.tesorero)

    def test_rechaza_cuenta_que_no_esta_autorizada_para_el_jugador(self):
        cuenta_externa = Usuario.objects.create_user(
            rut="23333447-2",
            password="PruebaSegura-2026",
        )
        respuesta = self.client.post(
            self.url_cobranza(),
            self.datos_aviso(cuenta_externa),
        )

        self.assertEqual(respuesta.status_code, 200)
        self.assertFalse(AvisoCobranza.objects.filter(jugador=self.jugador).exists())
        self.assertIn(
            "usuario_destinatario",
            respuesta.context["form"].errors,
        )

    def test_jugador_adulto_solo_puede_recibir_en_su_propia_cuenta(self):
        usuario_jugador = Usuario.objects.create_user(
            rut="23333448-0",
            password="PruebaSegura-2026",
        )
        jugador_adulto = Jugador.objects.create(
            usuario=usuario_jugador,
            rut="23333448-0",
            nombres="Camila",
            apellidos="Adulta",
            fecha_nacimiento=date(2000, 5, 10),
            rama=Jugador.Rama.DAMAS,
            estado=Jugador.Estado.ACTIVO,
            procedencia=Jugador.Procedencia.INDEPENDIENTE,
        )

        respuesta = self.client.get(self.url_cobranza(jugador_adulto))

        self.assertEqual(respuesta.status_code, 200)
        campo = respuesta.context["form"].fields["usuario_destinatario"]
        self.assertEqual(list(campo.queryset), [usuario_jugador])

    def test_no_ofrece_apoderados_inactivos_ni_sin_permiso_de_gestion(self):
        apoderado_no_autorizado = self.crear_apoderado(
            "23333449-9", "Pedro", "SinPermiso"
        )
        ApoderadoJugador.objects.create(
            apoderado=apoderado_no_autorizado["perfil"],
            jugador=self.jugador,
            parentesco="Tío",
            activo=True,
            puede_gestionar=False,
            es_principal=False,
        )

        apoderado_inactivo = self.crear_apoderado(
            "23333450-2", "Maria", "Inactiva"
        )
        ApoderadoJugador.objects.create(
            apoderado=apoderado_inactivo["perfil"],
            jugador=self.jugador,
            parentesco="Tía",
            activo=False,
            puede_gestionar=True,
            es_principal=False,
        )

        respuesta = self.client.get(self.url_cobranza())
        campo = respuesta.context["form"].fields["usuario_destinatario"]
        ids_disponibles = set(campo.queryset.values_list("pk", flat=True))

        self.assertIn(self.apoderado_principal["usuario"].pk, ids_disponibles)
        self.assertIn(self.apoderado_secundario["usuario"].pk, ids_disponibles)
        self.assertNotIn(apoderado_no_autorizado["usuario"].pk, ids_disponibles)
        self.assertNotIn(apoderado_inactivo["usuario"].pk, ids_disponibles)


class FiltrosMisCuotasTest(TestCase):
    def setUp(self):
        self.cuenta = Usuario.objects.create_user(
            rut="12345678-5",
            password="Clave.Prueba2026",
        )
        apoderado = Apoderado.objects.create(
            usuario=self.cuenta,
            rut="12345678-5",
            nombres="Valentina",
            apellidos="Morales Díaz",
            telefono="+56911111111",
            email="valentina@example.com",
        )
        hoy = timezone.localdate()
        mes_actual = hoy.replace(day=1)
        mes_anterior = (mes_actual - timedelta(days=1)).replace(day=1)
        mes_anterior_2 = (mes_anterior - timedelta(days=1)).replace(day=1)
        mes_anterior_3 = (mes_anterior_2 - timedelta(days=1)).replace(day=1)

        self.tomas = Jugador.objects.create(
            rut="23100001-1",
            nombres="Tomás",
            apellidos="Morales",
            fecha_nacimiento=date(2012, 1, 1),
            rama="VARONES",
        )
        self.sofia = Jugador.objects.create(
            rut="23100002-K",
            nombres="Sofía",
            apellidos="Morales",
            fecha_nacimiento=date(2014, 1, 1),
            rama="DAMAS",
        )

        for jugador in (self.tomas, self.sofia):
            ApoderadoJugador.objects.create(
                apoderado=apoderado,
                jugador=jugador,
                parentesco="Madre",
                es_principal=True,
                puede_gestionar=True,
            )

        self.cuota_tomas_vencida_reciente = self.crear_cuota(
            self.tomas,
            mes_anterior,
            hoy - timedelta(days=1),
        )
        self.cuota_tomas_vencida_anterior = self.crear_cuota(
            self.tomas,
            mes_anterior_2,
            hoy - timedelta(days=30),
        )
        self.cuota_tomas_pagada = self.crear_cuota(
            self.tomas,
            mes_anterior_3,
            hoy - timedelta(days=60),
            estado=Cuota.Estado.PAGADA,
        )
        self.cuota_sofia_pendiente = self.crear_cuota(
            self.sofia,
            mes_actual,
            hoy + timedelta(days=10),
        )

        self.client.force_login(self.cuenta)
        self.url = reverse("finanzas:mis_cuotas")

    def crear_cuota(self, jugador, periodo, vencimiento, estado=Cuota.Estado.PENDIENTE):
        return Cuota.objects.create(
            jugador=jugador,
            concepto="Mensualidad",
            periodo=periodo,
            monto=Decimal("15000"),
            fecha_vencimiento=vencimiento,
            estado=estado,
        )

    def test_filtra_por_jugador_y_estado_calculado(self):
        self.assertEqual(len(self.client.get(self.url).context["cuotas"]), 4)
        self.assertEqual(
            len(self.client.get(self.url, {"jugador": self.sofia.pk}).context["cuotas"]),
            1,
        )
        self.assertEqual(
            len(self.client.get(self.url, {"estado": "PENDIENTE"}).context["cuotas"]),
            1,
        )
        self.assertEqual(
            len(self.client.get(self.url, {"estado": "VENCIDA"}).context["cuotas"]),
            2,
        )
        filtradas = self.client.get(
            self.url,
            {"jugador": self.tomas.pk, "estado": "PAGADA"},
        ).context["cuotas"]
        self.assertEqual([cuota.jugador_id for cuota in filtradas], [self.tomas.pk])

    def test_filtros_invalidos_se_ignoran(self):
        respuesta = self.client.get(
            self.url,
            {"jugador": "xyz", "estado": "HACKEADO"},
        )
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(len(respuesta.context["cuotas"]), 4)

    def test_resumen_y_alerta_respetan_morosidad_central(self):
        respuesta = self.client.get(self.url)
        self.assertEqual(respuesta.context["deuda_vencida_total"], Decimal("30000"))
        self.assertEqual(
            respuesta.context["pendiente_por_vencer_total"],
            Decimal("15000"),
        )
        alertas = respuesta.context["alertas_morosidad"]
        self.assertEqual(len(alertas), 1)
        self.assertEqual(alertas[0]["jugador"].pk, self.tomas.pk)
        self.assertEqual(alertas[0]["meses_impagos"], 2)
        self.assertContains(respuesta, "La restricción impide la convocatoria a partidos")

    def test_historial_ordena_por_periodo_descendente(self):
        respuesta = self.client.get(self.url, {"vista": "historial", "anio": "todos"})
        grupo_tomas = next(
            grupo
            for grupo in respuesta.context["jugadores_agrupados"]
            if grupo["jugador"].pk == self.tomas.pk
        )
        self.assertEqual(
            [cuota.periodo for cuota in grupo_tomas["cuotas"]],
            sorted((c.periodo for c in grupo_tomas["cuotas"]), reverse=True),
        )
        self.assertEqual(
            respuesta.context["pagina_jugadores"].paginator.per_page,
            12,
        )

