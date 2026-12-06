import os
from calendar import monthrange
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from finanzas.models import Cuota, NotificacionFinanciera
from finanzas.services import (
    enviar_email_nueva_cuota,
    jugadores_con_cobertura_mensual,
)
from usuarios.models import Jugador


# Valores actuales heredados del generador anterior. Se pueden ajustar en .env.
MONTO_CUOTA_MENSUAL = os.environ.get("AYLLU_CUOTA_MENSUAL_MONTO", "15000")
DIA_VENCIMIENTO = os.environ.get("AYLLU_CUOTA_DIA_VENCIMIENTO", "1")


class Command(BaseCommand):
    help = "Genera las cuotas del mes para jugadores activos y notifica por correo."

    def add_arguments(self, parser):
        parser.add_argument(
            "--periodo",
            type=str,
            help="Período en formato AAAA-MM. Por defecto utiliza el mes actual.",
        )
        parser.add_argument(
            "--simular",
            action="store_true",
            help="Calcula las cuotas sin guardarlas ni enviar correos.",
        )
        parser.add_argument(
            "--proximo-mes",
            action="store_true",
            help=(
                "Prepara las cuotas del mes calendario siguiente. "
                "Se utiliza en la tarea mensual programada."
            ),
        )

    def handle(self, *args, **options):
        try:
            monto = Decimal(str(MONTO_CUOTA_MENSUAL))
        except (InvalidOperation, ValueError) as exc:
            raise CommandError("AYLLU_CUOTA_MENSUAL_MONTO debe ser un monto válido.") from exc
        try:
            dia_vencimiento = int(DIA_VENCIMIENTO)
        except (TypeError, ValueError) as exc:
            raise CommandError("AYLLU_CUOTA_DIA_VENCIMIENTO debe ser un número entero.") from exc
        if monto < 1:
            raise CommandError("El monto mensual debe ser mayor que cero.")
        if not 1 <= dia_vencimiento <= 31:
            raise CommandError("AYLLU_CUOTA_DIA_VENCIMIENTO debe estar entre 1 y 31.")

        periodo_indicado = options.get("periodo")
        if periodo_indicado:
            try:
                periodo = datetime.strptime(periodo_indicado, "%Y-%m").date().replace(day=1)
            except ValueError as exc:
                raise CommandError(
                    "El período debe tener formato AAAA-MM, por ejemplo 2026-11."
                ) from exc
        else:
            hoy = timezone.localdate()
            if options.get("proximo_mes"):
                if hoy.month == 12:
                    periodo = date(hoy.year + 1, 1, 1)
                else:
                    periodo = date(hoy.year, hoy.month + 1, 1)
            else:
                periodo = date(hoy.year, hoy.month, 1)

        ultimo_dia = monthrange(periodo.year, periodo.month)[1]
        fecha_vencimiento = date(
            periodo.year,
            periodo.month,
            min(dia_vencimiento, ultimo_dia),
        )
        hoy = timezone.localdate()
        limite_fecha_ingreso = date(periodo.year, periodo.month, ultimo_dia)
        regla_fecha_ingreso = Q(fecha_ingreso__lte=limite_fecha_ingreso)
        if periodo >= date(hoy.year, hoy.month, 1):
            regla_fecha_ingreso |= Q(fecha_ingreso__isnull=True)

        from usuarios.inactividad import jugadores_operativos, procesar_periodos
        if not options.get("simular"):
            procesar_periodos()
        reincorporables = jugadores_operativos().filter(estado=Jugador.Estado.INACTIVO,
            periodos_inactividad__iniciado=True, periodos_inactividad__cancelado=False,
            periodos_inactividad__fecha_reactivacion__isnull=True, periodos_inactividad__fecha_prevista__lt=periodo)
        jugadores = jugadores_con_cobertura_mensual(periodo).filter(
            Q(estado=Jugador.Estado.ACTIVO) | Q(pk__in=reincorporables),
            tiene_beca_en_periodo=False,
            tiene_inactividad_en_periodo=False,
        ).filter(regla_fecha_ingreso).order_by("pk")

        if options.get("simular"):
            total_elegibles = jugadores.count()
            existentes = Cuota.objects.filter(
                jugador__in=jugadores,
                periodo=periodo,
            ).count()
            por_generar = total_elegibles - existentes
            self.stdout.write(
                f"Simulación del período: {periodo:%Y-%m}\n"
                f"Jugadores activos sin beca ni inactividad: {total_elegibles}\n"
                f"Cuotas existentes: {existentes}\n"
                f"Cuotas que se crearían: {por_generar}\n"
                f"Monto por cuota: ${monto:,.0f} CLP\n"
                f"Vencimiento: {fecha_vencimiento:%d/%m/%Y}\n"
                "No se guardaron cuotas ni se enviaron correos."
            )
            return

        creadas = 0
        ya_existentes = 0
        with transaction.atomic():
            for jugador in jugadores.iterator():
                cuota, creada = Cuota.objects.get_or_create(
                    jugador=jugador,
                    periodo=periodo,
                    defaults={
                        "concepto": "Cuota mensual",
                        "monto": monto,
                        "fecha_vencimiento": fecha_vencimiento,
                    },
                )
                if creada:
                    creadas += 1
                else:
                    ya_existentes += 1

        correos_enviados = 0
        correos_pendientes = 0
        cuotas_notificables = Cuota.objects.filter(
            jugador__in=jugadores, periodo=periodo, estado=Cuota.Estado.PENDIENTE,
        ).select_related("jugador").order_by("pk")
        for cuota in cuotas_notificables.iterator():
            clave = f"cuota:{cuota.pk}:nueva"
            envio_previo = NotificacionFinanciera.objects.filter(
                clave_unica=clave,
            ).values_list("fecha_envio", flat=True).first()
            notificacion = enviar_email_nueva_cuota(cuota)
            if (
                envio_previo is None
                and notificacion.estado == "ENVIADO"
                and notificacion.fecha_envio is not None
            ):
                correos_enviados += 1
            elif notificacion.estado != "ENVIADO":
                correos_pendientes += 1

        self.stdout.write(self.style.SUCCESS(
            f"Período procesado: {periodo:%Y-%m}\n"
            f"Monto por cuota: ${monto:,.0f} CLP\n"
            f"Vencimiento: {fecha_vencimiento:%d/%m/%Y}\n"
            f"Cuotas creadas: {creadas}\n"
            f"Cuotas que ya existían: {ya_existentes}\n"
            f"Correos enviados: {correos_enviados}\n"
            f"Correos pendientes o con error: {correos_pendientes}"
        ))
