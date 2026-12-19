from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from smtplib import SMTPException
from threading import Barrier
from unittest.mock import patch
from urllib.parse import urlsplit

from django.contrib.auth.models import Group
from django.core import mail
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import IntegrityError, OperationalError, close_old_connections
from django.test import Client, RequestFactory, TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode

from deportivo.models import Asistencia, Entrenamiento
from deportivo.services import jugadores_que_puede_reportar
from finanzas.models import Cuota, Pago
from finanzas.views import usuario_puede_pagar_cuota

from .importacion_jugadores import importar_archivo_jugadores
from .models import AlertaSalud, Apoderado, ApoderadoJugador, Auditoria, Jugador, SolicitudInscripcion, Usuario
from .services import cuenta_puede_activarse
from .services_acceso_jugadores import habilitar_acceso_jugador
from .test_importacion_jugadores import fila_base, libro_xlsx
from .tokens import activacion_token_generator


CORREO = "jugador-h@example.invalid"
CLAVE = "CuentaFicticia.2026!"
CORREO_MEMORIA = {"default": {"BACKEND": "django.core.mail.backends.locmem.EmailBackend"}}


@override_settings(MAILERS=CORREO_MEMORIA)
class AccesoAdministrativoJugadoresTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = Usuario.objects.create_user(rut="99999999-9")
        cls.admin.groups.add(Group.objects.create(name="Administración"))
        cls.otro = Usuario.objects.create_user(rut="99999998-0", is_staff=True)
        hoy = timezone.localdate()
        call_command("cargar_categorias", temporada=hoy.year, verbosity=0)
        importar_archivo_jugadores(
            libro_xlsx([fila_base(**{"F.N": date(1990, 1, 1), "CAT.": "T/C"})]),
            temporada=hoy.year, fecha_referencia=hoy,
        )
        cls.jugador = Jugador.objects.get(rut="11111111-1")

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.client.force_login(self.admin)
        self.alta = reverse("habilitar_acceso_jugador", args=[self.jugador.pk])
        self.ficha = reverse("detalle_gestion_jugador", args=[self.jugador.pk])
        self.retorno = reverse(
            "detalle_gestion_jugador", args=[self.jugador.pk], query={"volver": reverse("gestion_jugadores")},
        )
        self.reenvio = reverse("reenviar_activacion_jugador", args=[self.jugador.pk])

    def datos(self, **cambios):
        self.jugador.refresh_from_db()
        return {
            "email": CORREO, "telefono": "+56912345678", "verificado": "on",
            "revision": self.jugador.updated_at.isoformat(), **cambios,
        }

    def habilitar(self, **cambios):
        with self.captureOnCommitCallbacks(execute=True):
            respuesta = self.client.post(self.alta, self.datos(**cambios))
        self.assertRedirects(respuesta, self.retorno)
        self.jugador.refresh_from_db()
        return self.jugador.usuario

    def reenviar(self, **cambios):
        with self.captureOnCommitCallbacks(execute=True):
            respuesta = self.client.post(self.reenvio, {
                "verificado": "on", "correo_confirmado": CORREO, **cambios,
            })
        self.assertRedirects(respuesta, self.retorno)
        auditoria = Auditoria.objects.filter(accion="REENVIO_ACTIVACION_JUGADOR").latest("pk")
        self.assertEqual(auditoria.usuario, self.admin)
        self.assertEqual(set(auditoria.detalle), {"cuenta_id", "resultado"})
        return auditoria.detalle["resultado"]

    def test_importado_activa_y_conserva_ficha_y_antecedentes(self):
        jugador = self.jugador
        jugador.telefono_contacto_apoderado_importado = "+56944445555"
        jugador.save(update_fields=["telefono_contacto_apoderado_importado"])
        hoy = timezone.localdate()
        cuota = Cuota.objects.create(
            jugador=jugador, periodo=hoy.replace(day=1), monto=10000,
            fecha_vencimiento=hoy, estado=Cuota.Estado.PAGADA,
        )
        pago = Pago.objects.create(
            cuota=cuota, usuario=self.admin, monto=10000, estado=Pago.Estado.CONFIRMADO,
            medio_pago=Pago.MedioPago.EFECTIVO,
        )
        entrenamiento = Entrenamiento.objects.create(
            categoria=jugador.categoria_actual, nombre="Práctica ficticia",
            duracion=45, fecha=hoy, creado_por=self.admin,
        )
        Asistencia.objects.create(entrenamiento=entrenamiento, jugador=jugador, registrado_por=self.admin)
        AlertaSalud.objects.create(jugador=jugador, tipo="Alerta ficticia", descripcion="Prueba")
        apoderado = Apoderado.objects.create(rut="12345678-5", nombres="Ana", apellidos="Prueba", telefono="+56912345678")
        ApoderadoJugador.objects.create(jugador=jugador, apoderado=apoderado, parentesco="Madre")

        def antecedentes():
            ficha = Jugador.objects.filter(pk=jugador.pk).values().get()
            for campo in ("usuario_id", "email", "telefono", "updated_at"):
                ficha.pop(campo)
            return [
                ficha, list(jugador.historial_categorias.values()), list(jugador.alertas_salud.values()),
                list(jugador.asistencias.values()), list(jugador.vinculos_apoderados.values()),
                list(jugador.cuotas.values()), list(cuota.pagos.values()),
            ]

        antes = antecedentes()
        self.assertContains(self.client.get(self.ficha), self.alta)
        formulario = self.client.get(self.alta)
        self.assertContains(formulario, "11.111.111-1")
        self.assertEqual(set(formulario.context["form"].fields), {"email", "telefono", "verificado", "revision"})
        self.assertNotContains(formulario, 'type="password"')
        cuenta = self.habilitar(telefono="", estado="INACTIVO", is_staff="on", password=CLAVE, rut="22222222-2")
        self.assertEqual(cuenta.rut, jugador.rut)
        self.assertFalse(cuenta.is_active or cuenta.has_usable_password() or cuenta.is_staff or cuenta.groups.exists())
        self.assertTrue(cuenta.activacion_administrativa_jugador_pendiente)
        self.assertEqual(jugador.telefono, "")
        self.assertEqual(jugador.email, CORREO)
        self.assertEqual(mail.outbox[0].to, [CORREO])
        self.assertEqual(len(mail.outbox), 1)
        evento = Auditoria.objects.get(accion="HABILITACION_ADMINISTRATIVA_ACCESO_JUGADOR")
        self.assertEqual((evento.usuario, evento.entidad_id, evento.detalle), (self.admin, jugador.pk, {"cuenta_id": cuenta.pk}))
        self.assertContains(self.client.get(self.ficha), "Reenviar activación")

        cliente = Client()
        cliente.post(reverse("login"), {"username": jugador.rut, "password": CLAVE})
        self.assertNotIn("_auth_user_id", cliente.session)
        enlace = next(linea for linea in mail.outbox[0].body.splitlines() if linea.startswith("http"))
        paso = cliente.get(urlsplit(enlace).path)
        respuesta = cliente.post(paso.url, {"new_password1": CLAVE, "new_password2": CLAVE})
        self.assertRedirects(respuesta, reverse("activacion_completa"))
        cuenta.refresh_from_db()
        self.assertTrue(cuenta.is_active)
        self.assertFalse(cuenta.activacion_administrativa_jugador_pendiente)
        self.assertTrue(Auditoria.objects.filter(accion="ACTIVACION_ADMINISTRATIVA_JUGADOR_COMPLETADA", usuario=cuenta).exists())
        self.assertNotContains(self.client.get(self.ficha), "Reenviar activación")
        self.assertRedirects(cliente.post(reverse("login"), {"username": jugador.rut, "password": CLAVE}), reverse("panel"))
        self.assertEqual(cliente.get(reverse("perfil_jugador")).context["jugador"].pk, jugador.pk)
        self.assertContains(cliente.get(reverse("finanzas:mis_cuotas")), "Alex")
        self.assertEqual(cliente.get(reverse("finanzas:comprobante_pago", args=[pago.pk])).status_code, 200)
        self.assertTrue(usuario_puede_pagar_cuota(cuenta, cuota))
        self.assertTrue(jugadores_que_puede_reportar(cuenta).filter(pk=jugador.pk).exists())
        self.assertEqual(antecedentes(), antes)
        self.assertEqual(Jugador.objects.count(), 1)
        self.assertFalse(SolicitudInscripcion.objects.exists())

    def test_rechaza_menor_en_todo_competidor_y_fichas_no_elegibles(self):
        hoy = timezone.localdate()
        self.jugador.fecha_nacimiento = hoy - timedelta(days=17 * 365)
        self.jugador.save(update_fields=["fecha_nacimiento"])
        self.assertIn("Todo Competidor", self.jugador.categoria_actual.nombre)
        self.assertNotContains(self.client.get(self.ficha), "Habilitar acceso")
        self.assertRedirects(self.client.post(self.alta, self.datos()), self.retorno)
        self.jugador.fecha_nacimiento = date(1990, 1, 1)
        for estado in ("INACTIVO", "PENDIENTE", "RECHAZADO"):
            self.jugador.estado = estado
            self.jugador.save(update_fields=["fecha_nacimiento", "estado"])
            self.assertNotContains(self.client.get(self.ficha), "Habilitar acceso")
            self.assertRedirects(self.client.post(self.alta, self.datos()), self.retorno)
        self.jugador.estado = "ACTIVO"
        self.jugador.save(update_fields=["estado"])
        solicitud = SolicitudInscripcion.objects.create(jugador=self.jugador, estado="EN_REVISION")
        self.assertRedirects(self.client.post(self.alta, self.datos()), self.retorno)
        self.assertFalse(Usuario.objects.filter(rut=self.jugador.rut).exists())
        solicitud.refresh_from_db()
        self.assertEqual(solicitud.estado, "EN_REVISION")
        self.assertEqual(mail.outbox, [])

    def test_conflictos_cuenta_correo_y_revision_de_ficha(self):
        correo_largo = "a" * 60 + "@" + ".".join(["b" * 60] * 4) + ".cl"
        invalido = self.client.post(self.alta, {**self.datos(), "email": correo_largo})
        self.assertIn("email", invalido.context["form"].errors)
        datos = self.datos()
        self.jugador.email = "distinto@example.invalid"
        self.jugador.save(update_fields=["email", "updated_at"])
        self.assertContains(self.client.post(self.alta, datos), "La ficha cambió")
        self.assertContains(self.client.post(self.alta, self.datos()), "El correo es diferente")
        self.jugador.email = ""
        self.jugador.save(update_fields=["email"])
        otra = Usuario.objects.create_user(rut="22222222-2", email=CORREO.upper())
        self.assertContains(self.client.post(self.alta, self.datos()), "El correo pertenece a otra cuenta")
        otra.email = "distinto@example.invalid"
        otra.save(update_fields=["email"])
        existente = Usuario.objects.create_user(rut=self.jugador.rut, email="existente@example.invalid", is_active=False)
        grupo = Group.objects.create(name="Entrenador")
        for activo, clave in ((False, None), (True, CLAVE), (False, CLAVE)):
            existente.is_active = activo
            existente.set_password(clave)
            existente.save()
            if activo:
                existente.groups.add(grupo)
            anterior = (existente.password, existente.email, list(existente.groups.values_list("pk", flat=True)))
            self.assertContains(self.client.post(self.alta, self.datos()), "El RUT ya está registrado")
            existente.refresh_from_db()
            self.assertEqual(anterior, (existente.password, existente.email, list(existente.groups.values_list("pk", flat=True))))
            self.assertEqual(existente.is_active, activo)
        self.jugador.refresh_from_db()
        self.assertIsNone(self.jugador.usuario_id)
        self.assertEqual(mail.outbox, [])

    def test_permisos_csrf_confirmacion_y_rollback(self):
        self.assertEqual(self.client.get(self.reenvio).status_code, 405)
        csrf = Client(enforce_csrf_checks=True)
        csrf.force_login(self.admin)
        for ruta in (self.alta, self.reenvio):
            self.assertEqual(csrf.post(ruta, self.datos()).status_code, 403)
        self.client.logout()
        self.assertEqual(self.client.get(self.alta).status_code, 302)
        self.assertEqual(self.client.post(self.reenvio).status_code, 302)
        self.client.force_login(self.otro)
        self.assertEqual(self.client.get(self.alta).status_code, 403)
        for ruta in (self.alta, self.reenvio):
            self.assertEqual(self.client.post(ruta, self.datos()).status_code, 403)
        self.client.force_login(self.admin)
        self.assertIn("verificado", self.client.post(self.alta, self.datos(verificado="")).context["form"].errors)
        with patch("usuarios.services_acceso_jugadores.registrar_auditoria", side_effect=IntegrityError):
            with self.captureOnCommitCallbacks(execute=True) as callbacks:
                self.assertEqual(self.client.post(self.alta, self.datos()).status_code, 200)
        self.assertEqual(callbacks, [])
        self.jugador.refresh_from_db()
        self.assertIsNone(self.jugador.usuario_id)
        self.assertFalse(Usuario.objects.filter(rut=self.jugador.rut).exists())
        self.assertFalse(Auditoria.objects.exists())
        self.assertEqual(mail.outbox, [])

    def test_fallo_de_correo_y_reenvio_limitado_al_destino_confirmado(self):
        with patch("usuarios.services.send_mail", side_effect=SMTPException):
            cuenta = self.habilitar()
        self.assertTrue(cuenta.activacion_administrativa_jugador_pendiente)
        self.assertFalse(cuenta.is_active)
        self.assertEqual(Auditoria.objects.get(accion="ENVIO_ACTIVACION_JUGADOR").detalle["resultado"], "fallo")
        self.assertEqual(self.reenviar(), "en_espera")
        cache.delete(f"activacion-reenvio:{cuenta.pk}")
        self.assertEqual(self.reenviar(correo_confirmado="otro@example.invalid"), "no_elegible")
        self.assertEqual(self.reenviar(verificado=""), "no_elegible")
        self.assertEqual(mail.outbox, [])
        self.assertEqual(self.reenviar(email="otro@example.invalid"), "aceptado")
        self.assertEqual([mensaje.to for mensaje in mail.outbox], [[CORREO]])
        self.assertEqual(self.reenviar(), "en_espera")

    def test_una_ficha_asociada_no_activa_inscripcion_publica_en_tramite(self):
        cuenta = Usuario.objects.create_user(rut=self.jugador.rut, email=CORREO, is_active=False)
        self.jugador.usuario = cuenta
        self.jugador.email = CORREO
        self.jugador.save(update_fields=["usuario", "email"])
        SolicitudInscripcion.objects.create(jugador=self.jugador, solicitante=cuenta, estado="PENDIENTE")
        self.assertFalse(cuenta_puede_activarse(cuenta))
        self.assertEqual(self.reenviar(), "no_elegible")
        ruta = reverse("confirmar_activacion", kwargs={
            "uidb64": urlsafe_base64_encode(force_bytes(cuenta.pk)),
            "token": activacion_token_generator.make_token(cuenta),
        })
        self.assertContains(Client().get(ruta), "Enlace no disponible")
        self.assertEqual(mail.outbox, [])

    def test_reenvio_y_token_revalidan_estado_identidad_y_permisos(self):
        cuenta = self.habilitar()
        cache.delete(f"activacion-reenvio:{cuenta.pk}")
        ruta = urlsplit(next(linea for linea in mail.outbox[0].body.splitlines() if linea.startswith("http"))).path
        cliente = Client()
        paso = cliente.get(ruta)
        grupo = Group.objects.create(name="Entrenador")
        cuenta.groups.add(grupo)
        self.assertEqual(self.reenviar(), "no_elegible")
        cuenta.groups.remove(grupo)
        Jugador.objects.filter(pk=self.jugador.pk).update(email="distinto@example.invalid")
        self.assertEqual(self.reenviar(), "no_elegible")
        Jugador.objects.filter(pk=self.jugador.pk).update(email=CORREO, estado="INACTIVO")
        self.assertEqual(self.reenviar(), "no_elegible")
        respuesta = cliente.post(paso.url, {"new_password1": CLAVE, "new_password2": CLAVE})
        self.assertContains(respuesta, "Enlace no disponible")
        cuenta.refresh_from_db()
        self.assertTrue(cuenta.activacion_administrativa_jugador_pendiente)
        self.assertFalse(cuenta.is_active or cuenta.has_usable_password())
        self.assertEqual(len(mail.outbox), 1)


@override_settings(MAILERS=CORREO_MEMORIA)
class ConcurrenciaAccesoJugadoresTest(TransactionTestCase):
    def test_dos_altas_simultaneas_crean_una_cuenta_y_un_correo(self):
        cache.clear()
        self.addCleanup(cache.clear)
        admin = Usuario.objects.create_user(rut="99999999-9")
        admin.groups.add(Group.objects.create(name="Administración"))
        jugador = Jugador.objects.create(
            rut="11111111-1", nombres="Alex", apellidos="Prueba", fecha_nacimiento=date(1990, 1, 1),
            rama="VARONES", estado="ACTIVO",
        )
        revision = jugador.updated_at.isoformat()
        inicio = Barrier(2)

        def operar():
            close_old_connections()
            try:
                usuario = Usuario.objects.get(pk=admin.pk)
                inicio.wait(timeout=10)
                habilitar_acceso_jugador(
                    usuario=usuario, jugador_id=jugador.pk,
                    datos={"email": CORREO, "telefono": "", "verificado": True, "revision": revision},
                    request=RequestFactory().get("/"), informar=lambda resultado: None,
                )
                return "creado"
            except (ValidationError, IntegrityError, OperationalError):
                return "rechazado"
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as ejecutor:
            pendientes = [ejecutor.submit(operar) for _ in range(2)]
            self.assertCountEqual([resultado.result(timeout=20) for resultado in pendientes], ["creado", "rechazado"])
        self.assertEqual(Usuario.objects.filter(rut=jugador.rut).count(), 1)
        self.assertEqual(Jugador.objects.count(), 1)
        self.assertEqual(Auditoria.objects.filter(accion="HABILITACION_ADMINISTRATIVA_ACCESO_JUGADOR").count(), 1)
        self.assertEqual(len(mail.outbox), 1)
