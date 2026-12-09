from . import permisos


def accesos_institucionales(request):
    accesos = {
        "normativa": permisos.puede_consultar_normativa(request.user),
        "gestionar_normativa": permisos.puede_gestionar_normativa(request.user),
        "publicar_normativa": permisos.puede_publicar_normativa(request.user),
        "miembros": permisos.puede_gestionar_miembros(request.user),
        "actas": permisos.puede_consultar_actas(request.user),
        "gestionar_actas": permisos.puede_gestionar_actas(request.user),
        "publicar_actas": permisos.puede_publicar_actas(request.user),
        "comite": permisos.puede_consultar_sanciones(request.user),
        "registrar_sanciones": permisos.puede_registrar_sanciones(request.user),
        "corregir_sanciones": permisos.puede_corregir_sanciones(request.user),
        "resolver_sanciones": permisos.puede_resolver_sanciones(request.user),
    }
    perfiles = []
    if accesos["gestionar_actas"]:
        perfiles.append("Secretaría")
    if accesos["comite"]:
        perfiles.append("Comité de Disciplina")
    disponible = any(accesos.values())
    usuario_encabezado = request.user
    roles_encabezado = []
    solicitudes_menu_total = 0
    reportes_salud_menu_total = 0
    if getattr(usuario_encabezado, "is_authenticated", False):
        from deportivo.permisos import es_administracion, es_entrenador

        # Se reutilizan las mismas comprobaciones que usa el panel para
        # Jugador, Apoderado, Administración y Entrenador.
        if hasattr(usuario_encabezado, "jugador"):
            roles_encabezado.append("Jugador")
        if hasattr(usuario_encabezado, "apoderado"):
            roles_encabezado.append("Apoderado")
        if es_administracion(usuario_encabezado):
            from usuarios.models import SolicitudInscripcion

            roles_encabezado.append("Administración")
            estados_abiertos = (
                SolicitudInscripcion.Estado.PENDIENTE,
                SolicitudInscripcion.Estado.EN_REVISION,
            )
            solicitudes_menu_total = SolicitudInscripcion.objects.filter(estado__in=estados_abiertos).count()
        if es_entrenador(usuario_encabezado):
            from deportivo.models import ReporteLesion
            from deportivo.services import reportes_para_validar

            roles_encabezado.append("Entrenador")
            reportes_salud_menu_total = reportes_para_validar(usuario_encabezado).filter(
                estado=ReporteLesion.Estado.PENDIENTE,
            ).count()

        # Secretaría y Comité provienen del mismo mapa de accesos institucional.
        roles_encabezado.extend(perfiles)

        # Tesorería se identifica por su grupo, igual que la navegación del club.
        if usuario_encabezado.groups.filter(name="Tesorería").exists():
            roles_encabezado.append("Tesorería")

    if not roles_encabezado and disponible:
        roles_encabezado.append("Consulta institucional")
    return {"institucional_accesos": accesos, "institucional_disponible": disponible,
            "institucional_perfiles": perfiles,
            "roles_encabezado": roles_encabezado,
            "solicitudes_menu_total": solicitudes_menu_total,
            "reportes_salud_menu_total": reportes_salud_menu_total,
            "institucional_acceso_tesoreria": disponible and request.user.groups.filter(name="Tesorería").exists()}
