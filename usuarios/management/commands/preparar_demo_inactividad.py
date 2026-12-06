"""Prepara exclusivamente en la demo 8003 el equivalente a una ejecución perdida."""
from datetime import date, timedelta

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction
from django.utils import timezone

from usuarios.inactividad import foto
from usuarios.models import EventoInactividad, Jugador, PeriodoInactividad


class Command(BaseCommand):
    help = "Crea un caso ficticio vencido para que la próxima ejecución real procese sus dos transiciones."

    @transaction.atomic
    def handle(self, *args, **options):
        if (getattr(settings, "PUERTO", None) != 8003 or connection.vendor != "sqlite" or
                settings.DEMO.parent.name != "8003" or
                settings.DEMO / "datos/evaluacion.sqlite3" != connection.settings_dict["NAME"] or
                "filebased" not in settings.MAILERS["default"]["BACKEND"]):
            raise CommandError("Se requiere la base aislada y el correo de prueba de la demo 8003.")
        hoy = timezone.localdate()
        # Una identidad distinta por prueba preserva incluso los historiales de demostración.
        for numero in range(95017000, 95018000):
            digito = -sum(int(n) * (2 + i % 6) for i, n in enumerate(reversed(str(numero)))) % 11
            rut = f"{numero}-{'0123456789K'[digito]}"
            if not Jugador.objects.filter(rut=rut).exists():
                break
        else:
            raise CommandError("Se agotaron las identidades de demostración.")
        jugador = Jugador.objects.create(rut=rut, nombres="Demostración", apellidos="Receso Automático",
            fecha_nacimiento=date(2010, 1, 1), rama="VARONES", estado=Jugador.Estado.ACTIVO)
        periodo = PeriodoInactividad(jugador=jugador, motivo="ESTUDIOS", iniciado=False,
            fecha_inicio=hoy - timedelta(days=1), fecha_prevista=hoy,
            observaciones="Ejemplo ficticio de recuperación de una ejecución perdida.")
        # Representa una programación previa cuyo proceso no corrió. La tarea real aplica las transiciones.
        PeriodoInactividad.objects.bulk_create([periodo])
        EventoInactividad.objects.create(periodo=periodo, accion="Preparación de demostración",
                                         nuevo=foto(periodo), correo="No corresponde")
        self.stdout.write(f"Jugador de demostración {jugador.pk}, período {periodo.pk}. Esperando la tarea de Windows.")
