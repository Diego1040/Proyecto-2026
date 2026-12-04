from django.db.models import OuterRef, Q, Subquery

from usuarios.models import Jugador, SolicitudInscripcion


def jugadores_elegibles():
    ultima = SolicitudInscripcion.objects.filter(jugador_id=OuterRef("pk")).order_by("-fecha_solicitud", "-pk")
    return Jugador.objects.filter(estado__in=[Jugador.Estado.ACTIVO, Jugador.Estado.INACTIVO]).alias(
        ultima_solicitud=Subquery(ultima.values("estado")[:1])
    ).filter(Q(ultima_solicitud="APROBADA") | Q(ultima_solicitud__isnull=True))
