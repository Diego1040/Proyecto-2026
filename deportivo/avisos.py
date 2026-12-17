from collections import defaultdict

from django.urls import reverse
from django.utils import timezone

from usuarios.models import ApoderadoJugador

from .models import AvisoPartido, Evento


def crear_avisos_partido(evento):
    if evento.tipo != Evento.Tipo.PARTIDO or not evento.categoria_id:
        return

    destinatarios = ApoderadoJugador.objects.filter(
        activo=True,
        jugador__categoria_actual_id=evento.categoria_id,
        apoderado__usuario__is_active=True,
    ).order_by().values_list("apoderado__usuario_id", flat=True).distinct()

    AvisoPartido.objects.bulk_create(
        [AvisoPartido(evento=evento, destinatario_id=pk) for pk in destinatarios],
        ignore_conflicts=True,
    )


def vinculos_vigentes(usuario):
    return ApoderadoJugador.objects.filter(apoderado__usuario=usuario, activo=True)


def avisos_vigentes(usuario):
    return AvisoPartido.objects.filter(
        destinatario=usuario,
        evento__tipo=Evento.Tipo.PARTIDO,
        evento__fecha__gte=timezone.localdate(),
        evento__categoria_id__in=vinculos_vigentes(usuario).values("jugador__categoria_actual_id"),
    )


def avisos_deportivos_panel(usuario):
    avisos = list(
        avisos_vigentes(usuario).filter(leido_en__isnull=True)
        .select_related("evento__categoria").order_by("evento__fecha", "evento__hora", "pk")
    )
    jugadores = defaultdict(list)
    for vinculo in vinculos_vigentes(usuario).filter(
        jugador__categoria_actual_id__in={aviso.evento.categoria_id for aviso in avisos},
    ).select_related("jugador").order_by("jugador__nombres", "jugador__apellidos"):
        jugador = vinculo.jugador
        jugadores[jugador.categoria_actual_id].append(f"{jugador.nombres} {jugador.apellidos}")

    for aviso in avisos:
        evento = aviso.evento
        aviso.jugadores = jugadores[evento.categoria_id]
        aviso.url_calendario = reverse("deportivo:calendario", query={
            "categoria": evento.categoria_id,
            "tipo": Evento.Tipo.PARTIDO,
            "desde": evento.fecha.isoformat(),
            "hasta": evento.fecha.isoformat(),
        })
    return avisos
