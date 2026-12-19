import logging

from django.db import transaction

from .models import Usuario
from .services import ResultadoEnvioActivacion, enviar_enlace_activacion, registrar_auditoria


logger = logging.getLogger(__name__)


def programar_envio_administrativo(*, perfil, usuario, accion, correo_confirmado, validar_destino, request, informar):
    perfil_id = perfil.pk
    cuenta_id = perfil.pk if isinstance(perfil, Usuario) else perfil.usuario_id
    entidad = type(perfil).__name__

    def enviar_y_auditar():
        resultado = ResultadoEnvioActivacion.NO_ELEGIBLE
        if cuenta_id is not None and correo_confirmado:
            try:
                resultado = enviar_enlace_activacion(
                    cuenta_id, request=request, limitar_reenvio=True,
                    validar_destino=lambda cuenta: validar_destino(perfil_id, cuenta, correo_confirmado),
                )
            except Exception as error:
                # La ficha ya está guardada. No registrar datos del mensaje ni del destinatario.
                logger.warning("Falló el envío administrativo de activación (%s).", type(error).__name__)
                resultado = ResultadoEnvioActivacion.FALLO
        registrar_auditoria(
            usuario=usuario, accion=accion, entidad=entidad, entidad_id=perfil_id,
            detalle={"cuenta_id": cuenta_id, "resultado": resultado.value},
        )
        informar(resultado)

    transaction.on_commit(enviar_y_auditar, robust=True)
