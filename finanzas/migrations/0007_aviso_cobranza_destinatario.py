from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


def vincular_destinatarios_existentes(apps, schema_editor):
    AvisoCobranza = apps.get_model("finanzas", "AvisoCobranza")
    ApoderadoJugador = apps.get_model("usuarios", "ApoderadoJugador")
    db_alias = schema_editor.connection.alias

    for aviso in AvisoCobranza.objects.using(db_alias).filter(
        usuario_destinatario__isnull=True
    ).select_related("jugador"):
        jugador = aviso.jugador
        nacimiento = jugador.fecha_nacimiento
        if not nacimiento:
            continue

        referencia = aviso.fecha_aviso
        edad = (
            referencia.year
            - nacimiento.year
            - ((referencia.month, referencia.day) < (nacimiento.month, nacimiento.day))
        )

        usuario_id = None
        if edad >= 18:
            usuario_id = jugador.usuario_id
        else:
            usuario_id = (
                ApoderadoJugador.objects.using(db_alias)
                .filter(
                    jugador_id=jugador.pk,
                    activo=True,
                    puede_gestionar=True,
                    apoderado__usuario__is_active=True,
                )
                .order_by("-es_principal", "pk")
                .values_list("apoderado__usuario_id", flat=True)
                .first()
            )

        if usuario_id:
            AvisoCobranza.objects.using(db_alias).filter(pk=aviso.pk).update(
                usuario_destinatario_id=usuario_id
            )


class Migration(migrations.Migration):
    dependencies = [
        ("finanzas", "0006_aviso_cobranza"),
        ("usuarios", "0017_alter_usuario_telefono"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name="avisocobranza",
            name="usuario_destinatario",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="avisos_cobranza_recibidos",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddField(
            model_name="avisocobranza",
            name="fecha_lectura",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.RunPython(
            vincular_destinatarios_existentes,
            migrations.RunPython.noop,
        ),
    ]
