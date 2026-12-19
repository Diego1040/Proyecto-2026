from datetime import timedelta

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core import mail
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from usuarios.models import Categoria
from .models import AsignacionCuerpoTecnico, InvitacionCuerpoTecnico, PerfilEntrenador

Usuario = get_user_model()


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class GestionCuerpoTecnicoTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("cargar_categorias", verbosity=0)
        cls.admin_group, _ = Group.objects.get_or_create(name="Administración")
        cls.trainer_group, _ = Group.objects.get_or_create(name="Entrenador")
        cls.u7 = Categoria.objects.get(nombre="U7 Mixto")
        cls.u9 = Categoria.objects.get(nombre="U9 Mixto")
        cls.u13v = Categoria.objects.get(nombre="U13 Varones")

    def setUp(self):
        self.admin = Usuario.objects.create_user(rut="33333333-3", password="Ayllu.Admin2026!")
        self.admin.groups.add(self.admin_group)
        self.client.force_login(self.admin)

    def test_formulario_creacion_muestra_campo_rut(self):
        respuesta = self.client.get(reverse("deportivo:crear_cuerpo_tecnico"))
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, 'name="rut"')
        self.assertContains(respuesta, "RUT")

    def payload(self, **changes):
        url = reverse("deportivo:crear_cuerpo_tecnico")
        paso = self.client.post(url, {"rut": "17888999-0"})
        data = {
            "paso": "confirmar", "identificacion": paso.context["identificacion"],
            "rut": "17888999-0",
            "first_name": "Joaquin",
            "apellido_paterno": "Entrenador", "apellido_materno": "Soto",
            "email": "joaquin@example.com",
            "telefono": "+56 9 1234 5678",
            "categorias": [str(self.u7.pk), str(self.u9.pk)],
            f"funcion_{self.u7.pk}": "ENTRENADOR_PRINCIPAL",
            f"funcion_{self.u9.pk}": "ASISTENTE",
        }
        data.update(changes)
        return data

    def test_administracion_crea_cuenta_nueva_y_envia_invitacion(self):
        respuesta = self.client.post(reverse("deportivo:crear_cuerpo_tecnico"), self.payload())
        usuario = Usuario.objects.get(rut="17888999-0")
        self.assertRedirects(respuesta, reverse("deportivo:detalle_cuerpo_tecnico", args=[usuario.pk]))
        self.assertFalse(usuario.is_active)
        self.assertFalse(usuario.has_usable_password())
        self.assertTrue(usuario.groups.filter(name="Entrenador").exists())
        perfil = PerfilEntrenador.objects.get(usuario=usuario)
        self.assertSetEqual(set(perfil.categorias.values_list("pk", flat=True)), {self.u7.pk, self.u9.pk})
        self.assertEqual(perfil.asignaciones.filter(activa=True).count(), 2)
        self.assertEqual(len(mail.outbox), 1)
        self.assertTrue(InvitacionCuerpoTecnico.objects.filter(usuario=usuario).exists())

    def test_reutiliza_cuenta_por_rut_y_conserva_otros_roles_y_password(self):
        usuario = Usuario.objects.create_user(rut="17888999-0", password="Clave.Existente2026!")
        secretario, _ = Group.objects.get_or_create(name="Secretaría")
        usuario.groups.add(secretario)
        respuesta = self.client.post(reverse("deportivo:crear_cuerpo_tecnico"), self.payload())
        self.assertRedirects(respuesta, reverse("deportivo:detalle_cuerpo_tecnico", args=[usuario.pk]))
        usuario.refresh_from_db()
        self.assertEqual(Usuario.objects.filter(rut="17888999-0").count(), 1)
        self.assertTrue(usuario.check_password("Clave.Existente2026!"))
        self.assertTrue(usuario.groups.filter(name="Secretaría").exists())
        self.assertTrue(usuario.groups.filter(name="Entrenador").exists())
        self.assertTrue(usuario.is_active)
        self.assertFalse(InvitacionCuerpoTecnico.objects.filter(usuario=usuario).exists())
        self.assertEqual(len(mail.outbox), 0)

    def test_cuenta_pendiente_ajena_a_f2_conserva_flujo_de_incorporacion(self):
        usuario = Usuario.objects.create_user(rut="17888999-0", is_active=False)
        respuesta = self.client.post(reverse("deportivo:crear_cuerpo_tecnico"), self.payload())
        self.assertRedirects(respuesta, reverse("deportivo:detalle_cuerpo_tecnico", args=[usuario.pk]))
        usuario.refresh_from_db()
        self.assertFalse(usuario.is_active)
        self.assertTrue(usuario.groups.filter(name="Entrenador").exists())
        self.assertTrue(PerfilEntrenador.objects.filter(usuario=usuario).exists())
        self.assertFalse(InvitacionCuerpoTecnico.objects.filter(usuario=usuario).exists())
        self.assertEqual(len(mail.outbox), 0)

    def test_no_permite_crear_rut_duplicado_como_cuenta_independiente(self):
        usuario = Usuario.objects.create_user(rut="17888999-0", password="Clave.Existente2026!")
        self.client.post(reverse("deportivo:crear_cuerpo_tecnico"), self.payload())
        self.assertEqual(Usuario.objects.filter(rut=usuario.rut).count(), 1)

    def test_editar_asignaciones_conserva_historial_de_funcion(self):
        usuario = Usuario.objects.create_user(rut="17888999-0", password="Clave.Existente2026!")
        usuario.groups.add(self.trainer_group)
        perfil = PerfilEntrenador.objects.create(usuario=usuario)
        perfil.categorias.add(self.u7)
        antigua = AsignacionCuerpoTecnico.objects.create(
            perfil=perfil, categoria=self.u7,
            funcion=AsignacionCuerpoTecnico.Funcion.SIN_DEFINIR,
        )
        datos = {
            "rut": usuario.rut,
            "categorias": [str(self.u7.pk), str(self.u13v.pk)],
            f"funcion_{self.u7.pk}": "ENTRENADOR_PRINCIPAL",
            f"funcion_{self.u13v.pk}": "ASISTENTE",
        }
        respuesta = self.client.post(reverse("deportivo:editar_cuerpo_tecnico", args=[usuario.pk]), datos)
        self.assertRedirects(respuesta, reverse("deportivo:detalle_cuerpo_tecnico", args=[usuario.pk]))
        antigua.refresh_from_db()
        self.assertFalse(antigua.activa)
        self.assertIsNotNone(antigua.fecha_retiro)
        actuales = perfil.asignaciones.filter(activa=True)
        self.assertEqual(actuales.count(), 2)
        self.assertEqual(actuales.get(categoria=self.u7).funcion, "ENTRENADOR_PRINCIPAL")
        self.assertEqual(actuales.get(categoria=self.u13v).funcion, "ASISTENTE")

    def test_detalle_muestra_modal_y_no_retira_al_abrirlo(self):
        usuario = Usuario.objects.create_user(rut="17888999-0", password="Clave.Existente2026!")
        usuario.groups.add(self.trainer_group)
        perfil = PerfilEntrenador.objects.create(usuario=usuario)
        perfil.categorias.add(self.u7)
        asignacion = AsignacionCuerpoTecnico.objects.create(
            perfil=perfil, categoria=self.u7, funcion="ASISTENTE"
        )

        respuesta = self.client.get(reverse("deportivo:detalle_cuerpo_tecnico", args=[usuario.pk]))

        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, '<dialog class="ct-modal"', html=False)
        self.assertContains(respuesta, "data-abrir-retiro", html=False)
        self.assertContains(respuesta, "data-cerrar-retiro", html=False)
        self.assertContains(respuesta, "Confirmación de acción sensible")
        self.assertContains(respuesta, '<h2 id="ct-modal-retiro-titulo">Retirar del cuerpo técnico</h2>', html=False)
        html_modal = respuesta.content
        inicio_modal = html_modal.index(b'<dialog class="ct-modal"')
        etiqueta = html_modal.index("Confirmación de acción sensible".encode("utf-8"), inicio_modal)
        titulo = html_modal.index("Retirar del cuerpo técnico".encode("utf-8"), inicio_modal)
        self.assertLess(etiqueta, titulo, "La etiqueta de acción sensible debe aparecer antes del título.")
        self.assertContains(respuesta, "ct-modal__contenido", html=False)
        self.assertContains(respuesta, "estilo-modal-retiro-cuerpo-tecnico", html=False)
        self.assertContains(respuesta, "Sí, retirar del cuerpo técnico")
        self.assertContains(respuesta, "js/modal-retiro-cuerpo-tecnico.js")
        usuario.refresh_from_db()
        asignacion.refresh_from_db()
        self.assertTrue(usuario.groups.filter(name="Entrenador").exists())
        self.assertTrue(asignacion.activa)

    def test_retirar_no_elimina_otros_roles_ni_historial(self):
        usuario = Usuario.objects.create_user(rut="17888999-0", password="Clave.Existente2026!")
        usuario.groups.add(self.trainer_group)
        secretary, _ = Group.objects.get_or_create(name="Secretaría")
        usuario.groups.add(secretary)
        perfil = PerfilEntrenador.objects.create(usuario=usuario)
        perfil.categorias.add(self.u7)
        asignacion = AsignacionCuerpoTecnico.objects.create(perfil=perfil, categoria=self.u7, funcion="ASISTENTE")
        respuesta = self.client.post(reverse("deportivo:retirar_cuerpo_tecnico", args=[usuario.pk]))
        self.assertRedirects(respuesta, reverse("deportivo:cuerpo_tecnico"))
        usuario.refresh_from_db()
        asignacion.refresh_from_db()
        self.assertTrue(usuario.is_active)
        self.assertTrue(usuario.groups.filter(name="Secretaría").exists())
        self.assertFalse(usuario.groups.filter(name="Entrenador").exists())
        self.assertFalse(asignacion.activa)
        self.assertEqual(AsignacionCuerpoTecnico.objects.filter(pk=asignacion.pk).count(), 1)

    def test_usuario_sin_administracion_no_gestiona_cuerpo_tecnico(self):
        otro = Usuario.objects.create_user(rut="44444444-4", password="Clave.Otro2026!")
        self.client.force_login(otro)
        respuesta = self.client.get(reverse("deportivo:cuerpo_tecnico"))
        self.assertEqual(respuesta.status_code, 302)
        self.assertEqual(respuesta["Location"], reverse("panel"))

    def test_invitacion_expirada_no_activa_la_cuenta(self):
        usuario = Usuario.objects.create_user(rut="17888999-0", password=None, is_active=False, email="joaquin@example.com")
        invitacion = InvitacionCuerpoTecnico.objects.create(
            usuario=usuario,
            creada_por=self.admin,
            expira_en=timezone.now() - timedelta(days=1),
        )
        from django.contrib.auth.tokens import default_token_generator
        from django.utils.encoding import force_bytes
        from django.utils.http import urlsafe_base64_encode
        uid = urlsafe_base64_encode(force_bytes(usuario.pk))
        token = default_token_generator.make_token(usuario)
        respuesta = self.client.get(reverse("deportivo:activar_cuenta_cuerpo_tecnico", kwargs={"uidb64": uid, "token": token}))
        self.assertContains(respuesta, "Invitación no disponible")
        usuario.refresh_from_db()
        invitacion.refresh_from_db()
        self.assertFalse(usuario.is_active)
        self.assertIsNone(invitacion.usada_en)

    def test_invitacion_valida_permite_activar_la_cuenta(self):
        usuario = Usuario.objects.create_user(rut="17888999-0", password=None, is_active=False, email="joaquin@example.com")
        usuario.groups.add(self.trainer_group)
        invitacion = InvitacionCuerpoTecnico.objects.create(
            usuario=usuario,
            creada_por=self.admin,
            expira_en=timezone.now() + timedelta(days=2),
        )
        from django.contrib.auth.tokens import default_token_generator
        from django.utils.encoding import force_bytes
        from django.utils.http import urlsafe_base64_encode
        uid = urlsafe_base64_encode(force_bytes(usuario.pk))
        token = default_token_generator.make_token(usuario)
        url = reverse("deportivo:activar_cuenta_cuerpo_tecnico", kwargs={"uidb64": uid, "token": token})
        respuesta = self.client.post(url, {"new_password1": "Ayllu.Fuerte2026!", "new_password2": "Ayllu.Fuerte2026!"})
        self.assertRedirects(respuesta, reverse("activacion_completa"))
        usuario.refresh_from_db()
        invitacion.refresh_from_db()
        self.assertTrue(usuario.is_active)
        self.assertTrue(usuario.check_password("Ayllu.Fuerte2026!"))
        self.assertIsNotNone(invitacion.usada_en)

    def test_doble_confirmacion_preserva_asignaciones(self):
        url = reverse("deportivo:crear_cuerpo_tecnico")
        datos = self.payload()
        self.client.post(url, datos)
        usuario = Usuario.objects.get(rut=datos["rut"])
        original = list(usuario.perfil_entrenador.asignaciones.values())
        datos["categorias"] = [self.u13v.pk]
        datos[f"funcion_{self.u13v.pk}"] = "GENERAL"
        self.assertRedirects(self.client.post(url, datos), reverse("deportivo:detalle_cuerpo_tecnico", args=[usuario.pk]))
        self.assertEqual(list(usuario.perfil_entrenador.asignaciones.values()), original)
        self.assertEqual(len(mail.outbox), 1)

    def test_cambio_de_cuenta_entre_identificacion_y_alta(self):
        datos = self.payload()
        cuenta = Usuario.objects.create_user(rut=datos["rut"], password=None)
        r = self.client.post(reverse("deportivo:crear_cuerpo_tecnico"), datos)
        self.assertContains(r, "Vuelve a comprobar el RUT")
        self.assertFalse(cuenta.groups.exists())

    def test_identidad_y_asignaciones_invalidas_conservan_el_formulario(self):
        url = reverse("deportivo:crear_cuerpo_tecnico")
        self.admin.email = "ocupado@example.com"
        self.admin.save()
        for cambios, campo in [
            ({"first_name":"123"}, "first_name"), ({"apellido_paterno":"###"}, "apellido_paterno"),
            ({"apellido_materno":""}, "apellido_materno"), ({"email":"OCUPADO@example.com"}, "email"),
            ({"email":"incorrecto"}, "email"), ({"telefono":"abc"}, "telefono"),
            ({f"funcion_{self.u13v.pk}":"GENERAL"}, f"funcion_{self.u13v.pk}"),
            ({f"funcion_{self.u7.pk}":"SIN_DEFINIR"}, f"funcion_{self.u7.pk}"),
            ({"categorias":[]}, "categorias"), ({f"funcion_{self.u7.pk}":""}, f"funcion_{self.u7.pk}"),
        ]:
            with self.subTest(campo=campo):
                r = self.client.post(url, self.payload(**cambios))
                self.assertIn(campo, {**r.context["form"].errors, **r.context["identidad"].errors})
                self.assertFalse(Usuario.objects.filter(rut="17888999-0").exists())
        self.assertIn("rut",self.client.post(url, {"rut":"17.888.999-9"}).context["form"].errors)

    def test_editar_ignora_identidad_y_permisos(self):
        self.client.post(reverse("deportivo:crear_cuerpo_tecnico"), self.payload())
        usuario = Usuario.objects.get(rut="17888999-0")
        anterior = (usuario.rut, usuario.first_name, usuario.last_name, usuario.email, usuario.telefono, usuario.password)
        self.client.post(reverse("deportivo:editar_cuerpo_tecnico", args=[usuario.pk]), {
            "categorias":[self.u7.pk], f"funcion_{self.u7.pk}":"GENERAL", "rut":self.admin.rut,
            "first_name":"Cambio", "last_name":"Cambio", "email":"nuevo@example.com", "telefono":"cambio",
            "is_active":"on", "is_superuser":"on",
        })
        usuario.refresh_from_db()
        self.assertEqual(anterior,(usuario.rut, usuario.first_name, usuario.last_name, usuario.email, usuario.telefono, usuario.password))
        self.assertFalse(usuario.is_active or usuario.is_superuser)
        self.assertEqual(usuario.perfil_entrenador.asignaciones.get(activa=True).funcion, "GENERAL")

    def test_renovar_invitacion_vencida_invalida_token_anterior(self):
        from django.contrib.auth.tokens import default_token_generator
        self.client.post(reverse("deportivo:crear_cuerpo_tecnico"), self.payload())
        usuario = Usuario.objects.get(rut="17888999-0")
        token = default_token_generator.make_token(usuario)
        invitacion = usuario.invitacion_cuerpo_tecnico
        invitacion.expira_en = timezone.now() - timedelta(days=1)
        invitacion.save()
        detalle = reverse("deportivo:detalle_cuerpo_tecnico", args=[usuario.pk])
        self.assertContains(self.client.get(detalle), "Invitación vencida")
        self.client.post(reverse("deportivo:reenviar_invitacion_cuerpo_tecnico", args=[usuario.pk]))
        usuario.refresh_from_db()
        self.assertFalse(default_token_generator.check_token(usuario,token))
        self.assertContains(self.client.get(detalle), "Pendiente de activación")
        self.assertEqual(len(mail.outbox), 2)

    def test_reutilizacion_no_habilita_una_cuenta_inhabilitada(self):
        usuario = Usuario.objects.create_user(rut="17888999-0",password="Clave.Antigua2026!",is_active=False)
        self.client.post(reverse("deportivo:crear_cuerpo_tecnico"), self.payload())
        pagina = self.client.get(reverse("deportivo:detalle_cuerpo_tecnico", args=[usuario.pk]))
        self.assertContains(pagina,"Inhabilitada")
        self.assertNotContains(pagina,"Reenviar invitación")
        self.client.post(reverse("deportivo:reenviar_invitacion_cuerpo_tecnico", args=[usuario.pk]))
        usuario.refresh_from_db()
        self.assertFalse(usuario.is_active)
        self.assertFalse(InvitacionCuerpoTecnico.objects.filter(usuario=usuario).exists())
        self.assertTrue(usuario.check_password("Clave.Antigua2026!"))

    def test_filtros_rut_paginacion_y_retorno(self):
        from urllib.parse import urlencode
        self.client.post(reverse("deportivo:crear_cuerpo_tecnico"), self.payload())
        usuario = Usuario.objects.get(rut="17888999-0")
        url = reverse("deportivo:cuerpo_tecnico")
        for q in ("17.888.999-0", "178889990", "Joaquin Soto"):
            params = dict(q=q, categoria=self.u9.pk, funcion="ASISTENTE", estado="pendiente")
            self.assertContains(self.client.get(url,params), "1 integrante")
            detalle = self.client.get(reverse("deportivo:detalle_cuerpo_tecnico",args=[usuario.pk]),params)
            self.assertContains(detalle,(url+"?"+urlencode(params)).replace("&","&amp;"))
        self.assertContains(self.client.get(url,{"categoria":self.u7.pk,"funcion":"ASISTENTE"}),"0 integrantes")
        for i in range(16):
            base = str(81000300+i)
            dv = -sum(int(d)*(2+k%6) for k,d in enumerate(reversed(base))) % 11
            cuenta = Usuario.objects.create_user(rut=f"{base}-{'0123456789K'[dv]}")
            cuenta.groups.add(self.trainer_group)
        self.assertEqual(len(self.client.get(url,{"page":2}).context["pagina"]),2)

    def test_otro_rol_no_puede_leer_ni_modificar_integrantes(self):
        self.client.post(reverse("deportivo:crear_cuerpo_tecnico"), self.payload())
        u = Usuario.objects.get(rut="17888999-0")
        otra = Usuario.objects.create_user(rut="44444444-4", is_staff=True, is_superuser=True)
        self.client.force_login(otra)
        for nombre in ("detalle_cuerpo_tecnico","editar_cuerpo_tecnico","reenviar_invitacion_cuerpo_tecnico","retirar_cuerpo_tecnico"):
            ruta = reverse("deportivo:"+nombre,args=[u.pk])
            self.assertRedirects(self.client.post(ruta),reverse("panel"),fetch_redirect_response=False)
        self.assertTrue(u.groups.filter(name="Entrenador").exists())

    def test_edicion_conserva_vinculo_anterior_sin_inventar_historial(self):
        usuario = Usuario.objects.create_user(rut="17888999-0", password=None)
        usuario.groups.add(self.trainer_group)
        perfil = PerfilEntrenador.objects.create(usuario=usuario)
        perfil.categorias.add(self.u7)
        url = reverse("deportivo:editar_cuerpo_tecnico", args=[usuario.pk])
        respuesta = self.client.post(url, {
            "categorias": [self.u7.pk], f"funcion_{self.u7.pk}": "SIN_DEFINIR",
        })
        self.assertEqual(respuesta.status_code, 302)
        self.assertFalse(perfil.asignaciones.exists())
        self.assertTrue(perfil.categorias.filter(pk=self.u7.pk).exists())

    def test_categoria_inactiva_se_conserva_y_no_admite_nuevas_asignaciones(self):
        self.client.post(reverse("deportivo:crear_cuerpo_tecnico"), self.payload())
        usuario = Usuario.objects.get(rut="17888999-0")
        self.u9.activa = False
        self.u9.save(update_fields=["activa"])
        url = reverse("deportivo:editar_cuerpo_tecnico", args=[usuario.pk])
        respuesta = self.client.post(url, {
            "categorias": [self.u7.pk, self.u9.pk], f"funcion_{self.u7.pk}": "GENERAL",
            f"funcion_{self.u9.pk}": "GENERAL",
        })
        self.assertIn("categorias", respuesta.context["form"].errors)
        self.client.post(url, {"categorias": [self.u7.pk], f"funcion_{self.u7.pk}": "GENERAL"})
        self.assertTrue(usuario.perfil_entrenador.asignaciones.filter(
            categoria=self.u9, funcion="ASISTENTE", activa=True).exists())
