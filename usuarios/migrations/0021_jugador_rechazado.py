from django.db import migrations, models
from django.db.models import OuterRef, Subquery


def marcar_jugadores_rechazados(apps, schema_editor):
    Jugador = apps.get_model("usuarios", "Jugador")
    SolicitudInscripcion = apps.get_model("usuarios", "SolicitudInscripcion")
    alias = schema_editor.connection.alias
    ultima_solicitud = (
        SolicitudInscripcion.objects.using(alias)
        .filter(jugador_id=OuterRef("pk"))
        .order_by("-fecha_solicitud", "-pk")
        .values("estado")[:1]
    )
    (
        Jugador.objects.using(alias)
        .filter(estado="PENDIENTE")
        .annotate(ultimo_estado_solicitud=Subquery(ultima_solicitud))
        .filter(ultimo_estado_solicitud="RECHAZADA")
        .update(estado="RECHAZADO")
    )


def restaurar_jugadores_rechazados(apps, schema_editor):
    Jugador = apps.get_model("usuarios", "Jugador")
    SolicitudInscripcion = apps.get_model("usuarios", "SolicitudInscripcion")
    alias = schema_editor.connection.alias
    ultima_solicitud = (
        SolicitudInscripcion.objects.using(alias)
        .filter(jugador_id=OuterRef("pk"))
        .order_by("-fecha_solicitud", "-pk")
        .values("estado")[:1]
    )
    (
        Jugador.objects.using(alias)
        .filter(estado="RECHAZADO")
        .annotate(ultimo_estado_solicitud=Subquery(ultima_solicitud))
        .filter(ultimo_estado_solicitud="RECHAZADA")
        .update(estado="PENDIENTE")
    )


class Migration(migrations.Migration):
    dependencies = [("usuarios", "0020_restauracion_categoria")]

    operations = [
        migrations.AlterField(
            model_name="jugador",
            name="estado",
            field=models.CharField(
                choices=[
                    ("PENDIENTE", "Pendiente"),
                    ("ACTIVO", "Activo"),
                    ("INACTIVO", "Inactivo"),
                    ("RECHAZADO", "Rechazado"),
                ],
                default="PENDIENTE",
                max_length=10,
            ),
        ),
        migrations.RunPython(
            marcar_jugadores_rechazados,
            restaurar_jugadores_rechazados,
        ),
    ]
