from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import IntegrityError, OperationalError, transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_http_methods

from .models import Jugador, PeriodoInactividad


class InicioForm(forms.Form):
    motivo = forms.ChoiceField(choices=[("", "Selecciona un motivo"), *PeriodoInactividad.Motivo.choices])
    fecha_inicio = forms.DateField(label="Fecha de inicio", widget=forms.DateInput(attrs={"type": "date"}))
    observaciones = forms.CharField(required=False, widget=forms.Textarea(attrs={"rows": 3}))


class ReincorporacionForm(forms.Form):
    fecha_reactivacion = forms.DateField(label="Fecha de reincorporación", widget=forms.DateInput(attrs={"type": "date"}))


def jugadores_autorizados(usuario):
    if not (usuario.has_perm("usuarios.view_periodoinactividad") or usuario.has_perm("usuarios.change_periodoinactividad")):
        raise PermissionDenied
    return Jugador.objects.exclude(
        estado__in=(Jugador.Estado.PENDIENTE, Jugador.Estado.RECHAZADO)
    )


@login_required
@require_GET
def listado(request):
    jugadores = jugadores_autorizados(request.user)
    busqueda = request.GET.get("q", "").strip()
    for palabra in busqueda.split():
        jugadores = jugadores.filter(
            Q(nombres__icontains=palabra) | Q(apellidos__icontains=palabra) | Q(rut__icontains=palabra.replace(".", ""))
        )
    pagina = Paginator(jugadores.order_by("apellidos", "nombres", "pk"), 25).get_page(request.GET.get("page"))
    return render(request, "usuarios/inactividad_listado.html", {"pagina": pagina, "busqueda": busqueda})


@login_required
@require_http_methods(["GET", "POST"])
def detalle(request, pk):
    jugadores = jugadores_autorizados(request.user)
    jugador = get_object_or_404(jugadores, pk=pk)
    periodos = jugador.periodos_inactividad.select_related("registrado_por", "reactivado_por")
    abierto = periodos.filter(fecha_reactivacion__isnull=True).first()
    accion = "reincorporar" if abierto else "registrar"
    permiso = "usuarios.change_periodoinactividad" if abierto else "usuarios.add_periodoinactividad"
    puede_operar = request.user.has_perm(permiso)
    formulario = (ReincorporacionForm if abierto else InicioForm)(request.POST if request.method == "POST" else None)
    if request.method == "POST":
        if not puede_operar:
            raise PermissionDenied
        if request.POST.get("accion") != accion or request.POST.get("periodo", "") != (str(abierto.pk) if abierto else ""):
            formulario.add_error(None, "El período cambió. Revisa el historial antes de continuar.")
        elif formulario.is_valid():
            try:
                with transaction.atomic():
                    # Serializa las operaciones por jugador y valida la intención de la pantalla original.
                    jugador = jugadores.select_for_update().get(pk=pk)
                    if abierto:
                        actualizado = jugador.periodos_inactividad.select_for_update().filter(
                            pk=abierto.pk, fecha_reactivacion__isnull=True,
                        ).first()
                        if actualizado is None:
                            raise ValidationError("El período ya se cerró.")
                        actualizado.fecha_reactivacion = formulario.cleaned_data["fecha_reactivacion"]
                        actualizado.reactivado_por = request.user
                        actualizado.save()
                    else:
                        PeriodoInactividad.objects.create(
                            jugador=jugador, registrado_por=request.user, **formulario.cleaned_data,
                        )
            except ValidationError as error:
                if hasattr(error, "error_dict"):
                    for campo, errores in error.error_dict.items():
                        formulario.add_error(campo if campo in formulario.fields else None, errores)
                else:
                    formulario.add_error(None, error)
            except OperationalError as error:
                if "database is locked" not in str(error).lower():
                    raise
                formulario.add_error(None, "Otro usuario está guardando cambios. Actualiza la página y vuelve a intentar.")
            except IntegrityError:
                formulario.add_error(None, "El período cambió. Actualiza la página para consultar su estado.")
            else:
                messages.success(request, "Reincorporación registrada." if abierto else "Inactividad registrada.")
                return redirect("inactividad_jugador", pk=pk)
    return render(request, "usuarios/inactividad_detalle.html", {
        "jugador": jugador, "periodos": periodos, "abierto": abierto, "accion": accion,
        "form": formulario, "puede_operar": puede_operar,
    })
