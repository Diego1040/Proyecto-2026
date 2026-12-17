from datetime import datetime, time, timedelta

from django.core.paginator import Paginator
from django.db.models import Case, Count, Exists, Max, Min, OuterRef, Prefetch, Q, Subquery, Sum, When, prefetch_related_objects
from django.db.models.functions import Coalesce, TruncDate, TruncMonth
from django.utils import timezone
from django.utils.dateparse import parse_date

from usuarios.models import Jugador

from .models import Cuota, Pago, sumar_meses


def mes_valido(texto):
    try:
        return parse_date(f"{texto}-01") if len(texto) == 7 else None
    except ValueError:
        return None


def con_numeros(pagina):
    pagina.numeros = list(pagina.paginator.get_elided_page_range(pagina.number, on_each_side=1))
    return pagina


def indicadores_deuda(hoy):
    vencidas = Q(estado=Cuota.Estado.PENDIENTE, fecha_vencimiento__lt=hoy)
    por_vencer = Q(estado=Cuota.Estado.PENDIENTE, fecha_vencimiento__gte=hoy)
    pendientes = Q(estado=Cuota.Estado.PENDIENTE)
    return {
        "vencidas": Count("pk", filter=vencidas),
        "por_vencer": Count("pk", filter=por_vencer),
        "pendientes": Count("pk", filter=pendientes),
        "monto_vencido": Sum("monto", filter=vencidas, default=0),
        "monto_por_vencer": Sum("monto", filter=por_vencer, default=0),
        "monto_pendiente": Sum("monto", filter=pendientes, default=0),
    }


def resumen_financiero(hoy, mes_solicitado):
    actual = hoy.replace(day=1)
    mes = mes_valido(mes_solicitado) or actual
    mes = min(mes, actual)
    meses = [sumar_meses(actual, salto) for salto in range(-5, 1)]

    def inicio_dia(dia):
        return timezone.make_aware(datetime.combine(dia, time.min))

    rango = Q(fecha_transaccion__gte=inicio_dia(meses[0]),
              fecha_transaccion__lt=inicio_dia(hoy + timedelta(days=1)))
    if mes < meses[0]:
        rango |= Q(fecha_transaccion__gte=inicio_dia(mes),
                   fecha_transaccion__lt=inicio_dia(sumar_meses(mes, 1)))

    webpay = Q(medio_pago=Pago.MedioPago.WEBPAY)
    # En un pago agrupado cada fila guarda el importe de su propia cuota.
    # La raíz identifica la transacción, incluso si su cuota se anuló después.
    por_mes = (Pago.objects.filter(rango, estado=Pago.Estado.CONFIRMADO)
        .annotate(mes=TruncMonth("fecha_transaccion"))
        .values("mes")
        .annotate(
            monto_total=Sum("monto", default=0), cuotas=Count("cuota_id", distinct=True),
            monto_webpay=Sum("monto", filter=webpay, default=0),
            monto_manual=Sum("monto", filter=~webpay, default=0),
            webpay=Count(Coalesce("pago_principal_id", "pk"), filter=webpay, distinct=True),
            manuales=Count("pk", filter=~webpay),
        ).order_by())
    registros = {fila["mes"].date(): fila for fila in por_mes}
    serie = [(fecha, registros.get(fecha, {}).get("monto_total", 0)) for fecha in meses]
    maximo = max(1, *(monto for _, monto in serie))
    return {
        "mes_recaudacion": mes,
        "recaudacion": registros.get(mes, {}),
        "serie_recaudacion": [
            {"mes": fecha, "monto": monto, "altura": round(100 * monto / maximo)}
            for fecha, monto in serie
        ],
        "deuda": Cuota.objects.aggregate(**indicadores_deuda(hoy)),
    }


def pagina_de_jugadores(cuotas, hoy, orden, parametros, abrir):
    prioridad = Case(
        When(estado=Cuota.Estado.PENDIENTE, fecha_vencimiento__lt=hoy, then=0),
        When(estado=Cuota.Estado.PENDIENTE, then=1),
        When(estado=Cuota.Estado.PAGADA, then=2),
        default=3,
    )
    grupos = cuotas.order_by().values(
        "jugador_id", "jugador__apellidos", "jugador__nombres",
    ).annotate(filtradas=Count("pk"), prioridad=Min(prioridad), reciente=Max("periodo"))
    if orden == "deuda":
        deuda = (Cuota.objects.filter(jugador_id=OuterRef("jugador_id"),
                    estado=Cuota.Estado.PENDIENTE, fecha_vencimiento__lt=hoy)
                .order_by().values("jugador_id").annotate(monto=Sum("monto")).values("monto"))
        grupos = grupos.annotate(deuda_orden=Subquery(deuda)).order_by(
            "-deuda_orden", "jugador__apellidos", "jugador__nombres", "jugador_id",
        )
    else:
        criterio = {"prioridad": ("prioridad",), "reciente": ("-reciente",)}.get(orden, ())
        grupos = grupos.order_by(*criterio, "jugador__apellidos", "jugador__nombres", "jugador_id")
    pagina = Paginator(grupos, 12).get_page(parametros.get("page"))
    grupos_visibles = list(pagina)
    ids = [grupo["jugador_id"] for grupo in grupos_visibles]
    jugadores = Jugador.objects.select_related("categoria_actual").in_bulk(ids)
    indicadores = {fila["jugador_id"]: fila for fila in (
        Cuota.objects.filter(jugador_id__in=ids).order_by().values("jugador_id")
        .annotate(total=Count("pk"), pagadas=Count("pk", filter=Q(estado=Cuota.Estado.PAGADA)),
                  **indicadores_deuda(hoy))
    )}
    intentos = Pago.objects.filter(cuota_id=OuterRef("pk"), estado=Pago.Estado.INICIADO)
    ultimo_pago = (
        Pago.objects.filter(cuota_id=OuterRef("pk"), estado=Pago.Estado.CONFIRMADO, fecha_transaccion__isnull=False)
        .order_by("-fecha_transaccion", "-pk").values("fecha_transaccion")[:1]
    )
    orden_vencimiento = Case(When(estado=Cuota.Estado.PENDIENTE, then="fecha_vencimiento"))
    orden_pagadas = Case(When(
        estado=Cuota.Estado.PAGADA,
        then=Coalesce(TruncDate(Subquery(ultimo_pago)), "periodo"),
    ))
    jugador_paginado = parametros.get("jugador_cuotas")
    jugador_abierto = str(abrir) if abrir is not None else jugador_paginado
    visibles = []
    for grupo in grupos_visibles:
        pk = grupo["jugador_id"]
        mensualidades = (cuotas.filter(jugador_id=pk)
                         .annotate(prioridad_cuota=prioridad, tiene_pago_iniciado=Exists(intentos))
                         .order_by("prioridad_cuota", orden_vencimiento.asc(nulls_last=True),
                                   orden_pagadas.desc(nulls_last=True), "-periodo", "-pk"))
        paginador = Paginator(mensualidades, 12)
        paginador.count = grupo["filtradas"]
        numero = parametros.get("cuotas_page") if jugador_paginado == str(pk) else 1
        pagina_cuotas = con_numeros(paginador.get_page(numero))
        for cuota in pagina_cuotas:
            cuota.estado_visual = "VENCIDA" if cuota.prioridad_cuota == 0 else cuota.estado
        visibles.extend(pagina_cuotas)
        grupo.update(indicadores.get(pk, {}), jugador=jugadores[pk], cuotas=pagina_cuotas,
                     abierto=jugador_abierto == str(pk))
    movimientos = Pago.objects.select_related("usuario").order_by(
        Coalesce("fecha_transaccion", "creado_en").desc(), "-pk",
    )
    prefetch_related_objects(visibles, Prefetch("pagos", queryset=movimientos))
    return con_numeros(pagina)
