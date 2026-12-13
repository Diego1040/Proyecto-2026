from datetime import date, timedelta
from uuid import uuid4

from django.contrib.auth.models import Group
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from usuarios.models import Apoderado, ApoderadoJugador, Jugador, Usuario
from .models import AvisoCobranza, Cuota, Pago


class SeguimientoCobranzaTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.tesorera = Usuario.objects.create_user(rut="12345678-5", first_name="Tesorera ficticia")
        cls.tesorera.groups.add(Group.objects.create(name="Tesorería"))
        cls.admin = Usuario.objects.create_user(
            rut="22222222-2", first_name="Apoderada", last_name="Ejemplo", is_staff=True
        )
        cls.admin.groups.add(Group.objects.get_or_create(name="Administración")[0])
        cls.apoderado = Apoderado.objects.create(
            usuario=cls.admin,
            rut=cls.admin.rut,
            nombres="Apoderada",
            apellidos="Ejemplo",
            telefono="999999999",
        )
        cls.jugador, cls.otro = [
            Jugador.objects.create(
                rut=rut, nombres=nombre, apellidos="Ejemplo", fecha_nacimiento=date(2010, 1, 1),
                rama="VARONES", estado="ACTIVO",
            ) for rut, nombre in [("11111111-1", "Mario"), ("33333333-3", "Ema")]
        ]
        ApoderadoJugador.objects.create(
            apoderado=cls.apoderado,
            jugador=cls.jugador,
            parentesco="Madre",
            es_principal=True,
            puede_gestionar=True,
            activo=True,
        )
        cls.otro.fecha_nacimiento = date(2000, 1, 1)
        cls.otro_usuario = Usuario.objects.create_user(
            rut=cls.otro.rut, first_name="Ema", last_name="Ejemplo"
        )
        cls.otro.usuario = cls.otro_usuario
        cls.otro.save(update_fields=["fecha_nacimiento", "usuario"])

    def setUp(self):
        self.client.force_login(self.tesorera)
        self.panel = reverse("finanzas:tesoreria")
        self.url = reverse("finanzas:cobranza_jugador", query={"jugador": self.jugador.pk})
        self.datos = {
            "fecha_aviso": timezone.localdate(),
            "medio": "Llamada telefónica",
            "usuario_destinatario": str(self.admin.pk),
            "detalle": "Se conversó sobre las cuotas pendientes.",
            "clave_registro": uuid4(),
        }

    def test_registro_desde_alerta_y_consulta_despues_de_regularizar(self):
        for mes in [1, 2]:
            Cuota.objects.create(jugador=self.jugador, periodo=date(2025, mes, 1), monto=15000,
                                 fecha_vencimiento=date(2025, mes, 15))
        alertas = self.client.get(reverse("finanzas:morosidad_tesoreria"))
        # El nombre y apellido aparecen como nodos de texto separados en el HTML.
        self.assertContains(alertas, "Mario")
        self.assertContains(alertas, 'aria-label="1 en morosidad crítica"')
        self.assertContains(alertas, "Ejemplo")
        self.assertNotContains(alertas, "Avisos de cobranza")
        self.assertNotContains(alertas, "Seguimiento de cobranza")
        selector_cobranza = self.client.get(reverse("finanzas:cobranza_jugador"))
        self.assertContains(selector_cobranza, "Seguimiento de cobranza")
        self.assertContains(selector_cobranza, "data-buscador-seleccionable")
        inicial = self.client.get(self.url)
        self.assertContains(inicial, "Mensaje para el destinatario")
        self.datos["clave_registro"] = inicial.context["form"]["clave_registro"].value()
        self.assertRedirects(self.client.post(self.url, {**self.datos, "responsable": self.admin.pk}), self.url)
        aviso = AvisoCobranza.objects.get()
        self.assertEqual((aviso.jugador, aviso.responsable, aviso.fecha_aviso),
                         (self.jugador, self.tesorera, self.datos["fecha_aviso"]))
        self.assertEqual(aviso.usuario_destinatario, self.admin)
        self.assertEqual(aviso.destinatario, "Apoderada Ejemplo")
        cliente_apoderada = Client()
        cliente_apoderada.force_login(self.admin)
        pagina_apoderada = cliente_apoderada.get(reverse("finanzas:mis_cuotas"))
        self.assertContains(pagina_apoderada, "Avisos")
        self.assertContains(pagina_apoderada, "(1)")
        self.assertNotContains(pagina_apoderada, ' en morosidad crítica"')
        # Mario puede aparecer legítimamente en la alerta de morosidad de Mis cuotas.
        # El nombre puede aparecer en el aria-label del contador global del menú.
        # Comprobar que desapareció el bloque de avisos de la plantilla, no ese contador.
        self.assertNotContains(pagina_apoderada, 'id="titulo-avisos-cobranza"')
        self.assertNotContains(pagina_apoderada, self.datos["detalle"])
        historial_apoderada = cliente_apoderada.get(
            reverse("finanzas:historial_avisos_cobranza")
        )
        self.assertContains(historial_apoderada, "Mario Ejemplo")
        self.assertEqual(Cuota.objects.filter(estado=Cuota.Estado.PENDIENTE).count(), 2)
        self.assertFalse(Pago.objects.exists())

        # La alerta desaparece al regularizar. El acceso desde el selector debe seguir disponible.
        Cuota.objects.update(estado=Cuota.Estado.PAGADA)
        panel = self.client.get(reverse("finanzas:morosidad_tesoreria"))
        self.assertContains(panel, "No hay jugadores en morosidad crítica")
        self.assertNotContains(panel, ' en morosidad crítica"')
        # El selector de seguimiento ahora vive en la opción Cobranza del menú,
        # no dentro de la página de alertas de Morosidad.
        self.assertNotContains(panel, "Seguimiento de cobranza")
        selector_despues = self.client.get(reverse("finanzas:cobranza_jugador"))
        self.assertContains(selector_despues, "data-buscador-seleccionable")
        resultados = self.client.get(reverse("finanzas:cobranza_jugador"), {"q": "Mario Ejemplo"}).json()
        self.assertEqual([j["id"] for j in resultados["resultados"]], [self.jugador.pk])
        otra_sesion = Client()
        otra_sesion.force_login(self.tesorera)
        historial = otra_sesion.get(self.url + "&vista=historial")
        for texto in ["Tesorera ficticia", "Llamada telefónica", "Apoderada Ejemplo", self.datos["detalle"]]:
            self.assertContains(historial, texto)
        ajeno = otra_sesion.get(reverse("finanzas:cobranza_jugador"), {"jugador": self.otro.pk, "vista": "historial"})
        self.assertNotContains(ajeno, self.datos["detalle"])

    def test_aviso_de_jugador_adulto_se_entrega_a_su_propia_cuenta(self):
        url_adulto = reverse(
            "finanzas:cobranza_jugador",
            query={"jugador": self.otro.pk},
        )
        datos = {
            **self.datos,
            "clave_registro": uuid4(),
            "usuario_destinatario": str(self.otro_usuario.pk),
        }
        self.assertRedirects(self.client.post(url_adulto, datos), url_adulto)
        aviso = AvisoCobranza.objects.get(jugador=self.otro)
        self.assertEqual(aviso.usuario_destinatario, self.otro_usuario)

        cliente_adulto = Client()
        cliente_adulto.force_login(self.otro_usuario)
        respuesta = cliente_adulto.get(
            reverse("finanzas:historial_avisos_cobranza")
        )
        self.assertContains(respuesta, "Ema Ejemplo")

        cliente_apoderada = Client()
        cliente_apoderada.force_login(self.admin)
        respuesta_apoderada = cliente_apoderada.get(
            reverse("finanzas:historial_avisos_cobranza")
        )
        self.assertNotContains(respuesta_apoderada, "Ema Ejemplo")

    def test_destinatario_puede_marcar_aviso_como_leido_y_terceros_no(self):
        url = reverse(
            "finanzas:cobranza_jugador",
            query={"jugador": self.jugador.pk},
        )
        datos = {**self.datos, "clave_registro": uuid4()}
        self.client.post(url, datos)
        aviso = AvisoCobranza.objects.get(jugador=self.jugador)
        url_leido = reverse(
            "finanzas:marcar_aviso_cobranza_leido",
            args=[aviso.pk],
        )

        cliente_apoderada = Client()
        cliente_apoderada.force_login(self.admin)
        self.assertRedirects(cliente_apoderada.post(url_leido), reverse("finanzas:mis_cuotas"))
        aviso.refresh_from_db()
        self.assertIsNotNone(aviso.fecha_lectura)
        contador_actualizado = cliente_apoderada.get(
            reverse("finanzas:mis_cuotas")
        )
        self.assertEqual(
            contador_actualizado.context["avisos_tesoreria_no_leidos"],
            0,
        )

        # Tesorería no puede marcar como leído un aviso dirigido a otra cuenta.
        self.assertEqual(self.client.post(url_leido).status_code, 404)

    def test_avisos_separados_de_mis_cuotas_contador_e_historial_paginado_por_aviso(self):
        # Doce jugadores y trece avisos distribuidos en dos páginas.
        jugadores = [self.jugador]
        def rut_con_digito_verificador(numero):
            # Algoritmo módulo 11 usado por los RUT chilenos.
            factores = (2, 3, 4, 5, 6, 7)
            suma = sum(
                int(digito) * factores[posicion % len(factores)]
                for posicion, digito in enumerate(reversed(str(numero)))
            )
            resto = 11 - (suma % 11)
            digito = "0" if resto == 11 else "K" if resto == 10 else str(resto)
            return f"{numero}-{digito}"

        for indice in range(11):
            jugadores.append(
                Jugador.objects.create(
                    rut=rut_con_digito_verificador(44000000 + indice),
                    nombres=f"Alumno{indice}",
                    apellidos="Grupo",
                    fecha_nacimiento=date(2010, 1, 1),
                    rama="VARONES",
                    estado="ACTIVO",
                )
            )

        for indice, jugador in enumerate(jugadores):
            AvisoCobranza.objects.create(
                jugador=jugador,
                responsable=self.tesorera,
                usuario_destinatario=self.admin,
                fecha_aviso=timezone.localdate() - timedelta(days=indice),
                medio="Correo",
                destinatario="Apoderada Ejemplo",
                detalle=f"Aviso de prueba {indice}",
            )
        AvisoCobranza.objects.create(
            jugador=self.jugador,
            responsable=self.tesorera,
            usuario_destinatario=self.admin,
            fecha_aviso=timezone.localdate(),
            medio="Llamada telefónica",
            destinatario="Apoderada Ejemplo",
            detalle="Segundo aviso de Mario",
        )

        cliente_apoderada = Client()
        cliente_apoderada.force_login(self.admin)
        url_mis_cuotas = reverse("finanzas:mis_cuotas")
        historial_url = reverse("finanzas:historial_avisos_cobranza")

        resumen = cliente_apoderada.get(url_mis_cuotas)
        self.assertContains(resumen, "Avisos")
        self.assertContains(resumen, "(13)")
        self.assertEqual(resumen.context["avisos_tesoreria_no_leidos"], 13)
        self.assertNotContains(resumen, "Aviso de prueba 0")
        primera = cliente_apoderada.get(historial_url)
        self.assertEqual(len(primera.context["pagina"]), 12)
        self.assertEqual(primera.context["avisos_cobranza_total"], 13)
        self.assertEqual(primera.context["avisos_cobranza_no_leidos"], 13)
        segunda = cliente_apoderada.get(historial_url, {"page": 2})
        self.assertEqual(len(segunda.context["pagina"]), 1)
        filtrada = cliente_apoderada.get(historial_url, {"jugador": self.jugador.pk, "lectura": "pendiente"})
        self.assertEqual(len(filtrada.context["pagina"]), 2)
        aviso = filtrada.context["pagina"][0]
        url_leido = reverse(
            "finanzas:marcar_aviso_cobranza_leido",
            args=[aviso.pk],
        )
        respuesta = cliente_apoderada.post(
            url_leido,
            {"volver_a_historial": "1", "pagina_regreso": "1"},
        )
        self.assertRedirects(respuesta, f"{historial_url}?page=1")

        menu_actualizado = cliente_apoderada.get(url_mis_cuotas)
        self.assertEqual(menu_actualizado.context["avisos_tesoreria_no_leidos"], 12)
        self.assertContains(menu_actualizado, "(12)")



    def test_aviso_historico_no_muestra_cuotas_actuales_si_se_pierde_el_permiso(self):
        hoy = timezone.localdate()
        AvisoCobranza.objects.create(
            jugador=self.jugador, responsable=self.tesorera, usuario_destinatario=self.admin,
            fecha_aviso=hoy - timedelta(days=10), medio="Llamada telefónica",
            destinatario="Apoderada Ejemplo", detalle="Gestión histórica de prueba",
        )
        Cuota.objects.create(
            jugador=self.jugador, periodo=hoy.replace(day=1),
            fecha_vencimiento=hoy + timedelta(days=5), monto=43789,
        )
        vinculo = ApoderadoJugador.objects.get(apoderado=self.apoderado, jugador=self.jugador)
        self.client.force_login(self.admin)
        url = reverse("finanzas:historial_avisos_cobranza")
        self.assertContains(self.client.get(url), "$43.789")

        for permisos in ({"activo": False, "puede_gestionar": True},
                         {"activo": True, "puede_gestionar": False}):
            with self.subTest(permisos=permisos):
                ApoderadoJugador.objects.filter(pk=vinculo.pk).update(**permisos)
                respuesta = self.client.get(url)
                self.assertContains(respuesta, "Gestión histórica de prueba")
                self.assertNotContains(respuesta, "Cuotas pendientes actualmente")
                self.assertNotContains(respuesta, "$43.789")
                aviso = respuesta.context["pagina"][0]
                self.assertEqual(aviso.jugador.cuotas_pendientes_aviso, [])

    def test_reintento_no_duplica_y_otra_gestion_conserva_ambas_en_orden(self):
        for _ in range(2):
            self.assertRedirects(self.client.post(self.url, self.datos), self.url)
        self.assertEqual(AvisoCobranza.objects.count(), 1)
        self.client.post(self.url, {**self.datos, "fecha_aviso": timezone.localdate() - timedelta(days=1),
                                    "medio": "WhatsApp", "clave_registro": uuid4()})
        historial = self.client.get(self.url + "&vista=historial").context["pagina"]
        self.assertEqual([a.medio for a in historial], ["Llamada telefónica", "WhatsApp"])

    def test_rechaza_fecha_futura_y_datos_incompletos(self):
        respuesta = self.client.post(self.url, {
            **self.datos, "fecha_aviso": timezone.localdate() + timedelta(days=1), "medio": " ",
        })
        self.assertFormError(respuesta.context["form"], "fecha_aviso", "La fecha del aviso no puede ser futura.")
        self.assertIn("medio", respuesta.context["form"].errors)
        self.assertFalse(AvisoCobranza.objects.exists())

    def test_consulta_y_registro_exigen_tesoreria_incluso_por_url_directa(self):
        self.client.logout()
        for metodo in [self.client.get, self.client.post]:
            self.assertEqual(metodo(self.url).status_code, 302)
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.assertEqual(self.client.post(self.url, self.datos).status_code, 403)
        self.assertFalse(AvisoCobranza.objects.exists())

    def test_jugador_inexistente_y_post_sin_csrf_no_registran(self):
        sin_jugador = reverse("finanzas:cobranza_jugador", query={"jugador": 99999})
        self.assertEqual(self.client.post(sin_jugador, self.datos).status_code, 404)
        estricto = Client(enforce_csrf_checks=True)
        estricto.force_login(self.tesorera)
        self.assertEqual(estricto.post(self.url, self.datos).status_code, 403)
        self.assertFalse(AvisoCobranza.objects.exists())

    def test_mensaje_obligatorio_y_fecha_del_correo(self):
        for mensaje in ("  ", "a" * 301):
            respuesta = self.client.post(self.url, {**self.datos, "detalle": mensaje})
            self.assertIn("detalle", respuesta.context["form"].errors)
        respuesta = self.client.post(self.url, {**self.datos, "medio": "Correo electrónico",
                                               "fecha_aviso": timezone.localdate() - timedelta(days=1)})
        self.assertIn("fecha_aviso", respuesta.context["form"].errors)
        self.assertFalse(AvisoCobranza.objects.exists())

    def test_historial_filtra_medio_y_lectura_y_restringe_el_acceso(self):
        self.client.post(self.url, self.datos)
        url = reverse("finanzas:cobranza_jugador")
        filtros = {"vista": "historial", "medio": "Llamada telefónica", "lectura": "pendiente"}
        self.assertEqual(self.client.get(url, filtros).context["pagina"].paginator.count, 1)
        self.assertEqual(self.client.get(url, {**filtros, "medio": "WhatsApp"}).context["pagina"].paginator.count, 0)
        self.assertEqual(self.client.get(url, {**filtros, "lectura": "leido"}).context["pagina"].paginator.count, 0)
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(url, filtros).status_code, 403)
        self.assertEqual(self.client.get(url, {"q": "Mario"}).status_code, 403)

    def test_restriccion_y_saldo_persisten_al_leer_y_filtrar(self):
        for mes in (1, 2):
            Cuota.objects.create(jugador=self.jugador, periodo=date(2025, mes, 1), monto=15000,
                                 fecha_vencimiento=date(2025, mes, 15))
        self.client.post(self.url, self.datos)
        aviso = AvisoCobranza.objects.get()
        morosidad = reverse("finanzas:morosidad_tesoreria")
        filtrada = self.client.get(morosidad, {"q": "Mario Ejemplo", "orden": "nombre"})
        registro = filtrada.context["morosos"][0]
        self.assertEqual(registro["ultima"], aviso)
        self.assertEqual(registro["telefono"], self.apoderado.telefono)
        vacia = self.client.get(morosidad, {"q": "Ema"})
        self.assertEqual(vacia.context["pagina"].paginator.count, 0)
        self.assertEqual(vacia.context["deuda_total"], 30000)
        self.client.force_login(self.admin)
        self.client.post(reverse("finanzas:marcar_aviso_cobranza_leido", args=[aviso.pk]))
        panel = self.client.get(reverse("panel"))
        self.assertEqual(panel.context["avisos_tesoreria_no_leidos"], 0)
        self.assertTrue(panel.context["restriccion_financiera_menu"])
        self.assertContains(panel, "2 mensualidades vencidas")
