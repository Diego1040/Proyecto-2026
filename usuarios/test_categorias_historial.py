from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from threading import Barrier
from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import connections
from django.test import Client, TestCase, TransactionTestCase
from django.urls import reverse
from django.utils import timezone

from .models import Auditoria, Categoria, HistorialCategoria, Jugador, Usuario
from .services import asignar_categoria_automatica, cambiar_categoria_manual, destinos_excepcion_categoria, reglas_excepcion_categoria, tiene_excepcion_manual


class CategoriasHistorialTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("cargar_categorias", verbosity=0)
        cls.admin = Usuario.objects.create_user(rut="22222222-2")
        cls.admin.groups.add(Group.objects.create(name="Administración"))
        cls.otro = Usuario.objects.create_user(rut="11111111-1", is_staff=True, is_superuser=True)
        cls.j = Jugador.objects.create(nombres="María José", apellidos="Soto Lagos", rut="12345678-5",
            estado="ACTIVO", rama="DAMAS", fecha_nacimiento=date(timezone.localdate().year-11, 1, 1))
        cls.natural = asignar_categoria_automatica(cls.j)
        cls.siguiente = Categoria.objects.get(nombre="U13 Damas")
        cls.lejana = Categoria.objects.get(nombre="U17 Damas")

    def setUp(self):
        self.client.force_login(self.admin)
        self.ficha = reverse("detalle_categoria_jugador", args=[self.j.pk])
        self.listado = reverse("categorias_jugadores")
        self.historial = reverse("historial_categorias")
        self.ascenso = reverse("cambio_categoria_jugador", args=[self.j.pk, "ascender"])
        self.restaurar = reverse("cambio_categoria_jugador", args=[self.j.pk, "restaurar"])

    def cambio(self, destino):
        cambiar_categoria_manual(self.j, destino, self.admin, "Evaluación técnica")

    def evento(self, tipo, **campos):
        return HistorialCategoria.objects.create(jugador=self.j, categoria_anterior=self.lejana,
            categoria_nueva=self.natural, tipo_cambio=tipo, **campos)

    def test_filtros_estado_fechas_y_motivo_minimo(self):
        datos = {"motivo": " 123456789 ", "categoria_id": self.siguiente.pk,
                 "revision": self.j.historial_categorias.latest("pk").pk}
        self.assertIn("motivo", self.client.post(self.ascenso, datos).context["form"].errors)
        with self.assertRaises(ValidationError):
            cambiar_categoria_manual(self.j, self.siguiente, self.admin, datos["motivo"])
        self.cambio(self.siguiente)
        self.assertContains(self.client.get(self.ficha), "Evaluación técnica")
        self.j.estado = "INACTIVO"
        self.j.save(update_fields=["estado"])
        for ruta in (self.listado, self.historial):
            self.assertNotContains(self.client.get(ruta, {"estado":"ACTIVO"}), "María José")
            self.assertContains(self.client.get(ruta, {"estado":"INACTIVO"}), "María José")
        futuro = timezone.localdate() + timedelta(days=1)
        for campo in ("desde", "hasta"):
            self.assertIn(campo, self.client.get(self.historial, {campo: futuro}).context["form"].errors)

    def test_solicitudes_no_aprobadas_no_admiten_ascensos_por_post(self):
        from .models import SolicitudInscripcion
        solicitud = SolicitudInscripcion.objects.create(jugador=self.j, procedencia="INDEPENDIENTE")
        for estado in ("PENDIENTE", "EN_REVISION", "RECHAZADA"):
            solicitud.estado = estado
            solicitud.save(update_fields=["estado"])
            self.assertNotContains(self.client.get(self.listado), "María José")
            self.assertNotContains(self.client.get(self.ficha), self.ascenso)
            self.assertEqual(self.client.post(self.ascenso, {"categoria_id": self.siguiente.pk,
                "motivo":"Cambio de prueba","revision":self.j.historial_categorias.latest("pk").pk}).status_code, 302)
            with self.assertRaises(ValidationError):
                self.cambio(self.siguiente)
        self.assertEqual(self.j.historial_categorias.count(), 1)

    def test_cambio_de_temporada_respeta_rama_al_salir_de_mixta(self):
        from .services import categoria_natural
        temporada = timezone.localdate().year
        call_command("cargar_categorias", temporada=temporada + 1, verbosity=0)
        for rama, nombre in (("DAMAS", "U13 Damas"), ("VARONES", "U13 Varones")):
            self.j.rama = rama
            self.assertEqual(categoria_natural(self.j, temporada).nombre, "U11 Mixto")
            self.assertEqual(categoria_natural(self.j, temporada + 1).nombre, nombre)

    def preparar_traslado(self):
        from deportivo.models import Asistencia, Entrenamiento, Nomina, NominaJugador, PerfilEntrenador
        from .models import AlertaSalud
        entrenador = Usuario.objects.create_user(rut="33333333-3")
        entrenador.groups.add(Group.objects.get_or_create(name="Entrenador")[0])
        PerfilEntrenador.objects.create(usuario=entrenador).categorias.add(self.natural)
        hoy = timezone.localdate()
        sesion = Entrenamiento.objects.create(categoria=self.natural, nombre="Práctica", fecha=hoy, duracion=60, creado_por=entrenador)
        asistencia = Asistencia.objects.create(entrenamiento=sesion, jugador=self.j, registrado_por=entrenador)
        nomina = Nomina.objects.create(categoria=self.natural, fecha=hoy, titulo="Partido", creado_por=entrenador)
        integrante = NominaJugador.objects.create(nomina=nomina, jugador=self.j)
        AlertaSalud.objects.create(jugador=self.j, categoria="RESPIRATORIA", subcategoria="ASMA",
                                   tipo="Asma", descripcion="Indicación privada vigente")
        self.client.force_login(entrenador)
        url = reverse("deportivo:tomar_asistencia", args=[sesion.pk])
        self.assertContains(self.client.get(url), "Indicación privada vigente")
        self.cambio(self.siguiente)
        return url, asistencia, integrante

    def test_traslado_cambia_candidatos_y_preserva_registros(self):
        from deportivo.models import Asistencia, NominaJugador
        from deportivo.services import candidatos_nomina
        _, asistencia, integrante = self.preparar_traslado()
        self.assertNotIn(self.j.pk, [c["jugador"].pk for c in candidatos_nomina(self.natural)])
        self.assertIn(self.j.pk, [c["jugador"].pk for c in candidatos_nomina(self.siguiente) if c["disponible"]])
        self.assertTrue(Asistencia.objects.filter(pk=asistencia.pk, entrenamiento__categoria=self.natural).exists())
        self.assertTrue(NominaJugador.objects.filter(pk=integrante.pk, nomina__categoria=self.natural).exists())

    def test_entrenador_anterior_sin_acceso_a_indicacion_actual(self):
        url, _, _ = self.preparar_traslado()
        self.assertFalse("Indicación privada vigente" in self.client.get(url).content.decode(),
                         "Asistencia muestra la indicación de salud actual tras el traslado.")

    def test_reglas_por_tramo_rama_estado_y_categoria_activa(self):
        otra_rama = Categoria.objects.get(nombre="U13 Varones")
        for destino in (otra_rama, self.lejana, self.natural, Categoria.objects.get(nombre="U9 Mixto")):
            with self.subTest(destino=destino), self.assertRaises(ValidationError):
                self.cambio(destino)
        for estado in ("PENDIENTE", "INACTIVO"):
            self.j.estado = estado
            self.j.save(update_fields=["estado"])
            if estado == "INACTIVO":
                self.assertContains(self.client.get(self.listado), "María José")
            else:
                self.assertNotContains(self.client.get(self.listado), "María José")
            self.assertNotContains(self.client.get(self.ficha), self.ascenso)
            with self.assertRaises(ValidationError):
                self.cambio(self.siguiente)
        self.j.estado = "ACTIVO"
        self.j.save(update_fields=["estado"])
        self.siguiente.activa = False
        self.siguiente.save()
        self.assertEqual(destinos_excepcion_categoria(self.j, reglas_excepcion_categoria()), [])

    def test_excepcion_acumulativa_denegada_y_restauracion_auditada(self):
        self.cambio(self.siguiente)
        with self.assertRaises(ValidationError):
            self.cambio(Categoria.objects.get(nombre="U15 Damas"))
        with self.assertRaises(ValidationError):
            cambiar_categoria_manual(self.j, self.natural, self.admin, "  ")
        self.cambio(self.natural)
        evento = self.j.historial_categorias.latest("pk")
        self.assertEqual((evento.tipo_cambio, evento.cambiado_por, evento.motivo), ("RESTAURACION", self.admin, "Evaluación técnica"))
        self.assertEqual(Auditoria.objects.get(accion="CATEGORIA_VUELVE_A_NATURAL").detalle["historial_id"], evento.pk)
        self.assertFalse(tiene_excepcion_manual(self.j))
        self.assertNotContains(self.client.get(self.ficha), self.restaurar)
        self.assertContains(self.client.get(self.historial, {"tipo":"RESTAURACION"}), "1 cambio registrado")

    def test_excepcion_historica_conservada_y_restaurable_incluso_inactivo(self):
        self.j.categoria_actual = self.lejana
        self.j.estado = "INACTIVO"
        self.j.save()
        antiguo = HistorialCategoria.objects.create(jugador=self.j, categoria_anterior=self.natural,
            categoria_nueva=self.lejana, tipo_cambio="EXCEPCION_MANUAL", motivo="Histórico", cambiado_por=self.admin)
        detalle = self.client.get(self.ficha)
        self.assertContains(detalle, "Revisar excepción histórica")
        self.assertContains(detalle, self.restaurar)
        self.assertNotContains(detalle, self.ascenso)
        self.cambio(self.natural)
        antiguo.refresh_from_db()
        self.assertEqual((antiguo.tipo_cambio, antiguo.categoria_nueva), ("EXCEPCION_MANUAL", self.lejana))

    def test_revision_protege_reintento_y_formulario_antiguo_tras_un_ciclo(self):
        datos = {"categoria_id": self.siguiente.pk, "motivo": "Ascenso deportivo", "revision": self.j.historial_categorias.latest("pk").pk}
        for intento in range(2):
            self.assertEqual(self.client.post(self.ascenso, datos).status_code, 302)
        self.assertEqual(self.j.historial_categorias.filter(tipo_cambio="EXCEPCION_MANUAL").count(), 1)
        self.cambio(self.natural)
        self.assertContains(self.client.post(self.ascenso, datos), "cambió desde que abriste")
        self.assertEqual(self.j.historial_categorias.count(), 3)

    def test_rut_nombres_retorno_y_termino_de_tramos(self):
        for q in ("12.345.678-5","12345678-5","123456785","María Lagos"):
            self.assertContains(self.client.get(self.listado, {"q":q}), "María José")
            self.assertContains(self.client.get(self.historial, {"q":q}), "1 cambio registrado")
        filtrado = reverse("categorias_jugadores", query={"rama":"DAMAS","page":2})
        self.assertEqual(self.client.get(self.ficha, {"volver":filtrado}).context["volver"],filtrado)
        self.assertEqual(self.client.get(self.ficha, {"volver":"https://example.invalid"}).context["volver"],self.listado)
        self.j.fecha_nacimiento = date(1999, 1, 1)
        self.j.rama = "VARONES"
        self.j.save()
        asignar_categoria_automatica(self.j)
        self.assertContains(self.client.get(self.ficha), "Todo Competidor Varones")
        self.assertNotContains(self.client.get(self.ficha), self.ascenso)

    def test_permisos_de_todas_las_pantallas_y_escritura(self):
        rutas = [self.listado, self.ficha, self.ascenso, self.restaurar, self.historial,
            reverse("historial_categoria_jugador", args=[self.j.pk]),
            reverse("detalle_cambio_categoria", args=[self.j.historial_categorias.latest("pk").pk])]
        self.client.logout()
        for ruta in rutas:
            self.assertIn(reverse("login"), self.client.get(ruta).url)
        self.client.force_login(self.otro)
        for ruta in rutas:
            self.assertRedirects(self.client.get(ruta),reverse("panel"),fetch_redirect_response=False)
        self.client.post(self.ascenso, {"categoria_id":self.siguiente.pk,"motivo":"Texto","revision":1})
        self.assertEqual(self.j.historial_categorias.count(),1)
        with self.assertRaises(ValidationError):
            cambiar_categoria_manual(self.j,self.siguiente,self.otro,"Texto")

    def test_paginacion_filtros_y_aislamiento_del_historial_individual(self):
        for i in range(18):
            numero = 41000000+i
            dv = -sum(int(d)*(2+k%6) for k,d in enumerate(reversed(str(numero)))) % 11
            otro = Jugador.objects.create(rut=f"{numero}-{'0123456789K'[dv]}", nombres="Equipo", apellidos=str(i),
                fecha_nacimiento=self.j.fecha_nacimiento,rama="DAMAS",estado="ACTIVO",categoria_actual=self.natural)
            HistorialCategoria.objects.create(jugador=otro,categoria_nueva=self.natural,tipo_cambio="AUTOMATICO")
        self.cambio(self.siguiente)
        for ruta in (self.listado,self.historial):
            p1 = self.client.get(ruta, {"rama":"DAMAS"})
            p2 = self.client.get(ruta, {"rama":"DAMAS","page":2})
            self.assertEqual(len(p1.context["pagina"]),15)
            self.assertFalse({x.pk for x in p1.context["pagina"]} & {x.pk for x in p2.context["pagina"]})
        hoy = timezone.localdate()
        filtros = {"origen":self.natural.pk,"destino":self.siguiente.pk,"tipo":"EXCEPCION_MANUAL",
                   "desde":hoy.isoformat(),"hasta":hoy.isoformat()}
        self.assertContains(self.client.get(self.historial,filtros), "1 cambio registrado")
        for cambios in ({"destino":self.lejana.pk},{"desde":hoy-timedelta(days=2),"hasta":hoy-timedelta(days=1)}):
            self.assertContains(self.client.get(self.historial,{**filtros,**cambios}), "0 cambios registrados")
        self.assertContains(self.client.get(self.historial,{"desde":"2026-06-01","hasta":"2026-05-01"}),"posterior al inicio")
        propio = self.client.get(reverse("historial_categoria_jugador",args=[self.j.pk]))
        self.assertContains(propio,"2 cambios registrados")
        self.assertNotContains(propio,"Equipo")

    def test_auditoria_historica_exige_coincidencia_unica_sin_reescritura(self):
        antiguo = self.evento("AUTOMATICO", cambiado_por=self.admin,motivo="Por edad")
        consulta = {"tipo":"RESTAURACION"}
        self.assertContains(self.client.get(self.historial,consulta),"0 cambios registrados")
        detalle = {"categoria_anterior":self.lejana.nombre,"categoria_nueva":self.natural.nombre,"motivo":"Por edad"}
        auditoria = Auditoria.objects.create(usuario=self.admin,accion="CATEGORIA_VUELVE_A_NATURAL",entidad="Jugador",
            entidad_id=self.j.pk,detalle=detalle)
        self.assertContains(self.client.get(self.historial,consulta),"1 cambio registrado")
        self.assertContains(self.client.get(reverse("detalle_cambio_categoria",args=[antiguo.pk])),"auditoría confirma")
        antiguo.refresh_from_db()
        self.assertEqual(antiguo.tipo_cambio,"AUTOMATICO")
        previo = self.evento("AUTOMATICO", cambiado_por=self.admin,motivo="Por edad")
        HistorialCategoria.objects.filter(pk=previo.pk).update(fecha=antiguo.fecha)
        self.assertContains(self.client.get(self.historial,consulta),"0 cambios registrados")
        self.assertContains(self.client.get(self.historial,{"tipo":"SIN_CONFIRMAR"}),"2 cambios registrados")


class ReintentoConcurrenteCategoriaTest(TransactionTestCase):
    def test_dos_envios_del_mismo_ascenso_solo_permiten_un_movimiento(self):
        call_command("cargar_categorias", verbosity=0)
        admin = Usuario.objects.create_user(rut="22222222-2")
        admin.groups.add(Group.objects.get_or_create(name="Administración")[0])
        jugador = Jugador.objects.create(rut="12345678-5", nombres="Ana", apellidos="Soto",
            estado="ACTIVO", rama="DAMAS", fecha_nacimiento=date(timezone.localdate().year-11, 1, 1))
        asignar_categoria_automatica(jugador)
        destino = Categoria.objects.get(nombre="U13 Damas")
        ruta = reverse("cambio_categoria_jugador", args=[jugador.pk, "ascender"])
        datos = {"revision": jugador.historial_categorias.latest("pk").pk, "categoria_id": destino.pk,
                 "motivo": "Evaluación deportiva"}
        clientes = [Client(), Client()]
        for cliente in clientes:
            cliente.force_login(admin)
        inicio = Barrier(2)

        def enviar(cliente):
            try:
                inicio.wait(timeout=10)
                return cliente.post(ruta, datos).status_code
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as equipo:
            for estado in equipo.map(enviar, clientes):
                self.assertIn(estado, (200, 302))
        # Un conflicto transitorio de SQLite permite reintentar el formulario original.
        self.assertEqual(clientes[0].post(ruta, datos).status_code, 302)
        jugador.refresh_from_db()
        self.assertEqual(jugador.categoria_actual, destino)
        self.assertEqual(jugador.historial_categorias.filter(tipo_cambio="EXCEPCION_MANUAL").count(), 1)
