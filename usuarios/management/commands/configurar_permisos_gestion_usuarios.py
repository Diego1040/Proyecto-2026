from django.contrib.auth.models import Group, Permission
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction


class Command(BaseCommand):
    help = (
        "Concede al grupo Administración los permisos para consultar cuentas "
        "y gestionar su estado desde la plataforma."
    )

    @transaction.atomic
    def handle(self, *args, **options):
        grupo = Group.objects.filter(name="Administración").first()
        if grupo is None:
            raise CommandError(
                "No existe el grupo Administración. Ejecuta primero configurar_institucional."
            )

        permisos = []
        for codigo in ("view_usuario", "gestionar_estado_usuario"):
            permiso = Permission.objects.filter(
                content_type__app_label="usuarios",
                content_type__model="usuario",
                codename=codigo,
            ).first()
            if permiso is None:
                raise CommandError(
                    f"No existe el permiso {codigo}. Ejecuta primero python manage.py migrate."
                )
            permisos.append(permiso)

        # add() conserva los permisos que el grupo ya tiene.
        grupo.permissions.add(*permisos)
        self.stdout.write(
            self.style.SUCCESS(
                "Permisos de consulta y gestion de estado asignados a Administración. "
                "No se modificaron cuentas ni otros permisos."
            )
        )
