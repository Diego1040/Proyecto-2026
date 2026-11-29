import os
from datetime import timedelta

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from finanzas.models import Cuota, NotificacionFinanciera
from finanzas.services import (
    enviar_email_alerta_morosidad,
    enviar_email_recordatorio_cuota,
    obtener_resumen_morosidad,
    reintentar_emails_finanzas,
)


class Command(BaseCommand):
    help = "Envía recordatorios de cuotas, avisos de morosidad y reintenta correos pendientes."

    def add_arguments(self, parser):
        parser.add_argument(
            "--simular",
            action="store_true",
            help="Muestra qué correos se enviarían sin enviar ni registrar nada.",
        )

    def handle(self, *args, **options):
        try:
            dias_antes = int(os.environ.get("AYLLU_DIAS_RECORDATORIO_PREVIO", "5"))
            dias_despues = int(os.environ.get("AYLLU_DIAS_RECORDATORIO_VENCIDO", "1"))
        except ValueError as exc:
            raise CommandError("Los días de recordatorio deben ser números enteros.") from exc
        if dias_antes < 0 or dias_despues < 0:
            raise CommandError("Los días de recordatorio no pueden ser negativos.")

        hoy = timezone.localdate()
        simular = options.get("simular", False)
        if simular:
            cuotas = Cuota.objects.filter(estado=Cuota.Estado.PENDIENTE).select_related("jugador")
            previos = vencidos = 0
            for cuota in cuotas:
                dias_restantes = (cuota.fecha_vencimiento - hoy).days
                if 0 <= dias_restantes <= dias_antes:
                    previos += 1
                elif dias_restantes < 0 and (hoy - cuota.fecha_vencimiento).days >= dias_despues:
                    vencidos += 1
            morosos = obtener_resumen_morosidad(hoy)
            self.stdout.write(
                f"Simulación de recordatorios para {hoy:%d/%m/%Y}\n"
                f"Recordatorios previos: {previos}\n"
                f"Recordatorios por vencimiento: {vencidos}\n"
                f"Avisos de morosidad: {len(morosos)}\n"
                "No se enviaron correos ni se modificó la base de datos."
            )
            return

        reintentados, fallidos = reintentar_emails_finanzas()
        previos = vencidos = morosidad = 0
        cuotas = Cuota.objects.filter(
            estado=Cuota.Estado.PENDIENTE,
        ).select_related("jugador").order_by("fecha_vencimiento", "pk")

        for cuota in cuotas.iterator():
            dias_restantes = (cuota.fecha_vencimiento - hoy).days
            if 0 <= dias_restantes <= dias_antes:
                clave = f"cuota:{cuota.pk}:recordatorio-previo"
                envio_previo = NotificacionFinanciera.objects.filter(
                    clave_unica=clave,
                ).values_list("fecha_envio", flat=True).first()
                resultado = enviar_email_recordatorio_cuota(
                    cuota,
                    NotificacionFinanciera.Tipo.RECORDATORIO_PREVIO,
                )
                if (
                    envio_previo is None
                    and resultado.estado == NotificacionFinanciera.Estado.ENVIADO
                    and resultado.fecha_envio is not None
                ):
                    previos += 1
            elif dias_restantes < 0 and (hoy - cuota.fecha_vencimiento).days >= dias_despues:
                clave = f"cuota:{cuota.pk}:recordatorio-vencido"
                envio_previo = NotificacionFinanciera.objects.filter(
                    clave_unica=clave,
                ).values_list("fecha_envio", flat=True).first()
                resultado = enviar_email_recordatorio_cuota(
                    cuota,
                    NotificacionFinanciera.Tipo.RECORDATORIO_VENCIDO,
                )
                if (
                    envio_previo is None
                    and resultado.estado == NotificacionFinanciera.Estado.ENVIADO
                    and resultado.fecha_envio is not None
                ):
                    vencidos += 1

        for registro in obtener_resumen_morosidad(hoy):
            clave = f"morosidad:{registro['jugador'].pk}:{hoy:%Y-%m}"
            envio_previo = NotificacionFinanciera.objects.filter(
                clave_unica=clave,
            ).values_list("fecha_envio", flat=True).first()
            resultado = enviar_email_alerta_morosidad(
                registro["jugador"],
                registro["meses_impagos"],
                registro["deuda_vencida"],
                hoy.replace(day=1),
            )
            if (
                envio_previo is None
                and resultado.estado == NotificacionFinanciera.Estado.ENVIADO
                and resultado.fecha_envio is not None
            ):
                morosidad += 1

        self.stdout.write(self.style.SUCCESS(
            f"Proceso de cobranza ejecutado: {hoy:%d/%m/%Y}\n"
            f"Correos reintentados y enviados: {reintentados}\n"
            f"Correos que continúan con error: {fallidos}\n"
            f"Recordatorios previos enviados: {previos}\n"
            f"Recordatorios por vencimiento enviados: {vencidos}\n"
            f"Avisos de morosidad enviados: {morosidad}"
        ))
