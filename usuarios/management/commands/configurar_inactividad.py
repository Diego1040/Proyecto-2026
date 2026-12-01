from django.contrib.auth.models import Group, Permission
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "Asigna al grupo Administración la consulta, alta y reincorporación de períodos de inactividad."

    def handle(self, *args, **options):
        grupo = Group.objects.filter(name="Administración").first()
        permisos = list(Permission.objects.filter(
            content_type__app_label="usuarios", content_type__model="periodoinactividad",
            codename__in=("view_periodoinactividad", "add_periodoinactividad", "change_periodoinactividad"),
        ))
        if grupo is None or len(permisos) != 3:
            raise CommandError("Se requieren el grupo Administración y los permisos del modelo PeriodoInactividad.")
        grupo.permissions.add(*permisos)
        self.stdout.write("Permisos de inactividad asignados a Administración.")
