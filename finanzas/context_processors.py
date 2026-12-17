def avisos_tesoreria_no_leidos(request):
    """Expone al menú la cantidad de avisos de Tesorería aún no leídos."""
    usuario = getattr(request, "user", None)
    if not usuario or not getattr(usuario, "is_authenticated", False):
        return {"avisos_tesoreria_no_leidos": 0}

    # Importación local para evitar dependencias al cargar la configuración Django.
    from .models import AvisoCobranza

    cantidad = AvisoCobranza.objects.filter(
        usuario_destinatario=usuario,
        fecha_lectura__isnull=True,
    ).count()
    casos_morosidad = 0
    if usuario.groups.filter(name="Tesorería").exists():
        from .services import obtener_resumen_morosidad

        casos_morosidad = len(obtener_resumen_morosidad())

    restriccion = False
    if getattr(usuario, "jugador", None) or getattr(usuario, "apoderado", None):
        from .views import _jugadores_autorizados_para_cuotas
        from .services import obtener_resumen_morosidad
        ids = _jugadores_autorizados_para_cuotas(usuario).values_list("pk", flat=True)
        restriccion = bool(obtener_resumen_morosidad(jugadores=ids))
    return {
        "restriccion_financiera_menu": restriccion,
        "avisos_tesoreria_no_leidos": cantidad,
        "morosidad_menu_total": casos_morosidad,
    }
