from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone as utc
from io import StringIO
from threading import Barrier
from unittest.mock import patch

from django.contrib import messages
from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import connections
from django.test import Client, TestCase, TransactionTestCase
from django.urls import reverse
from django.utils import timezone

from deportivo.models import Asistencia, Entrenamiento, Nomina, NominaJugador, ReporteLesion
from deportivo.services import candidatos_nomina, crear_nomina, jugadores_del_entrenamiento
from finanzas.models import Cuota, Pago
from .models import Apoderado, ApoderadoJugador, Categoria, Jugador, PeriodoInactividad, Usuario


def preparar_ciclo():
    grupo = Group.objects.create(name="Administración")
    call_command("configurar_inactividad", stdout=StringIO())
    admin = Usuario.objects.create_user(rut="11111111-1")
    admin.groups.add(grupo)
    jugador = Jugador.objects.create(rut="22222222-2", nombres="Darío", apellidos="Alba",
        fecha_nacimiento=date(2010, 1, 1), fecha_ingreso=date(2020, 1, 1), rama="VARONES", estado="ACTIVO")
    return admin, jugador


ALTA = {"modalidad": "indefinida", "accion": "registrar", "revision": "0", "fecha_inicio": "2026-06-06",
        "observaciones": "Receso acordado con el club", "motivo": "PERSONAL_FAMILIAR"}


class IntegracionInactividadTests(TestCase):
    def setUp(self):
        self.admin, self.jugador = preparar_ciclo()
        self.url = reverse("inactividad_jugador", args=[self.jugador.pk])
        self.client.force_login(self.admin)

    def iniciar(self):
        with patch("django.utils.timezone.now", return_value=datetime(2026, 6, 10, 12, tzinfo=utc.utc)):
            self.assertRedirects(self.client.post(self.url, ALTA), self.url)
        return self.jugador.periodos_inactividad.get()

    def cerrar(self, periodo):
        self.client.force_login(self.admin)
        self.assertRedirects(self.client.post(self.url, {"accion": "reincorporar", "periodo": periodo.pk,
                                                       "fecha_reactivacion": "2026-07-06"}), self.url)

    def generar(self, mes):
        call_command("generar_cuotas_mensuales", periodo="2026-" + mes, stdout=StringIO())

    def test_generador_junio_julio_y_busqueda_en_tesoreria(self):
        tesorero = Usuario.objects.create_user(rut="33333333-3")
        tesorero.groups.add(Group.objects.create(name="Tesorería"))
        panel = reverse("finanzas:tesoreria")
        self.client.force_login(tesorero)
        self.assertEqual(self.client.get(panel, {"buscar":"Alba"}).context["total_jugadores_cuotas"], 0)
        self.client.force_login(self.admin)
        self.generar("05")
        periodo = self.iniciar()
        self.generar("06")
        self.cerrar(periodo)
        for mes in ("06", "07", "08", "08"):
            self.generar(mes)
        self.assertEqual(set(self.jugador.cuotas.values_list("periodo", flat=True)),
                         {date(2026, 5, 1), date(2026, 8, 1)})
        self.assertEqual(self.jugador.cuotas.count(), 2)
        self.client.force_login(tesorero)
        self.assertEqual(self.client.get(panel, {"buscar":"Alba"}).context["total_jugadores_cuotas"], 1)

    def test_retroactividad_conserva_cuotas_pagos_cuentas_y_comprobantes(self):
        titular = Usuario.objects.create_user(rut=self.jugador.rut)
        self.jugador.usuario = titular
        self.jugador.save(update_fields=["usuario"])
        familiar = Usuario.objects.create_user(rut="33333333-3")
        apoderado = Apoderado.objects.create(usuario=familiar, rut=familiar.rut, nombres="José", apellidos="Alba")
        ApoderadoJugador.objects.create(jugador=self.jugador, apoderado=apoderado, parentesco="Padre",
                                        activo=True, puede_gestionar=True)
        for mes in ("05", "06", "07"):
            self.generar(mes)
        pagada = Cuota.objects.get(periodo=date(2026, 6, 1))
        pagada.estado = Cuota.Estado.PAGADA
        pagada.save()
        pago = Pago.objects.create(cuota=pagada, usuario=familiar, monto=pagada.monto,
                                   estado=Pago.Estado.CONFIRMADO, medio_pago="TRANSFERENCIA")
        def cuotas():
            return list(Cuota.objects.order_by("pk").values_list("pk", "periodo", "monto", "estado"))
        emitidas = cuotas()
        periodo = self.iniciar()
        for usuario in (titular, familiar):
            self.client.force_login(usuario)
            self.assertEqual(self.client.get(reverse("panel")).status_code, 200)
            self.assertContains(self.client.get(reverse("finanzas:mis_cuotas")), "Alba")
            self.assertEqual(self.client.get(reverse("finanzas:comprobante_pago", args=[pago.pk])).status_code, 200)
            pdf = self.client.get(reverse("finanzas:descargar_comprobante_pdf", args=[pago.pk]))
            self.assertEqual(pdf["Content-Type"], "application/pdf")
            self.assertEqual(self.client.post(self.url, ALTA).status_code, 403)
        self.cerrar(periodo)
        self.generar("07")
        self.assertEqual(cuotas(), emitidas)
        pago.refresh_from_db()
        self.assertEqual((pago.cuota_id, pago.monto, pago.estado), (pagada.pk, pagada.monto, Pago.Estado.CONFIRMADO))

    def test_asistencia_nominas_categoria_y_lesion_independiente(self):
        categoria = Categoria.objects.create(nombre="U17 Varones", orden=1, rama="VARONES")
        self.jugador.categoria_actual = categoria
        self.jugador.save(update_fields=["categoria_actual"])
        hoy = timezone.localdate()
        sesion = dict(categoria=categoria, duracion=60, fecha=hoy, creado_por=self.admin)
        anterior = Entrenamiento.objects.create(nombre="Anterior", **sesion)
        nueva = Entrenamiento.objects.create(nombre="Nueva", **sesion)
        asistencia = Asistencia.objects.create(entrenamiento=anterior, jugador=self.jugador, registrado_por=self.admin)
        nomina = Nomina.objects.create(categoria=categoria, fecha=hoy, titulo="Anterior", creado_por=self.admin)
        integrante = NominaJugador.objects.create(nomina=nomina, jugador=self.jugador)
        periodo = self.iniciar()
        self.assertIn(self.jugador, jugadores_del_entrenamiento(anterior))
        self.assertNotIn(self.jugador, jugadores_del_entrenamiento(nueva))
        self.assertFalse(candidatos_nomina(categoria))
        with self.assertRaisesMessage(ValidationError, "no están activos"):
            crear_nomina(usuario=self.admin, categoria=categoria, titulo="Partido", fecha=hoy, jugador_ids=[self.jugador.pk])
        self.cerrar(periodo)
        self.jugador.refresh_from_db()
        self.assertEqual(self.jugador.categoria_actual, categoria)
        self.assertIn(self.jugador, jugadores_del_entrenamiento(nueva))
        self.assertTrue(candidatos_nomina(categoria)[0]["disponible"])
        ReporteLesion.objects.create(jugador=self.jugador, tipo="LESION", descripcion="Reposo",
            fecha_inicio=hoy, fecha_fin=hoy, estado="VALIDADO", reportado_por=self.admin)
        self.assertTrue(candidatos_nomina(categoria)[0]["bloqueado_restriccion"])
        self.jugador.refresh_from_db()
        self.assertEqual(self.jugador.estado, Jugador.Estado.ACTIVO)
        self.assertEqual(self.jugador.periodos_inactividad.count(), 1)
        self.assertEqual(Asistencia.objects.get(pk=asistencia.pk).jugador_id, self.jugador.pk)
        self.assertEqual(NominaJugador.objects.get(pk=integrante.pk).jugador_id, self.jugador.pk)


class ConcurrenciaInactividadTests(TransactionTestCase):
    def test_dos_altas_y_dos_cierres_simultaneos(self):
        admin, jugador = preparar_ciclo()
        url = reverse("inactividad_jugador", args=[jugador.pk])
        clientes = [Client(), Client()]
        for cliente in clientes:
            cliente.force_login(admin)

        def simultaneos(datos):
            barrera = Barrier(2)
            def enviar(cliente):
                try:
                    barrera.wait(timeout=10)
                    respuesta = cliente.post(url, datos)
                    avisos = list(messages.get_messages(respuesta.wsgi_request))
                    return respuesta.status_code, avisos
                finally:
                    connections.close_all()
            with ThreadPoolExecutor(max_workers=2) as hilos:
                resultados = list(hilos.map(enviar, clientes))
            niveles = []
            for codigo, avisos in resultados:
                self.assertEqual(codigo, 302)
                self.assertEqual(len(avisos), 1)
                niveles.append(avisos[0].level)
            self.assertCountEqual(niveles, [messages.SUCCESS, messages.WARNING])
            for cliente in clientes:
                cliente.get(url)  # Consumir los mensajes antes de probar el cierre.

        simultaneos(ALTA)
        periodo = PeriodoInactividad.objects.get(jugador=jugador, fecha_reactivacion__isnull=True)
        simultaneos({"accion": "reincorporar", "periodo": periodo.pk, "fecha_reactivacion": timezone.localdate()})
        periodo.refresh_from_db()
        jugador.refresh_from_db()
        self.assertEqual(periodo.fecha_reactivacion, timezone.localdate())
        self.assertEqual(periodo.reactivado_por, admin)
        sello = periodo.actualizado_en
        clientes[0].post(url, {"accion":"reincorporar", "periodo":periodo.pk, "fecha_reactivacion":"2026-07-01"})
        clientes[0].post(url, {**ALTA, "fecha_inicio":"2026-07-02"})
        periodo.refresh_from_db()
        self.assertEqual((periodo.fecha_reactivacion, periodo.actualizado_en), (timezone.localdate(), sello))
        self.assertEqual(jugador.estado, Jugador.Estado.ACTIVO)
        self.assertEqual(jugador.periodos_inactividad.count(), 1)
