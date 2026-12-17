from datetime import timedelta

from django.db.models import Case, CharField, F, Q, Value, When
from django.db.models.functions import Replace

from usuarios.models import Jugador

from .models import Beca, sumar_meses


ACTUALES = (
    ("VENCIDA", "Vencida, pendiente de decisión", "no"),
    ("PROXIMA", "Próxima a vencer", "esp"),
    ("VIGENTE", "Vigente", "ok"),
    ("PROGRAMADA", "Programada", "cat"),
)
HISTORICAS = (
    ("RENOVADA", "Renovada", "gris"),
    ("FINALIZADA", "Finalizada anticipadamente", "gris"),
    ("CANCELADA", "Cancelada antes de comenzar", "gris"),
    ("CERRADA", "Cerrada sin renovación", "gris"),
    ("LEGADA", "Finalizada · sin fecha histórica", "gris"),
)
ESTADOS_BECAS = {codigo: (etiqueta, estilo) for codigo, etiqueta, estilo in ACTUALES + HISTORICAS}
AUDITORIA_RENOVACION = "BECA_RENOVADA"


def termino_beca(inicio):
    return sumar_meses(inicio, 6) - timedelta(days=1)


def condiciones_estado(hoy):
    finalizada = Q(estado=Beca.Estado.FINALIZADA)
    return {
        "RENOVADA": Q(estado=Beca.Estado.RENOVADA),
        "LEGADA": finalizada & Q(fecha_finalizacion__isnull=True),
        "CANCELADA": finalizada & Q(fecha_finalizacion__lt=F("fecha_inicio")),
        "CERRADA": finalizada & Q(fecha_finalizacion__gt=F("fecha_termino")),
        "FINALIZADA": finalizada,
        "PROGRAMADA": Q(fecha_inicio__gt=hoy),
        "VENCIDA": Q(fecha_termino__lt=hoy),
        "PROXIMA": Q(fecha_termino__lte=hoy + timedelta(days=30)),
    }


def con_estado_visible(queryset, hoy):
    return queryset.annotate(estado_visible=Case(
        *(When(condicion, then=Value(codigo)) for codigo, condicion in condiciones_estado(hoy).items()),
        default=Value("VIGENTE"), output_field=CharField(),
    ))


def buscar_jugador(queryset, texto, prefijo=""):
    for palabra in texto.split():
        rut = palabra.replace(".", "").replace("-", "")
        coincidencia = (
            Q(**{f"{prefijo}nombres__icontains": palabra})
            | Q(**{f"{prefijo}apellidos__icontains": palabra})
        )
        if rut.isdigit() or (rut.upper().endswith("K") and rut[:-1].isdigit()):
            queryset = queryset.alias(rut_sin_guion=Replace(f"{prefijo}rut", Value("-"), Value("")))
            coincidencia |= Q(rut_sin_guion__icontains=rut)
        queryset = queryset.filter(coincidencia)
    return queryset


def jugadores_elegibles():
    return Jugador.objects.filter(estado=Jugador.Estado.ACTIVO)


def fin_efectivo(beca):
    if beca.fecha_finalizacion is None:
        return beca.fecha_termino
    return min(beca.fecha_termino, beca.fecha_finalizacion - timedelta(days=1))


def periodo_superpuesto(periodos, inicio, termino):
    for beca in periodos:
        fin = fin_efectivo(beca)
        if beca.fecha_inicio <= fin and beca.fecha_inicio <= termino and fin >= inicio:
            return beca
    return None


def conflicto_renovacion(beca, periodos):
    anteriores = [otra for otra in periodos if otra.pk != beca.pk]
    inicio = beca.fecha_termino + timedelta(days=1)
    return periodo_superpuesto(anteriores, inicio, termino_beca(inicio)) or next(
        (otra for otra in anteriores if beca.fecha_inicio < otra.fecha_inicio <= fin_efectivo(otra)),
        None,
    )
