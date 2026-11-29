from datetime import timedelta

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.forms import SetPasswordForm
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import Group
from django.contrib.auth.tokens import default_token_generator
from django.core.exceptions import ValidationError
from django.core.mail import send_mail
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.encoding import force_str
from django.utils.http import urlsafe_base64_decode, urlsafe_base64_encode
from django.utils.encoding import force_bytes
from django.views.decorators.http import require_POST

from usuarios.models import Categoria
from .forms_cuerpo_tecnico import CuerpoTecnicoForm, FUNCIONES_CUERPO_TECNICO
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


def _funciones_por_categoria(post, categorias):
    validas = {valor for valor, _ in FUNCIONES_CUERPO_TECNICO}
    resultado = {}
    for categoria in categorias:
        funcion = (post.get(f"funcion_{categoria.pk}") or "").strip()
        if funcion not in validas or not funcion:
            raise ValidationError(f"Selecciona una función válida para {categoria}.")
        resultado[categoria.pk] = funcion
    return resultado


def _guardar_asignaciones(*, perfil, categorias, funciones, usuario_admin):
    """Cierra las asignaciones retiradas y crea una nueva versión si cambia la función."""
    ahora = timezone.now()
    seleccionadas = {categoria.pk: categoria for categoria in categorias}
    activas = {
        asignacion.categoria_id: asignacion
        for asignacion in perfil.asignaciones.filter(activa=True).select_related("categoria")
    }

    for categoria_id, asignacion in activas.items():
        if categoria_id not in seleccionadas or funciones[categoria_id] != asignacion.funcion:
            asignacion.activa = False
            asignacion.fecha_retiro = ahora
            asignacion.save(update_fields=["activa", "fecha_retiro"])

    for categoria_id, categoria in seleccionadas.items():
        actual = activas.get(categoria_id)
        funcion = funciones[categoria_id]
        if actual is not None and actual.activa and actual.funcion == funcion:
            continue
        AsignacionCuerpoTecnico.objects.create(
            perfil=perfil,
            categoria=categoria,
            funcion=funcion,
            asignada_por=usuario_admin,
        )

    # Compatibilidad con las vistas/permisos existentes que consultan el M2M.
    perfil.categorias.set(list(seleccionadas.values()))


def _crear_enlace_invitacion(request, usuario, administrador):
    if usuario.is_active:
        return False
    if usuario.has_usable_password():
        raise ValidationError("La cuenta ya tiene una contraseña; no se puede emitir una invitación inicial.")

    usuario.set_unusable_password()  # invalida cualquier enlace anterior
    usuario.save(update_fields=["password", "updated_at"])
    InvitacionCuerpoTecnico.objects.update_or_create(
        usuario=usuario,
        defaults={
            "creada_por": administrador,
            "expira_en": timezone.now() + timedelta(days=DIAS_VIGENCIA_INVITACION),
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
        f"El enlace vence en {DIAS_VIGENCIA_INVITACION} días. Si no esperabas esta invitación, "
        "puedes ignorar este correo.\n"
    )
    send_mail(asunto, cuerpo, getattr(settings, "DEFAULT_FROM_EMAIL", None), [usuario.email], fail_silently=False)
    return True


def _filas_cuerpo_tecnico():
    grupo = Group.objects.filter(name=GRUPO_ENTRENADOR).first()
    if grupo is None:
        return []
    usuarios = (
        Usuario.objects.filter(groups=grupo, perfil_entrenador__isnull=False)
        .select_related("perfil_entrenador")
        .prefetch_related("perfil_entrenador__categorias", "perfil_entrenador__asignaciones__categoria")
        .order_by("first_name", "last_name", "rut")
        .distinct()
    )
    filas = []
    for usuario in usuarios:
        perfil = usuario.perfil_entrenador
        asignaciones = {a.categoria_id: a for a in perfil.asignaciones.filter(activa=True)}
        categorias = []
        for categoria in perfil.categorias.filter(activa=True):
            asignacion = asignaciones.get(categoria.pk)
            categorias.append({
                "categoria": categoria,
                "funcion": asignacion.get_funcion_display() if asignacion else "Función por definir",
            })
        filas.append({"usuario": usuario, "categorias": categorias})
    return filas


@login_required
def lista_cuerpo_tecnico(request):
    if not _solo_administracion(request):
        return redirect("panel")
    return render(request, "deportivo/cuerpo_tecnico_listado.html", {"filas": _filas_cuerpo_tecnico()})


@login_required
def crear_cuerpo_tecnico(request):
    if not _solo_administracion(request):
        return redirect("panel")
    categorias = Categoria.objects.filter(activa=True).order_by("orden", "nombre")
    if request.method == "POST":
        form = CuerpoTecnicoForm(request.POST)
        if form.is_valid():
            seleccionadas = list(form.cleaned_data["categorias"])
            try:
                funciones = _funciones_por_categoria(request.POST, seleccionadas)
                with transaction.atomic():
                    rut = form.cleaned_data["rut"]
                    usuario = Usuario.objects.select_for_update().filter(rut=rut).first()
                    cuenta_nueva = usuario is None
                    if cuenta_nueva:
                        usuario = Usuario.objects.create_user(
                            rut=rut,
                            password=None,
                            first_name=form.cleaned_data["first_name"].strip(),
                            last_name=form.cleaned_data["last_name"].strip(),
                            email=form.cleaned_data["email"].strip(),
                            telefono=form.cleaned_data.get("telefono", ""),
                            is_active=False,
                        )
                    grupo, _ = Group.objects.get_or_create(name=GRUPO_ENTRENADOR)
                    usuario.groups.add(grupo)  # conserva todos sus otros grupos/roles
                    perfil, _ = PerfilEntrenador.objects.get_or_create(usuario=usuario)
                    _guardar_asignaciones(
                        perfil=perfil,
                        categorias=seleccionadas,
                        funciones=funciones,
                        usuario_admin=request.user,
                    )
                if cuenta_nueva:
                    try:
                        _crear_enlace_invitacion(request, usuario, request.user)
                    except Exception:
                        messages.warning(request, "La cuenta y sus asignaciones se crearon, pero no se pudo enviar el correo. Puedes reenviar la invitación desde el listado.")
                    else:
                        messages.success(request, "Cuenta creada. Se envió una invitación para activar el acceso.")
                else:
                    messages.success(request, "Se reutilizó la cuenta existente y se agregó el acceso al cuerpo técnico. Sus otros roles y contraseña se conservaron.")
                    if not usuario.is_active:
                        messages.warning(request, "La cuenta existente está inactiva. Se conservaron su estado y su proceso de activación actual.")
                return redirect("deportivo:cuerpo_tecnico")
            except ValidationError as error:
                form.add_error(None, error)
    else:
        form = CuerpoTecnicoForm()
    seleccionadas = set()
    funciones_iniciales = {}
    if request.method == "POST":
        try:
            seleccionadas = {int(valor) for valor in request.POST.getlist("categorias")}
            funciones_iniciales = {categoria.pk: request.POST.get(f"funcion_{categoria.pk}", "") for categoria in categorias}
        except (TypeError, ValueError):
            pass
    categorias_form = [{"categoria": c, "seleccionada": c.pk in seleccionadas, "funcion_actual": funciones_iniciales.get(c.pk, "")} for c in categorias]
    return render(request, "deportivo/cuerpo_tecnico_form.html", {
        "form": form,
        "categorias": categorias,
        "categorias_form": categorias_form,
        "funciones": FUNCIONES_CUERPO_TECNICO,
        "modo": "crear",
    })


@login_required
def editar_cuerpo_tecnico(request, pk):
    if not _solo_administracion(request):
        return redirect("panel")
    grupo = get_object_or_404(Group, name=GRUPO_ENTRENADOR)
    usuario = get_object_or_404(Usuario.objects.filter(groups=grupo, perfil_entrenador__isnull=False), pk=pk)
    perfil = usuario.perfil_entrenador
    categorias = Categoria.objects.filter(activa=True).order_by("orden", "nombre")
    actuales = list(perfil.categorias.filter(activa=True))
    asignaciones = {a.categoria_id: a for a in perfil.asignaciones.filter(activa=True)}
    funciones_iniciales = {
        categoria.pk: asignaciones[categoria.pk].funcion if categoria.pk in asignaciones else AsignacionCuerpoTecnico.Funcion.SIN_DEFINIR
        for categoria in actuales
    }
    if request.method == "POST":
        form = CuerpoTecnicoForm(request.POST)
        if form.is_valid():
            seleccionadas = list(form.cleaned_data["categorias"])
            try:
                funciones = _funciones_por_categoria(request.POST, seleccionadas)
                correo_anterior = usuario.email
                with transaction.atomic():
                    usuario = Usuario.objects.select_for_update().get(pk=usuario.pk)
                    usuario.first_name = form.cleaned_data.get("first_name", "").strip()
                    usuario.last_name = form.cleaned_data.get("last_name", "").strip()
                    usuario.email = form.cleaned_data.get("email", "").strip()
                    usuario.telefono = form.cleaned_data.get("telefono", "")
                    usuario.save(update_fields=["first_name", "last_name", "email", "telefono", "updated_at"])
                    perfil = PerfilEntrenador.objects.select_for_update().get(pk=perfil.pk)
                    _guardar_asignaciones(
                        perfil=perfil,
                        categorias=seleccionadas,
                        funciones=funciones,
                        usuario_admin=request.user,
                    )
                if not usuario.is_active and correo_anterior != usuario.email and InvitacionCuerpoTecnico.objects.filter(usuario=usuario, usada_en__isnull=True).exists():
                    try:
                        _crear_enlace_invitacion(request, usuario, request.user)
                    except Exception:
                        messages.warning(request, "Los datos se actualizaron, pero no se pudo reenviar la invitación al nuevo correo.")
                messages.success(request, "Los datos, categorías y funciones del integrante se actualizaron. El historial anterior se conservó.")
                return redirect("deportivo:cuerpo_tecnico")
            except ValidationError as error:
                form.add_error(None, error)
    else:
        form = CuerpoTecnicoForm(initial={
            "rut": usuario.rut,
            "first_name": usuario.first_name,
            "last_name": usuario.last_name,
            "email": usuario.email,
            "telefono": usuario.telefono,
            "categorias": actuales,
        })
    # En edición se muestran datos de identidad como lectura; el cambio de roles no altera otros perfiles.
    seleccionadas = set(c.pk for c in actuales)
    if request.method == "POST":
        try:
            seleccionadas = {int(valor) for valor in request.POST.getlist("categorias")}
            funciones_iniciales = {categoria.pk: request.POST.get(f"funcion_{categoria.pk}", "") for categoria in categorias}
        except (TypeError, ValueError):
            pass
    categorias_form = [{"categoria": c, "seleccionada": c.pk in seleccionadas, "funcion_actual": funciones_iniciales.get(c.pk, "")} for c in categorias]
    return render(request, "deportivo/cuerpo_tecnico_form.html", {
        "form": form,
        "usuario_edicion": usuario,
        "categorias": categorias,
        "categorias_form": categorias_form,
        "funciones": FUNCIONES_CUERPO_TECNICO,
        "modo": "editar",
    })


@login_required
@require_POST
def retirar_cuerpo_tecnico(request, pk):
    if not _solo_administracion(request):
        return redirect("panel")
    grupo = get_object_or_404(Group, name=GRUPO_ENTRENADOR)
    usuario = get_object_or_404(Usuario.objects.filter(groups=grupo, perfil_entrenador__isnull=False), pk=pk)
    perfil = usuario.perfil_entrenador
    ahora = timezone.now()
    with transaction.atomic():
        perfil.asignaciones.filter(activa=True).update(activa=False, fecha_retiro=ahora)
        perfil.categorias.clear()
        usuario.groups.remove(grupo)  # no elimina Administración, Secretaría ni otros roles
        invitacion = InvitacionCuerpoTecnico.objects.filter(usuario=usuario, usada_en__isnull=True).first()
        if invitacion:
            invitacion.usada_en = ahora
            invitacion.save(update_fields=["usada_en"])
    messages.success(request, "Se retiró su participación en el cuerpo técnico. La cuenta permanece intacta y se conservaron los demás roles y el historial deportivo.")
    return redirect("deportivo:cuerpo_tecnico")


@login_required
@require_POST
def reenviar_invitacion_cuerpo_tecnico(request, pk):
    if not _solo_administracion(request):
        return redirect("panel")
    grupo = get_object_or_404(Group, name=GRUPO_ENTRENADOR)
    usuario = get_object_or_404(Usuario.objects.filter(groups=grupo), pk=pk)
    try:
        _crear_enlace_invitacion(request, usuario, request.user)
    except Exception:
        messages.error(request, "No se pudo enviar la invitación. Verifica el correo y la configuración de envío.")
    else:
        messages.success(request, "Se envió una nueva invitación. Los enlaces anteriores quedaron invalidados.")
    return redirect("deportivo:cuerpo_tecnico")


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
        and invitacion
        and invitacion.usada_en is None
        and invitacion.expira_en >= timezone.now()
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
