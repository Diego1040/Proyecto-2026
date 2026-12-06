from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import date, datetime, time, timedelta, timezone as utc
from io import StringIO
from threading import Barrier
from unittest.mock import patch

from django.contrib.auth.models import Group
from django.core import mail
from django.core.management import call_command
from django.db import connection, connections
from django.test import Client, TestCase, TransactionTestCase
from django.urls import reverse

from deportivo.models import Nomina, NominaJugador, ReporteLesion
from deportivo.services import candidatos_nomina, jugadores_activos_en
from finanzas.models import Cuota
from finanzas.services import jugadores_con_cobertura_mensual
from .inactividad import procesar_periodos
from .models import Categoria, EventoInactividad, Jugador, PeriodoInactividad, Usuario
from .test_inactividad_integracion import preparar_ciclo


HOY = date(2026, 6, 15)


@contextmanager
def reloj(fecha):
    instante = datetime.combine(fecha, time(12), tzinfo=utc.utc)
    with patch("django.utils.timezone.now", return_value=instante):
        yield


def alta(inicio=HOY, dias=3):
    return {"accion":"registrar", "revision":"0", "fecha_inicio":inicio,
            "fecha_prevista":inicio + timedelta(days=dias), "duracion":str(dias),
            "motivo":"SALUD", "modalidad":"automatica", "observaciones":"Justificación de prueba"}


class ProgramacionTests(TestCase):
    def setUp(self):
        self.admin, self.jugador = preparar_ciclo()
        self.client.force_login(self.admin)
        self.url = reverse("inactividad_jugador", args=[self.jugador.pk])
        self.enterContext(reloj(HOY))

    def crear(self, inicio=HOY, dias=3):
        self.assertRedirects(self.client.post(self.url, alta(inicio, dias)), self.url)
        return PeriodoInactividad.objects.get()

    def test_regreso_retrasado_respeta_registro_e_inicio_incluso_en_legados(self):
        inicio = HOY - timedelta(days=10)
        # Directo al modelo para reproducir también un abierto migrado sin eventos.
        p = PeriodoInactividad.objects.create(jugador=self.jugador, motivo="LESION", fecha_inicio=inicio)
        with reloj(HOY + timedelta(days=3)):
            datos = {"accion": "reincorporar", "periodo": p.revision}
            respuesta = self.client.post(self.url, {**datos, "fecha_reactivacion": HOY - timedelta(days=1)})
            self.assertIn("fecha_reactivacion", respuesta.context["form"].errors)
            self.assertEqual(respuesta.context["form"].fields["fecha_reactivacion"].widget.attrs["min"], HOY.isoformat())
            self.assertFalse(p.eventos.exists())
            self.assertRedirects(self.client.post(self.url, {**datos, "fecha_reactivacion": HOY}), self.url)
        p.refresh_from_db()
        self.assertEqual(p.fecha_reactivacion, HOY)

    def test_periodo_agotado_y_modificacion_solo_con_motivo(self):
        respuesta = self.client.post(self.url, alta(HOY - timedelta(days=5), 4))
        self.assertContains(respuesta, "El período indicado ya terminó")
        self.assertFalse(PeriodoInactividad.objects.exists())
        p = self.crear()
        respuesta = self.client.post(self.url, {**alta(), "accion": "modificar", "periodo": p.revision,
                                                "razon": "Motivo sin cambios reales"})
        self.assertContains(respuesta, "Modifica al menos un dato del período para guardar los cambios")
        self.assertEqual(p.eventos.count(), 1)

    def test_rango_entero_exacto_y_modalidad(self):
        for clave, valor in (("duracion","0"), ("duracion","1.5"), ("duracion","-2"), ("duracion","1e2"),
                ("duracion","texto"), ("duracion","366"), ("duracion","1500"), ("duracion"," 3 "), ("fecha_prevista",HOY),
                ("fecha_prevista",HOY+timedelta(days=2)), ("modalidad","indefinida"),
                ("modalidad","otra")):
            with self.subTest(valor=valor):
                respuesta = self.client.post(self.url, {**alta(), clave:valor})
                self.assertTrue(respuesta.context["form"].errors)
        self.assertFalse(PeriodoInactividad.objects.exists())
        futuro = HOY + timedelta(days=31)
        self.assertIn("fecha_inicio", self.client.post(self.url, alta(futuro)).context["form"].errors)
        self.assertEqual(self.crear(HOY+timedelta(days=30),365).estado_periodo, "Programado")

    def test_programado_cancelado_historial_y_reemplazo(self):
        periodo = self.crear(HOY + timedelta(days=1))
        self.jugador.refresh_from_db()
        self.assertEqual(self.jugador.estado, "ACTIVO")
        lista = self.client.get(reverse("gestion_inactividad"), {"prevista":"programadas"})
        self.assertEqual(lista.context["pagina"].paginator.count, 1)
        cancelar = {"accion":"cancelar", "periodo":periodo.revision}
        self.assertIn("razon", self.client.post(self.url, cancelar).context["form"].errors)
        self.assertRedirects(self.client.post(self.url, {**cancelar, "razon":"Cambio de calendario"}), self.url)
        self.client.post(self.url, cancelar)
        periodo.refresh_from_db()
        self.assertEqual(periodo.estado_periodo, "Cancelado")
        self.assertFalse(jugadores_con_cobertura_mensual(HOY).get(pk=self.jugador.pk).tiene_inactividad_en_periodo)
        self.assertEqual(periodo.eventos.count(),2)
        self.assertRedirects(self.client.post(self.url,{**alta(), "revision":periodo.pk}), self.url)
        self.assertEqual(self.jugador.periodos_inactividad.count(),2)

    def test_indefinido_extension_reduccion_y_cierre_anticipado(self):
        self.client.post(self.url,{**alta(), "modalidad":"indefinida", "duracion":"", "fecha_prevista":""})
        p = self.jugador.periodos_inactividad.get()
        for dias in (4,7,2):
            datos = {**alta(dias=dias), "accion":"modificar", "periodo":p.revision, "razon":"Se actualizó el acuerdo"}
            self.assertRedirects(self.client.post(self.url,datos), self.url)
            p.refresh_from_db()
            self.assertEqual(p.fecha_prevista,HOY+timedelta(days=dias))
            self.client.post(self.url,datos)
        cierre = {"accion":"reincorporar", "periodo":p.revision, "fecha_reactivacion":HOY}
        self.assertIn("razon",self.client.post(self.url,cierre).context["form"].errors)
        self.client.post(self.url,{**cierre,"razon":"Regresó antes al club"})
        p.refresh_from_db()
        self.assertEqual((p.fecha_reactivacion,p.fecha_prevista,p.cierre_automatico), (HOY,HOY+timedelta(days=2),False))
        self.assertEqual(p.eventos.count(),5)
        with reloj(p.fecha_prevista):
            self.assertEqual(procesar_periodos()["cierres"], 0)
        self.assertEqual(p.eventos.count(), 5)
        self.assertEqual((p.duracion_prevista, p.duracion_efectiva), (2, 0))
        cambio=p.eventos.filter(accion="Modificación").latest("pk")
        self.assertEqual([campo for campo, _, _ in cambio.cambios], ["Reincorporación prevista"])
        self.assertEqual(cambio.responsable,self.admin)

    def test_comando_omite_instancia_simultanea_y_libera_el_bloqueo(self):
        from .management.commands.procesar_periodos_inactividad import turno
        salida = StringIO()
        with turno() as disponible:
            self.assertTrue(disponible)
            call_command("procesar_periodos_inactividad", stdout=salida)
        self.assertIn("otro proceso", salida.getvalue())
        with turno() as disponible:
            self.assertTrue(disponible)

    def test_recuperacion_tardia_simulacion_y_repeticion(self):
        p = self.crear(HOY+timedelta(days=1),2)
        with reloj(HOY+timedelta(days=9)):
            call_command("procesar_periodos_inactividad", simular=True, stdout=StringIO())
            self.assertEqual(p.eventos.count(),1)
            self.assertEqual(PeriodoInactividad.objects.get().estado_periodo,"Programado")
            call_command("procesar_periodos_inactividad", stdout=StringIO())
            call_command("procesar_periodos_inactividad", stdout=StringIO())
        p.refresh_from_db()
        self.jugador.refresh_from_db()
        self.assertEqual((self.jugador.estado,p.fecha_reactivacion,p.cierre_automatico),("ACTIVO",p.fecha_prevista,True))
        self.assertEqual(p.eventos.count(),3)

    def test_exclusiones_y_cobertura_anticipada(self):
        inicio, retorno = date(2026,7,1), date(2026,7,4)
        self.crear(inicio,3)
        self.assertTrue(jugadores_activos_en(HOY).filter(pk=self.jugador.pk).exists())
        self.assertFalse(jugadores_activos_en(inicio).filter(pk=self.jugador.pk).exists())
        self.assertTrue(jugadores_activos_en(retorno).filter(pk=self.jugador.pk).exists())
        with reloj(inicio):
            call_command("generar_cuotas_mensuales",periodo="2026-07",simular=True, stdout=StringIO())
            self.assertEqual(PeriodoInactividad.objects.get().estado_periodo,"Programado")
            call_command("generar_cuotas_mensuales",periodo="2026-07", stdout=StringIO())
            self.assertFalse(Cuota.objects.exists())
            self.assertEqual(PeriodoInactividad.objects.get().estado_periodo,"Vigente")
            call_command("generar_cuotas_mensuales",periodo="2026-08", stdout=StringIO())
            self.assertEqual(Cuota.objects.get().periodo,date(2026,8,1))

    def test_nomina_preexistente_y_cancelacion_conservan_integrantes_y_cobertura(self):
        categoria = Categoria.objects.create(nombre="U17 Varones", rama="VARONES", orden=1)
        Jugador.objects.filter(pk=self.jugador.pk).update(categoria_actual=categoria)
        partido = date(2026, 7, 1)
        nomina = Nomina.objects.create(categoria=categoria, creado_por=self.admin, fecha=partido, titulo="Partido")
        integrante = NominaJugador.objects.create(nomina=nomina, jugador=self.jugador)
        p = self.crear(partido)
        self.assertFalse(candidatos_nomina(categoria, partido))
        self.assertTrue(candidatos_nomina(categoria, p.fecha_prevista))
        self.client.post(self.url, {"accion": "cancelar", "periodo": p.revision, "razon": "Se canceló el receso"})
        self.assertTrue(candidatos_nomina(categoria, partido))
        self.assertTrue(nomina.integrantes.filter(pk=integrante.pk).exists())
        call_command("generar_cuotas_mensuales", periodo="2026-07", stdout=StringIO())
        self.assertEqual(Cuota.objects.get().periodo, partido)

    def test_retorno_no_elimina_restriccion_medica_ni_morosidad(self):
        categoria = Categoria.objects.create(nombre="U17 Varones", rama="VARONES", orden=1)
        Jugador.objects.filter(pk=self.jugador.pk).update(categoria_actual=categoria)
        p = self.crear()
        for mes in (4, 5):
            fecha = date(2026, mes, 1)
            Cuota.objects.create(jugador=self.jugador, periodo=fecha, fecha_vencimiento=fecha, monto=15000)
        ReporteLesion.objects.create(jugador=self.jugador, tipo="LESION", descripcion="Reposo",
            fecha_inicio=HOY, fecha_fin=p.fecha_prevista, estado="VALIDADO", reportado_por=self.admin)
        with reloj(p.fecha_prevista):
            procesar_periodos()
            candidato = candidatos_nomina(categoria, p.fecha_prevista)[0]
        self.assertTrue(candidato["bloqueado_morosidad"])
        self.assertTrue(candidato["bloqueado_restriccion"])
        self.assertFalse(candidato["disponible"])

    def test_tesoreria_y_generador_comparten_cobertura_programada(self):
        self.crear(date(2026, 7, 1), 3)
        tesorero = Usuario.objects.create_user(rut="33333333-3")
        tesorero.groups.add(Group.objects.create(name="Tesorería"))
        self.client.force_login(tesorero)
        url = reverse("finanzas:crear_cuota")
        datos = {"jugador": self.jugador.pk, "periodo": "2026-07", "concepto": "Mensualidad",
                 "monto": 15000, "fecha_vencimiento": "2026-07-20"}
        self.assertIn("periodo", self.client.post(url, datos).context["form"].errors)
        call_command("generar_cuotas_mensuales", periodo="2026-07", stdout=StringIO())
        self.assertFalse(Cuota.objects.exists())
        with reloj(date(2026, 7, 5)):
            self.client.force_login(tesorero)
            datos.update(periodo="2026-08", fecha_vencimiento="2026-08-20")
            self.assertRedirects(self.client.post(url, datos), reverse("finanzas:tesoreria"))
            self.assertEqual(PeriodoInactividad.objects.get().estado_periodo, "Finalizado")
            call_command("generar_cuotas_mensuales", periodo="2026-08", stdout=StringIO())
            self.assertEqual(Cuota.objects.count(), 1)

    def test_no_modifica_estados_ajenos(self):
        p=self.crear(HOY+timedelta(days=1))
        with reloj(HOY+timedelta(days=10)):
            for estado in ("PENDIENTE","RECHAZADO","INACTIVO"):
                Jugador.objects.filter(pk=self.jugador.pk).update(estado=estado)
                procesar_periodos()
                self.jugador.refresh_from_db()
                self.assertEqual(self.jugador.estado,estado)
                self.assertEqual(p.eventos.count(),1)
        p.refresh_from_db()
        self.assertFalse(p.iniciado)

    def test_correo_fallido_y_sin_destinatario(self):
        with self.captureOnCommitCallbacks(execute=True):
            p=self.crear()
        self.assertEqual(p.eventos.get().correo,"Sin destinatario")
        self.admin.email="club@example.invalid"
        self.admin.save(update_fields=["email"])
        with patch("finanzas.services.obtener_destinatario_email_finanzas",return_value=(self.admin,self.admin.email)), \
                patch("usuarios.inactividad.send_mail",side_effect=OSError("Prueba de correo")), \
                self.assertLogs("usuarios.inactividad",level="ERROR"), self.captureOnCommitCallbacks(execute=True):
            with reloj(p.fecha_prevista):
                procesar_periodos()
        p.refresh_from_db()
        self.assertTrue(p.cierre_automatico)
        self.assertEqual(p.eventos.latest("pk").correo,"Fallido")

    def test_notificacion_sin_datos_sensibles(self):
        self.jugador.fecha_nacimiento=date(2000,1,1)
        cuenta = Usuario.objects.create_user(rut=self.jugador.rut, email="demo@example.invalid")
        self.jugador.usuario=cuenta
        self.jugador.save()
        with self.captureOnCommitCallbacks(execute=True):
            p=self.crear()
        self.assertEqual(mail.outbox[-1].to,[cuenta.email])
        self.assertNotIn(p.observaciones, mail.outbox[-1].body)
        self.assertNotIn("médica",mail.outbox[-1].body)
        self.assertEqual(p.eventos.get().correo,"Enviado")


class CompetenciaSQLiteTests(TransactionTestCase):
    def test_dos_procesadores_y_cierre_manual_concurrente(self):
        self.assertEqual(connection.vendor,"sqlite")
        admin,jugador=preparar_ciclo()
        cliente=Client()
        cliente.force_login(admin)
        url=reverse("inactividad_jugador",args=[jugador.pk])
        with reloj(HOY):
            cliente.post(url,alta())
        p=PeriodoInactividad.objects.get()
        barrera=Barrier(3)
        def ejecutar(indice):
            try:
                barrera.wait(timeout=10)
                if indice == 2:
                    return cliente.post(url,{"accion":"reincorporar","periodo":p.revision,
                        "fecha_reactivacion":p.fecha_prevista,"razon":"Retorno comunicado al club"}).status_code
                return procesar_periodos()["cierres"]
            finally:
                connections.close_all()
        with reloj(p.fecha_prevista), ThreadPoolExecutor(max_workers=3) as hilos:
            a,b,http=list(hilos.map(ejecutar,range(3)))
        self.assertEqual((a+b,http),(1,302))
        self.assertEqual(EventoInactividad.objects.filter(accion="Reincorporación automática").count(),1)
        self.assertEqual(p.eventos.count(),2)
        jugador.refresh_from_db()
        self.assertEqual(jugador.estado,"ACTIVO")
