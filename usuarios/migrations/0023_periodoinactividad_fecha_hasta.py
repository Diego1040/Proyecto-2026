# Generated for RF-017: fecha prevista de término de la inactividad.

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("usuarios", "0022_ampliar_motivos_inactividad"),
    ]

    operations = [
        migrations.AddField(
            model_name="periodoinactividad",
            name="fecha_hasta",
            field=models.DateField(
                blank=True,
                help_text="Fecha estimada de término. No reactiva automáticamente al jugador.",
                null=True,
                verbose_name="fecha hasta prevista",
            ),
        ),
        migrations.AddConstraint(
            model_name="periodoinactividad",
            constraint=models.CheckConstraint(
                condition=(
                    models.Q(fecha_hasta__isnull=True)
                    | models.Q(fecha_hasta__gte=models.F("fecha_inicio"))
                ),
                name="fecha_hasta_inactividad_valida",
            ),
        ),
    ]
