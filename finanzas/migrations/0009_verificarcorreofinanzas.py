# Generated for finance email destination verification.
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


def marcar_aceptaciones_smtp_sin_destinatario_verificado(apps, schema_editor):
    Notificacion = apps.get_model("finanzas", "NotificacionFinanciera")
    CorreoVerificado = apps.get_model("finanzas", "CorreoFinanzasVerificado")
    for registro in Notificacion.objects.filter(estado="ENVIADO").iterator():
        verificado = False
        if registro.usuario_destinatario_id and registro.destinatario_email:
            verificado = CorreoVerificado.objects.filter(
                usuario_id=registro.usuario_destinatario_id,
                correo__iexact=registro.destinatario_email,
                activo=True,
            ).exists()
        if not verificado:
            registro.error = (
                "El servidor SMTP aceptó el mensaje, pero el destinatario no estaba "
                "verificado por el club; la entrega final no está confirmada."
            )
            registro.save(update_fields=["error"])


class Migration(migrations.Migration):
    dependencies = [
        ("finanzas", "0008_notificacionfinanciera"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="CorreoFinanzasVerificado",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("correo", models.EmailField(max_length=254, help_text="Dirección confirmada con el titular. No registrar correos de prueba o ficticios.")),
                ("activo", models.BooleanField(default=True)),
                ("verificado_en", models.DateTimeField(auto_now_add=True)),
                ("usuario", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="correos_finanzas_verificados", to=settings.AUTH_USER_MODEL)),
                ("verificado_por", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="verificaciones_correos_finanzas_realizadas", to=settings.AUTH_USER_MODEL)),
            ],
            options={
                "verbose_name": "correo financiero verificado",
                "verbose_name_plural": "correos financieros verificados",
                "ordering": ["usuario__last_name", "usuario__first_name", "correo"],
                "constraints": [models.UniqueConstraint(fields=("usuario", "correo"), name="finanzas_correo_usuario_unico")],
            },
        ),
        migrations.RunPython(
            marcar_aceptaciones_smtp_sin_destinatario_verificado,
            migrations.RunPython.noop,
        ),
        migrations.AlterField(
            model_name="notificacionfinanciera",
            name="estado",
            field=models.CharField(
                choices=[
                    ("PENDIENTE", "Pendiente"),
                    ("ENVIADO", "Aceptado por el servidor SMTP; entrega no confirmada"),
                    ("ERROR", "Error de envío"),
                    ("SIN_DESTINATARIO", "Sin correo registrado"),
                    ("MODO_CONSOLA", "Modo de prueba: no enviado al destinatario"),
                    ("NO_VERIFICADO", "Correo pendiente de verificación"),
                    ("REINTENTOS_AGOTADOS", "Límite de reintentos alcanzado"),
                ],
                default="PENDIENTE",
                max_length=20,
            ),
        ),
    ]
