from datetime import date
from enum import StrEnum
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.mail import send_mail
from django.core.validators import validate_email
from deportivo.permisos import es_administracion
from django.db.models import Q
from django.utils import timezone
from django.db import transaction
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode

from .models import (
    Apoderado,
    ApoderadoJugador,
    AlertaSalud,
    Usuario,
    Categoria, 
    ReglaCategoria,
    HistorialCategoria,
    Jugador,
    SolicitudInscripcion,
)

from .validators import (
    ERROR_IDENTIDAD_INSCRIPCION, normalizar_rut, validar_identidad_perfil,
    validar_relacion_apoderado_jugador, validar_reutilizacion_apoderado,
)
from .eligibilidad_institucional import autorizacion_vigente
from .tokens import activacion_token_generator
from .eligibilidad_activacion_jugador import cuenta_admite_activacion_administrativa_jugador
from .models import CategoriaAlertaSalud, SubcategoriaAlertaSalud


ACTIVACION_REENVIO_ESPERA_SEGUNDOS = 300


class ResultadoEnvioActivacion(StrEnum):
    ACEPTADO = "aceptado"
    FALLO = "fallo"
    EN_ESPERA = "en_espera"
    NO_ELEGIBLE = "no_elegible"


def calcular_edad(fecha_nacimiento, fecha_referencia=None):
    if fecha_referencia is None:
        fecha_referencia = timezone.localdate()

    if fecha_nacimiento > fecha_referencia:
        raise ValidationError(
            "La fecha de nacimiento no puede estar en el futuro."
        )

    return (
        fecha_referencia.year
        - fecha_nacimiento.year
        - (
            (fecha_referencia.month, fecha_referencia.day)
            <
            (
                fecha_nacimiento.month,
                fecha_nacimiento.day,
            )
        )
    )

"""NUEVO AGREGADO"""
def calcular_edad_deportiva(fecha_nacimiento, temporada):
    if fecha_nacimiento.year > temporada:
        raise ValidationError(
            "La fecha de nacimiento no puede estar en el futuro."
        )

    return temporada - fecha_nacimiento.year
"""FIN NUEVO AGREGADO"""

def obtener_categoria_automatica(
    fecha_nacimiento,
    rama,
    temporada=None,
    fecha_referencia=None,
):
    if fecha_referencia is None:
        fecha_referencia = timezone.localdate()

    if temporada is None:
        temporada = fecha_referencia.year

    if rama not in (
        Categoria.Rama.DAMAS,
        Categoria.Rama.VARONES,
    ):
        raise ValidationError(
            "La rama del jugador debe ser DAMAS o VARONES."
        )

    """NUEVO AGREGADO"""
    if fecha_nacimiento > fecha_referencia:
        raise ValidationError(
            "La fecha de nacimiento no puede estar en el futuro."
        )

    edad = calcular_edad_deportiva(
        fecha_nacimiento,
        temporada,
    )
    """FIN NUEVO AGREGADO"""

    reglas = (
        ReglaCategoria.objects
        .select_related("categoria")
        .filter(
            temporada=temporada,
            activa=True,
            categoria__activa=True,
            edad_min__lte=edad,
        )
        .filter(
            Q(edad_max__isnull=True)
            | Q(edad_max__gte=edad)
        )
        .filter(
            Q(categoria__rama=Categoria.Rama.MIXTO)
            | Q(categoria__rama=rama)
        )
    )

    cantidad = reglas.count()

    if cantidad == 0:
        return None

    if cantidad > 1:
        raise ValidationError(
            "Existe más de una regla de categoría aplicable. "
            "Revise la configuración."
        )

    return reglas.first().categoria


def mensaje_sin_categoria(rama, temporada):
    if rama == Categoria.Rama.DAMAS:
        return (
            "No hay una categoría femenina vigente compatible con la edad deportiva "
            f"para la temporada {temporada}. Consulta a Administración."
        )
    return f"No existe una categoría aplicable para el jugador en la temporada {temporada}."


@transaction.atomic
def asignar_categoria_automatica(
    jugador,
    temporada=None,
    fecha_referencia=None,
):
    if tiene_excepcion_manual(jugador):
        return jugador.categoria_actual

    nueva_categoria = obtener_categoria_automatica(
        fecha_nacimiento=jugador.fecha_nacimiento,
        rama=jugador.rama,
        temporada=temporada,
        fecha_referencia=fecha_referencia,
    )

    if nueva_categoria is None:
        return None

    categoria_anterior = jugador.categoria_actual

    if categoria_anterior_id_igual(
        categoria_anterior,
        nueva_categoria,
    ):
        return nueva_categoria

    jugador.categoria_actual = nueva_categoria
    jugador.save(update_fields=["categoria_actual"])

    historial = HistorialCategoria(
        jugador=jugador,
        categoria_anterior=categoria_anterior,
        categoria_nueva=nueva_categoria,
        tipo_cambio=HistorialCategoria.TipoCambio.AUTOMATICO,
    )
    historial.full_clean()
    historial.save()

    return nueva_categoria


@transaction.atomic
def marcar_solicitud_en_revision(*, solicitud, usuario):
    if usuario is None or not es_administracion(usuario) or not usuario.is_active:
        raise ValidationError(
            "Debe indicar personal administrativo para iniciar la revisión."
        )

    solicitud = SolicitudInscripcion.objects.select_for_update().get(pk=solicitud.pk)
    if solicitud.estado != SolicitudInscripcion.Estado.PENDIENTE:
        raise ValidationError(
            "Solo una solicitud pendiente puede pasar a revision."
        )

    solicitud.estado = SolicitudInscripcion.Estado.EN_REVISION
    solicitud.full_clean()
    solicitud.save(update_fields=["estado"])

    registrar_auditoria(
        usuario=usuario, accion="SOLICITUD_EN_REVISION",
        entidad="SolicitudInscripcion", entidad_id=solicitud.pk,
        detalle={"estado_anterior": "PENDIENTE", "estado_nuevo": "EN_REVISION"},
    )
    return solicitud

def tiene_excepcion_manual(jugador):
    if jugador.pk is None:
        return False

    ultimo = jugador.historial_categorias.order_by("-fecha", "-pk").first()

    return (
        ultimo is not None
        and ultimo.tipo_cambio == HistorialCategoria.TipoCambio.EXCEPCION_MANUAL
    )

@transaction.atomic
def aprobar_solicitud_inscripcion(
    *,
    solicitud,
    usuario,
    request=None,
):
    if usuario is None or not es_administracion(usuario) or not usuario.is_active:
        raise ValidationError(
            "Debe indicar personal administrativo para aprobar la solicitud."
        )

    solicitud = SolicitudInscripcion.objects.select_for_update().select_related(
        "jugador",
    ).get(pk=solicitud.pk)
    if solicitud.estado != SolicitudInscripcion.Estado.EN_REVISION:
        raise ValidationError(
            "Solo una solicitud en revision puede ser aprobada."
        )

    jugador = Jugador.objects.select_for_update().get(pk=solicitud.jugador_id)
    _validar_identidad_inscripcion(jugador)

    if jugador.categoria_actual_id is None:
        raise ValidationError(
            "El jugador debe tener una categoria asignada "
            "antes de aprobar la solicitud."
        )

    edad = calcular_edad(jugador.fecha_nacimiento)
    if edad >= 18:
        titular = jugador
        _validar_correo(titular.email, "El correo del jugador adulto es obligatorio.")
        if jugador.usuario_id and jugador.usuario.rut != jugador.rut:
            raise ValidationError("La cuenta del jugador tiene otro RUT.")
    else:
        principales = list(
            ApoderadoJugador.objects.select_for_update().select_related("apoderado")
            .filter(jugador=jugador, activo=True, es_principal=True, puede_gestionar=True)[:2]
        )
        if len(principales) != 1:
            raise ValidationError("El menor necesita un único apoderado principal que pueda gestionar.")
        titular = principales[0].apoderado
        _validar_correo(titular.email, "El correo del apoderado es obligatorio.")
        if jugador.usuario_id:
            raise ValidationError("Este flujo no autoriza una cuenta propia para un menor.")

    solicitud.estado = SolicitudInscripcion.Estado.APROBADA
    solicitud.revisado_por = usuario
    solicitud.fecha_revision = timezone.now()
    solicitud.motivo_rechazo = ""
    solicitud.full_clean()
    solicitud.save(update_fields=["estado", "revisado_por", "fecha_revision", "motivo_rechazo"])

    cuenta = _preparar_cuenta(titular)

    if titular.usuario_id != cuenta.pk:
        titular.usuario = cuenta
        titular.full_clean()
        titular.save(update_fields=["usuario", "updated_at"])

    solicitud.usuario_autorizado = cuenta
    solicitud.save(update_fields=["usuario_autorizado"])

    jugador.estado = Jugador.Estado.ACTIVO

    if jugador.fecha_ingreso is None:
        jugador.fecha_ingreso = timezone.localdate()

    jugador.full_clean()
    jugador.save()
    solicitud.jugador = jugador

    registrar_auditoria(
        usuario=usuario,
        accion="SOLICITUD_APROBADA",
        entidad="SolicitudInscripcion",
        entidad_id=solicitud.pk,
        detalle={
            "jugador_id": jugador.pk,
            "estado_anterior": "EN_REVISION",
            "estado_nuevo": "APROBADA",
            "usuario_autorizado_id": cuenta.pk,
        },
    )

    if cuenta_puede_activarse(cuenta) and not cuenta.rol_activacion_institucional:
        transaction.on_commit(lambda: enviar_enlace_activacion(cuenta.pk, request=request), robust=True)
    else:
        correo = _validar_correo(titular.email, "Debe indicar un correo.")
        transaction.on_commit(lambda: enviar_correo_aprobacion(correo=correo), robust=True)

    return solicitud

@transaction.atomic
def rechazar_solicitud_inscripcion(
    *,
    solicitud,
    usuario,
    motivo,
):
    if usuario is None or not es_administracion(usuario) or not usuario.is_active:
        raise ValidationError(
            "Debe indicar personal administrativo para rechazar la solicitud."
        )

    solicitud = SolicitudInscripcion.objects.select_for_update().get(pk=solicitud.pk)
    if solicitud.estado != SolicitudInscripcion.Estado.EN_REVISION:
        raise ValidationError(
            "Solo una solicitud en revision puede ser rechazada."
        )

    if not motivo or not motivo.strip():
        raise ValidationError(
            "Debe indicar el motivo del rechazo."
        )

    solicitud.estado = SolicitudInscripcion.Estado.RECHAZADA
    solicitud.revisado_por = usuario
    solicitud.fecha_revision = timezone.now()
    solicitud.motivo_rechazo = motivo.strip()

    solicitud.full_clean()
    solicitud.save()

    jugador = Jugador.objects.select_for_update().get(pk=solicitud.jugador_id)
    ultima_solicitud_id = (
        SolicitudInscripcion.objects.filter(jugador_id=jugador.pk)
        .order_by("-fecha_solicitud", "-pk")
        .values_list("pk", flat=True)
        .first()
    )
    if (
        ultima_solicitud_id == solicitud.pk
        and jugador.estado == Jugador.Estado.PENDIENTE
    ):
        jugador.estado = Jugador.Estado.RECHAZADO
        jugador.save(update_fields=["estado", "updated_at"])

    registrar_auditoria(
        usuario=usuario,
        accion="SOLICITUD_RECHAZADA",
        entidad="SolicitudInscripcion",
        entidad_id=solicitud.pk,
        detalle={
            "jugador_id": solicitud.jugador_id,
            "estado_anterior": "EN_REVISION",
            "estado_nuevo": "RECHAZADA",
        },
    )

    if calcular_edad(jugador.fecha_nacimiento) >= 18:
        correo = jugador.email
    else:
        principales = list(jugador.vinculos_apoderados.filter(
            activo=True, es_principal=True, puede_gestionar=True,
        ).select_related("apoderado")[:2])
        correo = principales[0].apoderado.email if len(principales) == 1 else ""
    # El rechazo de solicitudes históricas sin contacto sigue conservando su trazabilidad.
    if correo:
        try:
            correo = _validar_correo(correo, "Debe indicar un correo.")
        except ValidationError:
            correo = ""
    if correo:
        motivo_rechazo = solicitud.motivo_rechazo
        transaction.on_commit(lambda: enviar_correo_rechazo(correo=correo, motivo=motivo_rechazo), robust=True)

    # Para avisar a Administración si no había a quién notificar (no se guarda)
    solicitud.notificacion_enviada = bool(correo)
    return solicitud


def categoria_anterior_id_igual(anterior, nueva):
    if anterior is None:
        return False

    return anterior.pk == nueva.pk

def reglas_excepcion_categoria():
    return {
        regla.categoria_id: regla for regla in ReglaCategoria.objects
        .filter(temporada=timezone.localdate().year)
        .select_related("categoria").order_by("categoria__orden", "categoria__nombre")
    }


def ascensos_por_edad(jugador, natural, reglas):
    """El tramo inmediato se determina antes de descartar ramas o categorías inactivas."""
    origen = reglas.get(natural.pk) if natural else None
    if not origen or origen.edad_max is None:
        return []
    siguiente = min((r.edad_min for r in reglas.values() if r.edad_min > origen.edad_max), default=None)
    return [
        r.categoria for r in reglas.values()
        if r.edad_min == siguiente and r.activa and r.categoria.activa
        and r.categoria.rama in (Categoria.Rama.MIXTO, jugador.rama)
    ]


def destinos_excepcion_categoria(jugador, reglas):
    if jugador.estado not in (Jugador.Estado.ACTIVO, Jugador.Estado.INACTIVO):
        return []
    ultima = jugador.solicitudes_inscripcion.order_by("-fecha_solicitud", "-pk").values_list("estado", flat=True).first()
    if ultima is not None and ultima != SolicitudInscripcion.Estado.APROBADA:
        return []
    natural = categoria_natural(jugador)
    if not natural or not jugador.categoria_actual_id:
        return []
    if jugador.categoria_actual_id != natural.pk:
        return [natural]
    if jugador.estado != Jugador.Estado.ACTIVO:
        return []
    candidatos = ascensos_por_edad(jugador, natural, reglas)
    return candidatos if len(candidatos) == 1 else []


def categoria_natural(jugador, temporada=None):
    try:
        return obtener_categoria_automatica(
            fecha_nacimiento=jugador.fecha_nacimiento, rama=jugador.rama, temporada=temporada,
        )
    except ValidationError:
        return None


@transaction.atomic
def cambiar_categoria_manual(
    jugador,
    nueva_categoria,
    usuario,
    motivo,
    *,
    revision=None,
    accion=None,
):
    if len((motivo or "").strip()) < 10:
        raise ValidationError("Escribe un motivo de al menos 10 caracteres.")

    if usuario is None or not usuario.is_active or not es_administracion(usuario):
        raise ValidationError("Solo Administración puede registrar una excepción de categoría.")

    jugador.refresh_from_db(from_queryset=Jugador.objects.select_for_update())
    categoria_anterior = jugador.categoria_actual
    ultimo_id = jugador.historial_categorias.order_by("-fecha", "-pk").values_list("pk", flat=True).first()
    if revision is not None and revision != (ultimo_id or 0):
        raise ValidationError("La asignación cambió desde que abriste el formulario. Revisa la ficha.")
    vuelve_a_natural = nueva_categoria == categoria_natural(jugador)
    if not vuelve_a_natural and jugador.estado != Jugador.Estado.ACTIVO:
        raise ValidationError("Solo un jugador activo puede recibir una nueva excepción.")
    if accion is not None and accion != ("restaurar" if vuelve_a_natural else "ascender"):
        raise ValidationError("El destino ya no corresponde a la acción seleccionada.")
    if nueva_categoria not in destinos_excepcion_categoria(jugador, reglas_excepcion_categoria()):
        raise ValidationError("Solo se permite ascender un tramo desde la categoría por edad o restaurar esa categoría.")

    jugador.categoria_actual = nueva_categoria
    jugador.save(update_fields=["categoria_actual"])

    historial = HistorialCategoria(
        jugador=jugador,
        categoria_anterior=categoria_anterior,
        categoria_nueva=nueva_categoria,
        tipo_cambio=(
            HistorialCategoria.TipoCambio.RESTAURACION
            if vuelve_a_natural
            else HistorialCategoria.TipoCambio.EXCEPCION_MANUAL
        ),
        motivo=motivo.strip(),
        cambiado_por=usuario,
    )

    historial.full_clean()
    historial.save()
    registrar_auditoria(
        usuario=usuario,
        accion="CATEGORIA_VUELVE_A_NATURAL" if vuelve_a_natural else "CATEGORIA_EXCEPCION_MANUAL",
        entidad="Jugador",
        entidad_id=jugador.pk,
        detalle={
            "historial_id": historial.pk,
            "categoria_anterior": (
                str(categoria_anterior)
                if categoria_anterior else None
            ),
            "categoria_nueva": str(nueva_categoria),
            "motivo": motivo.strip(),
        },
    )

    return nueva_categoria

def registrar_auditoria(
    *,
    usuario,
    accion,
    entidad,
    entidad_id=None,
    detalle=None,
):
    from .models import Auditoria

    if detalle is None:
        detalle = {}

    return Auditoria.objects.create(
        usuario=usuario,
        accion=accion,
        entidad=entidad,
        entidad_id=entidad_id,
        detalle=detalle,
    )

def _validar_identidad_inscripcion(jugador):
    validar_identidad_perfil(jugador)
    if jugador.pk is not None:
        for vinculo in jugador.vinculos_apoderados.select_related("apoderado"):
            validar_relacion_apoderado_jugador(jugador=jugador, apoderado=vinculo.apoderado)
            if vinculo.activo:
                validar_identidad_perfil(vinculo.apoderado)

def obtener_parentesco_inicial(apoderado):
    parentescos = list(
        apoderado.vinculos_jugadores.filter(activo=True)
        .order_by().values_list("parentesco", flat=True).distinct()[:2]
    )
    return parentescos[0] if len(parentescos) == 1 else ""

@transaction.atomic
def crear_solicitud_inscripcion(
    *,
    jugador,
    solicitante=None,
    consentimiento,
    observaciones="",
    temporada=None,
    fecha_referencia=None,
):
    """
    Crea una solicitud de inscripcion para un jugador

    - Valida al jugador.
    - Comprueba apoderado activo si es menor de edad
    - Asigna categoria automaticamente
    - Crea la solicitud en estado pendiente
    """

    # Los históricos pueden omitirla; una inscripción normal sigue exigiéndola.
    if jugador.procedencia not in Jugador.Procedencia.values:
        raise ValidationError({"procedencia": "Debe indicar la procedencia para inscribir al jugador."})

    if fecha_referencia is None:
        fecha_referencia = timezone.localdate()

    edad = calcular_edad(jugador.fecha_nacimiento, fecha_referencia)
    if edad >= 18:
        _validar_correo(jugador.email, "El correo del jugador adulto es obligatorio.")
        if not all((jugador.telefono.strip(), jugador.nombre_contacto_emergencia.strip(),
                    jugador.telefono_contacto_emergencia.strip())):
            raise ValidationError("El adulto debe indicar teléfono y contacto de emergencia.")
    jugador.full_clean()
    _validar_identidad_inscripcion(jugador)

    # Permite utilizar tanto un jugador nuevo como uno ya guardado.
    if jugador.pk is None:
        jugador.save()

    if edad < 18:
        tiene_apoderado = (
            jugador.vinculos_apoderados
            .filter(activo=True)
            .exists()
        )

        if not tiene_apoderado:
            raise ValidationError(
                "Un jugador menor de edad debe tener "
                "al menos un apoderado activo."
            )

        principales = list(jugador.vinculos_apoderados.select_for_update().filter(
            activo=True, es_principal=True, puede_gestionar=True,
        ).select_related("apoderado")[:2])
        if len(principales) != 1:
            raise ValidationError("El menor debe tener un único apoderado principal que pueda gestionar.")
        _validar_correo(principales[0].apoderado.email, "El correo del apoderado es obligatorio.")

    categoria = asignar_categoria_automatica(
        jugador=jugador,
        temporada=temporada,
        fecha_referencia=fecha_referencia,
    )

    if categoria is None:
        raise ValidationError(mensaje_sin_categoria(jugador.rama, temporada or fecha_referencia.year))

    solicitud = SolicitudInscripcion(
        jugador=jugador,
        solicitante=solicitante,
        procedencia=jugador.procedencia,
        club_anterior=jugador.club_anterior,
        observaciones=observaciones.strip(),
        consentimiento=consentimiento,
    )

    solicitud.full_clean()
    solicitud.save()

    # Una nueva solicitud reabre el estado de un jugador previamente rechazado.
    if jugador.estado == Jugador.Estado.RECHAZADO:
        jugador.estado = Jugador.Estado.PENDIENTE
        jugador.save(update_fields=["estado", "updated_at"])

    return solicitud

def _validar_correo(correo, mensaje):
    correo = (correo or "").strip()
    if not correo:
        raise ValidationError(mensaje)
    try:
        validate_email(correo)
    except ValidationError as exc:
        raise ValidationError("Debe indicar un correo válido.") from exc
    return correo

def _preparar_cuenta(titular):
    """Solo se llama desde la aprobación, dentro de su transacción."""
    validar_identidad_perfil(titular)
    correo = _validar_correo(titular.email, "Debe indicar un correo.")
    rut = normalizar_rut(titular.rut)
    cuenta = Usuario.objects.select_for_update().filter(rut=rut).first()
    if cuenta is None:
        if titular.usuario_id:
            raise ValidationError("El perfil ya está vinculado a otra cuenta.")
        cuenta = Usuario.objects.create_user(
            rut=rut, email=correo, is_active=False,
            first_name=titular.nombres, last_name=titular.apellidos,
        )
        return cuenta

    if titular.usuario_id and titular.usuario_id != cuenta.pk:
        raise ValidationError("El perfil ya está vinculado a otra cuenta.")

    if isinstance(titular, Jugador):
        ocupado = Jugador.objects.filter(usuario=cuenta).exclude(pk=titular.pk).exists()
    else:
        ocupado = Apoderado.objects.filter(usuario=cuenta).exclude(pk=titular.pk).exists()
    if ocupado:
        raise ValidationError("La cuenta ya está asociada a otra persona del mismo perfil.")

    if cuenta.is_staff or cuenta.is_superuser or es_administracion(cuenta):
        if titular.usuario_id != cuenta.pk:
            raise ValidationError("El RUT corresponde a una cuenta administrativa; revise la identidad.")

    if cuenta.email and cuenta.email.casefold() != correo.casefold():
        raise ValidationError("El RUT ya tiene una cuenta con otro correo; revise la identidad.")

    if cuenta.is_active and cuenta.has_usable_password():
        if not cuenta.email:
            if isinstance(titular, Apoderado) and titular.usuario_id == cuenta.pk:
                return cuenta
            raise ValidationError("La cuenta existente no tiene correo registrado; revise la identidad.")
        return cuenta

    if cuenta.activado_en is not None or cuenta.has_usable_password():
        raise ValidationError("La cuenta está deshabilitada y no puede reactivarse por inscripción.")

    if cuenta.is_active:
        raise ValidationError("La cuenta existente está activa sin contraseña; revise su estado.")

    if not cuenta.email:
        cuenta.email = correo
        cuenta.save(update_fields=["email", "updated_at"])
    return cuenta


@transaction.atomic
def inscribir_jugador(*, datos, solicitante=None, apoderado_existente=None, usuario_jugador=None):
    edad = calcular_edad(datos["fecha_nacimiento"])
    if apoderado_existente is not None and (
        solicitante is None or not solicitante.is_authenticated or not solicitante.is_active
        or apoderado_existente.usuario_id != solicitante.pk
    ):
        raise ValidationError(ERROR_IDENTIDAD_INSCRIPCION)

    if usuario_jugador is not None:
        if edad < 18:
            raise ValidationError("Solo una persona mayor de edad puede asociar su propia cuenta como jugador.")
        if normalizar_rut(usuario_jugador.rut) != normalizar_rut(datos["rut"]):
            raise ValidationError(ERROR_IDENTIDAD_INSCRIPCION)
        if (usuario_jugador.email or "").strip().casefold() != (datos.get("email") or "").strip().casefold():
            raise ValidationError("El correo de la cuenta debe coincidir con el correo del jugador.")
        if usuario_jugador.is_active or usuario_jugador.has_usable_password():
            raise ValidationError("La cuenta ya está activa. Inicia sesión para continuar.")

    jugador = Jugador(
        usuario=usuario_jugador,
        rut=datos["rut"],
        nombres=datos["nombres"].strip(),
        apellidos=datos["apellidos"].strip(),
        fecha_nacimiento=datos["fecha_nacimiento"],
        rama=datos["rama"],
        telefono=(datos.get("telefono") or "").strip(),
        email=(datos.get("email") or "").strip(),
        nombre_contacto_emergencia=(datos.get("nombre_contacto_emergencia")or "").strip(),
        telefono_contacto_emergencia=(datos.get("telefono_contacto_emergencia")or "").strip(),
        procedencia=datos["procedencia"],
        club_anterior=(datos.get("club_anterior") or "").strip(),
        peso_kg=datos.get("peso_kg"),
        talla_cm=datos.get("talla_cm"),
    )

    jugador.full_clean()
    jugador.save()

    apoderado = apoderado_existente

    if edad < 18 and apoderado is None:
        rut = normalizar_rut(datos["rut_apoderado"])
        apoderado = Apoderado.objects.select_for_update().filter(rut=rut).first()
        if apoderado is not None:
            validar_reutilizacion_apoderado(apoderado, datos)
        else:
            apoderado = Apoderado(
                rut=rut, nombres=datos["nombres_apoderado"].strip(),
                apellidos=datos["apellidos_apoderado"].strip(),
                telefono=datos["telefono_apoderado"].strip(),
                email=datos["email_apoderado"].strip(),
            )
        apoderado.full_clean()
        if apoderado.pk is None:
            apoderado.save()

    if apoderado is not None:
        vinculo = ApoderadoJugador(
            apoderado=apoderado,
            jugador=jugador,
            parentesco=(datos.get("parentesco") or "").strip(),
            es_principal=True,
            puede_gestionar=True,
            activo=True,
        )

        vinculo.full_clean()
        vinculo.save()

    alerta_categoria = (datos.get("alerta_tipo") or "").strip()
    alerta_subcategoria = (datos.get("alerta_subtipo") or "").strip()
    alerta_temporalidad = (datos.get("alerta_temporalidad") or "").strip()
    alerta_descripcion = (datos.get("alerta_descripcion") or "").strip()

    if alerta_categoria and alerta_subcategoria and alerta_descripcion:
        nombre_categoria = dict(CategoriaAlertaSalud.choices).get(alerta_categoria, alerta_categoria)
        nombre_subcategoria = dict(SubcategoriaAlertaSalud.choices).get(alerta_subcategoria, alerta_subcategoria)
        tipo_legible = f"{nombre_categoria} · {nombre_subcategoria}"
        alerta = AlertaSalud(
            jugador=jugador,
            tipo=tipo_legible,
            categoria=alerta_categoria,
            subcategoria=alerta_subcategoria,
            temporalidad=alerta_temporalidad,
            descripcion=alerta_descripcion,
        )
        alerta.full_clean()
        alerta.save()

    solicitud = crear_solicitud_inscripcion(
        jugador=jugador,
        solicitante=solicitante,
        consentimiento=datos["consentimiento"],
        observaciones=(datos.get("observaciones") or "").strip(),
    )

    registrar_auditoria(
        usuario=solicitante, accion="SOLICITUD_CREADA",
        entidad="SolicitudInscripcion", entidad_id=solicitud.pk,
        detalle={"jugador_id": jugador.pk, "estado_nuevo": "PENDIENTE"},
    )

    # Aviso de solicitud recibida al apoderado (o al jugador adulto).
    correo = (apoderado.email if apoderado is not None else jugador.email or "").strip()
    if correo:
        nombre_jugador = f"{jugador.nombres} {jugador.apellidos}"
        transaction.on_commit(
            lambda: enviar_correo_solicitud_recibida(correo=correo, nombre_jugador=nombre_jugador),
            robust=True,
        )
    return solicitud


@transaction.atomic
def registrar_cuenta_apoderado(*, datos, request=None, programar_envio=True):
    """Crea una cuenta propia y la vincula a un perfil de apoderado verificable."""
    rut = normalizar_rut(datos["rut"])
    correo = _validar_correo(datos["email"], "Indica un correo electrónico válido.")
    nombres = datos["nombres"].strip()
    apellidos = datos["apellidos"].strip()
    telefono = datos["telefono"].strip()

    if Usuario.objects.select_for_update().filter(rut=rut).exists():
        raise ValidationError(
            "Ya existe una cuenta asociada a ese RUT. Inicia sesión o utiliza «Activar mi cuenta / reenviar enlace».",
            code="cuenta_existente",
        )

    apoderado = Apoderado.objects.select_for_update().filter(rut=rut).first()
    if apoderado is not None:
        datos_perfil = {
            "nombres_apoderado": nombres,
            "apellidos_apoderado": apellidos,
            "telefono_apoderado": telefono,
            "email_apoderado": correo,
        }
        try:
            validar_reutilizacion_apoderado(apoderado, datos_perfil)
        except ValidationError as exc:
            raise ValidationError(
                "No fue posible comprobar tus datos con el registro existente del club. "
                "Revisa la información o solicita ayuda a Administración.",
                code="identidad_discrepante",
            ) from exc

    cuenta = Usuario.objects.create_user(
        rut=rut,
        email=correo,
        first_name=nombres,
        last_name=apellidos,
        is_active=False,
    )

    if apoderado is None:
        apoderado = Apoderado(
            usuario=cuenta,
            rut=rut,
            nombres=nombres,
            apellidos=apellidos,
            telefono=telefono,
            email=correo,
        )
    else:
        apoderado.usuario = cuenta

    apoderado.full_clean()
    apoderado.save()

    if programar_envio:
        transaction.on_commit(
            lambda: enviar_enlace_activacion(
                cuenta.pk, request=request, limitar_reenvio=True,
            ),
            robust=True,
        )
    return cuenta




@transaction.atomic
def registrar_solicitud_jugador_adulto(*, datos):
    """Crea una cuenta pendiente y una solicitud para un jugador de 18 años o más."""
    edad = calcular_edad(datos["fecha_nacimiento"], timezone.localdate())
    if edad < 18:
        raise ValidationError(
            "Esta inscripción es solo para personas que tengan 18 años o más."
        )

    rut = normalizar_rut(datos["rut"])
    correo = _validar_correo(datos.get("email"), "Indica un correo electrónico válido.")

    if Usuario.objects.select_for_update().filter(rut=rut).exists():
        raise ValidationError(
            "Ya existe una cuenta con ese RUT. Inicia sesión o recupera el acceso a tu cuenta."
        )
    if Apoderado.objects.select_for_update().filter(rut=rut).exists():
        raise ValidationError(
            "Ese RUT ya está registrado como apoderado. Inicia sesión con esa cuenta o solicita ayuda a Administración."
        )

    cuenta = Usuario.objects.create_user(
        rut=rut,
        email=correo,
        first_name=datos["nombres"].strip(),
        last_name=datos["apellidos"].strip(),
        is_active=False,
    )
    return inscribir_jugador(
        datos=datos,
        solicitante=cuenta,
        usuario_jugador=cuenta,
    )


def cuenta_puede_activarse(cuenta):
    if not (
        cuenta
        and not cuenta.is_active
        and cuenta.activado_en is None
        and not cuenta.has_usable_password()
    ):
        return False

    if cuenta.rol_activacion_institucional:
        return autorizacion_vigente(cuenta)
    if cuenta.activacion_administrativa_jugador_pendiente:
        return cuenta_admite_activacion_administrativa_jugador(cuenta)

    tiene_inscripcion_aprobada = cuenta.solicitudes_autorizadoras.filter(
        estado=SolicitudInscripcion.Estado.APROBADA,
    ).exists()
    tiene_perfil_apoderado = Apoderado.objects.filter(
        usuario_id=cuenta.pk, email__iexact=cuenta.email,
    ).exists()
    return tiene_inscripcion_aprobada or tiene_perfil_apoderado


def cuenta_puede_recuperarse(cuenta):
    return bool(cuenta and cuenta.is_active and cuenta.has_usable_password())


def solicitar_activacion(*, rut, correo, request=None):
    """No revela si la combinación consultada corresponde a una cuenta."""
    try:
        rut = normalizar_rut(rut)
    except (TypeError, ValueError):
        return
    cuenta = Usuario.objects.filter(rut=rut, email__iexact=correo.strip()).first()
    if cuenta_puede_activarse(cuenta):
        transaction.on_commit(
            lambda: enviar_enlace_activacion(
                cuenta.pk, request=request, limitar_reenvio=True,
            )
        )


def enviar_enlace_activacion(usuario_id, *, request=None, limitar_reenvio=False, validar_destino=None):
    cuenta = Usuario.objects.filter(pk=usuario_id).first()
    if not cuenta_puede_activarse(cuenta) or (validar_destino and not validar_destino(cuenta)):
        return ResultadoEnvioActivacion.NO_ELEGIBLE
    if limitar_reenvio and not cache.add(
        f"activacion-reenvio:{cuenta.pk}", True,
        timeout=ACTIVACION_REENVIO_ESPERA_SEGUNDOS,
    ):
        return ResultadoEnvioActivacion.EN_ESPERA
    uidb64 = urlsafe_base64_encode(force_bytes(cuenta.pk))
    token = activacion_token_generator.make_token(cuenta)
    ruta = reverse("confirmar_activacion", kwargs={"uidb64": uidb64, "token": token})
    enlace = request.build_absolute_uri(ruta) if request is not None else ruta
    asunto = render_to_string("registration/activacion_subject.txt").strip()
    cuerpo = render_to_string("registration/activacion_email.txt", {"enlace": enlace})
    enviados = send_mail(asunto, cuerpo, None, [cuenta.email])
    return ResultadoEnvioActivacion.ACEPTADO if enviados else ResultadoEnvioActivacion.FALLO


@transaction.atomic
def completar_activacion(*, cuenta, formulario, token):
    cuenta = Usuario.objects.select_for_update().get(pk=cuenta.pk)
    if not cuenta_puede_activarse(cuenta) or not activacion_token_generator.check_token(cuenta, token):
        raise ValidationError("Este enlace de activación ya no está disponible.")
    formulario.user = cuenta
    formulario.save(commit=False)
    cuenta.is_active = True
    cuenta.activado_en = timezone.now()
    campos = ["password", "is_active", "activado_en", "updated_at"]
    if cuenta.rol_activacion_institucional:
        registrar_auditoria(usuario=cuenta, accion="ACTIVACION_INSTITUCIONAL_COMPLETADA",
                            entidad="Usuario", entidad_id=cuenta.pk, detalle={"rol": cuenta.rol_activacion_institucional})
        cuenta.rol_activacion_institucional = ""
        campos.append("rol_activacion_institucional")
    if cuenta.activacion_administrativa_jugador_pendiente:
        cuenta.activacion_administrativa_jugador_pendiente = False
        campos.append("activacion_administrativa_jugador_pendiente")
        registrar_auditoria(
            usuario=cuenta, accion="ACTIVACION_ADMINISTRATIVA_JUGADOR_COMPLETADA",
            entidad="Jugador", entidad_id=cuenta.jugador.pk, detalle={"cuenta_id": cuenta.pk},
        )
    cuenta.save(update_fields=campos)
    return cuenta


def enviar_correo_rechazo(*, correo, motivo):
    asunto = render_to_string("registration/rechazo_subject.txt").strip()
    cuerpo = render_to_string("registration/rechazo_email.txt", {"motivo": motivo})
    send_mail(asunto, cuerpo, None, [correo])


def enviar_correo_solicitud_recibida(*, correo, nombre_jugador):
    asunto = render_to_string("registration/solicitud_recibida_subject.txt").strip()
    cuerpo = render_to_string(
        "registration/solicitud_recibida_email.txt", {"nombre_jugador": nombre_jugador},
    )
    send_mail(asunto, cuerpo, None, [correo])


def enviar_correo_aprobacion(*, correo):
    asunto = render_to_string("registration/aprobacion_subject.txt").strip()
    cuerpo = render_to_string("registration/aprobacion_email.txt")
    send_mail(asunto, cuerpo, None, [correo])
