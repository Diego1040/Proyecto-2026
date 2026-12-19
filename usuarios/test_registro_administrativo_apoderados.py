from datetime import date
from smtplib import SMTPException
from unittest.mock import patch
from urllib.parse import urlsplit

from django.contrib.auth.models import Group
from django.core import mail
from django.core.cache import cache
from django.db import IntegrityError
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .models import Apoderado, ApoderadoJugador, Auditoria, Jugador, SolicitudInscripcion, Usuario


CORREO = "patricia@example.invalid"
RUT = "12345678-5"
CLAVE = "CuentaFicticia.2026!"


@override_settings(MAILERS={"default": {"BACKEND": "django.core.mail.backends.locmem.EmailBackend"}})
class RegistroAdministrativoApoderadosTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = Usuario.objects.create_user(rut="99999999-9")
        cls.admin.groups.add(Group.objects.create(name="Administración"))
        cls.otro = Usuario.objects.create_user(rut="22222222-2", is_staff=True, is_superuser=True)
        cls.jugador = Jugador.objects.create(
            rut="44444444-4", nombres="Álex", apellidos="Demo Menor",
            fecha_nacimiento=date(timezone.localdate().year - 12, 1, 1), rama="VARONES", estado="ACTIVO",
        )

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.client.force_login(self.admin)
        self.url = reverse("registrar_gestion_apoderado")

    def datos(self, **cambios):
        return {
            "rut": RUT, "nombres": "Patricia", "apellido_paterno": "Responsable",
            "apellido_materno": "Prueba", "telefono": "+56955556666",
            "email": CORREO, "verificado": "on", **cambios,
        }

    def ficha(self, **cambios):
        return Apoderado.objects.create(**{
            "rut": RUT, "nombres": "Patricia", "apellidos": "Responsable Prueba",
            "telefono": "+56 9 5555 6666", "email": CORREO, **cambios,
        })

    def registrar(self, **cambios):
        with self.captureOnCommitCallbacks(execute=True):
            respuesta = self.client.post(self.url, self.datos(**cambios))
        apoderado = Apoderado.objects.get(rut=RUT)
        self.assertRedirects(respuesta, reverse("detalle_gestion_apoderado", args=[apoderado.pk]))
        return apoderado

    def reenviar(self, apoderado, **cambios):
        datos = {"verificado": "on", "correo_confirmado": apoderado.email, **cambios}
        with self.captureOnCommitCallbacks(execute=True):
            return self.client.post(reverse("reenviar_activacion_apoderado", args=[apoderado.pk]), datos)

    def resultado_reenvio(self):
        evento = Auditoria.objects.filter(accion="REENVIO_ACTIVACION_APODERADO").latest("pk")
        self.assertEqual(evento.usuario, self.admin)
        self.assertEqual(set(evento.detalle), {"cuenta_id", "resultado"})
        return evento.detalle["resultado"]

    def test_permisos_metodos_y_csrf(self):
        ficha = self.ficha()
        reenvio = reverse("reenviar_activacion_apoderado", args=[ficha.pk])
        self.assertContains(self.client.get(reverse("gestion_apoderados")), self.url)
        formulario = self.client.get(self.url)
        self.assertNotContains(formulario, 'type="password"')
        self.assertContains(formulario, 'data-telefono="cl-estricto"')
        self.assertContains(formulario, "novalidate data-registro-apoderado")
        self.assertContains(formulario, 'type="submit" disabled>Registrar apoderado')
        self.assertContains(formulario, 'id="id_rut_aviso"')
        self.assertEqual(self.client.get(reenvio).status_code, 405)
        csrf = Client(enforce_csrf_checks=True)
        csrf.force_login(self.admin)
        for ruta in (self.url, reenvio):
            self.assertEqual(csrf.post(ruta, self.datos()).status_code, 403)
        self.client.logout()
        self.assertEqual(self.client.get(self.url).status_code, 302)
        self.assertEqual(self.client.post(reenvio).status_code, 302)
        self.client.force_login(self.otro)
        for ruta in (self.url, reenvio):
            self.assertEqual(self.client.post(ruta, self.datos()).status_code, 403)
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.assertFalse(Auditoria.objects.exists())
        self.assertEqual(mail.outbox, [])

    def test_validacion_de_identidad_y_alta_auditada_con_envio_unico(self):
        for campo, valor in (("verificado", ""), ("rut", "12345678-0"), ("telefono", "no válido")):
            respuesta = self.client.post(self.url, self.datos(**{campo: valor}))
            self.assertIn(campo, respuesta.context["form"].errors)
        self.assertFalse(Apoderado.objects.exists())
        apoderado = self.registrar(password=CLAVE, is_active="on", is_staff="on", is_superuser="on")
        cuenta = apoderado.usuario
        self.assertFalse(cuenta.is_active)
        self.assertFalse(cuenta.has_usable_password())
        self.assertFalse(cuenta.is_staff or cuenta.is_superuser or cuenta.groups.exists() or cuenta.user_permissions.exists())
        self.assertEqual(cuenta.email, CORREO)
        self.assertEqual(cuenta.rut, RUT)
        self.assertFalse(apoderado.vinculos_jugadores.exists())
        self.assertFalse(SolicitudInscripcion.objects.exists())
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, [CORREO])
        eventos = Auditoria.objects.filter(entidad="Apoderado", entidad_id=apoderado.pk, usuario=self.admin)
        self.assertEqual(eventos.get(accion="REGISTRO_ADMINISTRATIVO_APODERADO").detalle, {"cuenta_id": cuenta.pk})
        self.assertEqual(eventos.get(accion="ENVIO_ACTIVACION_APODERADO").detalle, {"cuenta_id": cuenta.pk, "resultado": "aceptado"})

    def test_ficha_coincidente_se_reutiliza_y_conserva_vinculos(self):
        ficha = self.ficha()
        vinculo = ApoderadoJugador.objects.create(apoderado=ficha, jugador=self.jugador, parentesco="Madre")
        discrepante = self.client.post(self.url, self.datos(email="otro@example.invalid"))
        self.assertContains(discrepante, "Requieren revisión administrativa")
        ficha.refresh_from_db()
        self.assertIsNone(ficha.usuario_id)
        self.assertEqual(ficha.email, CORREO)
        self.assertFalse(Usuario.objects.filter(rut=RUT).exists())
        apoderado = self.registrar()
        self.assertEqual(apoderado.pk, ficha.pk)
        self.assertEqual(list(apoderado.vinculos_jugadores.all()), [vinculo])

    def test_cuenta_existente_y_correo_ajeno_no_se_modifican(self):
        existente = Usuario.objects.create_user(rut=RUT, email=CORREO, password=CLAVE)
        datos_anteriores = (existente.password, existente.email, existente.is_active)
        for activo in (True, False):
            existente.is_active = activo
            existente.save(update_fields=["is_active"])
            with self.captureOnCommitCallbacks(execute=True):
                respuesta = self.client.post(self.url, self.datos())
            self.assertContains(respuesta, "Ese RUT ya tiene una cuenta")
            existente.refresh_from_db()
            self.assertEqual((existente.password, existente.email, existente.is_active), (*datos_anteriores[:2], activo))
        duplicado = self.client.post(self.url, self.datos(rut="11111111-1", email=CORREO.upper()))
        self.assertContains(duplicado, "El correo pertenece a otra cuenta")
        self.assertFalse(Apoderado.objects.exists())
        self.assertFalse(Auditoria.objects.exists())
        self.assertEqual(mail.outbox, [])

    def test_fallo_en_auditoria_de_alta_revierte_cuenta_ficha_y_envio(self):
        with patch("usuarios.services_registro_apoderados.registrar_auditoria", side_effect=IntegrityError):
            with self.captureOnCommitCallbacks(execute=True) as callbacks:
                respuesta = self.client.post(self.url, self.datos())
        self.assertEqual(respuesta.status_code, 200)
        self.assertFalse(Usuario.objects.filter(rut=RUT).exists())
        self.assertFalse(Apoderado.objects.exists())
        self.assertEqual(callbacks, [])
        self.assertEqual(mail.outbox, [])

    def test_fallo_envio_y_reenvio_limitado_usan_correo_guardado(self):
        with patch("usuarios.services.send_mail", side_effect=SMTPException):
            apoderado = self.registrar()
        cuenta = apoderado.usuario
        evento = Auditoria.objects.get(accion="ENVIO_ACTIVACION_APODERADO")
        self.assertEqual(evento.detalle["resultado"], "fallo")
        self.assertFalse(cuenta.is_active)
        ficha = self.client.get(reverse("detalle_gestion_apoderado", args=[apoderado.pk]))
        self.assertContains(ficha, "data-modal-reenvio")
        self.assertContains(ficha, 'type="submit" name="verificado" value="on">Reenviar activación')
        self.assertContains(ficha, "data-cancelar-reenvio")
        self.assertNotContains(ficha, "verificar_reenvio")
        self.assertEqual(self.reenviar(apoderado).status_code, 302)
        self.assertEqual(self.resultado_reenvio(), "en_espera")
        cache.delete(f"activacion-reenvio:{cuenta.pk}")
        self.reenviar(apoderado, correo_confirmado="otro@example.invalid")
        self.assertEqual(self.resultado_reenvio(), "no_elegible")
        self.reenviar(apoderado, verificado="")
        self.assertEqual(self.resultado_reenvio(), "no_elegible")
        self.assertEqual(mail.outbox, [])
        self.reenviar(apoderado, email="otro@example.invalid")
        self.assertEqual(self.resultado_reenvio(), "aceptado")
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, [CORREO])

    def test_reenvio_rechaza_discrepancias_cuentas_protegidas_y_deshabilitadas(self):
        apoderado = self.registrar()
        cuenta = apoderado.usuario
        cache.delete(f"activacion-reenvio:{cuenta.pk}")
        ruta = reverse("detalle_gestion_apoderado", args=[apoderado.pk])
        correo_distinto = "otro@example.invalid"
        cuenta.email = correo_distinto
        cuenta.save(update_fields=["email"])
        self.assertNotContains(self.client.get(ruta), "Reenviar activación")
        self.reenviar(apoderado, correo_confirmado=correo_distinto)
        self.assertEqual(self.resultado_reenvio(), "no_elegible")
        cuenta.email = CORREO
        cuenta.save(update_fields=["email"])
        Usuario.objects.create_user(rut="11111111-1", email=CORREO.upper())
        self.reenviar(apoderado)
        self.assertEqual(self.resultado_reenvio(), "no_elegible")
        Usuario.objects.filter(rut="11111111-1").update(email="distinto@example.invalid")
        grupo = Group.objects.create(name="Entrenador")
        cuenta.groups.add(grupo)
        self.reenviar(apoderado)
        self.assertEqual(self.resultado_reenvio(), "no_elegible")
        cuenta.groups.remove(grupo)
        cuenta.set_password(CLAVE)
        cuenta.activado_en = timezone.now()
        for activo in (False, True):
            cuenta.is_active = activo
            cuenta.save(update_fields=["password", "activado_en", "is_active"])
            anterior = cuenta.password
            self.reenviar(apoderado)
            self.assertEqual(self.resultado_reenvio(), "no_elegible")
            cuenta.refresh_from_db()
            self.assertEqual((cuenta.is_active, cuenta.password, cuenta.email), (activo, anterior, CORREO))
        self.assertEqual(len(mail.outbox), 1)

    def test_recorrido_desde_registro_hasta_portal_con_jugador_existente(self):
        apoderado = self.registrar()
        cliente_apoderado = Client()
        cliente_apoderado.post(reverse("login"), {"username": RUT, "password": CLAVE})
        self.assertNotIn("_auth_user_id", cliente_apoderado.session)
        vincular = reverse("gestion_vinculo_nuevo", args=["apoderado", apoderado.pk, "crear"])
        respuesta = self.client.post(vincular, {
            "seleccionado": self.jugador.pk, "parentesco": "Madre", "verificado": "on",
            "principal_actual": "0", "revision": "",
        })
        self.assertRedirects(respuesta, reverse("detalle_gestion_apoderado", args=[apoderado.pk]))
        self.assertTrue(apoderado.vinculos_jugadores.filter(activo=True, jugador=self.jugador).exists())
        enlace = next(linea for linea in mail.outbox[0].body.splitlines() if linea.startswith("http"))
        paso = cliente_apoderado.get(urlsplit(enlace).path)
        activacion = cliente_apoderado.post(paso.url, {"new_password1": CLAVE, "new_password2": CLAVE})
        self.assertRedirects(activacion, reverse("activacion_completa"))
        ingreso = cliente_apoderado.post(reverse("login"), {"username": RUT, "password": CLAVE})
        self.assertRedirects(ingreso, reverse("panel"))
        portal = cliente_apoderado.get(reverse("perfil_apoderado"))
        self.assertContains(portal, "Álex Demo Menor")
        self.assertEqual(Jugador.objects.count(), 1)
        self.assertFalse(SolicitudInscripcion.objects.exists())
        self.assertEqual(int(self.client.session["_auth_user_id"]), self.admin.pk)
