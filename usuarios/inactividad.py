"""Operaciones administrativas y transiciones automáticas de RF-017."""
import logging
import sqlite3
from time import sleep

from django.core.exceptions import ValidationError
from django.core.mail import send_mail
from django.db import OperationalError, connection, transaction
from django.db.models import F, OuterRef, Q, Subquery
from django.utils import timezone

from .models import EventoInactividad, Jugador, PeriodoInactividad, SolicitudInscripcion


MENSAJE_PERIODO_VENCIDO = "El período indicado ya terminó. Elige una reincorporación posterior a hoy."


class PeriodoDesactualizado(Exception):
    pass


def jugadores_operativos():
    ultima = SolicitudInscripcion.objects.filter(jugador_id=OuterRef("pk")).order_by("-fecha_solicitud", "-pk")
    return Jugador.objects.filter(estado__in=(Jugador.Estado.ACTIVO, Jugador.Estado.INACTIVO)).alias(
        solicitud_actual=Subquery(ultima.values("estado")[:1])
    ).filter(Q(solicitud_actual__isnull=True) | Q(solicitud_actual=SolicitudInscripcion.Estado.APROBADA))


def bloquear(jugador_id):
    if connection.vendor == "sqlite":
        Jugador.objects.filter(pk=jugador_id).update(estado=F("estado"))
    return Jugador.objects.select_for_update().get(pk=jugador_id)


def foto(p):
    return {"Estado": p.estado_periodo, "Inicio": p.fecha_inicio.isoformat(),
            "Reincorporación prevista": p.fecha_prevista.isoformat() if p.fecha_prevista else "",
            "Reincorporación efectiva": p.fecha_reactivacion.isoformat() if p.fecha_reactivacion else "",
            "Motivo": p.get_motivo_display(), "Justificación": p.observaciones}


def notificar(evento_id):
    from finanzas.services import obtener_destinatario_email_finanzas
    registros = EventoInactividad.objects.select_related("periodo__jugador")
    evento = reintentar_sqlite(registros.get, pk=evento_id)
    try:
        usuario, _ = obtener_destinatario_email_finanzas(evento.periodo.jugador)
        # Usar exclusivamente la dirección de la cuenta autorizada.
        correo = usuario.email if usuario else None
        estado = "Sin destinatario"
        if correo:
            enviado = send_mail("Ayllu Basket · Gestión de inactividad",
                f"Administración ha registrado la operación «{evento.accion}» en el período de inactividad. "
                "Puedes consultar al club para más información.", None, [correo])
            estado = "Enviado" if enviado else "Fallido"
    except Exception:
        logging.getLogger(__name__).exception("Fallo de correo RF-017, evento %s", evento_id)
        estado = "Fallido"
    reintentar_sqlite(EventoInactividad.objects.filter(pk=evento_id).update, correo=estado)


def evento(periodo, accion, anterior, usuario=None, motivo=""):
    registro = EventoInactividad.objects.create(periodo=periodo, accion=accion, anterior=anterior,
        nuevo=foto(periodo), responsable=usuario, motivo=motivo)
    transaction.on_commit(lambda: notificar(registro.pk), robust=True)


@transaction.atomic
def guardar_operacion(jugador_id, accion, revision, datos, usuario):
    jugador = bloquear(jugador_id)
    if not jugadores_operativos().filter(pk=jugador.pk).exists():
        raise PeriodoDesactualizado
    registros = jugador.periodos_inactividad
    abierto = registros.filter(cancelado=False, fecha_reactivacion__isnull=True).first()
    if accion == "registrar":
        ultimo = registros.order_by("-pk").first()
        if abierto or jugador.estado != Jugador.Estado.ACTIVO or str(ultimo.pk if ultimo else 0) != revision:
            raise PeriodoDesactualizado
        periodo = registros.create(registrado_por=usuario, **{k: datos[k] for k in
            ("motivo", "fecha_inicio", "observaciones", "fecha_prevista")})
        evento(periodo, "Registro" if periodo.iniciado else "Programación", {}, usuario)
        return
    if not abierto or revision != abierto.revision:
        raise PeriodoDesactualizado
    hoy = timezone.localdate()
    if (not abierto.iniciado and abierto.fecha_inicio <= hoy or
            abierto.fecha_prevista and abierto.fecha_prevista <= hoy):
        raise PeriodoDesactualizado
    if jugador.estado != (Jugador.Estado.INACTIVO if abierto.iniciado else Jugador.Estado.ACTIVO):
        raise PeriodoDesactualizado
    antes = foto(abierto)
    razon = datos.get("razon", "").strip()
    if (accion != "reincorporar" or abierto.fecha_prevista) and len(razon) < 10:
        raise ValidationError({"razon": "Escribe al menos 10 caracteres."})
    if accion == "modificar":
        if datos["fecha_prevista"] and datos["fecha_prevista"] <= hoy:
            raise ValidationError({"fecha_prevista": MENSAJE_PERIODO_VENCIDO})
        if abierto.iniciado and abierto.fecha_inicio != datos["fecha_inicio"]:
            raise PeriodoDesactualizado
        if not abierto.iniciado and datos["fecha_inicio"] <= hoy:
            raise ValidationError({"fecha_inicio": "Un inicio reprogramado debe ser posterior a hoy."})
        for campo in ("fecha_inicio", "fecha_prevista", "motivo", "observaciones"):
            setattr(abierto, campo, datos[campo])
        if foto(abierto) == antes:
            raise ValidationError("Modifica al menos un dato del período para guardar los cambios.")
        etiqueta = "Modificación"
    elif accion == "cancelar" and not abierto.iniciado:
        abierto.cancelado = True
        etiqueta = "Cancelación"
    elif accion == "reincorporar" and abierto.iniciado:
        fecha = datos["fecha_reactivacion"]
        limite = abierto.primera_reincorporacion_manual
        if fecha < limite:
            raise ValidationError({"fecha_reactivacion": (
                f"La reincorporación debe ser el {limite:%d/%m/%Y} o después. Se respeta la fecha más reciente entre el registro y el inicio."
            )})
        abierto.fecha_reactivacion = fecha
        abierto.reactivado_por = usuario
        etiqueta = "Reincorporación manual"
    else:
        raise PeriodoDesactualizado
    abierto.version += 1
    abierto.save()
    evento(abierto, etiqueta, antes, usuario, razon)


@transaction.atomic
def procesar_uno(pk, jugador_id, hoy):
    jugador = bloquear(jugador_id)
    periodo = PeriodoInactividad.objects.get(pk=pk)
    if (periodo.cancelado or periodo.fecha_reactivacion or
            not jugadores_operativos().filter(pk=jugador_id).exists()):
        return 0, 0
    inicios = cierres = 0
    if not periodo.iniciado and periodo.fecha_inicio <= hoy and jugador.estado == Jugador.Estado.ACTIVO:
        antes = foto(periodo)
        periodo.iniciado = True
        periodo.version += 1
        periodo.save()
        evento(periodo, "Inicio automático", antes)
        jugador.refresh_from_db(fields=["estado"])
        inicios = 1
    if (periodo.iniciado and periodo.fecha_prevista and periodo.fecha_prevista <= hoy
            and jugador.estado == Jugador.Estado.INACTIVO):
        antes = foto(periodo)
        periodo.fecha_reactivacion = periodo.fecha_prevista
        periodo.cierre_automatico = True
        periodo.version += 1
        periodo.save()
        evento(periodo, "Reincorporación automática", antes)
        cierres = 1
    return inicios, cierres


def reintentar_sqlite(operacion, *args, **kwargs):
    for intento in range(6):
        try:
            return operacion(*args, **kwargs)
        except OperationalError as exc:
            if (getattr(exc.__cause__, "sqlite_errorcode", 0) & 255
                    not in (sqlite3.SQLITE_LOCKED, sqlite3.SQLITE_BUSY) or intento == 5):
                raise
            sleep(0.02 * (2 ** intento))


def procesar_periodos(simular=False):
    hoy = timezone.localdate()
    pendientes = PeriodoInactividad.objects.filter(cancelado=False, fecha_reactivacion__isnull=True,
        jugador__in=jugadores_operativos()).filter(Q(iniciado=False, fecha_inicio__lte=hoy) |
                                                  Q(fecha_prevista__lte=hoy))
    total = {"inicios": 0, "cierres": 0, "omitidos": 0}
    for p in reintentar_sqlite(list, pendientes.select_related("jugador").order_by("pk")):
        if simular:
            inicio = not p.iniciado and p.fecha_inicio <= hoy and p.jugador.estado == Jugador.Estado.ACTIVO
            cierre = bool(p.fecha_prevista and p.fecha_prevista <= hoy and
                         (inicio or (p.iniciado and p.jugador.estado == Jugador.Estado.INACTIVO)))
        else:
            inicio, cierre = reintentar_sqlite(procesar_uno, p.pk, p.jugador_id, hoy)
        total["inicios"] += int(inicio)
        total["cierres"] += int(cierre)
        total["omitidos"] += int(not inicio and not cierre)
    return total
