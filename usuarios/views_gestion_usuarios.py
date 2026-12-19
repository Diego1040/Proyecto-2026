"""Consulta administrativa y gestión del acceso de cuentas existentes."""
from datetime import timedelta

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required, permission_required
from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db import connection, transaction
from django.db.models import Exists, F, OuterRef, Prefetch, Q, Value
from django.db.models.functions import Replace
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from deportivo.permisos import GRUPO_ENTRENADOR
from institucional.permisos import GRUPO_ADMINISTRACION, GRUPO_COMITE, GRUPO_SECRETARIA, ROLES_DEL_CLUB

from .eligibilidad_institucional import puede_dar_alta
from .models import Auditoria, PeriodoInactividad, SolicitudInscripcion, Usuario
from .navegacion_gestion import url_listado
from .services import cuenta_puede_activarse, registrar_auditoria
from .views_gestion_jugadores import credenciales_utilizables


ESTADOS_CUENTA = {
    "activa": "Activa",
    "pendiente": "Pendiente de activación",
    "deshabilitada": "Deshabilitada",
    "sin_activar": "Sin activar",
}
ROLES_INSTITUCIONALES = (GRUPO_ADMINISTRACION, "Tesorería", GRUPO_SECRETARIA, GRUPO_COMITE)
ORIGEN_INACTIVIDAD = "Inactividad registrada desde el detalle de cuenta."
AUDITORIA_ESTADO = "CAMBIO_ESTADO_CUENTA"


class InactividadCuentaForm(forms.Form):
    """Datos del período previsto al deshabilitar una cuenta de jugador."""

    motivo = forms.ChoiceField(
        label="Motivo de la inactividad",
        choices=[("", "Selecciona un motivo"), *PeriodoInactividad.Motivo.choices],
    )
    fecha_inicio = forms.DateField(label="Desde", widget=forms.DateInput(attrs={"type": "date"}))
    fecha_hasta = forms.DateField(
        label="Hasta (fecha estimada)",
        widget=forms.DateInput(attrs={"type": "date"}),
        help_text="Es una fecha prevista. La reincorporación sigue siendo manual.",
    )

    def clean(self):
        datos = super().clean()
        inicio = datos.get("fecha_inicio")
        hasta = datos.get("fecha_hasta")
        if inicio and hasta and hasta < inicio:
            self.add_error("fecha_hasta", "La fecha hasta no puede ser anterior a la fecha desde.")
        return datos


def _cuentas_institucionales():
    membresias = Usuario.groups.through.objects.filter(
        usuario_id=OuterRef("pk"), group__name__in=ROLES_INSTITUCIONALES,
    )
    return Usuario.objects.filter(Exists(membresias))


def _consulta_usuarios():
    return _cuentas_institucionales().select_related(
        "jugador", "apoderado", "invitacion_cuerpo_tecnico",
    ).prefetch_related(
        Prefetch(
            "groups", queryset=Group.objects.filter(name__in=ROLES_DEL_CLUB).order_by("name"),
            to_attr="grupos_funcionales",
        ),
    ).order_by("rut")


def _credenciales_utilizables(cuenta):
    return bool(cuenta.password and cuenta.has_usable_password())


def _estado_cuenta(cuenta, ahora):
    if _credenciales_utilizables(cuenta):
        return "activa" if cuenta.is_active else "deshabilitada"
    if cuenta.rol_activacion_institucional:
        return "pendiente" if cuenta_puede_activarse(cuenta) else "sin_activar"
    if not cuenta.is_active:
        if cuenta.activado_en:
            return "deshabilitada"
        invitacion = getattr(cuenta, "invitacion_cuerpo_tecnico", None)
        if cuenta_puede_activarse(cuenta) or (
            not cuenta.has_usable_password() and invitacion
            and invitacion.usada_en is None and invitacion.expira_en >= ahora
            and any(grupo.name == GRUPO_ENTRENADOR for grupo in cuenta.grupos_funcionales)
        ):
            return "pendiente"
    return "sin_activar"


def _filtrar_estado(usuarios, estado, ahora):
    utilizable = credenciales_utilizables("")
    if estado == "activa":
        return usuarios.filter(Q(is_active=True) & utilizable)
    if estado == "deshabilitada":
        return usuarios.filter(Q(is_active=False) & (utilizable | Q(activado_en__isnull=False)))
    if estado in ("pendiente", "sin_activar"):
        sin_activar = usuarios.filter(~utilizable).exclude(is_active=False, activado_en__isnull=False)
        candidatas = sin_activar.filter(is_active=False).filter(
            ~Q(rol_activacion_institucional="") | Q(activacion_administrativa_jugador_pendiente=True)
            | Q(apoderado__isnull=False)
            | Q(solicitudes_autorizadoras__estado=SolicitudInscripcion.Estado.APROBADA)
            | Q(invitacion_cuerpo_tecnico__usada_en__isnull=True, invitacion_cuerpo_tecnico__expira_en__gte=ahora),
        ).distinct()
        pendientes = [cuenta.pk for cuenta in candidatas if _estado_cuenta(cuenta, ahora) == "pendiente"]
        if estado == "pendiente":
            return sin_activar.filter(pk__in=pendientes)
        return sin_activar.exclude(pk__in=pendientes)
    return usuarios


@never_cache
@login_required
@permission_required("usuarios.view_usuario", raise_exception=True)
@require_GET
def listado_usuarios(request):
    usuarios = _consulta_usuarios()
    busqueda = request.GET.get("q", "").strip()[:100]
    estado = request.GET.get("estado", "").strip()
    if estado == "inactiva":
        estado = "deshabilitada"
    if estado not in ESTADOS_CUENTA:
        estado = ""
    grupo = request.GET.get("grupo", "").strip()
    if grupo and grupo not in ROLES_INSTITUCIONALES:
        # Conserva los enlaces anteriores que filtraban por el ID del grupo.
        grupos_por_id = Group.objects.filter(name__in=ROLES_INSTITUCIONALES).values_list("pk", "name")
        grupo = {str(pk): nombre for pk, nombre in grupos_por_id}.get(grupo, "")

    if busqueda:
        rut = busqueda.replace(".", "").replace("-", "").replace(" ", "")
        identidad = Q(email__icontains=busqueda) | Q(rut__icontains=busqueda)
        if rut.rstrip("kK").isascii() and rut.rstrip("kK").isdigit():
            usuarios = usuarios.alias(rut_busqueda=Replace("rut", Value("-"), Value("")))
            identidad |= Q(rut_busqueda__icontains=rut)
        nombres = Q()
        for parte in busqueda.split():
            nombres &= (
                Q(first_name__icontains=parte) | Q(last_name__icontains=parte)
                | Q(jugador__nombres__icontains=parte) | Q(jugador__apellidos__icontains=parte)
                | Q(apoderado__nombres__icontains=parte) | Q(apoderado__apellidos__icontains=parte)
            )
        usuarios = usuarios.filter(identidad | nombres)

    if grupo:
        usuarios = usuarios.filter(groups__name=grupo)

    ahora = timezone.now()
    pagina = Paginator(_filtrar_estado(usuarios, estado, ahora), 12).get_page(request.GET.get("page"))
    pagina.rango = pagina.paginator.get_elided_page_range(pagina.number)
    for cuenta in pagina:
        cuenta.estado_gestion = _estado_cuenta(cuenta, ahora)
        cuenta.etiqueta_estado = ESTADOS_CUENTA[cuenta.estado_gestion]
    return render(request, "usuarios/gestion_usuarios_listado.html", {
        "pagina": pagina,
        "puede_crear": puede_dar_alta(request.user),
        "grupos": sorted(ROLES_INSTITUCIONALES),
        "busqueda": busqueda,
        "estado": estado,
        "estados": ESTADOS_CUENTA,
        "grupo_seleccionado": grupo,
        "volver_listado": url_listado(request.get_full_path(), "gestion_usuarios"),
        "puede_gestionar_estado": request.user.has_perm("usuarios.gestionar_estado_usuario"),
    })


def _periodo_abierto(jugador):
    return jugador.periodos_inactividad.filter(fecha_reactivacion__isnull=True).first() if jugador else None


def _periodo_de_la_cuenta(cuenta, periodo):
    if not periodo:
        return False
    baja = Auditoria.objects.filter(
        entidad="Usuario", entidad_id=cuenta.pk, accion=AUDITORIA_ESTADO,
        detalle__estado_nuevo="deshabilitada",
    ).order_by("-pk").first()
    if baja:
        return baja.detalle.get("periodo_id") == periodo.pk
    # Los períodos anteriores a F.1 no tenían auditoría de cuenta. Verifica la
    # observación automática y que el período y la deshabilitación coincidan.
    return (
        periodo.observaciones == ORIGEN_INACTIVIDAD and periodo.registrado_por_id is not None
        and timedelta(0) <= cuenta.updated_at - periodo.creado_en <= timedelta(seconds=5)
    )


def _impedimento_estado(actor, cuenta, jugador, periodo, accion):
    if accion == "inactivar" and actor.pk == cuenta.pk:
        return "No puedes deshabilitar tu propia cuenta."
    if cuenta.groups.filter(name=GRUPO_ADMINISTRACION).exists():
        if accion == "inactivar":
            return "No puedes inactivar una cuenta que tenga el rol Administración."
        return "No puedes reactivar una cuenta que tenga el rol Administración."
    if cuenta.is_staff or cuenta.is_superuser or cuenta.user_permissions.exists() or cuenta.groups.filter(
        Q(permissions__content_type__app_label="auth")
        | Q(permissions__content_type__app_label="usuarios", permissions__content_type__model="usuario")
        | Q(permissions__content_type__app_label="institucional", permissions__codename="gestionar_miembros"),
    ).exists():
        return "La cuenta tiene privilegios especiales. Solicita una revisión administrativa."
    if jugador and cuenta.groups.filter(name__in=ROLES_DEL_CLUB).exists():
        return "La cuenta combina una ficha de jugador y un rol del club. Solicita una revisión administrativa."
    if cuenta.rol_activacion_institucional or not _credenciales_utilizables(cuenta):
        return "La cuenta requiere completar su activación o una revisión de sus credenciales."
    if accion == "inactivar" and periodo:
        return "El jugador ya tiene un período de inactividad abierto."
    return ""


@never_cache
@login_required
@permission_required("usuarios.view_usuario", raise_exception=True)
@require_GET
def detalle_usuario(request, pk):
    cuenta = get_object_or_404(_consulta_usuarios(), pk=pk)
    jugador = getattr(cuenta, "jugador", None)
    estado = _estado_cuenta(cuenta, timezone.now())
    puede_gestionar = request.user.has_perm("usuarios.gestionar_estado_usuario")
    accion = "inactivar" if cuenta.is_active else "reactivar"
    impedimento = _impedimento_estado(request.user, cuenta, jugador, None, accion) if puede_gestionar else ""
    return render(request, "usuarios/gestion_usuarios_detalle.html", {
        "cuenta": cuenta,
        "reenvio_institucional": bool(cuenta.rol_activacion_institucional and puede_dar_alta(request.user)
                                    and cuenta_puede_activarse(cuenta)),
        "revisar_alta": bool(cuenta.rol_activacion_institucional and estado != "pendiente"),
        "jugador": jugador,
        "es_entrenador": any(grupo.name == GRUPO_ENTRENADOR for grupo in cuenta.grupos_funcionales),
        "roles_institucionales": [
            grupo.name for grupo in cuenta.grupos_funcionales if grupo.name in ROLES_INSTITUCIONALES
        ],
        "estado": estado,
        "etiqueta_estado": ESTADOS_CUENTA[estado],
        "volver": url_listado(request.GET.get("volver", ""), "gestion_usuarios"),
        "accion": accion if puede_gestionar and not impedimento else "",
        "impedimento": impedimento,
    })


def _aplicar_estado(request, cuenta, accion):
    antes = cuenta.is_active
    habilitar = accion == "reactivar"
    if antes == habilitar:
        messages.info(request, "La cuenta ya se encuentra en el estado solicitado.")
        return

    jugador = getattr(cuenta, "jugador", None)
    periodo = _periodo_abierto(jugador)
    impedimento = _impedimento_estado(request.user, cuenta, jugador, periodo, accion)
    if impedimento:
        raise ValidationError(impedimento)

    periodo_modificado = None
    if not habilitar and jugador:
        formulario = InactividadCuentaForm(request.POST)
        if not formulario.is_valid():
            raise ValidationError(formulario.errors.as_data())
        periodo_modificado = PeriodoInactividad.objects.create(
            jugador=jugador, registrado_por=request.user, observaciones=ORIGEN_INACTIVIDAD,
            **formulario.cleaned_data,
        )
    elif habilitar and _periodo_de_la_cuenta(cuenta, periodo):
        periodo.fecha_reactivacion = timezone.localdate()
        periodo.reactivado_por = request.user
        periodo.save()
        periodo_modificado = periodo

    cuenta.is_active = habilitar
    cuenta.save(update_fields=["is_active", "updated_at"])
    registrar_auditoria(
        usuario=request.user, accion=AUDITORIA_ESTADO, entidad="Usuario", entidad_id=cuenta.pk,
        detalle={
            "estado_anterior": "activa" if antes else "deshabilitada",
            "estado_nuevo": "activa" if habilitar else "deshabilitada",
            "periodo_id": periodo_modificado.pk if periodo_modificado else None,
        },
    )

    if not habilitar and periodo_modificado:
        messages.success(request, "La cuenta fue deshabilitada y se registró su período de inactividad.")
    elif habilitar and periodo_modificado:
        messages.success(request, "La cuenta fue reactivada y se cerró el período iniciado desde la cuenta.")
    elif habilitar and periodo:
        messages.success(request, "La cuenta fue reactivada. El período de inactividad deportiva sigue vigente.")
    else:
        messages.success(request, "La cuenta fue reactivada." if habilitar else "La cuenta fue deshabilitada.")


@login_required
@permission_required("usuarios.gestionar_estado_usuario", raise_exception=True)
@require_POST
def cambiar_estado_usuario(request, pk):
    accion = request.POST.get("accion", "").strip()
    try:
        with transaction.atomic():
            cuentas = _cuentas_institucionales().filter(pk=pk)
            if connection.vendor == "sqlite":
                # Adquiere el bloqueo de escritura antes de comprobar el estado.
                cuentas.update(is_active=F("is_active"))
            cuenta = get_object_or_404(cuentas.select_for_update())
            if accion in ("inactivar", "reactivar"):
                _aplicar_estado(request, cuenta, accion)
            else:
                messages.error(request, "La acción solicitada no es válida.")
    except ValidationError as error:
        messages.error(request, " ".join(error.messages))

    volver = url_listado(request.GET.get("volver", ""), "gestion_usuarios")
    query = {"volver": volver} if volver != reverse("gestion_usuarios") else None
    return redirect(reverse("detalle_usuario", args=[pk], query=query))
