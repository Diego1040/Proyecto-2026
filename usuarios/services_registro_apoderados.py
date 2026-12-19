import logging

from django.core.exceptions import PermissionDenied, ValidationError
from django.core.validators import validate_email
from django.db import transaction

from deportivo.permisos import es_administracion
from institucional.permisos import ROLES_DEL_CLUB

from .models import Apoderado, Usuario
from .services import (
    ResultadoEnvioActivacion, cuenta_puede_activarse, enviar_enlace_activacion,
    registrar_auditoria, registrar_cuenta_apoderado,
)


logger = logging.getLogger(__name__)


def _exigir_administracion(usuario):
    if not usuario.is_active or not es_administracion(usuario):
        raise PermissionDenied


def _destino_confirmado(apoderado_id, cuenta, correo_confirmado):
    if not cuenta or cuenta.email != correo_confirmado:
        return False
    try:
        validate_email(cuenta.email)
    except ValidationError:
        return False
    if cuenta.is_staff or cuenta.is_superuser or cuenta.groups.filter(name__in=ROLES_DEL_CLUB).exists() or cuenta.user_permissions.exists():
        return False
    return (
        Apoderado.objects.filter(
            pk=apoderado_id, usuario_id=cuenta.pk, rut=cuenta.rut, email__iexact=cuenta.email,
        ).exists()
        and not Usuario.objects.filter(email__iexact=cuenta.email).exclude(pk=cuenta.pk).exists()
    )


def puede_reenviar_activacion_apoderado(apoderado):
    cuenta = apoderado.usuario
    return cuenta_puede_activarse(cuenta) and _destino_confirmado(apoderado.pk, cuenta, cuenta.email)


def _programar_activacion(*, apoderado, usuario, accion, correo_confirmado, request, informar):
    apoderado_id = apoderado.pk
    cuenta_id = apoderado.usuario_id

    def enviar_y_auditar():
        resultado = ResultadoEnvioActivacion.NO_ELEGIBLE
        if cuenta_id is not None and correo_confirmado:
            try:
                resultado = enviar_enlace_activacion(
                    cuenta_id, request=request, limitar_reenvio=True,
                    validar_destino=lambda cuenta: _destino_confirmado(apoderado_id, cuenta, correo_confirmado),
                )
            except Exception as error:
                # El fallo de transporte no revierte el alta ni expone datos del mensaje.
                logger.warning("Falló el envío administrativo de activación (%s).", type(error).__name__)
                resultado = ResultadoEnvioActivacion.FALLO
        registrar_auditoria(
            usuario=usuario, accion=accion, entidad="Apoderado", entidad_id=apoderado_id,
            detalle={"cuenta_id": cuenta_id, "resultado": resultado.value},
        )
        informar(resultado)

    transaction.on_commit(enviar_y_auditar, robust=True)


def registrar_apoderado_administrativo(*, usuario, datos, request, informar):
    _exigir_administracion(usuario)
    if not datos.get("verificado"):
        raise ValidationError("Confirma la identidad y el correo de destino.")
    with transaction.atomic():
        if Usuario.objects.filter(email__iexact=datos["email"]).exclude(rut=datos["rut"]).exists():
            raise ValidationError("El correo pertenece a otra cuenta. Requiere revisión administrativa.")
        cuenta = registrar_cuenta_apoderado(datos=datos, programar_envio=False)
        apoderado = cuenta.apoderado
        registrar_auditoria(
            usuario=usuario, accion="REGISTRO_ADMINISTRATIVO_APODERADO",
            entidad="Apoderado", entidad_id=apoderado.pk, detalle={"cuenta_id": cuenta.pk},
        )
        _programar_activacion(
            apoderado=apoderado, usuario=usuario, accion="ENVIO_ACTIVACION_APODERADO",
            correo_confirmado=cuenta.email, request=request, informar=informar,
        )
    return apoderado


def reenviar_activacion_apoderado(*, usuario, apoderado, correo_confirmado, request, informar):
    _exigir_administracion(usuario)
    _programar_activacion(
        apoderado=apoderado, usuario=usuario, accion="REENVIO_ACTIVACION_APODERADO",
        correo_confirmado=correo_confirmado, request=request, informar=informar,
    )
