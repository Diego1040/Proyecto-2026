from datetime import date
from decimal import Decimal
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from django.contrib.auth.models import Group
from django.core.management import call_command
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, OperationalError, close_old_connections, transaction
from django.test import Client, TestCase, TransactionTestCase
from django.urls import reverse
from django.utils import timezone

from deportivo.services import jugadores_que_puede_reportar
from finanzas.models import Cuota
from finanzas.views import usuario_puede_pagar_cuota

from .models import Apoderado, ApoderadoJugador, Auditoria, Categoria, Jugador, Usuario
from .services_vinculos import gestionar_vinculo, revision_vinculo
from .views_gestion_jugadores import consulta_jugadores


def rut_ficticio(numero):
    cuerpo = str(numero)
    suma = sum(int(d) * (2 + i % 6) for i, d in enumerate(reversed(cuerpo)))
    resto = 11 - suma % 11
    return f"{cuerpo}-{ {11: '0', 10: 'K'}.get(resto, str(resto)) }"


class GestionApoderadosTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = Usuario.objects.create_user(rut="99999999-9", password="Prueba-local-123")
        cls.admin.groups.add(Group.objects.create(name="Administración"))
        cls.cuenta = Usuario.objects.create_user(rut="11111111-1", password="Prueba-local-123", email="apoderado@example.invalid")
        cls.a = Apoderado.objects.create(
            rut=cls.cuenta.rut, usuario=cls.cuenta, nombres="María", apellidos="Demo Mayor",
            email=cls.cuenta.email, telefono="+56 9 1234 5678",
        )
        cls.b = Apoderado.objects.create(rut="22222222-2", nombres="Patricia", apellidos="Demo Segunda", telefono="+56 9 8765 4321")
        cls.cuenta_desactivada = Usuario.objects.create_user(rut="33333333-3", password="Prueba-local-123", is_active=False)
        cls.c = Apoderado.objects.create(rut=cls.cuenta_desactivada.rut, usuario=cls.cuenta_desactivada, nombres="Persona", apellidos="Demo Inactiva", telefono="+56 9 1111 2222")
        hoy = timezone.localdate()
        cls.j = Jugador.objects.create(rut="44444444-4", nombres="Álex", apellidos="Demo Menor", fecha_nacimiento=date(hoy.year-12, 1, 1), rama="VARONES", estado="ACTIVO")
        cls.otro = Jugador.objects.create(rut="55555555-5", nombres="Alma", apellidos="Demo Menor", fecha_nacimiento=date(hoy.year-10, 1, 1), rama="DAMAS", estado="ACTIVO")
        cls.adulto = Jugador.objects.create(rut="66666666-6", nombres="Adulto", apellidos="Demo", fecha_nacimiento=date(hoy.year-26, 1, 1), rama="VARONES", estado="ACTIVO")

    def setUp(self):
        self.client.force_login(self.admin)
        self.lista = reverse("gestion_apoderados")

    def ruta(self, origen, pk, accion, vinculo=None):
        if vinculo:
            return reverse("gestion_vinculo_existente", args=[origen, pk, accion, vinculo.pk])
        return reverse("gestion_vinculo_nuevo", args=[origen, pk, accion])

    def datos(self, **cambios):
        return {"parentesco": "Madre", "verificado": "on", "principal_actual": "0", "revision": "", **cambios}

    def crear(self, apoderado, jugador, **cambios):
        datos = self.datos(seleccionado=apoderado.pk, **cambios)
        respuesta = self.client.post(self.ruta("jugador", jugador.pk, "crear"), datos)
        self.assertEqual(respuesta.status_code, 302)
        return ApoderadoJugador.objects.get(apoderado=apoderado, jugador=jugador)

    def test_listado_filtros_busqueda_paginacion_y_rutas(self):
        ApoderadoJugador.objects.create(apoderado=self.a, jugador=self.j, parentesco="Madre")
        ApoderadoJugador.objects.create(apoderado=self.b, jugador=self.j, parentesco="Madre", activo=False)
        respuesta = self.client.get(self.lista)
        self.assertEqual((respuesta.context["total"], respuesta.context["activas"], respuesta.context["sin_vinculos"]), (3, 1, 2))
        for texto in ("María Demo", "11.111.111-1", "111111111", "912345678"):
            self.assertEqual([a.pk for a in self.client.get(self.lista, {"q": texto}).context["pagina"]], [self.a.pk], texto)
        self.assertEqual([a.pk for a in self.client.get(self.lista, {"cuenta": "desactivada"}).context["pagina"]], [self.c.pk])
        self.assertEqual([a.pk for a in self.client.get(self.lista, {"vinculacion": "historica"}).context["pagina"]], [self.b.pk])
        self.assertEqual([a.pk for a in self.client.get(self.lista, {"vinculacion": "activa"}).context["pagina"]], [self.a.pk])
        for i in range(12):
            Apoderado.objects.create(rut=rut_ficticio(19001000+i), nombres="Persona", apellidos="Paginación", telefono="+56987654321")
        pagina1 = self.client.get(self.lista).context["pagina"]
        pagina2 = self.client.get(self.lista, {"page": 2}).context["pagina"]
        self.assertEqual((len(pagina1), len(pagina2)), (12, 3))
        self.assertFalse(set(a.pk for a in pagina1) & set(a.pk for a in pagina2))
        volver = self.lista + "?q=Demo&page=2"
        ficha = self.client.get(reverse("detalle_gestion_apoderado", args=[self.a.pk]), {"volver": volver})
        self.assertEqual(ficha.context["volver"], volver)
        self.assertContains(ficha, reverse("detalle_gestion_jugador", args=[self.j.pk]))
        self.assertContains(ficha, "Editar teléfono")

    def test_administracion_y_proteccion_post_csrf(self):
        self.assertFalse(self.admin.is_superuser)
        crear = self.ruta("apoderado", self.a.pk, "crear")
        ficha = reverse("detalle_gestion_apoderado", args=[self.a.pk])
        edicion = reverse("editar_gestion_apoderado", args=[self.a.pk])
        for url in (self.lista, ficha, edicion, crear):
            self.assertEqual(self.client.get(url).status_code, 200)
        self.client.logout()
        for url in (ficha, edicion, crear):
            self.assertEqual(self.client.get(url).status_code, 302)
            self.assertEqual(self.client.post(url).status_code, 302)
        self.client.force_login(self.cuenta)
        for url in (ficha, edicion, crear):
            self.assertEqual(self.client.get(url).status_code, 403)
            self.assertEqual(self.client.post(url).status_code, 403)
        with self.assertRaises(PermissionDenied):
            gestionar_vinculo(usuario=self.cuenta, accion="crear", jugador_id=self.j.pk, apoderado_id=self.a.pk, datos={})
        csrf = Client(enforce_csrf_checks=True)
        csrf.force_login(self.admin)
        self.assertEqual(csrf.post(crear, self.datos(seleccionado=self.j.pk)).status_code, 403)

    def test_busqueda_selectiva_y_vinculacion_desde_ambas_fichas(self):
        ruta = self.ruta("apoderado", self.a.pk, "crear")
        respuesta = self.client.get(ruta, {"q": "Demo", "fragmento": "1"})
        self.assertTemplateUsed(respuesta, "usuarios/gestion_vinculos/contenido.html")
        self.assertEqual({j.pk for j in respuesta.context["resultados"]}, {self.j.pk, self.otro.pk})
        seleccionada = self.client.get(ruta, {"seleccionado": self.j.pk})
        self.assertEqual(seleccionada.context["seleccionado"], self.j)
        self.assertEqual(self.client.post(ruta, self.datos(seleccionado=self.j.pk, puede_gestionar="on")).status_code, 302)
        primero = ApoderadoJugador.objects.get(jugador=self.j, apoderado=self.a)
        self.assertTrue(primero.puede_gestionar)
        self.assertFalse(primero.es_principal)
        segundo = self.crear(self.a, self.otro, es_principal="on")
        self.assertFalse(segundo.puede_gestionar)
        self.assertTrue(segundo.es_principal)
        tercero = self.crear(self.b, self.j, puede_gestionar="on")
        self.assertEqual(self.a.vinculos_jugadores.count(), 2)
        self.assertEqual(self.j.vinculos_apoderados.count(), 2)
        self.assertEqual(Auditoria.objects.filter(accion="CREACION_VINCULO_APODERADO_JUGADOR").count(), 3)
        self.assertContains(self.client.post(ruta, self.datos(seleccionado=self.j.pk)), "Ya existe una relación")
        self.assertEqual(ApoderadoJugador.objects.count(), 3)
        self.assertEqual(consulta_jugadores().get(pk=self.j.pk).estado_acceso, "apoderado_activo")
        self.assertEqual(consulta_jugadores().get(pk=self.otro.pk).estado_acceso, "consulta_apoderado")
        self.assertTrue(tercero.puede_gestionar)
        self.assertEqual(self.j.vinculos_apoderados.filter(activo=True, puede_gestionar=True).count(), 2)

    def test_autocompletado_con_rut_estados_y_limite(self):
        self.crear(self.a, self.j)
        historico = ApoderadoJugador.objects.create(apoderado=self.b, jugador=self.j, parentesco="Madre", activo=False)
        hacia_apoderados = self.ruta("jugador", self.j.pk, "crear")
        hacia_jugadores = self.ruta("apoderado", self.a.pk, "crear")
        for ruta, consultas, esperado, rut_visible in (
            (hacia_apoderados, ("María Demo", "11.111.111-1", "111111111"), self.a, "11.111.111-1"),
            (hacia_jugadores, ("Álex Demo", "44.444.444-4", "444444444"), self.j, "44.444.444-4"),
        ):
            for q in consultas:
                respuesta = self.client.get(ruta, {"q": q, "resultados": 1})
                self.assertTemplateUsed(respuesta, "usuarios/gestion_vinculos/resultados.html")
                self.assertEqual(respuesta.context["resultados"], [esperado])
                self.assertContains(respuesta, "Vínculo activo")
                self.assertContains(respuesta, rut_visible)
                self.assertNotContains(respuesta, esperado.rut)
        respuesta = self.client.get(hacia_apoderados, {"q": "22.222.222-2", "resultados": 1})
        self.assertContains(respuesta, "Vínculo histórico")
        seleccion = self.client.get(hacia_apoderados, {"seleccionado": self.b.pk})
        self.assertContains(seleccion, self.ruta("jugador", self.j.pk, "rehabilitar", historico))
        nuevo = self.client.get(hacia_apoderados, {"seleccionado": self.c.pk})
        self.assertTrue(nuevo.context["form"]["puede_gestionar"].value())
        self.assertFalse(nuevo.context["form"]["verificado"].value())
        for n in range(9):
            Apoderado.objects.create(rut=rut_ficticio(19001000+n), nombres="Persona", apellidos="Demo", telefono="+56987654321")
        respuesta = self.client.get(hacia_apoderados, {"q": "Demo", "resultados": 1})
        self.assertEqual(len(respuesta.context["resultados"]), 8)
        self.assertTrue(respuesta.context["hay_mas"])
        self.client.force_login(self.cuenta)
        self.assertEqual(self.client.get(hacia_apoderados, {"q": "Demo", "resultados": 1}).status_code, 403)

    def test_todo_competidor_menor_y_retorno_acotado(self):
        call_command("cargar_categorias", verbosity=0)
        self.j.categoria_actual = Categoria.objects.get(nombre="Todo Competidor Varones")
        self.j.save(update_fields=["categoria_actual"])
        self.crear(self.a, self.j)
        apoderado = reverse("detalle_gestion_apoderado", args=[self.a.pk])
        jugador = reverse("detalle_gestion_jugador", args=[self.j.pk])
        lista = self.lista + "?q=Demo&page=2"
        inicio = reverse("detalle_gestion_apoderado", args=[self.a.pk], query={"volver": lista})
        ficha = self.client.get(jugador, {"volver": inicio})
        self.assertEqual(ficha.context["volver"], inicio)
        self.assertEqual(ficha.context["url_cruce"], jugador)
        self.assertEqual(ficha.context["vinculos"][0].url_ficha_relacionada, inicio)
        self.assertEqual(self.client.get(ficha.context["vinculos"][0].url_ficha_relacionada).context["volver"], lista)
        lista_jugadores = reverse("gestion_jugadores") + "?q=Demo&page=2"
        inicio_jugador = reverse("detalle_gestion_jugador", args=[self.j.pk], query={"volver": lista_jugadores})
        ficha_apoderado = self.client.get(apoderado, {"volver": inicio_jugador})
        self.assertEqual(ficha_apoderado.context["vinculos"][0].url_ficha_relacionada, inicio_jugador)
        self.assertEqual(self.client.get(inicio_jugador).context["volver"], lista_jugadores)
        respuesta = self.client.get(apoderado, {"volver": ficha.context["url_detalle"]})
        self.assertEqual(respuesta.context["volver"], reverse("detalle_gestion_jugador", args=[self.j.pk], query={"volver": reverse("gestion_jugadores")}))
        self.assertEqual(self.client.get(apoderado, {"volver": "//example.invalid/"}).context["volver"], self.lista)
        adulto = reverse("detalle_gestion_jugador", args=[self.adulto.pk])
        self.assertNotContains(self.client.get(adulto), "Apoderados vinculados")
        ApoderadoJugador.objects.create(apoderado=self.a, jugador=self.adulto, parentesco="Madre", activo=False)
        self.assertContains(self.client.get(adulto), "Histórico (inactivo)")
        self.assertNotContains(self.client.get(adulto), "Vincular apoderado")

    def test_orden_confirmacion_y_presentacion_portal(self):
        self.crear(self.a, self.j, es_principal="on")
        secundario = self.crear(self.b, self.j)
        historico = ApoderadoJugador.objects.create(apoderado=self.c, jugador=self.j, parentesco="Madre", activo=False)
        sin_vinculo = Apoderado.objects.create(rut="12000000-4", nombres="Persona", apellidos="Demo", telefono="+56912345678")
        alta = self.ruta("jugador", self.j.pk, "crear")
        for ruta, parametros in (
            (alta, {"seleccionado": sin_vinculo.pk}),
            (self.ruta("jugador", self.j.pk, "editar", secundario), {}),
            (self.ruta("jugador", self.j.pk, "rehabilitar", historico), {}),
        ):
            respuesta = self.client.get(ruta, parametros)
            self.assertContains(respuesta, "data-gj-sustitucion")
            campos = list(respuesta.context["form"].fields)
            self.assertEqual(campos[campos.index("es_principal") + 1], "confirmar_sustitucion")
        self.assertContains(self.client.get(alta, {"q": "120000004", "resultados": 1}), "12.000.000-4")
        self.j.procedencia = ""
        self.j.save(update_fields=["procedencia"])
        self.client.force_login(self.cuenta)
        portal = self.client.get(reverse("perfil_apoderado"))
        self.assertContains(portal, "44.444.444-4")
        self.assertContains(portal, "<span>Procedencia</span><strong>Sin registrar</strong>", html=True)
        self.j.refresh_from_db()
        self.assertEqual(self.j.rut, "44444444-4")
        self.assertEqual(self.j.procedencia, "")

    def test_principal_sustitucion_controlada_y_restriccion_bd(self):
        principal = self.crear(self.a, self.j, es_principal="on", puede_gestionar="on")
        ruta = self.ruta("jugador", self.j.pk, "crear")
        datos = self.datos(seleccionado=self.b.pk, es_principal="on", principal_actual=str(principal.pk))
        self.assertContains(self.client.post(ruta, datos), "Confirma el cambio")
        datos["confirmar_sustitucion"] = "on"
        self.assertContains(self.client.post(ruta, {**datos, "principal_actual": "0"}), "otro principal activo")
        self.assertEqual(self.client.post(ruta, datos).status_code, 302)
        principal.refresh_from_db()
        nuevo = ApoderadoJugador.objects.get(apoderado=self.b, jugador=self.j)
        self.assertFalse(principal.es_principal)
        self.assertTrue(principal.puede_gestionar)
        self.assertTrue(nuevo.es_principal)
        self.assertFalse(nuevo.puede_gestionar)
        self.assertTrue(Auditoria.objects.filter(accion="CAMBIO_PRINCIPAL_APODERADO_JUGADOR", entidad_id=principal.pk).exists())
        with self.assertRaises(IntegrityError), transaction.atomic():
            ApoderadoJugador.objects.create(apoderado=self.c, jugador=self.j, parentesco="Madre", es_principal=True)

    def test_edicion_baja_rehabilitacion_y_retiro_de_acceso_real(self):
        vinculo = self.crear(self.a, self.j, es_principal="on", puede_gestionar="on")
        self.crear(self.a, self.otro, puede_gestionar="on")
        cuota = Cuota.objects.create(jugador=self.j, periodo=date(timezone.localdate().year, 1, 1), monto=Decimal("10000"), fecha_vencimiento=timezone.localdate())
        self.assertTrue(usuario_puede_pagar_cuota(self.cuenta, cuota))
        self.assertIn(self.j, jugadores_que_puede_reportar(self.cuenta))
        editar = self.ruta("apoderado", self.a.pk, "editar", vinculo)
        datos = {"revision": revision_vinculo(vinculo), "parentesco": "Padre", "es_principal": "on", "principal_actual": "0"}
        self.assertEqual(self.client.post(editar, datos).status_code, 302)
        vinculo.refresh_from_db()
        self.assertEqual(vinculo.parentesco, "Padre")
        self.assertFalse(vinculo.puede_gestionar)
        self.assertFalse(usuario_puede_pagar_cuota(self.cuenta, cuota))
        self.assertNotIn(self.j, jugadores_que_puede_reportar(self.cuenta))
        self.assertIn(self.otro, jugadores_que_puede_reportar(self.cuenta))
        self.assertEqual(consulta_jugadores().get(pk=self.j.pk).estado_acceso, "consulta_apoderado")
        self.assertContains(self.client.post(editar, datos), "El vínculo cambió")
        datos["revision"] = revision_vinculo(vinculo)
        self.assertEqual(self.client.post(editar, datos).status_code, 302)
        self.assertEqual(Auditoria.objects.filter(accion="MODIFICACION_VINCULO_APODERADO_JUGADOR").count(), 1)
        self.assertIn("verificado", self.client.post(editar, {**datos, "puede_gestionar": "on"}).context["form"].errors)
        self.client.force_login(self.cuenta)
        respuesta = self.client.get(reverse("perfil_apoderado"))
        self.assertContains(respuesta, self.j.nombres)
        self.client.force_login(self.admin)
        baja = self.ruta("jugador", self.j.pk, "desvincular", vinculo)
        self.assertEqual(self.client.post(baja, {"revision": revision_vinculo(vinculo), "confirmar_baja": "on"}).status_code, 302)
        vinculo.refresh_from_db()
        self.assertFalse(vinculo.activo)
        self.assertFalse(vinculo.es_principal)
        self.assertTrue(self.a.vinculos_jugadores.get(jugador=self.otro).activo)
        self.cuenta.refresh_from_db()
        self.assertTrue(self.cuenta.is_active)
        self.assertEqual(consulta_jugadores().get(pk=self.j.pk).estado_acceso, "sin_vinculo")
        self.client.force_login(self.cuenta)
        respuesta = self.client.get(reverse("perfil_apoderado"))
        self.assertNotContains(respuesta, self.j.nombres)
        self.assertContains(respuesta, self.otro.nombres)
        self.client.force_login(self.admin)
        rehab = self.ruta("apoderado", self.a.pk, "rehabilitar", vinculo)
        datos = self.datos(revision=revision_vinculo(vinculo), puede_gestionar="on", es_principal="on")
        self.assertIn("verificado", self.client.post(rehab, {**datos, "verificado": ""}).context["form"].errors)
        self.assertEqual(self.client.post(rehab, datos).status_code, 302)
        vinculo.refresh_from_db()
        self.assertTrue(vinculo.activo)
        self.assertTrue(usuario_puede_pagar_cuota(self.cuenta, cuota))
        self.assertIn(self.j, jugadores_que_puede_reportar(self.cuenta))
        self.assertTrue(Auditoria.objects.filter(accion="DESVINCULACION_APODERADO_JUGADOR", entidad_id=vinculo.pk).exists())
        self.assertTrue(Auditoria.objects.filter(accion="REHABILITACION_VINCULO_APODERADO_JUGADOR", entidad_id=vinculo.pk).exists())
        self.assertEqual(self.client.post(baja, {"revision": revision_vinculo(vinculo), "confirmar_baja": "on"}).status_code, 302)
        vinculo.refresh_from_db()
        self.assertTrue(vinculo.puede_gestionar)  # Se conserva como antecedente histórico.
        self.assertFalse(usuario_puede_pagar_cuota(self.cuenta, cuota))
        self.assertNotIn(self.j, jugadores_que_puede_reportar(self.cuenta))
        self.assertIn(self.otro, jugadores_que_puede_reportar(self.cuenta))

    def test_adultos_cuenta_desactivada_y_post_manipulado(self):
        ruta = self.ruta("apoderado", self.a.pk, "crear")
        self.assertEqual(self.client.post(ruta, self.datos(seleccionado=self.adulto.pk)).status_code, 404)
        self.assertEqual(self.client.get(self.ruta("jugador", self.adulto.pk, "crear")).status_code, 404)
        self.assertContains(self.client.post(ruta, self.datos(seleccionado=self.j.pk, verificado="")), "Este campo es obligatorio")
        invalido = self.client.post(ruta, self.datos(seleccionado=self.j.pk, parentesco="Invención"))
        self.assertIn("parentesco", invalido.context["form"].errors)
        self.assertContains(self.client.post(ruta, self.datos(seleccionado=self.j.pk, usuario="1")), "campos no autorizados")
        vinculo = self.crear(self.c, self.j, puede_gestionar="on")
        self.assertEqual(consulta_jugadores().get(pk=self.j.pk).estado_acceso, "vinculo_sin_acceso")
        self.assertEqual(self.client.get(self.ruta("apoderado", self.a.pk, "editar", vinculo)).status_code, 404)
        self.client.force_login(self.cuenta_desactivada)
        self.assertEqual(self.client.get(reverse("finanzas:mis_cuotas")).status_code, 302)
        self.assertEqual(self.client.get(reverse("perfil_apoderado")).status_code, 302)

    def test_edicion_antecedentes_restringida_y_auditoria(self):
        ruta = reverse("editar_gestion_apoderado", args=[self.a.pk]) + "?modal=1"
        datos = {"revision": self.a.updated_at.isoformat(), "telefono": "+56911112222"}
        self.assertContains(self.client.post(ruta, {**datos, "email": "otro@example.invalid"}), "no se pueden editar")
        invalido = self.client.post(ruta, {**datos, "telefono": "123abc"})
        self.assertIn("telefono", invalido.context["form"].errors)
        self.assertEqual(self.client.post(ruta, datos).status_code, 302)
        self.a.refresh_from_db()
        self.assertEqual(self.a.telefono, "+56 9 1111 2222")
        self.assertEqual(self.a.email, self.cuenta.email)
        self.assertContains(self.client.post(ruta, datos), "La ficha cambió")
        auditoria = Auditoria.objects.get(accion="ACTUALIZACION_ANTECEDENTES_APODERADO")
        self.assertEqual(auditoria.detalle, {"campos_actualizados": ["telefono"]})
        datos = {"revision": self.b.updated_at.isoformat(), "telefono": "987654321", "nombres": "Patricia Elena", "apellidos": self.b.apellidos}
        self.assertEqual(self.client.post(reverse("editar_gestion_apoderado", args=[self.b.pk]), datos).status_code, 302)
        self.b.refresh_from_db()
        self.assertEqual(self.b.nombres, "Patricia Elena")


class ConcurrenciaVinculosTest(TransactionTestCase):
    def test_dos_solicitudes_simultaneas_no_crean_dos_principales(self):
        admin = Usuario.objects.create_user(rut="99999999-9")
        admin.groups.add(Group.objects.create(name="Administración"))
        jugador = Jugador.objects.create(rut="44444444-4", nombres="Menor", apellidos="Demo", fecha_nacimiento=date(timezone.localdate().year-10, 1, 1), rama="VARONES")
        apoderados = [
            Apoderado.objects.create(rut=rut, nombres="Persona", apellidos="Demo", telefono="+56912345678")
            for rut in ("11111111-1", "22222222-2")
        ]
        barrera = Barrier(2)

        def operar(apoderado_id):
            close_old_connections()
            try:
                usuario = Usuario.objects.get(pk=admin.pk)
                barrera.wait(timeout=5)
                gestionar_vinculo(
                    usuario=usuario, accion="crear", jugador_id=jugador.pk, apoderado_id=apoderado_id,
                    datos={"parentesco": "Madre", "verificado": True, "es_principal": True, "principal_actual": 0},
                )
                return "creado"
            except (ValidationError, OperationalError):
                return "rechazado"
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as ejecutor:
            resultados = list(ejecutor.map(operar, [a.pk for a in apoderados]))
        self.assertCountEqual(resultados, ["creado", "rechazado"])
        self.assertEqual(ApoderadoJugador.objects.filter(jugador=jugador, activo=True, es_principal=True).count(), 1)
