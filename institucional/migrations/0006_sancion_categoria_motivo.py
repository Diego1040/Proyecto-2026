# Generated for RF-020: catálogo de motivos disciplinarios.
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("institucional", "0005_integridad_expedientes")]

    operations = [
        migrations.AddField(
            model_name="sancion",
            name="categoria_motivo",
            field=models.CharField(
                blank=True,
                choices=[
                    ("CONDUCTA_ANTIDEPORTIVA", "Conducta antideportiva"),
                    ("FALTA_RESPETO", "Falta de respeto o agresión verbal"),
                    ("AGRESION_FISICA", "Agresión física"),
                    ("INCUMPLIMIENTO_NORMAS", "Incumplimiento de normas internas"),
                    ("INASISTENCIA_INJUSTIFICADA", "Inasistencia o abandono injustificado"),
                    ("USO_INDEBIDO", "Uso indebido de instalaciones o equipamiento"),
                    ("REITERACION_FALTAS", "Reiteración de faltas disciplinarias"),
                    ("OTRO", "Otro"),
                ],
                default="",
                max_length=40,
                verbose_name="categoría del motivo",
            ),
        ),
    ]
