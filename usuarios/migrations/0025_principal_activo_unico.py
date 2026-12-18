from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("usuarios", "0024_jugador_telefono_contacto_apoderado_importado")]

    operations = [
        migrations.AddConstraint(
            model_name="apoderadojugador",
            constraint=models.UniqueConstraint(
                fields=["jugador"],
                condition=models.Q(activo=True, es_principal=True),
                name="unique_principal_activo_jugador",
            ),
        ),
    ]
