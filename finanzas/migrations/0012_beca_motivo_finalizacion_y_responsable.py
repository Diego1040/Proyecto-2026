from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ("finanzas", "0011_detalle_tarjeta_webpay"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name="beca",
            name="motivo_finalizacion",
            field=models.TextField(
                blank=True,
                default="",
                help_text="Justificación obligatoria al finalizar la beca.",
            ),
        ),
        migrations.AddField(
            model_name="beca",
            name="finalizada_por",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="becas_finalizadas",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
    ]
