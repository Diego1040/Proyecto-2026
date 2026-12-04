from datetime import date
from decimal import Decimal
from io import StringIO

from django.contrib.auth.models import Permission
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from usuarios.models import Jugador, PeriodoInactividad, Usuario
from .models import Cuota


class CongelacionCuotasTests(TestCase):
    def setUp(self):
        self.jugador = Jugador.objects.create(
            rut="23456789-6",
            nombres="Jugador",
            apellidos="De Prueba",
            fecha_nacimiento=date(2012, 3, 15),
            rama=Jugador.Rama.VARONES,
            estado=Jugador.Estado.ACTIVO,
            fecha_ingreso=date(2014, 1, 1),
        )

    def test_acceso_a_recesos_y_desactivacion_de_cuenta(self):
        operador = Usuario.objects.create_user(rut="11111111-1", is_staff=True)
        self.client.force_login(operador)
        recesos = reverse("admin:usuarios_periodoinactividad_changelist")
        cuentas = reverse("admin:usuarios_usuario_changelist")
        self.assertNotContains(self.client.get(reverse("inicio")), recesos)
        self.assertEqual(self.client.get(recesos).status_code, 403)
        operador.user_permissions.add(Permission.objects.get(
            content_type__app_label="usuarios", codename="view_periodoinactividad",
        ))
        self.assertContains(self.client.get(reverse("inicio")), reverse("gestion_inactividad"))
        self.assertEqual(self.client.get(recesos).status_code, 200)
        self.assertEqual(self.client.get(cuentas).status_code, 403)

        operador.is_active = False
        operador.save(update_fields=["is_active"])
        self.assertRedirects(self.client.get(recesos), reverse("admin:login", query={"next": recesos}))
        self.assertNotContains(self.client.get(reverse("inicio")), recesos)

    def test_inicio_extremo_se_rechaza_sin_congelar_al_jugador(self):
        for fecha in (date(1000, 1, 1), date(2013, 12, 31)):
            with self.subTest(fecha=fecha), self.assertRaises(ValidationError) as error:
                PeriodoInactividad.objects.create(jugador=self.jugador, motivo="LESION", fecha_inicio=fecha)
            self.assertIn("fecha_inicio", error.exception.message_dict)
        self.jugador.refresh_from_db()
        self.assertEqual(self.jugador.estado, Jugador.Estado.ACTIVO)
        self.assertFalse(PeriodoInactividad.objects.exists())

    def test_inicio_historico_en_el_limite_del_club(self):
        periodo = PeriodoInactividad.objects.create(
            jugador=self.jugador, motivo="LESION", fecha_inicio=date(2014, 1, 1),
        )
        periodo.fecha_reactivacion = date(2014, 1, 2)
        periodo.save()
        self.jugador.refresh_from_db()
        self.assertEqual(self.jugador.estado, Jugador.Estado.ACTIVO)

    def generar_cuotas(self, periodo):
        call_command(
            "generar_cuotas_mensuales",
            periodo=periodo,
            stdout=StringIO(),
            verbosity=0,
        )

    def test_inactividad_congela_meses_y_reactivacion_reanuda(self):
        inactividad = PeriodoInactividad.objects.create(
            jugador=self.jugador,
            motivo=PeriodoInactividad.Motivo.LESION,
            fecha_inicio=date(2026, 8, 10),
            observaciones="Lesión de prueba",
        )

        self.jugador.refresh_from_db()
        self.assertEqual(
            self.jugador.estado,
            Jugador.Estado.INACTIVO,
        )

        # Agosto queda congelado.
        self.generar_cuotas("2026-08")
        self.assertFalse(
            Cuota.objects.filter(
                jugador=self.jugador,
                periodo=date(2026, 8, 1),
            ).exists()
        )

        # Reincorporación manual el 15 de septiembre.
        inactividad.fecha_reactivacion = date(2026, 9, 15)
        inactividad.save()

        self.jugador.refresh_from_db()
        self.assertEqual(
            self.jugador.estado,
            Jugador.Estado.ACTIVO,
        )

        # Septiembre también queda congelado.
        self.generar_cuotas("2026-09")
        self.assertFalse(
            Cuota.objects.filter(
                jugador=self.jugador,
                periodo=date(2026, 9, 1),
            ).exists()
        )

        # Octubre vuelve a generar una cuota.
        self.generar_cuotas("2026-10")

        cuota_octubre = Cuota.objects.get(
            jugador=self.jugador,
            periodo=date(2026, 10, 1),
        )

        self.assertEqual(cuota_octubre.monto, Decimal("15000"))

    def test_la_inactividad_no_elimina_una_cuota_existente(self):
        cuota = Cuota.objects.create(
            jugador=self.jugador,
            concepto="Cuota mensual",
            periodo=date(2026, 8, 1),
            monto=Decimal("15000"),
            fecha_vencimiento=date(2026, 8, 10),
            estado=Cuota.Estado.PENDIENTE,
        )

        PeriodoInactividad.objects.create(
            jugador=self.jugador,
            motivo=PeriodoInactividad.Motivo.RECESO_PERSONAL,
            fecha_inicio=date(2026, 8, 10),
        )

        self.generar_cuotas("2026-08")

        cuota.refresh_from_db()

        self.assertEqual(cuota.estado, Cuota.Estado.PENDIENTE)
        self.assertEqual(cuota.monto, Decimal("15000"))
        self.assertTrue(
            Cuota.objects.filter(pk=cuota.pk).exists()
        )

    
    def test_reactivacion_el_primer_dia_del_mes_congela_ese_mes(self):
        inactividad = PeriodoInactividad.objects.create(
            jugador=self.jugador,
            motivo=PeriodoInactividad.Motivo.LESION,
            fecha_inicio=date(2026, 8, 10),
        )

        inactividad.fecha_reactivacion = date(2026, 9, 1)
        inactividad.save()

        self.jugador.refresh_from_db()
        self.assertEqual(
            self.jugador.estado,
            Jugador.Estado.ACTIVO,
        )

        self.generar_cuotas("2026-09")

        self.assertFalse(
            Cuota.objects.filter(
                jugador=self.jugador,
                periodo=date(2026, 9, 1),
            ).exists()
        )

        self.generar_cuotas("2026-10")

        self.assertTrue(
            Cuota.objects.filter(
                jugador=self.jugador,
                periodo=date(2026, 10, 1),
            ).exists()
        )

    def test_generar_dos_veces_no_duplica_cuotas(self):
        inactividad = PeriodoInactividad.objects.create(
            jugador=self.jugador,
            motivo=PeriodoInactividad.Motivo.LESION,
            fecha_inicio=date(2026, 8, 10),
        )

        inactividad.fecha_reactivacion = date(2026, 9, 15)
        inactividad.save()

        self.generar_cuotas("2026-10")
        self.generar_cuotas("2026-10")

        self.assertEqual(
            Cuota.objects.filter(
                jugador=self.jugador,
                periodo=date(2026, 10, 1),
            ).count(),
            1,
        )
