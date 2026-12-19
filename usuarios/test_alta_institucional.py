from unittest.mock import patch
from urllib.parse import urlsplit

from django.contrib.auth.models import Group, Permission
from django.core import mail, signing
from django.core.cache import cache
from django.core.management import call_command
from django.test import Client, TestCase
from django.urls import reverse

from deportivo.models import AsignacionCuerpoTecnico, InvitacionCuerpoTecnico, PerfilEntrenador

from .models import Apoderado, Auditoria, Categoria, Usuario
from .services import cuenta_puede_activarse


class AltaInstitucionalTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("configurar_institucional")
        call_command("configurar_tesoreria")
        cls.admin = Usuario.objects.create_user(rut="99999999-9")
        cls.grupo = Group.objects.get(name="Administración")
        cls.admin.groups.add(cls.grupo)
        cls.permiso = Permission.objects.get(content_type__app_label="usuarios", codename="alta_institucional")
        cls.vista = Permission.objects.get(content_type__app_label="usuarios", codename="view_usuario")
        cls.admin.user_permissions.add(cls.permiso, cls.vista)

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.client.force_login(self.admin)
        self.alta = reverse("crear_usuario_institucional")
        self.datos = dict(rut="12.345.678-5", nombres="Laura", apellidos="Prueba",
                          rol="Secretaría", email="personal@example.invalid", verificado="on")

    def crear(self, **cambios):
        with self.captureOnCommitCallbacks(execute=True):
            return self.client.post(self.alta, {**self.datos, **cambios})

    def reenviar(self, cuenta, **cambios):
        with self.captureOnCommitCallbacks(execute=True):
            return self.client.post(reverse("reenviar_usuario_institucional", args=[cuenta.pk]),
                                    {"verificado": "on", "correo_confirmado": cuenta.email, **cambios})

    def test_permiso_individual_y_grupo_son_obligatorios(self):
        self.admin.user_permissions.remove(self.permiso)
        self.grupo.permissions.add(self.permiso)
        self.assertNotContains(self.client.get(reverse("gestion_usuarios")), self.alta)
        self.assertEqual(self.client.get(self.alta).status_code, 403)
        self.assertEqual(self.crear().status_code, 403)
        self.assertEqual(self.reenviar(self.admin).status_code, 403)
        self.admin.is_superuser = True
        self.admin.save()
        self.assertEqual(self.crear().status_code, 403)
        self.admin.groups.clear()
        self.admin.user_permissions.add(self.permiso)
        self.assertEqual(self.crear().status_code, 403)
        self.assertEqual(Usuario.objects.count(), 1)

    def test_formulario_csrf_y_roles_excluidos(self):
        cliente = Client(enforce_csrf_checks=True)
        cliente.force_login(self.admin)
        self.assertEqual(cliente.post(self.alta, self.datos).status_code, 403)
        self.assertContains(self.client.get(self.alta), "Seleccionar rol autorizado")
        for rol in ("Administración", "Entrenador", "Jugador", "Apoderado", ["Tesorería", "Secretaría"]):
            self.assertIn("rol", self.crear(rol=rol).context["form"].errors)
        self.assertIn("verificado", self.crear(verificado="").context["form"].errors)
        self.assertEqual(Usuario.objects.count(), 1)

    def test_formulario_inicial_y_rut_confirmado(self):
        respuesta = self.client.get(self.alta)
        self.assertFalse(respuesta.context["form"].is_bound)
        self.assertNotContains(respuesta, 'class="errorlist"')
        self.assertContains(respuesta, 'autocomplete="off"')
        self.assertContains(respuesta, 'data-rut-aviso="id_rut_aviso"')
        self.assertIn("rut", self.crear(rut="123456789-2").context["form"].errors)
        self.assertIn("rut", self.crear(rut="12.345.678-4").context["form"].errors)
        self.assertEqual(self.crear(rut="12.345.678-5").status_code, 302)
        cuenta = Usuario.objects.get(email=self.datos["email"])
        self.assertEqual(cuenta.rut, "12345678-5")

    def test_tres_roles_activacion_ingreso_y_modulo(self):
        casos = [("Secretaría", "institucional:actas", "12345678-5"),
                 ("Tesorería", "finanzas:tesoreria", "11111111-1"),
                 ("Comité de Disciplina", "institucional:sanciones", "22222222-2")]
        for indice, (rol, modulo, rut) in enumerate(casos):
            correo = f"personal{indice}@example.invalid"
            respuesta = self.crear(rol=rol, rut=rut, email=correo, is_superuser="on", password="ignorada")
            cuenta = Usuario.objects.get(rut=rut)
            self.assertEqual(respuesta.status_code, 302)
            self.assertContains(self.client.get(respuesta.url), "Reenviar activación")
            self.assertFalse(cuenta.is_active or cuenta.has_usable_password() or cuenta.is_superuser)
            self.assertEqual(list(cuenta.groups.values_list("name", flat=True)), [rol])
            self.assertFalse(cuenta.user_permissions.exists())
            evento = Auditoria.objects.get(accion="ALTA_INSTITUCIONAL", entidad_id=cuenta.pk)
            self.assertEqual((evento.usuario, evento.detalle), (self.admin, {"rol_inicial": rol}))
            self.assertEqual(mail.outbox[-1].to, [correo])
            enlace = next(x for x in mail.outbox[-1].body.splitlines() if x.startswith("http"))
            cliente = Client()
            paso = cliente.get(urlsplit(enlace).path)
            clave = "ClavePersonalFicticia.2026!"
            self.assertRedirects(cliente.post(paso.url, {"new_password1": clave, "new_password2": clave}),
                                 reverse("activacion_completa"))
            cuenta.refresh_from_db()
            self.assertTrue(cuenta.is_active and cuenta.check_password(clave))
            self.assertEqual(cuenta.rol_activacion_institucional, "")
            self.assertTrue(Auditoria.objects.filter(accion="ACTIVACION_INSTITUCIONAL_COMPLETADA", usuario=cuenta).exists())
            self.assertRedirects(cliente.post(reverse("login"), {"username": rut, "password": clave}), reverse("panel"),
                                 fetch_redirect_response=False)
            self.assertEqual(cliente.session["_auth_user_id"], str(cuenta.pk))
            self.assertEqual(cliente.get(reverse(modulo)).status_code, 200)

    def test_cuerpo_tecnico_exige_activacion_institucional_antes_de_incorporar(self):
        call_command("cargar_categorias", verbosity=0)
        categoria = Categoria.objects.get(nombre="U7 Mixto")
        self.crear()
        cuenta = Usuario.objects.get(rut="12345678-5")
        url = reverse("deportivo:crear_cuerpo_tecnico")
        datos = {
            "rut": cuenta.rut,
            "paso": "confirmar",
            "identificacion": signing.dumps([cuenta.rut, cuenta.pk, self.admin.pk], salt="rf007-alta"),
            "categorias": [str(categoria.pk)],
            f"funcion_{categoria.pk}": "ASISTENTE",
        }
        antes = Usuario.objects.filter(pk=cuenta.pk).values().get()
        for payload in ({"rut": cuenta.rut}, datos):
            respuesta = self.client.post(url, payload)
            self.assertContains(respuesta, "debe completar primero su activación institucional")
            self.assertEqual(Usuario.objects.filter(pk=cuenta.pk).values().get(), antes)
            self.assertEqual(list(cuenta.groups.values_list("name", flat=True)), ["Secretaría"])
            self.assertFalse(PerfilEntrenador.objects.filter(usuario=cuenta).exists())
            self.assertFalse(AsignacionCuerpoTecnico.objects.filter(perfil__usuario=cuenta).exists())
            self.assertFalse(InvitacionCuerpoTecnico.objects.filter(usuario=cuenta).exists())
            self.assertEqual(len(mail.outbox), 1)

        enlace = next(x for x in mail.outbox[0].body.splitlines() if x.startswith("http"))
        titular = Client()
        paso = titular.get(urlsplit(enlace).path)
        clave = "ClavePersonalFicticia.2026!"
        self.assertRedirects(titular.post(paso.url, {"new_password1": clave, "new_password2": clave}),
                             reverse("activacion_completa"))
        cuenta.refresh_from_db()
        self.assertTrue(cuenta.is_active)
        self.assertEqual(cuenta.rol_activacion_institucional, "")
        paso_alta = self.client.post(url, {"rut": cuenta.rut})
        datos["identificacion"] = paso_alta.context["identificacion"]
        self.assertRedirects(self.client.post(url, datos),
                             reverse("deportivo:detalle_cuerpo_tecnico", args=[cuenta.pk]))
        cuenta.refresh_from_db()
        self.assertSetEqual(set(cuenta.groups.values_list("name", flat=True)), {"Secretaría", "Entrenador"})
        self.assertTrue(cuenta.is_active and cuenta.check_password(clave))
        self.assertTrue(AsignacionCuerpoTecnico.objects.filter(perfil__usuario=cuenta, categoria=categoria, activa=True).exists())
        self.assertFalse(InvitacionCuerpoTecnico.objects.filter(usuario=cuenta).exists())
        self.assertEqual(len(mail.outbox), 1)

    def test_pendiente_no_admite_reactivacion_de_f1(self):
        self.crear()
        cuenta = Usuario.objects.get(rut="12345678-5")
        permiso = Permission.objects.get(content_type__app_label="usuarios", codename="gestionar_estado_usuario")
        self.admin.user_permissions.add(permiso)
        self.client.post(reverse("cambiar_estado_usuario", args=[cuenta.pk]), {"accion": "reactivar"})
        cuenta.refresh_from_db()
        self.assertFalse(cuenta.is_active or cuenta.has_usable_password())
        self.assertTrue(cuenta_puede_activarse(cuenta))

    def test_conflictos_no_modifican_cuentas_ni_fichas(self):
        self.assertIn("rut", self.crear(rut=self.admin.rut).context["form"].errors)
        Apoderado.objects.create(rut="12345678-5", nombres="Ana", apellidos="Prueba")
        self.assertIn("rut", self.crear().context["form"].errors)
        self.admin.email = self.datos["email"].upper()
        self.admin.save()
        self.assertIn("email", self.crear(rut="11111111-1").context["form"].errors)
        self.assertEqual(Usuario.objects.count(), 1)
        self.assertEqual(mail.outbox, [])

    def test_rollback_sin_correo(self):
        with patch("usuarios.views_alta_institucional.registrar_auditoria", side_effect=RuntimeError), self.assertRaises(RuntimeError):
            self.crear()
        self.assertEqual(Usuario.objects.count(), 1)
        self.assertEqual(mail.outbox, [])

    def test_fallo_limite_destinatario_y_reintento(self):
        with patch("usuarios.services.send_mail", side_effect=OSError):
            self.assertEqual(self.crear().status_code, 302)
        cuenta = Usuario.objects.get(rut="12345678-5")
        self.assertEqual(Auditoria.objects.get(accion="ENVIO_ACTIVACION_INSTITUCIONAL").detalle["resultado"], "fallo")
        for cambios, resultado in [({}, "en_espera"), ({"correo_confirmado": "otro@example.invalid"}, "no_elegible")]:
            self.reenviar(cuenta, **cambios)
            self.assertEqual(Auditoria.objects.latest("pk").detalle["resultado"], resultado)
        cache.clear()
        self.reenviar(cuenta)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, [cuenta.email])

    def test_cambio_de_rol_y_privilegios_bloquean_enlace_emitido_y_reenvio(self):
        self.crear()
        cuenta = Usuario.objects.get(rut="12345678-5")
        original = cuenta.groups.get()
        enlace = next(x for x in mail.outbox[0].body.splitlines() if x.startswith("http"))
        cliente = Client()
        paso = cliente.get(urlsplit(enlace).path)
        cuenta.groups.clear()
        self.assertFalse(cuenta_puede_activarse(cuenta))
        cuenta.groups.add(Group.objects.get(name="Tesorería"))
        self.assertFalse(cuenta_puede_activarse(cuenta))
        cuenta.groups.add(original)
        self.assertFalse(cuenta_puede_activarse(cuenta))
        cuenta.groups.set([original])
        cuenta.user_permissions.add(self.vista)
        self.assertFalse(cuenta_puede_activarse(cuenta))
        cuenta.user_permissions.clear()
        original.permissions.add(self.vista)
        self.assertFalse(cuenta_puede_activarse(cuenta))
        self.reenviar(cuenta)
        self.assertEqual(Auditoria.objects.latest("pk").detalle["resultado"], "no_elegible")
        self.assertEqual(len(mail.outbox), 1)
        clave = "ClavePersonalFicticia.2026!"
        cliente.post(paso.url, {"new_password1": clave, "new_password2": clave})
        cuenta.refresh_from_db()
        self.assertFalse(cuenta.is_active or cuenta.has_usable_password())
