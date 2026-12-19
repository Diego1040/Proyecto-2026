from django.core.exceptions import ValidationError
from django.core.validators import validate_email

from .models import Apoderado, Jugador, SolicitudInscripcion, Usuario


def ficha_admite_acceso_administrativo(jugador):
    edad = jugador.edad
    return (
        edad is not None and edad >= 18
        and jugador.estado == Jugador.Estado.ACTIVO
        and not jugador.solicitudes_inscripcion.filter(estado__in=(
            SolicitudInscripcion.Estado.PENDIENTE, SolicitudInscripcion.Estado.EN_REVISION,
        )).exists()
    )


def cuenta_admite_activacion_administrativa_jugador(cuenta):
    jugador = getattr(cuenta, "jugador", None)
    if (
        not jugador or jugador.rut != cuenta.rut
        or jugador.email.casefold() != cuenta.email.casefold()
        or cuenta.is_staff or cuenta.is_superuser
        or cuenta.groups.exists() or cuenta.user_permissions.exists()
    ):
        return False
    try:
        validate_email(cuenta.email)
    except ValidationError:
        return False
    return (
        ficha_admite_acceso_administrativo(jugador)
        and not Apoderado.objects.filter(rut=cuenta.rut).exists()
        and not Usuario.objects.filter(email__iexact=cuenta.email).exclude(pk=cuenta.pk).exists()
    )
