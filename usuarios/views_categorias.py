from collections import defaultdict
from datetime import timedelta
from functools import wraps
from urllib.parse import urlsplit

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db import OperationalError
from django.db.models import Case, CharField, F, OuterRef, Q, Subquery, Value, When
from django.db.models.functions import Replace
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import Resolver404, resolve, reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_GET, require_http_methods

from deportivo.permisos import es_administracion
from .models import Auditoria, Categoria, HistorialCategoria, Jugador, SolicitudInscripcion
from .services import (
    ascensos_por_edad, cambiar_categoria_manual, categoria_natural,
    destinos_excepcion_categoria, reglas_excepcion_categoria,
)

TIPO = HistorialCategoria.TipoCambio
POR_PAGINA = 15


def administracion(vista):
    @login_required
    @wraps(vista)
    def protegida(request, *args, **kwargs):
        if not es_administracion(request.user):
            messages.error(request, "Necesitas el rol Administración para consultar las categorías.")
            return redirect("panel")
        return vista(request, *args, **kwargs)
    return protegida


def regreso(request, defecto, permitidas):
    url = request.GET.get("volver", "")
    if url.startswith("/") and url_has_allowed_host_and_scheme(url, allowed_hosts=set()):
        try:
            if resolve(urlsplit(url).path).url_name in permitidas:
                return url
        except Resolver404:
            pass
    return defecto


def buscar_jugador(registros, texto, prefijo=""):
    if not texto.strip():
        return registros
    rut = texto.strip().replace(".", "").replace("-", "").replace(" ", "")
    if rut and rut.rstrip("kK").isascii() and rut.rstrip("kK").isdigit():
        return registros.alias(rut_busqueda=Replace(F(prefijo + "rut"), Value("-"), Value(""))).filter(
            rut_busqueda__icontains=rut)
    for parte in texto.split():
        registros = registros.filter(Q(**{prefijo + "nombres__icontains": parte})
                                     | Q(**{prefijo + "apellidos__icontains": parte}))
    return registros


class FiltroEstado(forms.Form):
    estado = forms.ChoiceField(label="Estado actual del jugador", required=False, choices=[
        ("", "Todos"), (Jugador.Estado.ACTIVO, "Activos"), (Jugador.Estado.INACTIVO, "Inactivos"),
    ])


class FiltrosListado(FiltroEstado):
    q = forms.CharField(label="Nombre o RUT", required=False, max_length=100)
    categoria = forms.ModelChoiceField(label="Categoría actual", queryset=Categoria.objects.all(),
                                       empty_label="Todas", required=False)
    rama = forms.ChoiceField(label="Rama", choices=[("", "Todas"), *Jugador.Rama.choices], required=False)
    tipo = forms.ChoiceField(label="Tipo de asignación", required=False, choices=[
        ("", "Todos"), ("edad", "Por edad"), ("excepcion", "Excepción deportiva"),
    ])


@administracion
@require_GET
def listado(request):
    ultimo = HistorialCategoria.objects.filter(jugador_id=OuterRef("pk")).order_by("-fecha", "-pk")
    solicitud = SolicitudInscripcion.objects.filter(jugador_id=OuterRef("pk")).order_by("-fecha_solicitud", "-pk")
    jugadores = Jugador.objects.filter(estado__in=(Jugador.Estado.ACTIVO, Jugador.Estado.INACTIVO)).alias(
        ultima_solicitud=Subquery(solicitud.values("estado")[:1])
    ).filter(Q(ultima_solicitud__isnull=True) | Q(ultima_solicitud=SolicitudInscripcion.Estado.APROBADA)).select_related("categoria_actual").annotate(
        ultimo_tipo=Subquery(ultimo.values("tipo_cambio")[:1])
    ).order_by("apellidos", "nombres", "pk")
    form = FiltrosListado(request.GET)
    form.is_valid()
    filtros = form.cleaned_data
    jugadores = buscar_jugador(jugadores, filtros.get("q", ""))
    if filtros.get("estado"):
        jugadores = jugadores.filter(estado=filtros["estado"])
    if filtros.get("categoria"):
        jugadores = jugadores.filter(categoria_actual=filtros["categoria"])
    if filtros.get("rama"):
        jugadores = jugadores.filter(rama=filtros["rama"])
    if filtros.get("tipo") == "excepcion":
        jugadores = jugadores.filter(ultimo_tipo=TIPO.EXCEPCION_MANUAL)
    elif filtros.get("tipo") == "edad":
        jugadores = jugadores.filter(categoria_actual__isnull=False).filter(
            ultimo_tipo__in=(TIPO.AUTOMATICO, TIPO.CAMBIO_TEMPORADA, TIPO.RESTAURACION))
    pagina = Paginator(jugadores, POR_PAGINA).get_page(request.GET.get("page"))
    return render(request, "usuarios/categorias_jugadores.html", {"pagina": pagina, "form": form})


def ficha(request, pk):
    jugador = get_object_or_404(Jugador.objects.select_related("categoria_actual"), pk=pk)
    reglas = reglas_excepcion_categoria()
    natural = categoria_natural(jugador)
    ultimo = jugador.historial_categorias.order_by("-fecha", "-pk").first()
    excepcion = bool(ultimo and ultimo.tipo_cambio == TIPO.EXCEPCION_MANUAL)
    destinos = destinos_excepcion_categoria(jugador, reglas)
    restaurar = bool(destinos and natural in destinos)
    revisar = (excepcion and natural != jugador.categoria_actual
               and jugador.categoria_actual not in ascensos_por_edad(jugador, natural, reglas))
    volver = regreso(request, reverse("categorias_jugadores"), {"categorias_jugadores", "detalle_gestion_jugador"})
    return {"jugador": jugador, "natural": natural, "excepcion": excepcion, "revisar": revisar,
            "destinos": destinos, "edad_deportiva": timezone.localdate().year - jugador.fecha_nacimiento.year if jugador.fecha_nacimiento else None, "restaurar": restaurar, "revision": ultimo.pk if ultimo else 0,
            "volver": volver, "volver_a_ficha": volver.split("?", 1)[0] == reverse("detalle_gestion_jugador", args=[pk])}


@administracion
@require_GET
def detalle(request, pk):
    contexto = ficha(request, pk)
    contexto["pagina"] = paginar_movimientos(movimientos().filter(jugador_id=pk), request.GET.get("page"))
    return render(request, "usuarios/categorias/detalle.html", contexto)


class FormularioCambio(forms.Form):
    categoria_id = forms.IntegerField(min_value=1)
    revision = forms.IntegerField(min_value=0, widget=forms.HiddenInput)
    motivo = forms.CharField(label="Motivo del cambio", max_length=2000, min_length=10, strip=True,
        widget=forms.Textarea(attrs={"rows": 3, "aria-describedby": "ayuda-motivo", "placeholder": "Explica por qué se realiza este cambio."}),
        error_messages={"required": "Escribe el motivo del cambio."})


@administracion
@require_http_methods(["GET", "POST"])
def cambio(request, pk, accion):
    try:
        return _procesar_cambio(request, pk, accion)
    except OperationalError as error:
        if "locked" not in str(error).lower():
            raise
        messages.warning(request, "Hay otro cambio en curso. Vuelve a comprobar la categoría.")
        return redirect(reverse("detalle_categoria_jugador", args=[pk], query=request.GET))


def _procesar_cambio(request, pk, accion):
    if accion not in ("ascender", "restaurar"):
        raise Http404
    contexto = ficha(request, pk)
    destinos = contexto["destinos"]
    consulta = {"volver": contexto["volver"]}
    if request.GET.get("page", "").isdigit():
        consulta["page"] = request.GET["page"]
    url_detalle = reverse("detalle_categoria_jugador", args=[pk], query=consulta)
    if not destinos or contexto["restaurar"] != (accion == "restaurar"):
        messages.warning(request, "Esta acción ya no está disponible para la asignación actual.")
        return redirect(url_detalle)
    form = FormularioCambio(request.POST if request.method == "POST" else None,
                            initial={"revision": contexto["revision"], "categoria_id": destinos[0].pk})
    if request.method == "POST" and form.is_valid():
        destino = next((c for c in destinos if c.pk == form.cleaned_data["categoria_id"]), None)
        if destino is None:
            form.add_error(None, "El destino seleccionado no está disponible para este jugador.")
        else:
            try:
                cambiar_categoria_manual(contexto["jugador"], destino, request.user, form.cleaned_data["motivo"],
                                         revision=form.cleaned_data["revision"], accion=accion)
            except ValidationError as error:
                form.add_error(None, error)
            else:
                messages.success(request, f"Cambio registrado. La categoría actual es {destino}.")
                return redirect(url_detalle)
    return render(request, "usuarios/categorias/cambio.html", {
        **contexto, "form": form, "url_detalle": url_detalle,
    })


def restauraciones_documentadas():
    """Las versiones anteriores guardaban el historial y la auditoría seguidos, sin una clave común."""
    auditorias = Auditoria.objects.filter(accion="CATEGORIA_VUELVE_A_NATURAL", entidad="Jugador")
    por_clave = defaultdict(list)
    for jugador, actor, detalle, fecha in auditorias.values_list("entidad_id", "usuario_id", "detalle", "fecha").iterator():
        if not isinstance(detalle, dict) or "historial_id" in detalle:
            continue
        clave = (jugador, actor, detalle.get("categoria_anterior"), detalle.get("categoria_nueva"), detalle.get("motivo"))
        if all(isinstance(v, str) for v in clave[2:]):
            por_clave[clave].append(fecha)
    if not por_clave:
        return []
    candidatos = HistorialCategoria.objects.filter(tipo_cambio=TIPO.AUTOMATICO,
        jugador_id__in={k[0] for k in por_clave}, cambiado_por__isnull=False)
    por_evento = defaultdict(list)
    for pk, jugador, actor, origen, destino, motivo, fecha in candidatos.values_list(
        "pk", "jugador_id", "cambiado_por_id", "categoria_anterior__nombre", "categoria_nueva__nombre", "motivo", "fecha"
    ).iterator():
        clave = (jugador, actor, origen, destino, motivo)
        coincidencias = [f for f in por_clave.get(clave, ()) if fecha <= f <= fecha + timedelta(seconds=2)]
        for f in coincidencias:
            por_evento[(clave, f)].append((pk, len(coincidencias)))
    return [filas[0][0] for filas in por_evento.values() if len(filas) == 1 and filas[0][1] == 1]


SIN_CONFIRMAR = "SIN_CONFIRMAR"
TIPOS_HISTORIAL = [*TIPO.choices, (SIN_CONFIRMAR, "Registro histórico sin clasificar")]


def movimientos():
    return HistorialCategoria.objects.select_related("jugador", "categoria_anterior", "categoria_nueva",
        "cambiado_por").annotate(tipo_visible=Case(
            When(pk__in=restauraciones_documentadas(), then=Value(TIPO.RESTAURACION.value)),
            When(Q(tipo_cambio=TIPO.AUTOMATICO) & (Q(cambiado_por__isnull=False) | ~Q(motivo="")),
                 then=Value(SIN_CONFIRMAR)), default=F("tipo_cambio"), output_field=CharField()
        )).order_by("-fecha", "-pk")


class FiltrosHistorial(FiltroEstado):
    field_order = ["q", "estado", "tipo", "origen", "destino", "desde", "hasta"]
    estado = forms.ChoiceField(label="Estado actual del jugador", required=False,
                               choices=[("", "Todos"), *Jugador.Estado.choices])
    q = forms.CharField(label="Nombre o RUT", max_length=100, required=False)
    origen = forms.ModelChoiceField(label="Categoría de origen", queryset=Categoria.objects.all(), empty_label="Todas", required=False)
    destino = forms.ModelChoiceField(label="Categoría de destino", queryset=Categoria.objects.all(), empty_label="Todas", required=False)
    tipo = forms.ChoiceField(label="Tipo de cambio", choices=[("", "Todos"), *TIPOS_HISTORIAL], required=False)
    desde = forms.DateField(label="Desde", widget=forms.DateInput(attrs={"type":"date"}, format="%Y-%m-%d"),
                            input_formats=["%Y-%m-%d"], required=False)
    hasta = forms.DateField(label="Hasta", widget=forms.DateInput(attrs={"type":"date"}, format="%Y-%m-%d"),
                            input_formats=["%Y-%m-%d"], required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for nombre in ("desde", "hasta"):
            campo = self.fields[nombre]
            campo.widget.attrs["max"] = timezone.localdate().isoformat()
            campo.error_messages["invalid"] = "Introduce una fecha válida."

    def clean(self):
        datos = super().clean()
        for nombre in ("desde", "hasta"):
            if datos.get(nombre) and datos[nombre] > timezone.localdate():
                self.add_error(nombre, "La fecha no puede ser posterior a hoy.")
        if datos.get("desde") and datos.get("hasta") and datos["hasta"] < datos["desde"]:
            self.add_error("hasta", "El término debe ser igual o posterior al inicio.")
        return datos


def paginar_movimientos(registros, numero):
    pagina = Paginator(registros, POR_PAGINA).get_page(numero)
    for registro in pagina.object_list:
        registro.etiqueta = dict(TIPOS_HISTORIAL).get(registro.tipo_visible, "Tipo sin identificar")
    return pagina


@administracion
@require_GET
def historial(request, pk=None):
    jugador = get_object_or_404(Jugador, pk=pk) if pk is not None else None
    registros = movimientos()
    form = FiltrosHistorial(request.GET)
    if jugador:
        registros = registros.filter(jugador=jugador)
        del form.fields["q"]
        volver = regreso(request, reverse("detalle_categoria_jugador", args=[pk]), {"detalle_categoria_jugador"})
    else:
        volver = regreso(request, reverse("categorias_jugadores"), {"categorias_jugadores"})
    if form.is_valid():
        datos = form.cleaned_data
        registros = buscar_jugador(registros, datos.get("q", ""), "jugador__")
        for filtro, campo in (("estado", "jugador__estado"), ("origen", "categoria_anterior"), ("destino", "categoria_nueva"), ("tipo", "tipo_visible"),
                              ("desde", "fecha__date__gte"), ("hasta", "fecha__date__lte")):
            if datos[filtro]:
                registros = registros.filter(**{campo: datos[filtro]})
    else:
        registros = registros.none()
    pagina = paginar_movimientos(registros, request.GET.get("page"))
    return render(request, "usuarios/categorias/historial.html", {"form":form, "pagina":pagina, "jugador":jugador, "volver":volver})


@administracion
@require_GET
def movimiento(request, pk):
    registro = get_object_or_404(movimientos(), pk=pk)
    return render(request, "usuarios/categorias/movimiento.html", {
        "registro": registro, "etiqueta": dict(TIPOS_HISTORIAL).get(registro.tipo_visible, "Tipo sin identificar"),
        "volver": regreso(request, reverse("historial_categorias"), {"historial_categorias", "historial_categoria_jugador"}),
    })
