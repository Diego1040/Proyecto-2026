from datetime import date, timedelta
from unittest.mock import patch

from django.contrib.auth.models import Group, Permission
from django.core.management import call_command
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from deportivo.models import InvitacionCuerpoTecnico

from .models import Apoderado, Auditoria, Jugador, SolicitudInscripcion, Usuario
from .views_gestion_usuarios import AUDITORIA_ESTADO


class GestionUsuariosConsultaTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.administrador = Usuario.objects.create_user(
            rut="12345678-5",
            password="ClaveSegura.123",
            email="admin@ayllubasket.cl",
            first_name="Admin",
            last_name="Prueba",
        )
        cls.cuenta_inactiva = Usuario.objects.create_user(
            rut="20347119-K",
            password="ClaveSegura.123",
            email="inactiva@ayllubasket.cl",
            is_active=False,
        )
        cls.cuenta_sin_permiso = Usuario.objects.create_user(
            rut="11111111-1",
            password="ClaveSegura.123",
            email="sinpermiso@ayllubasket.cl",
        )
        cls.grupo_administracion = Group.objects.create(name="Administración")
        cls.secretaria = Group.objects.create(name="Secretaría")
        call_command("configurar_permisos_gestion_usuarios", verbosity=0)
        cls.administrador.groups.add(cls.grupo_administracion)
        cls.cuenta_inactiva.groups.add(cls.secretaria)

    def test_usuario_no_autenticado_debe_iniciar_sesion(self):
        respuesta = self.client.get(reverse("gestion_usuarios"))
        self.assertEqual(respuesta.status_code, 302)

    def test_usuario_sin_permiso_no_puede_ver_el_listado(self):
        self.client.force_login(self.cuenta_sin_permiso)
        respuesta = self.client.get(reverse("gestion_usuarios"))
        self.assertEqual(respuesta.status_code, 403)

    def test_administracion_consulta_solo_personal_institucional(self):
        self.client.force_login(self.administrador)
        respuesta = self.client.get(reverse("gestion_usuarios"))
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "12.345.678-5")
        self.assertContains(respuesta, "20.347.119-K")
        self.assertNotContains(respuesta, "11.111.111-1")
        self.assertNotContains(respuesta, "Tipo de usuario")
        self.assertNotContains(respuesta, "Perfiles")

    def test_busqueda_por_rut_filtra_las_cuentas(self):
        self.client.force_login(self.administrador)
        for texto in ("20347119-K", "20.347.119-k", "20347119K", "347.119", "inactiva@"):
            with self.subTest(texto=texto):
                respuesta = self.client.get(reverse("gestion_usuarios"), {"q": texto})
                self.assertContains(respuesta, "20.347.119-K")
                self.assertNotContains(respuesta, "12.345.678-5")

    def test_filtro_de_estado_muestra_cuentas_inactivas(self):
        self.client.force_login(self.administrador)
        respuesta = self.client.get(
            reverse("gestion_usuarios"),
            {"estado": "deshabilitada"},
        )
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "20.347.119-K")
        self.assertNotContains(respuesta, "12.345.678-5")
        self.assertNotContains(respuesta, "11.111.111-1")

    def test_administracion_puede_consultar_detalle_sin_modificarlo(self):
        self.client.force_login(self.administrador)
        respuesta = self.client.get(
            reverse("detalle_usuario", args=[self.cuenta_inactiva.pk])
        )
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "20.347.119-K")
        self.assertContains(respuesta, "Deshabilitada")
        self.assertNotContains(respuesta, "Perfiles y funciones asociados")

    def test_administracion_puede_inactivar_cuenta_sin_eliminarla(self):
        cuenta = Usuario.objects.create_user(
            rut="22222222-2", password="ClaveSegura.123", is_active=True,
        )
        cuenta.groups.add(self.secretaria)
        self.client.force_login(self.administrador)
        respuesta = self.client.post(
            reverse("cambiar_estado_usuario", args=[cuenta.pk]),
            {"accion": "inactivar"},
        )
        self.assertRedirects(respuesta, reverse("detalle_usuario", args=[cuenta.pk]))
        cuenta.refresh_from_db()
        self.assertFalse(cuenta.is_active)
        self.assertTrue(Usuario.objects.filter(pk=cuenta.pk).exists())

    def test_administracion_puede_reactivar_cuenta_con_contrasena_utilizable(self):
        self.client.force_login(self.administrador)
        respuesta = self.client.post(
            reverse("cambiar_estado_usuario", args=[self.cuenta_inactiva.pk]),
            {"accion": "reactivar"},
        )
        self.assertRedirects(
            respuesta, reverse("detalle_usuario", args=[self.cuenta_inactiva.pk])
        )
        self.cuenta_inactiva.refresh_from_db()
        self.assertTrue(self.cuenta_inactiva.is_active)

    def test_cuenta_pendiente_sin_contrasena_no_se_puede_reactivar(self):
        pendiente = Usuario.objects.create_user(
            rut="22222222-2", is_active=False,
        )
        pendiente.groups.add(self.secretaria)
        self.client.force_login(self.administrador)
        self.client.post(
            reverse("cambiar_estado_usuario", args=[pendiente.pk]),
            {"accion": "reactivar"},
        )
        pendiente.refresh_from_db()
        self.assertFalse(pendiente.is_active)

    def test_administracion_no_puede_inactivar_su_propia_cuenta(self):
        self.client.force_login(self.administrador)
        self.client.post(
            reverse("cambiar_estado_usuario", args=[self.administrador.pk]),
            {"accion": "inactivar"},
        )
        self.administrador.refresh_from_db()
        self.assertTrue(self.administrador.is_active)

    def test_no_se_puede_inactivar_la_ultima_cuenta_de_administracion(self):
        superusuario = Usuario.objects.create_superuser(
            rut="22222222-2", password="ClaveSegura.123",
        )
        self.client.force_login(superusuario)
        respuesta = self.client.post(
            reverse("cambiar_estado_usuario", args=[self.administrador.pk]),
            {"accion": "inactivar"},
        )
        self.assertRedirects(
            respuesta, reverse("detalle_usuario", args=[self.administrador.pk])
        )
        self.administrador.refresh_from_db()
        self.assertTrue(self.administrador.is_active)

    def test_administracion_no_puede_inactivar_otra_cuenta_del_rol_administracion(self):
        otro_administrador = Usuario.objects.create_user(
            rut="22222222-2",
            password="ClaveSegura.123",
            is_active=True,
        )
        otro_administrador.groups.add(self.grupo_administracion)
        self.client.force_login(self.administrador)

        detalle = self.client.get(
            reverse("detalle_usuario", args=[otro_administrador.pk])
        )
        self.assertEqual(detalle.status_code, 200)
        self.assertContains(
            detalle,
            "No puedes inactivar una cuenta que tenga el rol Administración.",
        )
        self.assertNotContains(detalle, 'name="accion" value="inactivar"')

        respuesta = self.client.post(
            reverse("cambiar_estado_usuario", args=[otro_administrador.pk]),
            {"accion": "inactivar"},
            follow=True,
        )
        self.assertRedirects(
            respuesta,
            reverse("detalle_usuario", args=[otro_administrador.pk]),
        )
        self.assertContains(
            respuesta,
            "No puedes inactivar una cuenta que tenga el rol Administración.",
        )
        otro_administrador.refresh_from_db()
        self.assertTrue(otro_administrador.is_active)

    def test_usuario_sin_permiso_no_puede_cambiar_estado(self):
        self.client.force_login(self.cuenta_sin_permiso)
        respuesta = self.client.post(
            reverse("cambiar_estado_usuario", args=[self.cuenta_inactiva.pk]),
            {"accion": "reactivar"},
        )
        self.assertEqual(respuesta.status_code, 403)
        self.cuenta_inactiva.refresh_from_db()
        self.assertFalse(self.cuenta_inactiva.is_active)

    def test_cambiar_estado_rechaza_metodo_get(self):
        self.client.force_login(self.administrador)
        respuesta = self.client.get(
            reverse("cambiar_estado_usuario", args=[self.cuenta_inactiva.pk])
        )
        self.assertEqual(respuesta.status_code, 405)

    def test_paginacion_y_regreso_al_listado_filtrado(self):
        tesoreria = Group.objects.create(name="Tesorería")
        cuentas = Usuario.objects.bulk_create([
            Usuario(rut=str(numero), first_name="Cuenta", last_name="Prueba",
                    password=self.cuenta_sin_permiso.password)
            for numero in range(1, 14)
        ])
        for cuenta in cuentas:
            cuenta.groups.add(tesoreria)
        self.client.force_login(self.administrador)
        filtros = {"q": "Cuenta Prueba", "grupo": tesoreria.pk, "estado": "activa"}
        primera = self.client.get(reverse("gestion_usuarios"), filtros)
        self.assertEqual(len(primera.context["pagina"].object_list), 12)
        self.assertContains(primera, 'aria-label="Página 2"')
        segunda = self.client.get(reverse("gestion_usuarios"), {**filtros, "page": 2})
        self.assertEqual(len(segunda.context["pagina"].object_list), 1)
        objetivo = segunda.context["pagina"][0]
        listado = segunda.context["volver_listado"]
        detalle = reverse("detalle_usuario", args=[objetivo.pk], query={"volver": listado})
        self.assertContains(segunda, detalle.replace("&", "&amp;"))
        respuesta = self.client.get(detalle)
        self.assertEqual(respuesta.context["volver"], listado)
        accion = reverse("cambiar_estado_usuario", args=[objetivo.pk], query={"volver": listado})
        self.assertRedirects(self.client.post(accion, {"accion": "inactivar"}), detalle)
        inseguro = self.client.get(detalle.split("?")[0], {"volver": "//externo.example.invalid/"})
        self.assertEqual(inseguro.context["volver"], reverse("gestion_usuarios"))

    def test_filtro_de_roles_institucionales_incluye_cuentas_mixtas_sin_duplicarlas(self):
        self.client.force_login(self.administrador)
        listado = reverse("gestion_usuarios")
        mixta = self.cuenta_sin_permiso
        entrenador = Group.objects.create(name="Entrenador")
        tesoreria = Group.objects.create(name="Tesorería")
        mixta.groups.add(entrenador, tesoreria, self.secretaria)
        Jugador.objects.create(
            usuario=mixta, rut=mixta.rut, nombres="Jugador", apellidos="Prueba",
            fecha_nacimiento=date(1990, 1, 1), rama="VARONES", estado="ACTIVO",
        )
        respuesta = self.client.get(listado)
        self.assertCountEqual([cuenta.pk for cuenta in respuesta.context["pagina"]], [
            self.administrador.pk, mixta.pk, self.cuenta_inactiva.pk,
        ])
        self.assertCountEqual(respuesta.context["grupos"], [
            "Administración", "Tesorería", "Secretaría", "Comité de Disciplina",
        ])
        self.assertNotContains(respuesta, "Entrenador")
        respuesta = self.client.get(listado, {
            "grupo": "Tesorería", "estado": "activa", "q": "Jugador Prueba",
        })
        self.assertEqual([cuenta.pk for cuenta in respuesta.context["pagina"]], [mixta.pk])
        ficha = self.client.get(reverse("detalle_usuario", args=[mixta.pk]))
        self.assertContains(ficha, "Estado deportivo")
        self.assertContains(ficha, "Entrenador")
        self.assertContains(ficha, "Solicita una revisión administrativa")
        self.assertNotContains(ficha, "data-abrir-modal-estado")

    def test_cuentas_fuera_del_alcance_no_se_consultan_ni_cambian_por_rutas_directas(self):
        jugador = self.cuenta_sin_permiso
        Jugador.objects.create(
            usuario=jugador, rut=jugador.rut, nombres="Jugador", apellidos="Prueba",
            fecha_nacimiento=date(1990, 1, 1), rama="VARONES", estado="ACTIVO",
        )
        apoderado = Usuario.objects.create_user(rut="99999999-9", password="CuentaFicticia.123", is_active=False)
        Apoderado.objects.create(usuario=apoderado, rut=apoderado.rut, nombres="Apoderada", apellidos="Prueba")
        entrenador = Usuario.objects.create_user(rut="88888888-8", password="CuentaFicticia.123")
        grupo_entrenador = Group.objects.create(name="Entrenador")
        entrenador.groups.add(grupo_entrenador)

        self.client.force_login(self.administrador)
        for grupo in ("", "Entrenador", grupo_entrenador.pk):
            respuesta = self.client.get(reverse("gestion_usuarios"), {"grupo": grupo, "tipo": "jugadores"})
            self.assertCountEqual([cuenta.pk for cuenta in respuesta.context["pagina"]], [
                self.administrador.pk, self.cuenta_inactiva.pk,
            ])
        for cuenta in (jugador, apoderado, entrenador):
            with self.subTest(cuenta=cuenta.pk):
                self.assertEqual(self.client.get(reverse("detalle_usuario", args=[cuenta.pk])).status_code, 404)
                url = reverse("cambiar_estado_usuario", args=[cuenta.pk])
                for accion in ("inactivar", "reactivar", "invalida"):
                    self.assertEqual(self.client.post(url, {"accion": accion}).status_code, 404)
                self.assertEqual(Usuario.objects.get(pk=cuenta.pk).is_active, cuenta.is_active)
        self.assertFalse(Auditoria.objects.filter(accion=AUDITORIA_ESTADO).exists())

    def test_cambio_de_estado_muestra_una_sola_alerta_global(self):
        self.cuenta_sin_permiso.groups.add(self.secretaria)
        self.client.force_login(self.administrador)
        ruta = reverse("cambiar_estado_usuario", args=[self.cuenta_sin_permiso.pk])
        for accion, estado in (("inactivar", "deshabilitada"), ("reactivar", "reactivada")):
            respuesta = self.client.post(ruta, {"accion": accion}, follow=True)
            texto = f"La cuenta fue {estado}."
            self.assertContains(respuesta, texto, count=1)
            self.assertContains(respuesta, f'<p class="aviso success" role="status">{texto}</p>')

    def test_estados_corresponden_a_tramites_reales(self):
        pendiente = Usuario.objects.create_user(rut="22222222-2", email="pendiente@example.invalid", is_active=False)
        Apoderado.objects.create(usuario=pendiente, rut=pendiente.rut, nombres="Ejemplo",
                                 apellidos="Prueba", email=pendiente.email)
        sin_tramite = Usuario.objects.create_user(rut="99999999-9", is_active=False)
        jugador = Jugador.objects.create(usuario=sin_tramite, rut=sin_tramite.rut, nombres="Jugador",
                                        apellidos="Prueba", rama="VARONES", fecha_nacimiento=date(1990, 1, 1))
        SolicitudInscripcion.objects.create(jugador=jugador, usuario_autorizado=sin_tramite, estado="PENDIENTE")
        entrenador = Usuario.objects.create_user(rut="88888888-8", is_active=False)
        entrenador.groups.add(Group.objects.create(name="Entrenador"))
        invitacion = InvitacionCuerpoTecnico.objects.create(usuario=entrenador, expira_en=timezone.now() + timedelta(hours=1))
        for cuenta in (pendiente, sin_tramite, entrenador, self.cuenta_sin_permiso):
            cuenta.groups.add(self.secretaria)
        self.client.force_login(self.administrador)
        url = reverse("gestion_usuarios")
        casos = {
            "activa": {self.administrador.pk, self.cuenta_sin_permiso.pk},
            "pendiente": {pendiente.pk, entrenador.pk},
            "deshabilitada": {self.cuenta_inactiva.pk},
            "sin_activar": {sin_tramite.pk},
        }
        for estado, esperados in casos.items():
            with self.subTest(estado=estado):
                respuesta = self.client.get(url, {"estado": estado})
                self.assertEqual({cuenta.pk for cuenta in respuesta.context["pagina"]}, esperados)
                self.assertTrue(all(cuenta.estado_gestion == estado for cuenta in respuesta.context["pagina"]))
        invitacion.expira_en = timezone.now() - timedelta(seconds=1)
        invitacion.save(update_fields=["expira_en"])
        sin_activar = self.client.get(url, {"estado": "sin_activar"}).context["pagina"]
        self.assertEqual({cuenta.pk for cuenta in sin_activar}, {sin_tramite.pk, entrenador.pk})

    def test_personal_conserva_roles_y_audita_solo_cambios_efectivos(self):
        cuenta = self.cuenta_sin_permiso
        roles = [Group.objects.create(name="Tesorería"), self.secretaria]
        cuenta.groups.add(*roles)
        url = reverse("cambiar_estado_usuario", args=[cuenta.pk])
        self.client.force_login(self.administrador)
        for accion in ("inactivar", "inactivar", "reactivar", "reactivar"):
            self.client.post(url, {"accion": accion})
        cuenta.refresh_from_db()
        self.assertTrue(cuenta.is_active)
        self.assertEqual(set(cuenta.groups.all()), set(roles))
        acciones = Auditoria.objects.filter(accion=AUDITORIA_ESTADO, entidad_id=cuenta.pk).order_by("pk")
        self.assertEqual(list(acciones.values_list("usuario_id", "detalle")), [
            (self.administrador.pk, {"estado_anterior": "activa", "estado_nuevo": "deshabilitada", "periodo_id": None}),
            (self.administrador.pk, {"estado_anterior": "deshabilitada", "estado_nuevo": "activa", "periodo_id": None}),
        ])

    def test_protege_ambas_acciones_para_privilegios_y_cuentas_mixtas(self):
        self.client.force_login(self.administrador)
        cuenta = self.cuenta_sin_permiso
        url = reverse("cambiar_estado_usuario", args=[cuenta.pk])
        ficha = reverse("detalle_usuario", args=[cuenta.pk])
        permiso = Permission.objects.get(content_type__app_label="usuarios", codename="view_usuario")
        delegado = Group.objects.create(name="Grupo de prueba con privilegios")
        delegado.permissions.add(permiso)
        rol = Group.objects.create(name="Tesorería")
        for tipo in ("grupo_admin", "staff", "superusuario", "individual", "grupo_delegado", "mixta"):
            cuenta.is_staff = tipo == "staff"
            cuenta.is_superuser = tipo == "superusuario"
            cuenta.user_permissions.set([permiso] if tipo == "individual" else [])
            cuenta.groups.set({
                "grupo_admin": [self.grupo_administracion], "grupo_delegado": [delegado, rol],
            }.get(tipo, [rol]))
            if tipo == "mixta":
                Jugador.objects.create(usuario=cuenta, rut=cuenta.rut, nombres="Jugador", apellidos="Prueba",
                                       rama="VARONES", fecha_nacimiento=date(1990, 1, 1), estado="ACTIVO")
            for activo, accion in ((True, "inactivar"), (False, "reactivar")):
                with self.subTest(tipo=tipo, accion=accion):
                    cuenta.is_active = activo
                    cuenta.save()
                    self.assertNotContains(self.client.get(ficha), 'data-abrir-modal-estado')
                    self.client.post(url, {"accion": accion})
                    cuenta.refresh_from_db()
                    self.assertEqual(cuenta.is_active, activo)
        self.assertFalse(Auditoria.objects.filter(accion=AUDITORIA_ESTADO).exists())

    def test_csrf_y_rollback_si_falla_auditoria(self):
        cuenta = self.cuenta_sin_permiso
        cuenta.groups.add(self.secretaria)
        url = reverse("cambiar_estado_usuario", args=[cuenta.pk])
        cliente = Client(enforce_csrf_checks=True)
        cliente.force_login(self.administrador)
        self.assertEqual(cliente.post(url, {"accion": "inactivar"}).status_code, 403)

        self.client.force_login(self.administrador)
        with patch("usuarios.views_gestion_usuarios.registrar_auditoria", side_effect=RuntimeError("Prueba")):
            with self.assertRaises(RuntimeError):
                self.client.post(url, {"accion": "inactivar"})
        cuenta.refresh_from_db()
        self.assertTrue(cuenta.is_active)
