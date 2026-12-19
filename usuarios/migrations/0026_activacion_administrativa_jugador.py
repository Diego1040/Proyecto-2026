from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("usuarios", "0025_principal_activo_unico")]

    operations = [
        migrations.AddField(
            model_name="usuario",
            name="activacion_administrativa_jugador_pendiente",
            field=models.BooleanField(default=False, editable=False),
        ),
    ]
