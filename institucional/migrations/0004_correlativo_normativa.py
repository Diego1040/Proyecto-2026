import re

from django.db import migrations, models


def iniciar_correlativo(apps, schema_editor):
    base = schema_editor.connection.alias
    documentos = apps.get_model("institucional", "DocumentoNormativo").objects.using(base)
    mayor = 0
    for codigo in documentos.values_list("codigo", flat=True).iterator():
        coincidencia = re.fullmatch(r"NOR-([0-9]+)", codigo, re.IGNORECASE)
        if coincidencia:
            mayor = max(mayor, int(coincidencia[1]))
    apps.get_model("institucional", "CorrelativoNormativa").objects.using(base).create(pk=1, ultimo=mayor)


class Migration(migrations.Migration):
    dependencies = [("institucional", "0003_correlativo_actas")]
    operations = [
        migrations.CreateModel(
            name="CorrelativoNormativa",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("ultimo", models.PositiveBigIntegerField(default=0)),
            ],
        ),
        migrations.RemoveConstraint(model_name="versiondocumentonormativo", name="inst_documento_version_unica"),
        migrations.RunPython(iniciar_correlativo, migrations.RunPython.noop),
    ]
