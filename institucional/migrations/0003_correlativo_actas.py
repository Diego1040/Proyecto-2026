import re

from django.db import migrations, models


def iniciar_correlativo(apps, schema_editor):
    base = schema_editor.connection.alias
    actas = apps.get_model("institucional", "Acta").objects.using(base)
    mayor = 0
    for codigo in actas.values_list("codigo", flat=True).iterator():
        coincidencia = re.fullmatch(r"ACT-([0-9]+)", codigo, re.IGNORECASE)
        if coincidencia:
            mayor = max(mayor, int(coincidencia[1]))
    apps.get_model("institucional", "CorrelativoActa").objects.using(base).create(pk=1, ultimo=mayor)


class Migration(migrations.Migration):
    dependencies = [("institucional", "0002_visibilidad_normativa")]
    operations = [
        migrations.CreateModel(
            name="CorrelativoActa",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("ultimo", models.PositiveBigIntegerField(default=0)),
            ],
        ),
        migrations.RunPython(iniciar_correlativo, migrations.RunPython.noop),
    ]
