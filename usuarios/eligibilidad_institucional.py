from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.core.validators import validate_email

from .models import Apoderado, Jugador, Usuario


# Permisos de los comandos configurar_institucional y configurar_tesoreria.
PERMISOS_POR_ROL = {
    "Tesorería": {("finanzas", modelo, f"{accion}_{modelo}") for modelo in ("pago", "cuota")
                  for accion in ("view", "add", "change")},
    "Secretaría": {("institucional", "acta", codigo) for codigo in
                  ("view_acta", "add_acta", "change_acta", "publicar_acta")},
    "Comité de Disciplina": {("institucional", "sancion", codigo) for codigo in
                             ("view_sancion", "add_sancion", "change_sancion", "resolver_sancion")},
}


def puede_dar_alta(actor):
    if not actor.is_authenticated:
        return False
    return Usuario.objects.filter(
        pk=actor.pk, is_active=True, groups__name="Administración",
        user_permissions__content_type__app_label="usuarios",
        user_permissions__content_type__model="usuario",
        user_permissions__codename="alta_institucional",
    ).exists()


def rol_seguro(grupo):
    if not grupo or grupo.name not in PERMISOS_POR_ROL:
        return False
    efectivos = set(grupo.permissions.values_list("content_type__app_label", "content_type__model", "codename"))
    return efectivos <= PERMISOS_POR_ROL[grupo.name]


def identidad_en_ficha(rut):
    return Jugador.objects.filter(rut=rut).exists() or Apoderado.objects.filter(rut=rut).exists()


def autorizacion_vigente(cuenta):
    rol = cuenta.rol_activacion_institucional
    if (rol not in PERMISOS_POR_ROL or cuenta.is_staff or cuenta.is_superuser
            or cuenta.activacion_administrativa_jugador_pendiente or cuenta.user_permissions.exists()
            or identidad_en_ficha(cuenta.rut) or hasattr(cuenta, "jugador") or hasattr(cuenta, "apoderado")
            or hasattr(cuenta, "perfil_entrenador") or hasattr(cuenta, "invitacion_cuerpo_tecnico")):
        return False
    try:
        validate_email(cuenta.email)
    except ValidationError:
        return False
    grupos = list(Group.objects.filter(user=cuenta))
    return (len(grupos) == 1 and grupos[0].name == rol and rol_seguro(grupos[0])
            and not Usuario.objects.filter(email__iexact=cuenta.email).exclude(pk=cuenta.pk).exists())
