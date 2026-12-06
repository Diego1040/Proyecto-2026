import sqlite3
from datetime import timedelta
from time import sleep

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import IntegrityError, OperationalError, connection
from django.db.models import Count, Exists, OuterRef, Q, Subquery
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods

from ayllubasket.fechas import INICIO_CLUB
from deportivo.permisos import es_administracion
from .inactividad import MENSAJE_PERIODO_VENCIDO, PeriodoDesactualizado, guardar_operacion, jugadores_operativos
from .models import Categoria, Jugador, PeriodoInactividad
from .views_categorias import FiltroEstado, buscar_jugador, regreso


class Filtros(FiltroEstado):
    q = forms.CharField(label="Nombre, apellidos o RUT", max_length=100, required=False, widget=forms.TextInput(attrs={"autocomplete":"off"}))
    categoria = forms.ModelChoiceField(label="Categoría actual", queryset=Categoria.objects.all(),
                                       empty_label="Todas", required=False)
    motivo = forms.ChoiceField(label="Motivo del receso vigente", required=False,
                               choices=[("", "Todos"), *PeriodoInactividad.Motivo.choices])
    prevista = forms.ChoiceField(label="Programación", required=False, choices=[("", "Todas"), ("proximas", "Reincorporación en 7 días"), ("programadas", "Inicio programado"), ("sin_fecha", "Sin fecha prevista")])
    field_order = ["q", "estado", "categoria", "motivo"]


def campo_fecha(etiqueta):
    return forms.DateField(label=etiqueta, widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}))


class InicioForm(forms.Form):
    motivo = forms.ChoiceField(choices=[("", "Selecciona un motivo"), *((m.value, m.label) for m in PeriodoInactividad.Motivo
                                     if m.value not in {"LESION", "ENFERMEDAD", "RECESO_PERSONAL"})])
    fecha_inicio = campo_fecha("Fecha de inicio")
    modalidad = forms.ChoiceField(choices=[("indefinida", "Sin fecha definida"), ("automatica", "Con reincorporación automática")])
    duracion = forms.RegexField(regex=r"^[1-9][0-9]{0,2}\Z", strip=False, required=False, label="Duración en días",
        help_text="Ingresa un número entero de 1 a 365 o elige la fecha prevista.",
        widget=forms.TextInput(attrs={"inputmode":"numeric", "pattern":"[1-9][0-9]{0,2}"}),
        error_messages={"invalid":"Escribe un número entero de 1 a 365."})
    fecha_prevista = campo_fecha("Fecha prevista de reincorporación")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["fecha_prevista"].required = False

    def clean(self):
        datos = super().clean()
        dias, fin, inicio = datos.get("duracion"), datos.get("fecha_prevista"), datos.get("fecha_inicio")
        if datos.get("modalidad") == "automatica":
            if "duracion" not in self.errors and (not dias or int(dias) > 365):
                self.add_error("duracion", "Escribe una duración entre 1 y 365 días.")
            if "fecha_prevista" not in self.errors:
                if not fin:
                    self.add_error("fecha_prevista", "Indica la fecha prevista de reincorporación.")
                elif fin <= timezone.localdate():
                    self.add_error("fecha_prevista", MENSAJE_PERIODO_VENCIDO)
                elif inicio and fin <= inicio:
                    self.add_error("fecha_prevista", "La reincorporación debe ser posterior al inicio.")
                elif inicio and dias and (fin - inicio).days != int(dias):
                    self.add_error("fecha_prevista", "La fecha no coincide con el inicio y la duración.")
        elif dias or fin:
            self.add_error("modalidad", "Para indicar una fecha selecciona reincorporación automática.")
        return datos

    observaciones = forms.CharField(label="Justificación de la inactividad", min_length=10,
        help_text="Explica el motivo del receso en al menos 10 caracteres. No se necesitan detalles médicos.",
        widget=forms.Textarea(attrs={"rows": 3}))


class ReincorporacionForm(forms.Form):
    fecha_reactivacion = campo_fecha("Fecha de reincorporación")


def comprobar_consulta(usuario):
    if not (usuario.has_perm("usuarios.view_periodoinactividad") or usuario.has_perm("usuarios.change_periodoinactividad")):
        raise PermissionDenied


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
    abiertos = PeriodoInactividad.objects.filter(jugador_id=OuterRef("pk"), cancelado=False, fecha_reactivacion__isnull=True)
    jugadores = jugadores.annotate(prevista=Subquery(abiertos.values("fecha_prevista")[:1]),
        programado=Exists(abiertos.filter(iniciado=False)), con_periodo=Exists(abiertos))
    hoy = timezone.localdate()
    if filtros.get("prevista") == "proximas":
        jugadores = jugadores.filter(prevista__range=(hoy, hoy + timedelta(days=7)))
    elif filtros.get("prevista") == "programadas":
        jugadores = jugadores.filter(programado=True)
    elif filtros.get("prevista") == "sin_fecha":
        jugadores = jugadores.filter(con_periodo=True, prevista__isnull=True)
    if filtros.get("motivo"):
        jugadores = jugadores.filter(Exists(PeriodoInactividad.objects.filter(
            jugador_id=OuterRef("pk"), iniciado=True, cancelado=False, fecha_reactivacion__isnull=True, motivo=filtros["motivo"])))
    if filtros.get("estado"):
        jugadores = jugadores.filter(estado=filtros["estado"])
    conteos = jugadores.aggregate(activos=Count("pk", filter=Q(estado=Jugador.Estado.ACTIVO)),
                                  inactivos=Count("pk", filter=Q(estado=Jugador.Estado.INACTIVO)))
    jugadores = jugadores.select_related("categoria_actual").order_by("apellidos", "nombres", "pk")
    pagina = Paginator(jugadores, 15).get_page(request.GET.get("pagina") or request.GET.get("page"))
    pagina.rango = pagina.paginator.get_elided_page_range(pagina.number)
    parametros = request.GET.copy()
    for clave in ("page", "pagina"):
        parametros.pop(clave, None)
    return render(request, "usuarios/inactividad_listado.html", {
        "pagina": pagina, "parametros": parametros.urlencode(), "form": form, **conteos, "historicos": consulta_historica,
        "hay_historicos": historicos.exists(),
    })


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
    abierto = periodos.filter(cancelado=False, fecha_reactivacion__isnull=True).first()
    registrar = not abierto and jugador.estado == Jugador.Estado.ACTIVO
    cerrar = abierto and abierto.iniciado and jugador.estado == Jugador.Estado.INACTIVO
    programado = abierto and not abierto.iniciado and jugador.estado == Jugador.Estado.ACTIVO
    acciones = (["registrar"] if registrar else ["modificar", "reincorporar"] if cerrar else
                ["modificar", "cancelar"] if programado else [])
    seleccion = request.POST.get("accion") if request.method == "POST" else request.GET.get("accion")
    accion = seleccion if seleccion in acciones else next(iter(acciones), "")
    etiquetas = {"registrar":"Registrar inactividad", "modificar":"Modificar período",
                 "cancelar":"Cancelar período", "reincorporar": ("Reincorporar anticipadamente" if abierto and abierto.fecha_prevista
                                  else "Registrar reincorporación")}
    permiso = "usuarios.add_periodoinactividad" if registrar else "usuarios.change_periodoinactividad"
    administrador = es_administracion(request.user)
    puede_operar = operable and bool(acciones) and administrador and request.user.has_perm(permiso)
    hoy = timezone.localdate()
    en_espera = abierto and (not abierto.iniciado and abierto.fecha_inicio <= hoy or
                            abierto.fecha_prevista and abierto.fecha_prevista <= hoy)
    original = {}
    if abierto and accion == "modificar":
        original = {"motivo": abierto.motivo, "fecha_inicio": abierto.fecha_inicio.isoformat(),
                    "modalidad": "automatica" if abierto.fecha_prevista else "indefinida", "observaciones": abierto.observaciones,
                    "fecha_prevista": abierto.fecha_prevista.isoformat() if abierto.fecha_prevista else ""}
    if en_espera:
        puede_operar = False
    desde = max(INICIO_CLUB, jugador.fecha_nacimiento, jugador.fecha_ingreso or INICIO_CLUB)
    anterior = periodos.filter(fecha_reactivacion__isnull=False, cancelado=False).first()
    if anterior:
        desde = max(desde, anterior.fecha_reactivacion + timedelta(days=1))
    limite = hoy + timedelta(days=30)
    inicial = {"fecha_inicio": max(hoy, desde), "modalidad": "indefinida", "fecha_reactivacion": hoy}
    if abierto:
        inicial.update(fecha_inicio=abierto.fecha_inicio, motivo=abierto.motivo, observaciones=abierto.observaciones,
                       modalidad="automatica" if abierto.fecha_prevista else "indefinida",
                       fecha_prevista=abierto.fecha_prevista, duracion=abierto.duracion)
    clase = {"reincorporar": ReincorporacionForm, "cancelar": forms.Form}.get(accion, InicioForm)
    formulario = clase(request.POST if request.method == "POST" else None, initial=inicial)
    if accion in ("cancelar", "modificar") or (accion == "reincorporar" and abierto.fecha_prevista):
        razones = {"modificar": "Motivo de la modificación", "cancelar": "Motivo de la cancelación",
                   "reincorporar": "Motivo de la reincorporación anticipada"}
        formulario.fields["razon"] = forms.CharField(
            label=razones[accion], min_length=10,
            help_text="Explica por qué realizas esta operación. Se guardará en el historial. Mínimo 10 caracteres.",
            widget=forms.Textarea(attrs={"rows": 2}),
        )
    if "fecha_inicio" in formulario.fields:
        campo = formulario.fields["fecha_inicio"]
        if abierto and abierto.iniciado:
            campo.disabled = True
        elif programado:
            desde = max(desde, hoy + timedelta(days=1))
        campo.widget.attrs.update(min=desde.isoformat(), max=limite.isoformat())
        formulario.fields["fecha_prevista"].widget.attrs["min"] = (hoy + timedelta(days=1)).isoformat()
        if abierto and abierto.motivo not in dict(formulario.fields["motivo"].choices):
            formulario.fields["motivo"].choices += [(abierto.motivo, abierto.get_motivo_display())]
    if accion == "reincorporar":
        formulario.fields["fecha_reactivacion"].widget.attrs.update(min=abierto.primera_reincorporacion_manual.isoformat(), max=hoy.isoformat())
    volver = regreso(request, reverse("gestion_inactividad"), {"gestion_inactividad"})
    if request.method == "POST":
        if not administrador or not operable:
            raise PermissionDenied
        operacion = request.POST.get("accion")
        permiso_post = "usuarios.change_periodoinactividad" if operacion != "registrar" else "usuarios.add_periodoinactividad"
        if not request.user.has_perm(permiso_post):
            raise PermissionDenied
        revision_enviada = request.POST.get("periodo") if abierto else request.POST.get("revision")
        esperada = abierto.revision if abierto else revision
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
                messages.success(request, {"reincorporar":"Reincorporación registrada.", "registrar":"Inactividad registrada.", "cancelar":"Período cancelado.", "modificar":"Período modificado."}[accion])
                consulta = request.GET.copy()
                consulta.pop("accion", None)
                destino = request.path
                if consulta:
                    destino += "?" + consulta.urlencode()
                return redirect(destino)
    finalizados = periodos.filter(Q(fecha_reactivacion__isnull=False) | Q(cancelado=True)).prefetch_related("eventos__responsable")
    return render(request, "usuarios/inactividad_detalle.html", {
        "jugador": jugador, "pagina": Paginator(finalizados, 10).get_page(request.GET.get("page")),
        "abierto": abierto, "accion": accion, "revision": revision,
        "form": formulario, "puede_operar": puede_operar, "volver": volver, "operable": operable,
        "en_espera": en_espera, "etiqueta": etiquetas.get(accion),
        "acciones": [(a, etiquetas[a]) for a in acciones], "original": original,
        "desplegado": formulario.is_bound or seleccion in acciones,
        "situacion_incoherente": not acciones, "sin_fecha": registrar and desde > limite, "primera_fecha": desde,
    })
