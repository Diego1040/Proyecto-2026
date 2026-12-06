"""Vistas de consulta para la administración de cuentas de usuario.

Esta primera etapa es deliberadamente de solo lectura: no modifica cuentas,
perfiles, contraseñas ni grupos.
"""
from django import forms
from datetime import timedelta
from django.contrib import messages
from django.contrib.auth.decorators import login_required, permission_required
from django.contrib.auth.models import Group
from django.core.exceptions import ObjectDoesNotExist, ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Prefetch, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from .models import PeriodoInactividad, Usuario


class InactividadCuentaForm(forms.Form):
    """Datos del período previsto al inhabilitar una cuenta de jugador."""

    motivo = forms.ChoiceField(
        label="Motivo de la inactividad",
        choices=[("", "Selecciona un motivo"), *PeriodoInactividad.Motivo.choices],
        widget=forms.Select(attrs={"form": "form-inactivar-cuenta"}),
    )
    fecha_inicio = forms.DateField(
        label="Desde",
        widget=forms.DateInput(attrs={"type": "date", "form": "form-inactivar-cuenta"}),
    )
    fecha_hasta = forms.DateField(
        label="Hasta (fecha estimada)",
        widget=forms.DateInput(attrs={"type": "date", "form": "form-inactivar-cuenta"}),
        help_text="Es una fecha prevista. No reactiva automáticamente la cuenta ni al jugador.",
    )

    def clean(self):
        datos = super().clean()
        inicio = datos.get("fecha_inicio")
        hasta = datos.get("fecha_hasta")
        if inicio and hasta and hasta < inicio:
            self.add_error("fecha_hasta", "La fecha hasta no puede ser anterior a la fecha desde.")
        return datos


def obtener_jugador_cuenta(cuenta):
    try:
        return cuenta.jugador
    except ObjectDoesNotExist:
        return None


ROLES_INSTITUCIONALES = (
    "Administración",
    "Secretaría",
    "Comité de Disciplina",
    "Tesorería",
    "Entrenador",
)
USUARIOS_POR_PAGINA = 25
GRUPO_ADMINISTRACION = "Administración"


def _consulta_usuarios():
    """Prepara cuentas y relaciones sin alterar ningún dato."""
    grupos_funcionales = Group.objects.filter(
        name__in=ROLES_INSTITUCIONALES,
    ).order_by("name")

    usuarios = (
        Usuario.objects
        .select_related("jugador", "apoderado")
        .prefetch_related(
            Prefetch(
                "groups",
                queryset=Group.objects.filter(name__in=ROLES_INSTITUCIONALES),
                to_attr="grupos_funcionales",
            )
        )
        .order_by("rut")
    )
    return usuarios, grupos_funcionales


@login_required
@permission_required("usuarios.view_usuario", raise_exception=True)
def listado_usuarios(request):
    """Lista todas las cuentas, incluidas las que no tienen perfil asociado."""
    usuarios, grupos = _consulta_usuarios()

    busqueda = request.GET.get("q", "").strip()[:100]
    estado = request.GET.get("estado", "").strip()
    grupo_seleccionado = request.GET.get("grupo", "").strip()

    if busqueda:
        usuarios = usuarios.filter(
            Q(rut__icontains=busqueda)
            | Q(email__icontains=busqueda)
            | Q(first_name__icontains=busqueda)
            | Q(last_name__icontains=busqueda)
            | Q(jugador__nombres__icontains=busqueda)
            | Q(jugador__apellidos__icontains=busqueda)
            | Q(apoderado__nombres__icontains=busqueda)
            | Q(apoderado__apellidos__icontains=busqueda)
        )

    if estado == "activa":
        usuarios = usuarios.filter(is_active=True)
    elif estado == "inactiva":
        usuarios = usuarios.filter(is_active=False)
    else:
        estado = ""

    ids_grupos_disponibles = set(grupos.values_list("pk", flat=True))
    if grupo_seleccionado.isdigit() and int(grupo_seleccionado) in ids_grupos_disponibles:
        usuarios = usuarios.filter(groups__pk=int(grupo_seleccionado))
    else:
        grupo_seleccionado = ""

    usuarios = usuarios.distinct()
    total_usuarios = usuarios.count()
    pagina = Paginator(usuarios, USUARIOS_POR_PAGINA).get_page(
        request.GET.get("page")
    )

    return render(
        request,
        "usuarios/gestion_usuarios_listado.html",
        {
            "page_obj": pagina,
            "grupos": grupos,
            "busqueda": busqueda,
            "estado": estado,
            "grupo_seleccionado": grupo_seleccionado,
            "total_usuarios": total_usuarios,
        },
    )


@login_required
@permission_required("usuarios.view_usuario", raise_exception=True)
def detalle_usuario(request, pk):
    """Muestra información básica y de solo lectura de una cuenta."""
    usuarios, _ = _consulta_usuarios()
    usuario = get_object_or_404(usuarios, pk=pk)
    return render(
        request,
        "usuarios/gestion_usuarios_detalle.html",
        {
            "cuenta": usuario,
            "inactividad_form": InactividadCuentaForm(initial={
                "fecha_inicio": timezone.localdate(),
                "fecha_hasta": timezone.localdate() + timedelta(days=30),
            }),
            "requiere_periodo_inactividad": obtener_jugador_cuenta(usuario) is not None,
            "puede_gestionar_estado": request.user.has_perm("usuarios.gestionar_estado_usuario"),
            "es_cuenta_propia": request.user.pk == usuario.pk,
            "es_cuenta_administradora": usuario.groups.filter(name=GRUPO_ADMINISTRACION).exists(),
            "puede_reactivar": (not usuario.is_active and usuario.has_usable_password()),
            "es_ultimo_administrador": (
                usuario.is_active
                and usuario.groups.filter(name=GRUPO_ADMINISTRACION).exists()
                and not Usuario.objects.filter(
                    groups__name=GRUPO_ADMINISTRACION, is_active=True
                ).exclude(pk=usuario.pk).exists()
            ),
            "es_ultimo_superusuario": (
                usuario.is_active and usuario.is_superuser
                and not Usuario.objects.filter(is_superuser=True, is_active=True)
                    .exclude(pk=usuario.pk).exists()
            ),
        },
    )

@login_required
@permission_required("usuarios.gestionar_estado_usuario", raise_exception=True)
@require_POST
def cambiar_estado_usuario(request, pk):
    """Activa o inactiva una cuenta sin eliminar perfiles ni historial."""
    with transaction.atomic():
        cuenta = get_object_or_404(
            Usuario.objects.select_for_update().select_related("jugador", "apoderado"), pk=pk
        )
        accion = request.POST.get("accion", "").strip()

        if accion == "inactivar":
            if not cuenta.is_active:
                messages.info(request, "La cuenta ya se encuentra inactiva.")
            elif cuenta.pk == request.user.pk:
                messages.error(request, "No puedes inactivar tu propia cuenta.")
            elif cuenta.groups.filter(name=GRUPO_ADMINISTRACION).exists():
                messages.error(
                    request,
                    "No puedes inactivar una cuenta que tenga el rol Administración.",
                )
            else:
                es_ultimo_administrador = (
                    cuenta.groups.filter(name=GRUPO_ADMINISTRACION).exists()
                    and not Usuario.objects.filter(
                        groups__name=GRUPO_ADMINISTRACION, is_active=True
                    ).exclude(pk=cuenta.pk).exists()
                )
                es_ultimo_superusuario = (
                    cuenta.is_superuser
                    and not Usuario.objects.filter(is_superuser=True, is_active=True)
                        .exclude(pk=cuenta.pk).exists()
                )

                if es_ultimo_administrador:
                    messages.error(
                        request,
                        "No se puede inactivar la ultima cuenta activa del grupo Administración.",
                    )
                elif es_ultimo_superusuario:
                    messages.error(
                        request,
                        "No se puede inactivar el ultimo superusuario activo.",
                    )
                else:
                    jugador = obtener_jugador_cuenta(cuenta)
                    if jugador:
                        formulario = InactividadCuentaForm(request.POST)
                        if not formulario.is_valid():
                            errores = []
                            for campo, mensajes_campo in formulario.errors.items():
                                errores.extend(str(mensaje) for mensaje in mensajes_campo)
                            messages.error(request, "No se pudo registrar la inactividad: " + " ".join(errores))
                        elif PeriodoInactividad.objects.filter(
                            jugador=jugador, fecha_reactivacion__isnull=True
                        ).exists():
                            messages.error(request, "El jugador ya tiene un período de inactividad abierto.")
                        else:
                            try:
                                PeriodoInactividad.objects.create(
                                    jugador=jugador,
                                    motivo=formulario.cleaned_data["motivo"],
                                    fecha_inicio=formulario.cleaned_data["fecha_inicio"],
                                    fecha_hasta=formulario.cleaned_data["fecha_hasta"],
                                    registrado_por=request.user,
                                    observaciones="Inactividad registrada desde el detalle de cuenta.",
                                )
                                cuenta.is_active = False
                                cuenta.save(update_fields=["is_active", "updated_at"])
                            except ValidationError as error:
                                if hasattr(error, "message_dict"):
                                    detalle = " ".join(
                                        str(mensaje)
                                        for mensajes_campo in error.message_dict.values()
                                        for mensaje in mensajes_campo
                                    )
                                else:
                                    detalle = " ".join(str(mensaje) for mensaje in error.messages)
                                messages.error(request, "No se pudo registrar el período: " + detalle)
                            else:
                                cuenta.is_active = False
                                cuenta.save(update_fields=["is_active", "updated_at"])
                                messages.success(request, "La cuenta fue inhabilitada y se registró su período de inactividad.")
                    else:
                        cuenta.is_active = False
                        cuenta.save(update_fields=["is_active", "updated_at"])
                        messages.success(request, "La cuenta fue inactivada. Sus perfiles e historial se conservaron.")

        elif accion == "reactivar":
            if cuenta.is_active:
                messages.info(request, "La cuenta ya se encuentra activa.")
            elif not cuenta.has_usable_password():
                messages.error(
                    request,
                    "Esta cuenta aun no tiene una contraseña utilizable. Debe completar su activación antes de reactivarla.",
                )
            else:
                jugador = obtener_jugador_cuenta(cuenta)
                periodo_abierto = None
                if jugador:
                    periodo_abierto = PeriodoInactividad.objects.filter(
                        jugador=jugador, fecha_reactivacion__isnull=True
                    ).order_by("-fecha_inicio", "-pk").first()
                try:
                    if periodo_abierto:
                        periodo_abierto.fecha_reactivacion = timezone.localdate()
                        periodo_abierto.reactivado_por = request.user
                        periodo_abierto.save()
                    cuenta.is_active = True
                    cuenta.save(update_fields=["is_active", "updated_at"])
                except ValidationError as error:
                    if hasattr(error, "message_dict"):
                        detalle = " ".join(
                            str(mensaje)
                            for mensajes_campo in error.message_dict.values()
                            for mensaje in mensajes_campo
                        )
                    else:
                        detalle = " ".join(str(mensaje) for mensaje in error.messages)
                    messages.error(request, "No se pudo completar la reactivación: " + detalle)
                else:
                    if periodo_abierto:
                        messages.success(request, "La cuenta fue reactivada y el período de inactividad se cerró con la fecha de hoy.")
                    else:
                        messages.success(request, "La cuenta fue reactivada correctamente.")
        else:
            messages.error(request, "La accion solicitada no es valida.")

    return redirect("detalle_usuario", pk=pk)
