import hashlib

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connection, transaction
from django.db.models import F

from deportivo.permisos import es_administracion

from .models import Apoderado, ApoderadoJugador, Jugador
from .services import registrar_auditoria
from .validators import validar_parentesco


def revision_vinculo(vinculo):
    if not vinculo:
        return ""
    datos = (vinculo.pk, vinculo.parentesco, vinculo.activo, vinculo.es_principal, vinculo.puede_gestionar)
    return hashlib.sha256(repr(datos).encode()).hexdigest()


def otro_principal(jugador_id, apoderado_id):
    return ApoderadoJugador.objects.filter(
        jugador_id=jugador_id, activo=True, es_principal=True,
    ).exclude(apoderado_id=apoderado_id).select_related("apoderado").first()


def auditar_vinculo(usuario, vinculo, accion, **detalle):
    registrar_auditoria(
        usuario=usuario, accion=accion, entidad="ApoderadoJugador", entidad_id=vinculo.pk,
        detalle={"jugador_id": vinculo.jugador_id, "apoderado_id": vinculo.apoderado_id, **detalle},
    )


def gestionar_vinculo(*, usuario, accion, jugador_id, apoderado_id, datos):
    if not usuario.is_active or not es_administracion(usuario):
        raise PermissionDenied
    if accion not in ("crear", "editar", "desvincular", "rehabilitar"):
        raise ValidationError("Operación de vinculación inválida.")
    return _guardar_vinculo(
        usuario=usuario, accion=accion, jugador_id=jugador_id, apoderado_id=apoderado_id, datos=datos,
    )


@transaction.atomic
def _guardar_vinculo(*, usuario, accion, jugador_id, apoderado_id, datos):
    # En SQLite una escritura inicial reserva el escritor antes de consultar el estado.
    # En motores con bloqueo de filas se serializan las operaciones sobre el jugador.
    if connection.vendor == "sqlite":
        Jugador.objects.filter(pk=jugador_id).update(estado=F("estado"))
    jugador = Jugador.objects.select_for_update().get(pk=jugador_id)
    apoderado = Apoderado.objects.get(pk=apoderado_id)
    vinculo = ApoderadoJugador.objects.select_for_update().filter(
        jugador=jugador, apoderado=apoderado,
    ).first()
    if accion == "crear" and vinculo:
        raise ValidationError("Ya existe una relación para estas fichas. Si es histórica, utiliza Rehabilitar vínculo.")
    if accion != "crear" and (not vinculo or revision_vinculo(vinculo) != datos.get("revision")):
        raise ValidationError("El vínculo cambió. Cierra el formulario y vuelve a abrirlo.")
    if accion in ("editar", "desvincular") and not vinculo.activo:
        raise ValidationError("El vínculo ya no está activo.")
    if accion == "rehabilitar" and vinculo.activo:
        raise ValidationError("El vínculo ya está activo.")

    if accion == "desvincular":
        if not datos.get("confirmar_baja"):
            raise ValidationError("Confirma la desvinculación.")
        campos = ["activo"]
        if vinculo.es_principal:
            campos.append("es_principal")
        vinculo.activo = False
        vinculo.es_principal = False
        # El permiso histórico queda registrado, pero un vínculo inactivo no lo ejerce.
        vinculo.save(update_fields=campos)
        auditar_vinculo(usuario, vinculo, "DESVINCULACION_APODERADO_JUGADOR", campos_actualizados=campos)
        return vinculo, True

    if jugador.edad is None or jugador.edad >= 18:
        raise ValidationError("Solo se pueden vincular o gestionar relaciones de jugadores menores de edad.")
    if accion in ("crear", "rehabilitar") and not datos.get("verificado"):
        raise ValidationError("Confirma la verificación de identidad y representación.")
    if accion == "editar" and not vinculo.puede_gestionar and datos.get("puede_gestionar") and not datos.get("verificado"):
        raise ValidationError("Confirma la representación antes de autorizar la gestión.")
    parentesco = validar_parentesco(datos.get("parentesco"))
    if not parentesco:
        raise ValidationError("Selecciona un parentesco válido.")

    principal = otro_principal(jugador.pk, apoderado.pk)
    if datos.get("es_principal") and principal:
        if datos.get("principal_actual") != principal.pk:
            raise ValidationError("El jugador ya tiene otro principal activo. Cierra el formulario y vuelve a abrirlo para verificar su identidad.")
        if not datos.get("confirmar_sustitucion"):
            raise ValidationError("El jugador ya tiene otro principal activo. Revisa y confirma su sustitución.")
        principal.es_principal = False
        principal.save(update_fields=["es_principal"])
        auditar_vinculo(usuario, principal, "CAMBIO_PRINCIPAL_APODERADO_JUGADOR", principal=False)

    valores = {
        "parentesco": parentesco, "es_principal": bool(datos.get("es_principal")),
        "puede_gestionar": bool(datos.get("puede_gestionar")), "activo": True,
    }
    nuevo = vinculo is None
    if nuevo:
        vinculo = ApoderadoJugador(jugador=jugador, apoderado=apoderado)
    cambios = [campo for campo, valor in valores.items() if nuevo or getattr(vinculo, campo) != valor]
    if not cambios:
        return vinculo, False
    for campo, valor in valores.items():
        setattr(vinculo, campo, valor)
    vinculo.full_clean()
    vinculo.save()
    evento = {
        "crear": "CREACION_VINCULO_APODERADO_JUGADOR",
        "editar": "MODIFICACION_VINCULO_APODERADO_JUGADOR",
        "rehabilitar": "REHABILITACION_VINCULO_APODERADO_JUGADOR",
    }[accion]
    detalle_verificacion = {"representacion_verificada": True} if datos.get("verificado") else {}
    auditar_vinculo(
        usuario, vinculo, evento, campos_actualizados=cambios,
        principal=vinculo.es_principal, puede_gestionar=vinculo.puede_gestionar,
        **detalle_verificacion,
    )
    return vinculo, True
