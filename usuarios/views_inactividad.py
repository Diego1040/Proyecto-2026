import sqlite3
from datetime import timedelta
from time import sleep

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import IntegrityError, OperationalError, connection, transaction
from django.db.models import Count, Exists, F, OuterRef, Q, Subquery
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods

from ayllubasket.fechas import INICIO_CLUB
from deportivo.permisos import es_administracion
from .models import Categoria, Jugador, PeriodoInactividad, SolicitudInscripcion
from .views_categorias import FiltroEstado, buscar_jugador, regreso


class Filtros(FiltroEstado):
    q = forms.CharField(label="Nombre, apellidos o RUT", max_length=100, required=False)
    categoria = forms.ModelChoiceField(label="Categoría actual", queryset=Categoria.objects.all(),
                                       empty_label="Todas", required=False)
    motivo = forms.ChoiceField(label="Motivo del receso vigente", required=False,
                               choices=[("", "Todos"), *PeriodoInactividad.Motivo.choices])
    field_order = ["q", "estado", "categoria", "motivo"]


def campo_fecha(etiqueta):
    return forms.DateField(label=etiqueta, widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}))


class InicioForm(forms.Form):
    motivo = forms.ChoiceField(choices=[("", "Selecciona un motivo"), *((m.value, m.label) for m in PeriodoInactividad.Motivo
                                     if m != PeriodoInactividad.Motivo.RECESO_PERSONAL)])
    fecha_inicio = campo_fecha("Fecha de inicio")
    fecha_hasta = campo_fecha("Fecha hasta (estimada)")
    observaciones = forms.CharField(label="Justificación", min_length=10,
        help_text="Mínimo 10 caracteres. No se necesitan detalles médicos.",
        widget=forms.Textarea(attrs={"rows": 3}))

    def clean(self):
        datos = super().clean()
        inicio = datos.get("fecha_inicio")
        hasta = datos.get("fecha_hasta")
        if inicio and hasta and hasta < inicio:
            self.add_error("fecha_hasta", "La fecha hasta no puede ser anterior a la fecha de inicio.")
        return datos


def comprobar_consulta(usuario):
    if not (usuario.has_perm("usuarios.view_periodoinactividad") or usuario.has_perm("usuarios.change_periodoinactividad")):
        raise PermissionDenied


def jugadores_operativos():
    ultima = SolicitudInscripcion.objects.filter(jugador_id=OuterRef("pk")).order_by("-fecha_solicitud", "-pk")
    return Jugador.objects.filter(estado__in=(Jugador.Estado.ACTIVO, Jugador.Estado.INACTIVO)).alias(
        solicitud_actual=Subquery(ultima.values("estado")[:1])
    ).filter(Q(solicitud_actual__isnull=True) | Q(solicitud_actual=SolicitudInscripcion.Estado.APROBADA))


@login_required
@require_GET
def listado(request):
    comprobar_consulta(request.user)
    operativos = jugadores_operativos()
    historicos = Jugador.objects.exclude(pk__in=operativos).filter(
        Exists(PeriodoInactividad.objects.filter(jugador_id=OuterRef("pk"))))
    consulta_historica = request.GET.get("historicos") == "1"
    jugadores = historicos if consulta_historica else operativos
    form = Filtros(request.GET)
    form.is_valid()
    filtros = form.cleaned_data
    jugadores = buscar_jugador(jugadores, filtros.get("q", ""))
    if filtros.get("categoria"):
        jugadores = jugadores.filter(categoria_actual=filtros["categoria"])
    if filtros.get("motivo"):
        jugadores = jugadores.filter(Exists(PeriodoInactividad.objects.filter(
            jugador_id=OuterRef("pk"), fecha_reactivacion__isnull=True, motivo=filtros["motivo"])))
    if filtros.get("estado"):
        jugadores = jugadores.filter(estado=filtros["estado"])
    conteos = jugadores.aggregate(activos=Count("pk", filter=Q(estado=Jugador.Estado.ACTIVO)),
                                  inactivos=Count("pk", filter=Q(estado=Jugador.Estado.INACTIVO)))
    jugadores = jugadores.select_related("categoria_actual").order_by("apellidos", "nombres", "pk")
    pagina = Paginator(jugadores, 15).get_page(request.GET.get("page"))
    return render(request, "usuarios/inactividad_listado.html", {
        "pagina": pagina, "form": form, **conteos, "historicos": consulta_historica,
        "hay_historicos": historicos.exists(),
    })


class PeriodoDesactualizado(Exception):
    pass


def guardar_operacion(jugador_id, accion, revision, datos, usuario):
    with transaction.atomic():
        if connection.vendor == "sqlite":
            # SQLite ignora SELECT FOR UPDATE. Reservar escritura antes de leer la revisión
            # evita que dos transacciones lectoras intenten ascender a escritoras a la vez.
            Jugador.objects.filter(pk=jugador_id).update(estado=F("estado"))
        jugador = get_object_or_404(Jugador.objects.select_for_update(), pk=jugador_id)
        registros = jugador.periodos_inactividad
        ultimo = registros.order_by("-pk").first() if accion == "registrar" else registros.filter(fecha_reactivacion__isnull=True).first()
        if revision != str(ultimo.pk if ultimo else 0) or not jugadores_operativos().filter(pk=jugador_id).exists():
            raise PeriodoDesactualizado
        if accion == "registrar":
            if jugador.estado != Jugador.Estado.ACTIVO or (ultimo and ultimo.fecha_reactivacion is None):
                raise PeriodoDesactualizado
            PeriodoInactividad.objects.create(jugador=jugador, registrado_por=usuario, **datos)
        else:
            if jugador.estado != Jugador.Estado.INACTIVO or not ultimo or ultimo.fecha_reactivacion is not None:
                raise PeriodoDesactualizado
            ultimo.fecha_reactivacion = timezone.localdate()
            ultimo.reactivado_por = usuario
            ultimo.save()


@login_required
@require_http_methods(["GET", "POST"])
def detalle(request, pk):
    if request.method != "POST" or connection.vendor != "sqlite":
        return _detalle(request, pk)
    for espera in (0.01, 0.03, 0.09, None):
        try:
            return _detalle(request, pk)
        except OperationalError as error:
            codigo = getattr(error.__cause__, "sqlite_errorcode", 0)
            if (codigo & 0xff) not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                raise
            # La transacción ya terminó. Releer la revisión antes de volver a operar.
            if espera is None:
                messages.warning(request, "Otra operación está en curso. Revisa la ficha antes de volver a intentar.")
                return redirect(request.get_full_path())
            sleep(espera)


def _detalle(request, pk):
    comprobar_consulta(request.user)
    jugador = get_object_or_404(Jugador.objects.select_related("categoria_actual"), pk=pk)
    operable = jugadores_operativos().filter(pk=pk).exists()
    periodos = jugador.periodos_inactividad.select_related("registrado_por", "reactivado_por").order_by("-fecha_inicio", "-pk")
    revision = periodos.order_by("-pk").values_list("pk", flat=True).first() or 0
    ultimo = periodos.first()
    if not operable and not ultimo:
        raise Http404
    abierto = periodos.filter(fecha_reactivacion__isnull=True).first()
    registrar = not abierto and jugador.estado == Jugador.Estado.ACTIVO
    cerrar = abierto and jugador.estado == Jugador.Estado.INACTIVO
    accion = "reincorporar" if abierto else "registrar"
    permiso = "usuarios.change_periodoinactividad" if abierto else "usuarios.add_periodoinactividad"
    administrador = es_administracion(request.user)
    puede_operar = operable and (registrar or cerrar) and administrador and request.user.has_perm(permiso)
    hoy = timezone.localdate()
    datos_post = request.POST if request.method == "POST" else None
    formulario = forms.Form(datos_post) if abierto else InicioForm(datos_post, initial={"fecha_inicio": hoy})
    desde = max(INICIO_CLUB, jugador.fecha_nacimiento)
    if abierto:
        desde = max(desde, abierto.fecha_inicio)
    else:
        if jugador.fecha_ingreso:
            desde = max(desde, jugador.fecha_ingreso)
        if ultimo:
            desde = max(desde, ultimo.fecha_reactivacion + timedelta(days=1))
        formulario.fields["fecha_inicio"].widget.attrs.update(min=desde.isoformat(), max=hoy.isoformat())
        fecha_inicio_valor = formulario["fecha_inicio"].value()
        formulario.fields["fecha_hasta"].widget.attrs.update(min=str(fecha_inicio_valor or desde.isoformat()))
    volver = regreso(request, reverse("gestion_inactividad"), {"gestion_inactividad", "detalle_gestion_jugador"})
    if request.method == "POST":
        if not administrador or not operable:
            raise PermissionDenied
        operacion = request.POST.get("accion")
        permiso_post = "usuarios.change_periodoinactividad" if operacion == "reincorporar" else "usuarios.add_periodoinactividad"
        if not request.user.has_perm(permiso_post):
            raise PermissionDenied
        revision_enviada = request.POST.get("periodo") if abierto else request.POST.get("revision")
        esperada = abierto.pk if abierto else revision
        if operacion != accion or not puede_operar or revision_enviada != str(esperada):
            messages.warning(request, "El período cambió. Revisa la situación actual antes de continuar.")
            return redirect(request.get_full_path())
        if formulario.is_valid():
            try:
                guardar_operacion(pk, accion, revision_enviada, formulario.cleaned_data, request.user)
            except ValidationError as error:
                if hasattr(error, "error_dict"):
                    for nombre, errores in error.error_dict.items():
                        formulario.add_error(nombre if nombre in formulario.fields else None, errores)
                else:
                    formulario.add_error(None, error)
            except (PeriodoDesactualizado, IntegrityError):
                messages.warning(request, "El período cambió. Revisa el historial antes de continuar.")
                return redirect(request.get_full_path())
            else:
                messages.success(request, "Reincorporación registrada." if abierto else "Inactividad registrada.")
                return redirect(request.get_full_path())
    pagina = Paginator(periodos, 12).get_page(request.GET.get("page"))
    pagina.rango = pagina.paginator.get_elided_page_range(pagina.number)
    return render(request, "usuarios/inactividad_detalle.html", {
        "jugador": jugador, "pagina": pagina, "hoy": hoy,
        "reincorporacion_pendiente": bool(abierto and abierto.fecha_hasta and abierto.fecha_hasta < hoy),
        "abierto": abierto, "accion": accion, "revision": revision,
        "form": formulario, "puede_operar": puede_operar, "volver": volver, "operable": operable,
        "volver_a_ficha": volver.split("?", 1)[0] == reverse("detalle_gestion_jugador", args=[pk]),
        "situacion_incoherente": not registrar and not cerrar, "sin_fecha": desde > hoy, "primera_fecha": desde,
    })
