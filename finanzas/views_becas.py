from collections import defaultdict
from datetime import timedelta

from django.contrib import messages
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Case, Count, F, Value, When
from django.db.models.functions import Coalesce
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from usuarios.models import Auditoria, Jugador
from usuarios.services import registrar_auditoria

from .becas import (
    ACTUALES, AUDITORIA_RENOVACION, ESTADOS_BECAS, HISTORICAS,
    buscar_jugador, con_estado_visible, conflicto_renovacion, jugadores_elegibles,
    periodo_superpuesto, termino_beca,
)
from .forms import BecaForm
from .models import Beca
from .permissions import becas_required


ORDENES = {
    "nombre": ("jugador__apellidos", "jugador__nombres", "pk"),
    "estado": ("prioridad", "-fecha_inicio", "-pk"),
    "inicio": ("-fecha_inicio", "-pk"),
    "termino": ("fecha_termino", "-pk"),
}
OPERACIONES = {
    "renovar": ("Renovar", "Motivo de renovación", "Confirmar renovación",
                "Se abrirá el período indicado. Las cuotas y pagos registrados se conservan.", ("VENCIDA",)),
    "finalizar": ("Finalizar anticipadamente", "Motivo de finalización", "Confirmar finalización",
                  "La beca deja de cubrir desde la fecha efectiva. Las cuotas y pagos registrados se conservan.",
                  ("VIGENTE", "PROXIMA")),
    "cancelar": ("Cancelar programación", "Motivo de cancelación", "Confirmar cancelación",
                 "El período no llegará a cubrir al jugador. Las cuotas y pagos registrados se conservan.",
                 ("PROGRAMADA",)),
    "cerrar": ("Cerrar sin renovación", "Motivo de no renovación", "Confirmar cierre",
               "El período pasa al historial y conserva la cobertura hasta su término.", ("VENCIDA",)),
}


def _datos_jugador(jugador):
    return {
        "id": jugador.pk, "nombre": f"{jugador.nombres} {jugador.apellidos}",
        "detalle": f"{jugador.rut} · {jugador.categoria_actual or 'Sin categoría'}",
    }


def _id_jugador(valor):
    texto = str(valor or "")
    return int(texto) if texto.isascii() and texto.isdecimal() and len(texto) <= 18 else None


@becas_required
def listar_becas(request):
    hoy = timezone.localdate()
    historial = request.GET.get("vista") == "historial"
    estados = HISTORICAS if historial else ACTUALES
    estado = request.GET.get("estado", "")
    estado = estado if estado in {codigo for codigo, _, _ in estados} else ""
    orden = request.GET.get("orden", "")
    orden = orden if orden in ORDENES else ""
    texto = request.GET.get("q", "").strip()[:100]
    todas = con_estado_visible(Beca.objects.all(), hoy)
    conteos = dict(todas.order_by().values("estado_visible").annotate(total=Count("pk")).values_list(
        "estado_visible", "total",
    ))
    becas = todas.select_related("jugador__categoria_actual", "finalizada_por")
    becas = becas.exclude(estado=Beca.Estado.ACTIVA) if historial else becas.filter(estado=Beca.Estado.ACTIVA)
    if texto:
        becas = buscar_jugador(becas, texto, "jugador__")
    if estado:
        becas = becas.filter(estado_visible=estado)
    becas = becas.annotate(prioridad=Case(
        *(When(estado_visible=codigo, then=Value(pos)) for pos, (codigo, _, _) in enumerate(estados)),
    ))
    if historial:
        becas = becas.alias(referencia_historial=Coalesce("fecha_finalizacion", "fecha_termino"))
    orden_inicial = ("-referencia_historial", "-pk") if historial else ("prioridad", "fecha_termino", "pk")
    pagina = Paginator(becas.order_by(*ORDENES.get(orden, orden_inicial)), 12).get_page(request.GET.get("pagina"))
    pagina.rango = list(pagina.paginator.get_elided_page_range(pagina.number, on_each_side=2, on_ends=1))
    filas = list(pagina.object_list)

    periodos = defaultdict(list)
    vencidos = {b.jugador_id for b in filas if b.estado_visible == "VENCIDA"}
    for periodo in Beca.objects.filter(jugador_id__in=vencidos).order_by("fecha_inicio", "pk"):
        periodos[periodo.jugador_id].append(periodo)

    ids_renovados = [b.pk for b in filas if b.estado_visible == "RENOVADA"]
    auditorias = {
        a.entidad_id: a for a in Auditoria.objects.filter(
            accion=AUDITORIA_RENOVACION, entidad="Beca", entidad_id__in=ids_renovados,
        ).select_related("usuario").order_by("fecha", "pk")
    }
    for beca in filas:
        beca.etiqueta, beca.estilo = ESTADOS_BECAS[beca.estado_visible]
        beca.renovacion = auditorias.get(beca.pk)
        beca.renovacion_bloqueada = (
            beca.estado_visible == "VENCIDA" and conflicto_renovacion(beca, periodos[beca.jugador_id])
        )
        beca.acciones = [
            {"codigo": codigo, "titulo": datos[0], "motivo": datos[1], "confirmar": datos[2],
             "consecuencia": datos[3], "url": reverse(f"finanzas:{codigo}_beca", args=[beca.pk])}
            for codigo, datos in OPERACIONES.items()
            if beca.estado_visible in datos[4] and (codigo != "renovar" or not beca.renovacion_bloqueada)
        ]
        if beca.estado_visible == "VENCIDA":
            beca.nuevo_inicio = beca.fecha_termino + timedelta(days=1)
            beca.nuevo_termino = termino_beca(beca.nuevo_inicio)

    parametros = request.GET.copy()
    parametros.pop("pagina", None)
    return render(request, "finanzas/listar_becas.html", {
        "becas": filas, "pagina": pagina, "parametros": parametros.urlencode(), "historial": historial,
        "indicadores": [(codigo, etiqueta, estilo, conteos.get(codigo, 0)) for codigo, etiqueta, estilo in ACTUALES],
        "texto": texto, "estado_actual": estado, "estados": estados, "orden_actual": orden,
        "hay_filtros": bool(texto or estado or orden), "hoy": hoy,
    })


@becas_required
@require_GET
@never_cache
def buscar_jugadores_beca(request):
    jugadores = jugadores_elegibles().select_related("categoria_actual")
    if "q" in request.GET:
        texto = request.GET.get("q", "").strip()[:100]
        resultados = buscar_jugador(jugadores, texto).order_by("apellidos", "nombres", "pk")
        return JsonResponse({"resultados": [_datos_jugador(j) for j in resultados[:15]] if texto else []})

    try:
        inicio = parse_date(request.GET.get("inicio", "")[:10])
    except ValueError:
        inicio = None
    hoy = timezone.localdate()
    termino = termino_beca(inicio) if inicio and abs((inicio - hoy).days) <= 365 else None
    respuesta = {"termino": termino, "periodos": [], "conflicto": None}
    if "jugador" in request.GET:
        jugador = get_object_or_404(jugadores, pk=_id_jugador(request.GET["jugador"]))
        periodos = list(con_estado_visible(jugador.becas.all(), hoy).order_by("-fecha_inicio", "-pk"))
        conflicto = periodo_superpuesto(periodos, inicio, termino) if termino else None
        respuesta.update(
            periodos=[{
                "inicio": b.fecha_inicio, "termino": b.fecha_termino, "estado": ESTADOS_BECAS[b.estado_visible][0],
            } for b in periodos if b.estado == Beca.Estado.ACTIVA],
            historicos=sum(b.estado != Beca.Estado.ACTIVA for b in periodos),
            conflicto={"inicio": conflicto.fecha_inicio, "termino": conflicto.fecha_termino} if conflicto else None,
        )
    return JsonResponse(respuesta)


@becas_required
def crear_beca(request):
    hoy = timezone.localdate()
    form = BecaForm(request.POST if request.method == "POST" else None, initial={"fecha_inicio": hoy}, hoy=hoy)
    if request.method == "POST":
        jugador_id = _id_jugador(request.POST.get("jugador"))
        with transaction.atomic():
            # Serializa altas y decisiones de un mismo jugador, también en SQLite,
            # donde select_for_update() no toma un bloqueo.
            Jugador.objects.filter(pk=jugador_id).update(estado=F("estado"))
            if form.is_valid():
                form.save()
                messages.success(request, "La beca se registró correctamente.")
                return redirect("finanzas:listar_becas")

    seleccionado = jugadores_elegibles().select_related("categoria_actual").filter(
        pk=_id_jugador(form["jugador"].value()),
    ).first()
    return render(request, "finanzas/crear_beca.html", {
        "form": form, "seleccionado": _datos_jugador(seleccionado) if seleccionado else None,
    })


@becas_required
@require_POST
def decidir_beca(request, beca_id, accion):
    referencia = get_object_or_404(Beca, pk=beca_id)
    hoy = timezone.localdate()
    motivo = (request.POST.get("motivo_finalizacion") or "").strip()
    if not 10 <= len(motivo) <= 500:
        messages.error(request, "Debes indicar un motivo de al menos 10 caracteres y como máximo 500.")
        return redirect("finanzas:listar_becas")
    with transaction.atomic():
        Jugador.objects.filter(pk=referencia.jugador_id).update(estado=F("estado"))
        beca = get_object_or_404(con_estado_visible(Beca.objects.all(), hoy), pk=beca_id)
        if beca.estado_visible not in OPERACIONES[accion][4]:
            messages.error(request, "La decisión ya no está disponible para el estado actual de la beca.")
            return redirect("finanzas:listar_becas")

        if accion == "renovar":
            if conflicto_renovacion(beca, beca.jugador.becas.all()):
                messages.error(request, "No se puede renovar: existe otro período posterior o incompatible.")
                return redirect("finanzas:listar_becas")
            nueva = Beca.objects.create(
                jugador_id=beca.jugador_id, fecha_inicio=beca.fecha_termino + timedelta(days=1),
                observaciones=motivo,
            )
            beca.estado = Beca.Estado.RENOVADA
            beca.save(update_fields=["estado", "actualizado_en"])
            registrar_auditoria(usuario=request.user, accion=AUDITORIA_RENOVACION, entidad="Beca",
                                entidad_id=beca.pk, detalle={"nuevo_periodo": nueva.pk, "motivo": motivo})
            messages.success(request, "La beca se renovó por un nuevo período de seis meses.")
        else:
            beca.estado = Beca.Estado.FINALIZADA
            beca.fecha_finalizacion = hoy
            beca.motivo_finalizacion = motivo
            beca.finalizada_por = request.user
            beca.save(update_fields=[
                "estado", "fecha_finalizacion", "motivo_finalizacion", "finalizada_por", "actualizado_en",
            ])
            messages.success(request, "Decisión registrada. El período está disponible en Historial.")
    return redirect(reverse("finanzas:listar_becas", query={"vista": "historial"}))
