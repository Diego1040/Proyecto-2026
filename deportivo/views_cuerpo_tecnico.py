from datetime import timedelta
from smtplib import SMTPException

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.forms import SetPasswordForm
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import Group
from django.contrib.auth.tokens import default_token_generator
from django.core.exceptions import ValidationError
from django.core.mail import send_mail
from django.core import signing
from django.core.paginator import Paginator
from django.db.models import Q, Value
from django.db.models.functions import Replace
from django.db import IntegrityError, transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.encoding import force_str
from django.utils.http import urlsafe_base64_decode, urlsafe_base64_encode
from django.utils.encoding import force_bytes
from django.views.decorators.http import require_POST, require_http_methods

from usuarios.models import Categoria
from .forms_cuerpo_tecnico import AsignacionesForm, IdentidadNuevaForm, IdentificarForm, FUNCIONES
from .models import AsignacionCuerpoTecnico, InvitacionCuerpoTecnico, PerfilEntrenador
from .permisos import es_administracion

Usuario = get_user_model()
GRUPO_ENTRENADOR = "Entrenador"
DIAS_VIGENCIA_INVITACION = 5


def _solo_administracion(request):
    if not es_administracion(request.user):
        messages.error(request, "No tienes permiso para gestionar el cuerpo técnico.")
        return False
    return True


def _guardar_asignaciones(*, perfil, categorias, funciones, usuario_admin):
    """Cierra las asignaciones retiradas y crea una nueva versión si cambia la función."""
    ahora = timezone.now()
    seleccionadas = {categoria.pk: categoria for categoria in categorias}
    activas = {
        asignacion.categoria_id: asignacion
        for asignacion in perfil.asignaciones.filter(activa=True).select_related("categoria")
    }

    categorias_previas = list(perfil.categorias.all())
    anteriores = {categoria.pk for categoria in categorias_previas}
    conservadas = [categoria for categoria in categorias_previas if not categoria.activa]
    for categoria_id, asignacion in activas.items():
        if not asignacion.categoria.activa:
            continue
        if categoria_id not in seleccionadas or funciones[categoria_id] != asignacion.funcion:
            asignacion.activa = False
            asignacion.fecha_retiro = ahora
            asignacion.save(update_fields=["activa", "fecha_retiro"])

    for categoria_id, categoria in seleccionadas.items():
        actual = activas.get(categoria_id)
        funcion = funciones[categoria_id]
        if actual is None and categoria_id in anteriores and funcion == FUNCIONES.SIN_DEFINIR:
            continue  # El vínculo antiguo no tiene un movimiento histórico documentado.
        if actual is not None and actual.activa and actual.funcion == funcion:
            continue
        AsignacionCuerpoTecnico.objects.create(
            perfil=perfil,
            categoria=categoria,
            funcion=funcion,
            asignada_por=usuario_admin,
        )

    # Compatibilidad con las vistas/permisos existentes que consultan el M2M.
    perfil.categorias.set([*conservadas, *seleccionadas.values()])


def _crear_enlace_invitacion(request, usuario, administrador):
    if usuario.is_active or usuario.activado_en:
        raise ValidationError("Esta cuenta no admite una invitación inicial.")
    if usuario.has_usable_password():
        raise ValidationError("La cuenta ya tiene una contraseña; no se puede emitir una invitación inicial.")

    usuario.set_unusable_password()  # invalida cualquier enlace anterior
    usuario.save(update_fields=["password", "updated_at"])
    vigencia = min(timedelta(days=DIAS_VIGENCIA_INVITACION), timedelta(seconds=settings.PASSWORD_RESET_TIMEOUT))
    expira = timezone.now() + vigencia
    InvitacionCuerpoTecnico.objects.update_or_create(
        usuario=usuario,
        defaults={
            "creada_por": administrador,
            "expira_en": expira,
            "usada_en": None,
        },
    )
    uid = urlsafe_base64_encode(force_bytes(usuario.pk))
    token = default_token_generator.make_token(usuario)
    ruta = reverse("deportivo:activar_cuenta_cuerpo_tecnico", kwargs={"uidb64": uid, "token": token})
    enlace = request.build_absolute_uri(ruta)
    asunto = "Activa tu cuenta del cuerpo técnico — Ayllu Basket"
    cuerpo = (
        f"Hola {usuario.get_full_name() or usuario.rut},\n\n"
        "Administración de Ayllu Basket creó tu acceso al cuerpo técnico. "
        "Para activar tu cuenta y establecer tu contraseña, abre este enlace:\n\n"
        f"{enlace}\n\n"
        f"El enlace vence el {timezone.localtime(expira):%d/%m/%Y a las %H:%M}. Si no esperabas esta invitación, "
        "puedes ignorar este correo.\n"
    )
    try:
        send_mail(asunto, cuerpo, getattr(settings, "DEFAULT_FROM_EMAIL", None), [usuario.email], fail_silently=False)
    except (OSError, SMTPException):
        messages.warning(request, "El correo no pudo enviarse. Puedes reenviar la invitación desde el detalle.")
        return False
    return True


ESTADOS = {
    "activa": "Activa", "pendiente": "Pendiente de activación", "vencida": "Invitación vencida",
    "inhabilitada": "Inhabilitada", "inactiva": "Inactiva sin invitación vigente",
}


def estado_cuenta(usuario):
    if usuario.is_active:
        return "activa"
    if usuario.has_usable_password() or usuario.activado_en:
        return "inhabilitada"
    inv = getattr(usuario, "invitacion_cuerpo_tecnico", None)
    if inv and inv.usada_en is None:
        return "vencida" if inv.expira_en < timezone.now() else "pendiente"
    return "inactiva"


def integrantes():
    return Usuario.objects.filter(groups__name=GRUPO_ENTRENADOR).select_related(
        "perfil_entrenador", "invitacion_cuerpo_tecnico").prefetch_related(
        "groups", "perfil_entrenador__categorias", "perfil_entrenador__asignaciones__categoria"
    ).order_by("last_name", "first_name", "pk")


def asignaciones_actuales(usuario):
    perfil = getattr(usuario, "perfil_entrenador", None)
    if not perfil:
        return []
    actuales = {a.categoria_id: a.funcion for a in perfil.asignaciones.all() if a.activa}
    return [(c, FUNCIONES(actuales.get(c.pk, FUNCIONES.SIN_DEFINIR))) for c in perfil.categorias.all()]


def destino(request, nombre, *args):
    return reverse("deportivo:" + nombre, args=args, query=request.GET)


@login_required
def lista_cuerpo_tecnico(request):
    if not _solo_administracion(request):
        return redirect("panel")
    usuarios = integrantes()
    busqueda = request.GET.get("q", "").strip()
    for palabra in busqueda.split():
        rut = palabra.replace(".", "").replace("-", "")
        usuarios = usuarios.alias(rut_simple=Replace("rut", Value("-"), Value(""))).filter(
            Q(first_name__icontains=palabra) | Q(last_name__icontains=palabra) | Q(rut_simple__icontains=rut))
    categoria = request.GET.get("categoria", "")
    funcion = request.GET.get("funcion", "")
    estado = request.GET.get("estado", "")
    filas = []
    for usuario in usuarios:
        codigo = estado_cuenta(usuario)
        if estado and estado != codigo:
            continue
        asignadas = asignaciones_actuales(usuario)
        if (categoria or funcion) and not any(
            (not categoria or str(c.pk) == categoria) and (not funcion or f == funcion) for c, f in asignadas
        ):
            continue
        filas.append((usuario, asignadas, codigo, ESTADOS[codigo]))
    pagina = Paginator(filas, 15).get_page(request.GET.get("page"))
    return render(request, "deportivo/cuerpo_tecnico_listado.html", {"pagina": pagina,
        "categorias": Categoria.objects.all(), "funciones": FUNCIONES.choices, "estados": ESTADOS.items()})


@login_required
def detalle_cuerpo_tecnico(request, pk):
    if not _solo_administracion(request):
        return redirect("panel")
    persona = get_object_or_404(integrantes(), pk=pk)
    perfil = getattr(persona, "perfil_entrenador", None)
    estado = estado_cuenta(persona)
    return render(request, "deportivo/cuerpo_tecnico_detalle.html", {"persona": persona,
        "estado": ESTADOS[estado], "codigo": estado, "asignaciones": asignaciones_actuales(persona),
        "historial": perfil.asignaciones.select_related("categoria", "asignada_por").order_by("-fecha_asignacion","-pk") if perfil else (),
        "puede_reenviar": estado in ("pendiente", "vencida")})


@login_required
@require_http_methods(["GET", "POST"])
def crear_cuerpo_tecnico(request):
    if not _solo_administracion(request):
        return redirect("panel")
    identificar = IdentificarForm(request.POST if request.method == "POST" else None)
    if not identificar.is_valid():
        return render(request, "deportivo/cuerpo_tecnico_identificar.html", {"form": identificar})
    rut = identificar.cleaned_data["rut"]
    confirmar = request.POST.get("paso") == "confirmar"
    datos = request.POST if confirmar else None
    with transaction.atomic():
        persona = Usuario.objects.select_for_update().filter(rut=rut).first()
        if persona and persona.rol_activacion_institucional:
            identificar.add_error(None, "La persona debe completar primero su activación institucional antes de incorporarse al cuerpo técnico.")
            return render(request, "deportivo/cuerpo_tecnico_identificar.html", {"form": identificar})
        if persona and persona.groups.filter(name=GRUPO_ENTRENADOR).exists():
            messages.info(request, "Esta persona ya pertenece al cuerpo técnico.")
            return redirect(destino(request, "detalle_cuerpo_tecnico", persona.pk))
        esperado = [rut, persona.pk if persona else None, request.user.pk]
        identidad = None if persona else IdentidadNuevaForm(datos)
        asignaciones = AsignacionesForm(datos)
        if confirmar:
            try:
                identificada = signing.loads(request.POST.get("identificacion", ""), salt="rf007-alta", max_age=3600)
            except signing.BadSignature:
                identificada = None
            if identificada != esperado:
                identificar.add_error(None, "Vuelve a comprobar el RUT antes de confirmar el alta.")
                return render(request, "deportivo/cuerpo_tecnico_identificar.html", {"form": identificar})
            asignaciones_validas = asignaciones.is_valid()
            if (identidad is None or identidad.is_valid()) and asignaciones_validas:
                nueva = persona is None
                try:
                    with transaction.atomic():
                        if nueva:
                            info = identidad.cleaned_data
                            persona = Usuario.objects.create_user(rut=rut, password=None, first_name=info["first_name"],
                                last_name=info["last_name"], email=info["email"], telefono=info["telefono"], is_active=False)
                        grupo, _ = Group.objects.get_or_create(name=GRUPO_ENTRENADOR)
                        persona.groups.add(grupo)
                        perfil, _ = PerfilEntrenador.objects.get_or_create(usuario=persona)
                        _guardar_asignaciones(perfil=perfil, categorias=asignaciones.cleaned_data["categorias"],
                            funciones=asignaciones.cleaned_data["funciones"], usuario_admin=request.user)
                        if nueva:
                            _crear_enlace_invitacion(request, persona, request.user)
                except IntegrityError:
                    identificar.add_error(None, "La cuenta cambió durante el alta. Comprueba nuevamente el RUT.")
                    return render(request, "deportivo/cuerpo_tecnico_identificar.html", {"form": identificar})
                messages.success(request, "Integrante agregado al cuerpo técnico.")
                return redirect(destino(request, "detalle_cuerpo_tecnico", persona.pk))
    return render(request, "deportivo/cuerpo_tecnico_form.html", {"persona": persona, "rut": rut,
        "identificacion": signing.dumps(esperado, salt="rf007-alta"), "identidad": identidad, "form": asignaciones})


@login_required
@require_http_methods(["GET", "POST"])
@transaction.atomic
def editar_cuerpo_tecnico(request, pk):
    if not _solo_administracion(request):
        return redirect("panel")
    persona = get_object_or_404(Usuario.objects.select_for_update().filter(groups__name=GRUPO_ENTRENADOR), pk=pk)
    perfil = getattr(persona, "perfil_entrenador", None)
    form = AsignacionesForm(request.POST if request.method == "POST" else None, perfil=perfil)
    if form.is_valid():
        if perfil is None:
            perfil = PerfilEntrenador.objects.create(usuario=persona)
        _guardar_asignaciones(perfil=perfil, categorias=form.cleaned_data["categorias"],
            funciones=form.cleaned_data["funciones"], usuario_admin=request.user)
        messages.success(request, "Asignaciones actualizadas.")
        return redirect(destino(request, "detalle_cuerpo_tecnico", persona.pk))
    return render(request, "deportivo/cuerpo_tecnico_form.html", {"persona": persona, "editar": True, "form": form})

@login_required
@require_POST
@transaction.atomic
def retirar_cuerpo_tecnico(request, pk):
    if not _solo_administracion(request):
        return redirect("panel")
    grupo = get_object_or_404(Group, name=GRUPO_ENTRENADOR)
    usuario = get_object_or_404(Usuario.objects.select_for_update().filter(groups=grupo), pk=pk)
    perfil = getattr(usuario, "perfil_entrenador", None)
    ahora = timezone.now()
    with transaction.atomic():
        if perfil:
            perfil.asignaciones.filter(activa=True).update(activa=False, fecha_retiro=ahora)
            perfil.categorias.clear()
        usuario.groups.remove(grupo)  # no elimina Administración, Secretaría ni otros roles
        invitacion = InvitacionCuerpoTecnico.objects.filter(usuario=usuario, usada_en__isnull=True).first()
        if invitacion:
            invitacion.usada_en = ahora
            invitacion.save(update_fields=["usada_en"])
    messages.success(request, "Se retiró su participación en el cuerpo técnico. La cuenta permanece intacta y se conservaron los demás roles y el historial deportivo.")
    return redirect(destino(request, "cuerpo_tecnico"))


@login_required
@require_POST
@transaction.atomic
def reenviar_invitacion_cuerpo_tecnico(request, pk):
    if not _solo_administracion(request):
        return redirect("panel")
    usuario = get_object_or_404(Usuario.objects.select_for_update().filter(groups__name=GRUPO_ENTRENADOR), pk=pk)
    if estado_cuenta(usuario) not in ("pendiente", "vencida"):
        messages.error(request, "Esta cuenta no tiene una invitación que pueda renovarse.")
    elif _crear_enlace_invitacion(request, usuario, request.user):
        messages.success(request, "Invitación renovada. El enlace anterior quedó invalidado.")
    return redirect(destino(request, "detalle_cuerpo_tecnico", pk))


def activar_cuenta_cuerpo_tecnico(request, uidb64, token):
    cuenta = None
    invitacion = None
    try:
        uid = force_str(urlsafe_base64_decode(uidb64))
        cuenta = Usuario.objects.filter(pk=uid).first()
        if cuenta is not None:
            invitacion = InvitacionCuerpoTecnico.objects.filter(usuario=cuenta).first()
    except (TypeError, ValueError, OverflowError):
        cuenta = None

    valido = bool(
        cuenta
        and not cuenta.rol_activacion_institucional
        and invitacion
        and invitacion.usada_en is None
        and invitacion.expira_en >= timezone.now()
        and not cuenta.activado_en
        and cuenta.groups.filter(name=GRUPO_ENTRENADOR).exists()
        and not cuenta.is_active
        and not cuenta.has_usable_password()
        and default_token_generator.check_token(cuenta, token)
    )
    form = SetPasswordForm(cuenta, request.POST or None) if valido else None
    if request.method == "POST" and valido and form.is_valid():
        with transaction.atomic():
            cuenta = Usuario.objects.select_for_update().get(pk=cuenta.pk)
            invitacion = InvitacionCuerpoTecnico.objects.select_for_update().get(pk=invitacion.pk)
            if (
                invitacion.usada_en is not None
                or invitacion.expira_en < timezone.now()
                or cuenta.rol_activacion_institucional
                or cuenta.activado_en or cuenta.has_usable_password()
                or not cuenta.groups.filter(name=GRUPO_ENTRENADOR).exists()
                or cuenta.is_active
                or not default_token_generator.check_token(cuenta, token)
            ):
                valido = False
            else:
                form.user = cuenta
                form.save()
                cuenta.is_active = True
                cuenta.activado_en = timezone.now()
                cuenta.save(update_fields=["password", "is_active", "activado_en", "updated_at"])
                invitacion.usada_en = timezone.now()
                invitacion.save(update_fields=["usada_en"])
        if valido:
            messages.success(request, "Tu cuenta del cuerpo técnico quedó activada.")
            return redirect("activacion_completa")
    return render(request, "deportivo/activar_cuenta_cuerpo_tecnico.html", {"validlink": valido, "form": form})
