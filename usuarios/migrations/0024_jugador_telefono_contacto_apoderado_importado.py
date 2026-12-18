from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("usuarios", "0023_periodoinactividad_fecha_hasta"),
    ]

    operations = [
        migrations.AddField(
            model_name="jugador",
            name="telefono_contacto_apoderado_importado",
            field=models.CharField(
                blank=True,
                default="",
                max_length=20,
                verbose_name="teléfono de contacto del apoderado importado",
                help_text="Contacto informado en el Excel para un menor, pendiente de verificar su representación.",
            ),
        ),
    ]
