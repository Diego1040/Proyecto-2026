from datetime import date
from unittest.mock import patch

from django.contrib.auth.models import Group, Permission
from django.core.management import call_command
from django.test import Client, TestCase
from django.urls import reverse

from .importacion_jugadores import importar_archivo_jugadores
from .models import Apoderado, ApoderadoJugador, Auditoria, Categoria, Jugador, SolicitudInscripcion, Usuario
from .services import obtener_categoria_automatica
from .test_importacion_jugadores import fila_base, libro_xlsx


REFERENCIA = date(2026, 12, 18)


class GestionJugadoresTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("cargar_categorias", temporada=2026, verbosity=0)
        cls.admin = Usuario.objects.create_user(rut="99999999-9", password="Prueba-local-123")
        cls.admin.groups.add(Group.objects.create(name="Administración"))
        cls.tc = Categoria.objects.get(nombre="Todo Competidor Varones")
        cls.menor = Jugador.objects.create(
            rut="11111111-1", nombres="Álex", apellidos="Demo Menor",
            fecha_nacimiento=date(2008, 12, 31), rama="VARONES",
            categoria_actual=cls.tc, estado="ACTIVO",
            telefono_contacto_apoderado_importado="+56 9 1234 5678",
        )
        cls.cuenta = Usuario.objects.create_user(rut="22222222-2", password="Prueba-local-123")
        cls.adulto = Jugador.objects.create(
            rut=cls.cuenta.rut, nombres="Bruno", apellidos="Demo Adulto",
            fecha_nacimiento=date(2000, 1, 1), rama="VARONES", categoria_actual=cls.tc,
            estado="INACTIVO", usuario=cls.cuenta, telefono="+56 9 8765 4321",
        )

    def setUp(self):
        reloj = patch("usuarios.views_gestion_jugadores.timezone.localdate", return_value=REFERENCIA)
        reloj.start()
        self.addCleanup(reloj.stop)
        self.client.force_login(self.admin)
        self.lista = reverse("gestion_jugadores")
        self.ficha = reverse("detalle_gestion_jugador", args=[self.menor.pk])
        self.edicion = reverse("editar_gestion_jugador", args=[self.menor.pk])

    def filas(self, **filtros):
        respuesta = self.client.get(self.lista, filtros)
        self.assertEqual(respuesta.status_code, 200)
        return {j.pk: j.estado_acceso for j in respuesta.context["pagina"]}

    def datos(self, **cambios):
        self.menor.refresh_from_db()
        return {
            "revision": self.menor.updated_at.isoformat(), "nombres": self.menor.nombres,
            "apellidos": self.menor.apellidos,
            "telefono_contacto_apoderado_importado": self.menor.telefono_contacto_apoderado_importado,
            **cambios,
        }

    def apoderado(self, rut, *, activo=True, gestion=True, vinculo_activo=True, password="Prueba-local-123"):
        usuario = Usuario.objects.create_user(rut=rut, password=password, is_active=activo)
        apoderado = Apoderado.objects.create(
            usuario=usuario, rut=rut, nombres="Persona", apellidos="Demo",
            telefono="+56 9 4444 5678",
        )
        return ApoderadoJugador.objects.create(
            apoderado=apoderado, jugador=self.menor, parentesco="Madre",
            activo=vinculo_activo, puede_gestionar=gestion,
        )

    def test_acceso_administrativo_y_rechazo_directo(self):
        self.assertFalse(self.admin.is_superuser)
        self.assertContains(self.client.get(reverse("panel")), self.lista)
        for ruta in (self.lista, self.ficha, self.edicion):
            self.assertEqual(self.client.get(ruta).status_code, 200)
        self.assertEqual(self.client.get(reverse("detalle_gestion_jugador", args=[99999])).status_code, 404)
        self.client.logout()
        for ruta in (self.lista, self.ficha, self.edicion):
            self.assertEqual(self.client.get(ruta).status_code, 302)
            self.assertEqual(self.client.post(ruta).status_code, 302)
        otro = Usuario.objects.create_user(rut="33333333-3", is_staff=True, is_superuser=True)
        self.client.force_login(otro)
        for grupo in ("Tesorería", "Entrenador", "Apoderado"):
            otro.groups.set([Group.objects.get_or_create(name=grupo)[0]])
            for ruta in (self.lista, self.ficha, self.edicion):
                self.assertEqual(self.client.get(ruta).status_code, 403)
                self.assertEqual(self.client.post(ruta).status_code, 403)
        csrf = Client(enforce_csrf_checks=True)
        csrf.force_login(self.admin)
        self.assertEqual(csrf.post(self.edicion, self.datos()).status_code, 403)

    def test_indicadores_edad_y_estados_independientes(self):
        respuesta = self.client.get(self.lista)
        self.assertEqual((respuesta.context["total"], respuesta.context["activos"], respuesta.context["sin_acceso"]), (2, 1, 1))
        self.assertEqual(self.filas(), {self.menor.pk: "sin_vinculo", self.adulto.pk: "activa"})
        self.assertEqual(self.filas(categoria=self.tc.pk, edad="menor", estado="ACTIVO", acceso="sin_habilitar"), {self.menor.pk: "sin_vinculo"})
        self.assertEqual(self.filas(edad="adulto", estado="INACTIVO", acceso="habilitado"), {self.adulto.pk: "activa"})
        self.assertEqual(self.menor.edad, 17)
        self.assertEqual(obtener_categoria_automatica(
            self.menor.fecha_nacimiento, self.menor.rama, temporada=2026, fecha_referencia=REFERENCIA,
        ), self.tc)
        self.assertContains(self.client.get(self.ficha), "Teléfono de contacto del apoderado importado")
        self.assertContains(self.client.get(self.ficha), "+56 9 1234 5678")
        self.cuenta.is_active = False
        self.cuenta.save()
        self.assertEqual(self.filas(edad="adulto", acceso="desactivada"), {self.adulto.pk: "desactivada"})
        self.cuenta.set_unusable_password()
        self.cuenta.activado_en = None
        self.cuenta.save()
        self.assertEqual(self.filas(edad="adulto", acceso="pendiente"), {self.adulto.pk: "pendiente"})
        self.cuenta.is_active = True
        self.cuenta.save()
        self.assertEqual(self.filas(edad="adulto", acceso="sin_credenciales"), {self.adulto.pk: "sin_credenciales"})
        self.adulto.usuario = None
        self.adulto.save()
        self.assertEqual(self.filas(edad="adulto", acceso="sin_cuenta"), {self.adulto.pk: "sin_cuenta"})

    def test_opciones_acceso_dependen_del_grupo_y_validan_url(self):
        general = {"", "habilitado", "sin_habilitar"}
        for edad, especificos in (
            ("", set()),
            ("menor", {"sin_vinculo", "vinculo_sin_acceso", "apoderado_activo", "consulta_apoderado"}),
            ("adulto", {"sin_cuenta", "pendiente", "activa", "desactivada", "sin_credenciales"}),
        ):
            respuesta = self.client.get(self.lista, {"edad": edad})
            self.assertEqual(set(dict(respuesta.context["form"].fields["acceso"].choices)), general | especificos)
            self.assertContains(respuesta, "Grupo de edad")
            self.assertContains(respuesta, 'id="gj-opciones-acceso"')
            self.assertContains(respuesta, "data-gj-rut")
        self.assertEqual(self.filas(edad="menor", acceso="activa"), {self.menor.pk: "sin_vinculo"})
        self.assertEqual(self.filas(edad="adulto", acceso="sin_vinculo"), {self.adulto.pk: "activa"})
        self.assertEqual(self.filas(acceso="activa"), self.filas())
        respuesta = self.client.get(self.lista, {"edad": "menor", "acceso": "desconocido"})
        self.assertIn("acceso", respuesta.context["form"].errors)
        self.assertEqual(self.filas(edad="menor", acceso="sin_vinculo"), {self.menor.pk: "sin_vinculo"})

    def test_vinculos_activos_historicos_y_permisos(self):
        self.apoderado("33333333-3", vinculo_activo=False)
        self.assertEqual(self.filas()[self.menor.pk], "sin_vinculo")
        self.apoderado("44444444-4", activo=False)
        self.assertEqual(self.filas()[self.menor.pk], "vinculo_sin_acceso")
        self.apoderado("77777777-7", password=None)
        self.assertEqual(self.filas()[self.menor.pk], "vinculo_sin_acceso")
        self.apoderado("55555555-5", gestion=False)
        self.assertEqual(self.filas()[self.menor.pk], "consulta_apoderado")
        self.apoderado("66666666-6")
        self.assertEqual(self.filas()[self.menor.pk], "apoderado_activo")
        self.assertEqual(self.filas(q="44445678"), {self.menor.pk: "apoderado_activo"})
        respuesta = self.client.get(self.ficha)
        self.assertContains(respuesta, "Histórico (inactivo)")
        self.assertContains(respuesta, "Teléfono del apoderado registrado")
        self.assertContains(respuesta, "Autorización de gestión")
        self.assertContains(respuesta, "Cuenta desactivada")

    def test_busqueda_paginada_y_regreso(self):
        for consulta in ("Álex Demo Menor", "11.111.111-1", "111111", "912345678", "+56 9 1234 5678"):
            self.assertEqual(self.filas(q=consulta), {self.menor.pk: "sin_vinculo"}, consulta)
        self.assertEqual(self.filas(q="987654321"), {self.adulto.pk: "activa"})
        for n in range(12):
            cuerpo = str(12000000 + n)
            suma = sum(int(d) * (2 + i % 6) for i, d in enumerate(reversed(cuerpo)))
            dv = {11: "0", 10: "K"}.get(11 - suma % 11, str(11 - suma % 11))
            Jugador.objects.create(rut=f"{cuerpo}-{dv}", nombres="Persona", apellidos="Demo",
                                   fecha_nacimiento=date(2010, 1, 1), rama="VARONES")
        primera = self.client.get(self.lista).context["pagina"]
        segunda = self.client.get(self.lista, {"page": 2}).context["pagina"]
        self.assertEqual((len(primera), len(segunda)), (12, 2))
        self.assertFalse(set(j.pk for j in primera) & set(j.pk for j in segunda))
        regreso = self.lista + "?q=Demo&edad=menor&page=2"
        ficha = self.client.get(self.ficha, {"volver": regreso})
        self.assertEqual(ficha.context["volver"], regreso)
        self.assertEqual(self.client.get(self.ficha, {"volver": "https://example.invalid/"}).context["volver"], self.lista)
        self.assertContains(ficha, reverse("detalle_categoria_jugador", args=[self.menor.pk]))
        self.assertNotContains(ficha, reverse("inactividad_jugador", args=[self.menor.pk]))
        self.admin.user_permissions.add(Permission.objects.get(codename="view_periodoinactividad"))
        ficha = self.client.get(self.ficha, {"volver": regreso})
        self.assertContains(ficha, reverse("inactividad_jugador", args=[self.menor.pk]))
        categoria = self.client.get(reverse("detalle_categoria_jugador", args=[self.menor.pk]), {"volver": ficha.context["url_detalle"]})
        self.assertContains(categoria, "Volver a la ficha")

    def test_edicion_auditada_y_validaciones(self):
        datos = self.datos(nombres="Álex José", telefono_contacto_apoderado_importado="912345679")
        respuesta = self.client.post(self.edicion, datos)
        self.assertEqual(respuesta.status_code, 302)
        self.menor.refresh_from_db()
        self.assertEqual((self.menor.nombres, self.menor.telefono_contacto_apoderado_importado), ("Álex José", "+56 9 1234 5679"))
        auditoria = Auditoria.objects.get(accion="ACTUALIZACION_ANTECEDENTES_JUGADOR")
        self.assertEqual((auditoria.usuario, auditoria.entidad_id), (self.admin, self.menor.pk))
        self.assertEqual(set(auditoria.detalle["campos_actualizados"]), {"nombres", "telefono_contacto_apoderado_importado"})
        self.assertContains(self.client.post(self.edicion, datos), "La ficha cambió")
        invalida = self.client.post(self.edicion, self.datos(nombres="123", telefono_contacto_apoderado_importado="123"))
        self.assertIn("nombres", invalida.context["form"].errors)
        self.assertIn("telefono_contacto_apoderado_importado", invalida.context["form"].errors)
        for campo in ("rut", "fecha_nacimiento", "rama", "categoria_actual", "estado", "usuario", "puede_gestionar", "telefono"):
            self.assertContains(self.client.post(self.edicion, self.datos(**{campo: "1"})), "no se pueden editar")
        self.assertEqual(Auditoria.objects.filter(accion=auditoria.accion).count(), 1)
        self.menor.refresh_from_db()
        self.assertEqual(self.menor.nombres, "Álex José")
        self.assertEqual(self.menor.estado, "ACTIVO")
        self.assertFalse(self.menor.usuario_id)
        self.assertEqual(self.client.post(self.edicion, self.datos()).status_code, 302)
        self.assertEqual(Auditoria.objects.filter(accion=auditoria.accion).count(), 1)

    def test_edicion_adulto_con_cuenta_no_modifica_identidad(self):
        url = reverse("editar_gestion_jugador", args=[self.adulto.pk])
        respuesta = self.client.get(url)
        self.assertNotIn("nombres", respuesta.context["form"].fields)
        datos = {"revision": self.adulto.updated_at.isoformat(), "telefono": "+56 9 7777 1234"}
        self.assertContains(self.client.post(url, {**datos, "nombres": "Alterado"}), "no se pueden editar")
        self.assertEqual(self.client.post(url, datos).status_code, 302)
        self.adulto.refresh_from_db()
        self.cuenta.refresh_from_db()
        self.assertEqual(self.adulto.telefono, "+56 9 7777 1234")
        self.assertEqual(self.adulto.nombres, "Bruno")
        self.assertEqual(self.adulto.usuario_id, self.cuenta.pk)

    def test_modal_reutiliza_formulario_y_conserva_errores(self):
        ficha = self.client.get(self.ficha)
        self.assertContains(ficha, 'data-gj-modal')
        self.assertContains(ficha, 'data-telefono="cl-estricto"')
        self.assertContains(ficha, "Editar antecedentes")
        self.assertContains(ficha, "Solicitud de inscripción")
        self.assertContains(ficha, "Sin solicitud asociada")
        SolicitudInscripcion.objects.create(
            jugador=self.menor, procedencia=Jugador.Procedencia.INDEPENDIENTE,
            estado=SolicitudInscripcion.Estado.APROBADA,
        )
        self.assertContains(self.client.get(self.ficha), "Con solicitud asociada · Aprobada")
        adulto = self.client.get(reverse("detalle_gestion_jugador", args=[self.adulto.pk]))
        self.assertContains(adulto, "Editar teléfono")
        self.assertContains(adulto, 'data-telefono="cl-estricto"')
        self.assertNotIn("nombres", adulto.context["form"].fields)
        for telefono in ("+56 9 1234 56789", "+56 9 ABCD 5678"):
            respuesta = self.client.post(reverse("editar_gestion_jugador", args=[self.adulto.pk]) + "?modal=1", {
                "revision": self.adulto.updated_at.isoformat(), "telefono": telefono,
            })
            self.assertIn("telefono", respuesta.context["form"].errors)
            respuesta = self.client.post(self.edicion + "?modal=1", self.datos(telefono_contacto_apoderado_importado=telefono))
            self.assertIn("telefono_contacto_apoderado_importado", respuesta.context["form"].errors)
        url = self.edicion + "?modal=1"
        datos = self.datos(telefono_contacto_apoderado_importado="abc")
        respuesta = self.client.post(url, datos)
        self.assertTemplateUsed(respuesta, "usuarios/gestion_jugadores/detalle.html")
        self.assertContains(respuesta, "data-gj-autoabrir")
        self.assertIn("telefono_contacto_apoderado_importado", respuesta.context["form"].errors)
        self.assertFalse(Auditoria.objects.filter(accion="ACTUALIZACION_ANTECEDENTES_JUGADOR").exists())
        datos = self.datos(telefono_contacto_apoderado_importado="")
        self.assertEqual(self.client.post(url, datos).status_code, 302)
        self.menor.refresh_from_db()
        self.assertEqual(self.menor.telefono_contacto_apoderado_importado, "")
        self.assertEqual(Auditoria.objects.filter(accion="ACTUALIZACION_ANTECEDENTES_JUGADOR").count(), 1)
        respuesta = self.client.post(url, datos)
        self.assertContains(respuesta, "La ficha cambió")

    def test_ficha_generada_por_importacion_real(self):
        importar_archivo_jugadores(libro_xlsx([fila_base(RUT="77.777.777-7")]), temporada=2026, fecha_referencia=REFERENCIA)
        jugador = Jugador.objects.get(rut="77777777-7")
        self.assertEqual(self.filas(q="77777777")[jugador.pk], "sin_vinculo")
        respuesta = self.client.get(reverse("detalle_gestion_jugador", args=[jugador.pk]))
        self.assertContains(respuesta, "Sin solicitud asociada")
        self.assertContains(respuesta, "+56 9 1234 5678")
        self.assertIsNone(jugador.usuario_id)
        datos = {"revision": jugador.updated_at.isoformat(), "nombres": jugador.nombres,
                 "apellidos": jugador.apellidos, "telefono_contacto_apoderado_importado": "+56 9 1234 5678"}
        self.assertEqual(self.client.post(reverse("editar_gestion_jugador", args=[jugador.pk]), datos).status_code, 302)
        jugador.refresh_from_db()
        self.assertEqual(jugador.telefono_contacto_apoderado_importado, "+56912345678")
        self.assertFalse(Auditoria.objects.filter(accion="ACTUALIZACION_ANTECEDENTES_JUGADOR").exists())
