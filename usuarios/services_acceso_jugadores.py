from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connection, transaction
from django.db.models import F

from deportivo.permisos import es_administracion

from .eligibilidad_activacion_jugador import ficha_admite_acceso_administrativo
from .models import Apoderado, Jugador, Usuario
from .services import cuenta_puede_activarse, registrar_auditoria
from .services_envio_activacion_administrativa import programar_envio_administrativo
from .validators import normalizar_rut, validar_rut, validar_telefono


def _exigir_administracion(usuario):
    if not usuario.is_active or not es_administracion(usuario):
        raise PermissionDenied


def puede_habilitar_acceso_jugador(jugador):
    return jugador.usuario_id is None and ficha_admite_acceso_administrativo(jugador)


def _destino_confirmado(jugador_id, cuenta, correo_confirmado):
    return (
        cuenta.activacion_administrativa_jugador_pendiente
        and cuenta.email == correo_confirmado
        and Jugador.objects.filter(pk=jugador_id, usuario_id=cuenta.pk).exists()
    )


def puede_reenviar_activacion_jugador(jugador):
    cuenta = jugador.usuario
    return bool(cuenta and cuenta.activacion_administrativa_jugador_pendiente and cuenta_puede_activarse(cuenta))


def habilitar_acceso_jugador(*, usuario, jugador_id, datos, request, informar):
    _exigir_administracion(usuario)
    if not datos.get("verificado"):
        raise ValidationError("Confirma la identidad y el correo de destino.")
    with transaction.atomic():
        jugadores = Jugador.objects.filter(pk=jugador_id)
        if connection.vendor == "sqlite":
            # Reserva la escritura antes de releer la ficha, sin cambiar su asociación.
            jugadores.update(usuario_id=F("usuario_id"))
        jugador = jugadores.select_for_update().first()
        if not jugador or not puede_habilitar_acceso_jugador(jugador):
            raise ValidationError("La ficha ya no reúne los requisitos para habilitar el acceso.")
        if jugador.updated_at.isoformat() != datos["revision"]:
            raise ValidationError("La ficha cambió. Vuelve a abrirla y verifica los datos.")

        rut = normalizar_rut(jugador.rut)
        validar_rut(rut)
        if rut != jugador.rut:
            raise ValidationError("El RUT de la ficha requiere revisión administrativa.")
        if Usuario.objects.filter(rut=rut).exists() or Apoderado.objects.filter(rut=rut).exists():
            raise ValidationError("El RUT ya está registrado en una cuenta o ficha de apoderado. Requiere revisión administrativa.")

        correo = datos["email"].strip()
        Usuario._meta.get_field("email").clean(correo, None)
        if jugador.email and jugador.email.casefold() != correo.casefold():
            raise ValidationError("El correo es diferente al registrado en la ficha. Requiere revisión administrativa.")
        if Usuario.objects.filter(email__iexact=correo).exists():
            raise ValidationError("El correo pertenece a otra cuenta. Requiere revisión administrativa.")
        telefono = validar_telefono(datos["telefono"])
        cuenta = Usuario.objects.create_user(
            rut=rut, email=correo, first_name=jugador.nombres, last_name=jugador.apellidos,
            is_active=False, activacion_administrativa_jugador_pendiente=True,
        )
        jugador.usuario = cuenta
        jugador.email = jugador.email or correo
        jugador.telefono = telefono
        jugador.save(update_fields=["usuario", "email", "telefono", "updated_at"])
        registrar_auditoria(
            usuario=usuario, accion="HABILITACION_ADMINISTRATIVA_ACCESO_JUGADOR",
            entidad="Jugador", entidad_id=jugador.pk, detalle={"cuenta_id": cuenta.pk},
        )
        programar_envio_administrativo(
            perfil=jugador, usuario=usuario, accion="ENVIO_ACTIVACION_JUGADOR",
            correo_confirmado=cuenta.email, validar_destino=_destino_confirmado,
            request=request, informar=informar,
        )
    return jugador


def reenviar_activacion_jugador(*, usuario, jugador, correo_confirmado, request, informar):
    _exigir_administracion(usuario)
    programar_envio_administrativo(
        perfil=jugador, usuario=usuario, accion="REENVIO_ACTIVACION_JUGADOR",
        correo_confirmado=correo_confirmado, validar_destino=_destino_confirmado,
        request=request, informar=informar,
    )
