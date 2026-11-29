# Generated manually for Ayllu Basket.
from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ("usuarios", "0018_alertasalud_categoria_alertasalud_subcategoria_and_more"),
    ]

    operations = [
        migrations.AlterModelOptions(
            name="usuario",
            options={
                "ordering": ["rut"],
                "permissions": [
                    ("gestionar_estado_usuario", "Puede activar e inactivar cuentas de usuario"),
                ],
                "verbose_name": "usuario",
                "verbose_name_plural": "usuarios",
            },
        ),
    ]
