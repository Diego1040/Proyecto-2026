from .avisos import avisos_vigentes


def avisos_deportivos_no_leidos(request):
    usuario = request.user
    if not usuario.is_authenticated or not hasattr(usuario, "apoderado"):
        return {}
    total = avisos_vigentes(usuario).filter(leido_en__isnull=True).count()
    return {
        "avisos_deportivos_menu_total": total,
        "avisos_deportivos_menu_etiqueta": (
            "aviso deportivo sin leer" if total == 1 else "avisos deportivos sin leer"
        ),
    }
