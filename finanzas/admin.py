from django.contrib import admin

from .models import (
    Cuota, Pago, NotificacionFinanciera, CorreoFinanzasVerificado,
)


@admin.register(Cuota)
class CuotaAdmin(admin.ModelAdmin):
    def add_view(self, request, form_url="", extra_context=None):
        if request.method == "POST" and self.has_add_permission(request):
            from usuarios.inactividad import procesar_periodos
            procesar_periodos()
        return super().add_view(request, form_url, extra_context)


    list_display = (
        "id",
        "jugador",
        "periodo",
        "monto",
        "fecha_vencimiento",
        "estado",
    )

    list_filter = (
        "estado",
        "periodo",
    )

    search_fields = (
        "jugador__rut",
        "jugador__nombres",
        "jugador__apellidos",
        "concepto",
    )

    list_select_related = ("jugador",)

    readonly_fields = (
        "creado_en",
        "actualizado_en",
    )


@admin.register(Pago)
class PagoAdmin(admin.ModelAdmin):
    list_display = (
        "orden_compra",
        "cuota",
        "usuario",
        "monto",
        "estado",
        "creado_en",
        "fecha_transaccion",
    )

    list_filter = (
        "estado",
        "creado_en",
    )

    search_fields = (
        "orden_compra",
        "cuota__jugador__rut",
        "cuota__jugador__nombres",
        "cuota__jugador__apellidos",
        "usuario__rut",
    )

    list_select_related = (
        "cuota",
        "cuota__jugador",
        "usuario",
    )

    # Los intentos de pago se consultan, pero no se crean
    # ni modifican manualmente desde Django Admin.
    readonly_fields = (
        "cuota",
        "usuario",
        "orden_compra",
        "session_id",
        "token_ws",
        "monto",
        "estado",
        "codigo_autorizacion",
        "codigo_respuesta",
        "fecha_transaccion",
        "creado_en",
        "actualizado_en",
    )

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    exclude = ("token_ws",)


@admin.register(NotificacionFinanciera)
class NotificacionFinancieraAdmin(admin.ModelAdmin):
    list_display = (
        "tipo", "jugador", "destinatario_email", "estado",
        "intentos", "fecha_envio", "creado_en",
    )
    list_filter = ("tipo", "estado", "creado_en")
    search_fields = (
        "jugador__rut", "jugador__nombres", "jugador__apellidos",
        "destinatario_email", "asunto",
    )
    list_select_related = ("jugador", "cuota", "usuario_destinatario")
    readonly_fields = (
        "clave_unica", "tipo", "jugador", "cuota", "aviso_cobranza",
        "usuario_destinatario", "destinatario_email", "asunto", "contenido",
        "estado", "intentos", "error", "fecha_ultimo_intento", "fecha_envio",
        "creado_en", "actualizado_en",
    )

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

@admin.register(CorreoFinanzasVerificado)
class CorreoFinanzasVerificadoAdmin(admin.ModelAdmin):
    list_display = ("usuario", "correo", "activo", "verificado_en", "verificado_por")
    list_filter = ("activo", "verificado_en")
    search_fields = ("usuario__rut", "usuario__first_name", "usuario__last_name", "correo")
    list_select_related = ("usuario", "verificado_por")
    readonly_fields = ("verificado_en", "verificado_por")

    def get_readonly_fields(self, request, obj=None):
        campos = list(super().get_readonly_fields(request, obj))
        if obj is not None:
            # Para cambiar una dirección, desactiva el registro y crea uno nuevo.
            campos.append("correo")
        return tuple(campos)

    def save_model(self, request, obj, form, change):
        if not change and obj.verificado_por_id is None:
            obj.verificado_por = request.user
        super().save_model(request, obj, form, change)
