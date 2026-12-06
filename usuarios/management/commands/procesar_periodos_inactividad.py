from contextlib import contextmanager
from hashlib import sha256
import os
from pathlib import Path
from tempfile import gettempdir

from django.core.management.base import BaseCommand
from django.db import connection
from django.utils import timezone

from usuarios.inactividad import procesar_periodos


@contextmanager
def turno():
    clave = sha256(str(connection.settings_dict["NAME"]).encode()).hexdigest()[:20]
    ruta = Path(gettempdir()) / f"ayllu-inactividad-{clave}.lock"
    with ruta.open("a+b") as archivo:
        archivo.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(archivo.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(archivo, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except (PermissionError, BlockingIOError):
            yield False
        else:
            yield True  # Cerrar el descriptor libera el bloqueo incluso si termina el proceso.


class Command(BaseCommand):
    help = "Aplica inicios y reincorporaciones cuya fecha efectiva ya llegó."

    def add_arguments(self, parser):
        parser.add_argument("--simular", action="store_true", help="Consultar sin guardar ni enviar correos.")

    def handle(self, *args, **options):
        if options["simular"]:
            resultado = procesar_periodos(simular=True)
            prefijo = "Simulación"
        else:
            with turno() as disponible:
                if not disponible:
                    self.stdout.write("Ejecución omitida: otro proceso está en curso.")
                    return
                resultado = procesar_periodos()
            prefijo = "Procesado"
        self.stdout.write(f"{timezone.localtime():%d/%m/%Y %H:%M:%S} {prefijo}: " +
                          ", ".join(f"{k}={v}" for k, v in resultado.items()))
