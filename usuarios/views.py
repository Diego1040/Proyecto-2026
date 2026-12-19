from django.contrib import messages
from django.contrib.auth.decorators import login_required, user_passes_test
from django.contrib.auth.views import PasswordResetConfirmView, INTERNAL_RESET_SESSION_TOKEN
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.views.decorators.http import require_GET, require_POST
from django.core.paginator import Paginator
from django.db.models import Prefetch, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.html import format_html
from deportivo.avisos import avisos_deportivos_panel
from deportivo.permisos import es_administracion, es_entrenador  # NUEVO (HU-07)
from deportivo.services import resumen_asistencia_mes  # NUEVO (HU-07)
from institucional.permisos import puede_acceder as puede_acceder_institucional
from .forms import (
    ContactoApoderadoForm, InscripcionJugadorForm, RechazoSolicitudForm,
    RegistroApoderadoForm, RegistroJugadorAdultoForm, SolicitudActivacionForm, TelefonoJugadorForm,
)
from .services import (
    inscribir_jugador,
    aprobar_solicitud_inscripcion,
    marcar_solicitud_en_revision,
    rechazar_solicitud_inscripcion,
    registrar_auditoria,
    completar_activacion,
    cuenta_puede_activarse,
    cuenta_puede_recuperarse,
    solicitar_activacion,
    registrar_cuenta_apoderado,
    registrar_solicitud_jugador_adulto,
    ResultadoEnvioActivacion,
)
from .models import (
    AlertaSalud,
    Apoderado,
    ApoderadoJugador,
    HistorialCategoria,
    Jugador,
    SolicitudInscripcion,
    Usuario,
)
from .tokens import activacion_token_generator


# =========================================================
# ROLES
# =========================================================



def inicio(request):
    """Portada pública del club."""
    return render(request, "paginas/inicio.html")


@login_required
def panel(request):
    """Presenta los accesos autorizados para esta cuenta."""
    usuario = request.user
    if usuario.groups.filter(name="Tesorería").exists():
        if puede_acceder_institucional(usuario):
            messages.info(request, format_html(
                'También tienes acceso al área institucional. <a href="{}">Ingresar al área institucional</a>.',
                reverse("institucional:inicio"),
            ))
        return redirect("finanzas:tesoreria")

    tiene_jugador = hasattr(usuario, "jugador")
    tiene_apoderado = hasattr(usuario, "apoderado")
    administracion = es_administracion(usuario)
    entrenador = es_entrenador(usuario)
    perfiles = []
    if tiene_jugador:
        perfiles.append("Jugador")
    if tiene_apoderado:
        perfiles.append("Apoderado")
    if administracion:
        perfiles.append("Administración")
    if entrenador:
        perfiles.append("Entrenador")
    if not perfiles and not puede_acceder_institucional(usuario):
        messages.info(request, "Tu cuenta aún no tiene un perfil autorizado. Contacta a la administración del club.")
        return redirect("inicio")

    # Los avisos de cobranza se muestran en el panel solo a su destinatario.
    # Se consultan únicamente para cuentas de jugador o apoderado.
    avisos_panel = []
    avisos_panel_no_leidos = 0
    alertas_panel_morosidad = []
    if tiene_jugador or tiene_apoderado:
        from finanzas.models import AvisoCobranza

        avisos_pendientes = (
            AvisoCobranza.objects.filter(
                usuario_destinatario=usuario,
                fecha_lectura__isnull=True,
            )
            .select_related("jugador")
            .order_by("-fecha_aviso", "-pk")
        )
        avisos_panel_no_leidos = avisos_pendientes.count()
        # El panel conserva una altura contenida: presenta como máximo dos avisos.
        avisos_panel = list(avisos_pendientes[:2])

        # Alertas de morosidad: solo jugadores propios o vinculados
        # mediante una relación activa que permita gestión al apoderado.
        from finanzas.services import obtener_resumen_morosidad

        jugadores_autorizados = Jugador.objects.filter(
            Q(usuario_id=usuario.pk)
            | Q(
                vinculos_apoderados__apoderado__usuario_id=usuario.pk,
                vinculos_apoderados__activo=True,
                vinculos_apoderados__puede_gestionar=True,
            )
        ).distinct()

        jugadores_autorizados_ids = set(
            jugadores_autorizados.values_list("pk", flat=True)
        )

        if jugadores_autorizados_ids:
            alertas_panel_morosidad = [
                registro
                for registro in obtener_resumen_morosidad(
                    fecha=timezone.localdate()
                )
                if registro["jugador"].pk in jugadores_autorizados_ids
            ]

    # Compatibilidad con los formularios del panel anterior.
    if request.method == "POST" and request.POST.get("accion") == "contacto":
        return perfil_apoderado(request)
    if request.method == "POST" and request.POST.get("accion") == "inscripcion":
        return redirect("agregar_jugador_apoderado")
    return render(request, "paginas/panel.html", {
        "perfiles": perfiles,
        "tiene_perfil_jugador": tiene_jugador,
        "tiene_perfil_apoderado": tiene_apoderado,
        "es_administracion": administracion,
        "es_entrenador": entrenador,
        "avisos_panel": avisos_panel,
        "avisos_panel_no_leidos": avisos_panel_no_leidos,
        "alertas_panel_morosidad": alertas_panel_morosidad,
        "avisos_deportivos": avisos_deportivos_panel(usuario) if tiene_apoderado else [],
    })


@login_required
@require_GET
def panel_jugador(request):
    return redirect("perfil_jugador")


# =========================================================
# HU-03 · VALIDACIÓN DE FICHAS
# =========================================================
@login_required
@require_GET
def validar_fichas(request):
    if not es_administracion(request.user):
        messages.error(request, "No tienes permiso para revisar solicitudes.")
        return redirect("panel")
    return redirect("solicitudes_administracion")


def _agregar_error_validacion(form, exc):
    if isinstance(exc, IntegrityError):
        form.add_error(None, "No es posible completar la inscripción. Solicita revisión administrativa.")
        return
    if hasattr(exc, "message_dict"):
        for campo, mensajes in exc.message_dict.items():
            destino = campo if campo in form.fields else None

            for mensaje in mensajes:
                form.add_error(destino, mensaje,)
        return

    for mensaje in exc.messages:
        form.add_error(None, mensaje,)


def inscripcion_publica(request):
    """La inscripción de jugadores solo puede comenzar desde un flujo autenticado."""
    if not request.user.is_authenticated:
        return redirect("registro_publico")

    if hasattr(request.user, "apoderado"):
        return redirect("agregar_jugador_apoderado")
    if hasattr(request.user, "jugador"):
        return redirect("perfil_jugador")

    messages.info(
        request,
        "Para inscribir un jugador, primero debes completar el registro correspondiente a tu cuenta.",
    )
    return redirect("panel")

def inscripcion_exito(request):
    solicitud_id = request.session.pop("ultima_solicitud_id",None,)

    return render(
        request,
        "usuarios/inscripcion_exito.html",
        {
            "solicitud_id": solicitud_id,
        },
    )


@login_required
def agregar_jugador_apoderado(request):
    try:
        apoderado = request.user.apoderado
    except Apoderado.DoesNotExist:
        messages.error(
            request,
            "Necesitas un perfil de apoderado para agregar jugadores.",
        )
        return redirect("panel")

    if request.method == "POST":
        form = InscripcionJugadorForm(
            request.POST,
            apoderado_existente=apoderado,
        )

        if form.is_valid():
            try:
                inscribir_jugador(
                    datos=form.cleaned_data,
                    solicitante=request.user,
                    apoderado_existente=apoderado,
                )
            except (ValidationError, IntegrityError) as exc:
                _agregar_error_validacion(form, exc)
            else:
                messages.success(
                    request,
                    "La solicitud fue enviada correctamente.",
                )
                return redirect("panel")
    else:
        form = InscripcionJugadorForm(
            apoderado_existente=apoderado,
        )

    return render(
        request,
        "usuarios/inscripcion_form.html",
        {
            "form": form,
            "modo_apoderado": True,
        },
    )


AVISO_RECHAZO_SIN_CORREO = (
    "Solicitud rechazada, pero no se pudo notificar: no hay un correo válido "
    "del apoderado o del jugador. Avísale por otro medio (teléfono o WhatsApp)."
)


def _mensaje_rechazo(request, solicitud):
    """Éxito si se notificó por correo; advertencia si no había a quién notificar."""
    if getattr(solicitud, "notificacion_enviada", True):
        messages.success(request, "Solicitud rechazada. Se envió el motivo por correo.")
    else:
        messages.warning(request, AVISO_RECHAZO_SIN_CORREO)


@user_passes_test(
    es_administracion,
    login_url="login",
)
def solicitudes_administracion(request):
    estado = request.GET.get("estado", "").strip()

    solicitudes = (
        SolicitudInscripcion.objects
        .select_related(
            "jugador",
            "jugador__categoria_actual",
            "revisado_por",
        )
        .order_by("-fecha_solicitud")
    )

    estados_validos = {
        valor
        for valor, _ in SolicitudInscripcion.Estado.choices
    }

    if estado in estados_validos:
        solicitudes = solicitudes.filter(
            estado=estado
        )

    # Búsqueda por nombre, apellido o RUT (con o sin puntos y guion)
    texto = request.GET.get("q", "").strip()[:100]
    if texto:
        # El RUT se guarda como 12345678-9: se acepta con o sin puntos y guion
        rut = texto.replace(".", "").replace(" ", "").upper()
        if "-" not in rut and len(rut) > 1:
            rut = f"{rut[:-1]}-{rut[-1]}"
        solicitudes = solicitudes.filter(
            Q(jugador__nombres__icontains=texto)
            | Q(jugador__apellidos__icontains=texto)
            | Q(jugador__rut__icontains=texto)
            | Q(jugador__rut__icontains=texto.replace(".", ""))
            | Q(jugador__rut__iexact=rut)
        )

    # 20 solicitudes por página, conservando los filtros en los enlaces
    pagina = Paginator(solicitudes, 20).get_page(request.GET.get("pagina"))
    parametros = request.GET.copy()
    parametros.pop("pagina", None)

    return render(
        request,
        "usuarios/solicitudes_lista.html",
        {
            "solicitudes": pagina.object_list,
            "pagina": pagina,
            "parametros": parametros.urlencode(),
            "texto": texto,
            "hay_filtros": bool(estado or texto),
            "estado_actual": estado,
            "estados": SolicitudInscripcion.Estado.choices,
        },
    )


@user_passes_test(es_administracion, login_url="login",)
def solicitud_detalle(request, pk):
    solicitud = get_object_or_404(
        SolicitudInscripcion.objects
        .select_related(
            "jugador",
            "jugador__categoria_actual",
            "solicitante",
            "revisado_por",
        )
        .prefetch_related(
            "jugador__vinculos_apoderados__apoderado",
            "jugador__alertas_salud",
        ),
        pk=pk,
    )

    rechazo_form = RechazoSolicitudForm(use_required_attribute=False)

    return render(
        request,
        "usuarios/solicitud_detalle.html",
        {
            "solicitud": solicitud,
            "rechazo_form": rechazo_form,
        },
    )


@require_POST
@user_passes_test(es_administracion, login_url="login",)
def solicitud_iniciar_revision(request, pk):
    solicitud = get_object_or_404(
        SolicitudInscripcion,
        pk=pk,
    )

    try:
        marcar_solicitud_en_revision(solicitud=solicitud, usuario=request.user)
    except ValidationError as exc:
        messages.error(
            request,
            " ".join(exc.messages),
        )
    else:
        messages.success(request, "La solicitud pasó a revisión.",)

    return redirect(
        "solicitud_detalle",
        pk=pk,
    )


@require_POST
@user_passes_test(es_administracion, login_url="login",)
def solicitud_aprobar(request, pk):
    # Resuelve la solicitud desde el formulario único de RF-004.
    # La ruta antigua se conserva: POST heredados sin decision siguen aprobando.
    if request.method != "POST":
        return redirect("solicitud_detalle", pk=pk)

    solicitud = get_object_or_404(
        SolicitudInscripcion,
        pk=pk,
    )
    decision = (request.POST.get("decision") or "").strip().upper()

    if decision == "RECHAZAR":
        form = RechazoSolicitudForm(request.POST)
        if not form.is_valid():
            messages.error(
                request,
                "Debe indicar un motivo válido para rechazar la solicitud.",
            )
            return redirect("solicitud_detalle", pk=pk)

        try:
            rechazada = rechazar_solicitud_inscripcion(
                solicitud=solicitud,
                usuario=request.user,
                motivo=form.cleaned_data["motivo"],
            )
        except ValidationError as exc:
            messages.error(request, " ".join(exc.messages))
        else:
            _mensaje_rechazo(request, rechazada)
        return redirect("solicitud_detalle", pk=pk)

    if decision != "APROBAR":
        messages.error(request, "Selecciona si deseas aprobar o rechazar la solicitud.")
        return redirect("solicitud_detalle", pk=pk)

    try:
        aprobar_solicitud_inscripcion(
            solicitud=solicitud,
            usuario=request.user,
            request=request,
        )
    except IntegrityError:
        messages.error(
            request,
            "No fue posible preparar la cuenta. Solicita revisión de identidad.",
        )
    except ValidationError as exc:
        messages.error(request, " ".join(exc.messages))
    else:
        messages.success(request, "Solicitud aprobada correctamente.")

    return redirect("solicitud_detalle", pk=pk)



@require_POST
@user_passes_test(es_administracion, login_url="login",)
def solicitud_rechazar(request, pk):
    solicitud = get_object_or_404(
        SolicitudInscripcion,
        pk=pk,
    )

    form = RechazoSolicitudForm(
        request.POST
    )

    if form.is_valid():
        try:
            rechazada = rechazar_solicitud_inscripcion(
                solicitud=solicitud,
                usuario=request.user,
                motivo=form.cleaned_data["motivo"],
            )
        except ValidationError as exc:
            messages.error(
                request,
                " ".join(exc.messages),
            )
        else:
            _mensaje_rechazo(request, rechazada)
    else:
        messages.error(
            request,
            "Debe indicar un motivo válido para rechazar.",
        )

    return redirect(
        "solicitud_detalle",
        pk=pk,
    )


def registro_publico(request):
    """Página de entrada para elegir el tipo de registro público."""
    if request.user.is_authenticated:
        return redirect("panel")
    return render(request, "registration/registro_publico.html")


def registro_jugador_adulto(request):
    """Inscripción y creación de cuenta para un jugador adulto."""
    if request.user.is_authenticated:
        return redirect("panel")

    if request.method == "POST":
        form = RegistroJugadorAdultoForm(request.POST)
        if form.is_valid():
            try:
                registrar_solicitud_jugador_adulto(datos=form.cleaned_data)
            except (ValidationError, IntegrityError) as exc:
                _agregar_error_validacion(form, exc)
            else:
                return redirect("registro_jugador_adulto_enviado")
    else:
        form = RegistroJugadorAdultoForm()

    return render(
        request,
        "registration/registro_jugador_adulto.html",
        {"form": form},
    )


def registro_apoderado(request):
    if request.user.is_authenticated:
        return redirect("panel")

    if request.method == "POST":
        form = RegistroApoderadoForm(request.POST)
        if form.is_valid():
            try:
                registrar_cuenta_apoderado(
                    datos=form.cleaned_data,
                    request=request,
                )
            except (ValidationError, IntegrityError) as exc:
                _agregar_error_validacion(form, exc)
            else:
                return redirect("activacion_enviada")
    else:
        form = RegistroApoderadoForm()

    return render(
        request,
        "registration/registro_apoderado.html",
        {"form": form},
    )


def informar_envio_activacion_administrativa(request, resultado, *, institucional=False):
    if resultado == ResultadoEnvioActivacion.ACEPTADO:
        messages.success(request, "El correo de activación fue aceptado para envío.")
    elif resultado == ResultadoEnvioActivacion.FALLO:
        registro = "La cuenta se conservó." if institucional else "La ficha y la cuenta se conservaron."
        messages.warning(request, f"No se pudo enviar el correo. {registro} Puedes reintentar luego de cinco minutos.")
    elif resultado == ResultadoEnvioActivacion.EN_ESPERA:
        messages.info(request, "Ya hubo un intento reciente. Espera cinco minutos desde ese intento para reenviar.")
    elif institucional:
        messages.warning(request, "El alta institucional requiere revisión. Comprueba el rol, los permisos y el correo registrado.")
    else:
        messages.warning(request, "No se envió el correo. Revisa que la cuenta esté pendiente y que su identidad y correo coincidan con los de la ficha.")


def activar_cuenta(request):
    if request.method == "POST":
        form = SolicitudActivacionForm(request.POST)
        if form.is_valid():
            solicitar_activacion(
                rut=form.cleaned_data["rut"],
                correo=form.cleaned_data["email"],
                request=request,
            )
            return redirect("activacion_enviada")
    else:
        form = SolicitudActivacionForm()
    return render(request, "registration/activacion_solicitud.html", {"form": form})


class ConfirmarActivacionView(PasswordResetConfirmView):
    template_name = "registration/activacion_confirmar.html"
    token_generator = activacion_token_generator

    def get_user(self, uidb64):
        cuenta = super().get_user(uidb64)
        return cuenta if cuenta_puede_activarse(cuenta) else None

    def form_valid(self, form):
        try:
            completar_activacion(
                cuenta=self.user, formulario=form,
                token=self.request.session.get(INTERNAL_RESET_SESSION_TOKEN),
            )
        except ValidationError:
            self.validlink = False
            return self.render_to_response(self.get_context_data())
        self.request.session.pop(INTERNAL_RESET_SESSION_TOKEN, None)
        return redirect("activacion_completa")


class ConfirmarRecuperacionView(PasswordResetConfirmView):
    def get_user(self, uidb64):
        cuenta = super().get_user(uidb64)
        return cuenta if cuenta_puede_recuperarse(cuenta) else None

    @transaction.atomic
    def form_valid(self, form):
        cuenta = Usuario.objects.select_for_update().get(pk=self.user.pk)
        token = self.request.session.get(INTERNAL_RESET_SESSION_TOKEN)
        if not cuenta_puede_recuperarse(cuenta) or not self.token_generator.check_token(cuenta, token):
            self.validlink = False
            return self.render_to_response(self.get_context_data())
        self.user = cuenta
        form.user = cuenta
        return super().form_valid(form)


@login_required
def perfil_jugador(request):
    try:
        jugador_vinculado = request.user.jugador
    except Jugador.DoesNotExist:
        messages.error(
            request,
            "Tu cuenta no tiene un perfil de jugador asociado.",
        )
        return redirect("panel")

    jugador = (
        Jugador.objects
        .select_related("categoria_actual")
        .prefetch_related(
            Prefetch(
                "alertas_salud",
                queryset=(
                    AlertaSalud.objects
                    .filter(activa=True)
                    .order_by("tipo")
                ),
                to_attr="alertas_activas",
            ),
            Prefetch(
                "historial_categorias",
                queryset=(
                    HistorialCategoria.objects
                    .select_related(
                        "categoria_anterior",
                        "categoria_nueva",
                        "cambiado_por",
                    )
                    .order_by("-fecha")
                ),
                to_attr="historial_categorias_cargado",
            ),
        )
        .get(pk=jugador_vinculado.pk)
    )

    if request.method == "POST":
        telefono_form = TelefonoJugadorForm(
            request.POST,
            instance=jugador,
        )

        if telefono_form.is_valid():
            jugador_actualizado = telefono_form.save(commit=False)
            jugador_actualizado.save(
                update_fields=("telefono", "updated_at"),
            )
            messages.success(
                request,
                "Tu teléfono fue actualizado correctamente.",
            )
            return redirect("perfil_jugador")
    else:
        telefono_form = TelefonoJugadorForm(instance=jugador)

    jugador.asistencia_mes = resumen_asistencia_mes(jugador)

    return render(
        request,
        "usuarios/perfil_jugador.html",
        {
            "jugador": jugador,
            "telefono_form": telefono_form,
        },
    )


@login_required
def perfil_apoderado(request):
    try:
        apoderado = request.user.apoderado
    except Apoderado.DoesNotExist:
        messages.error(
            request,
            "Tu cuenta no tiene un perfil de apoderado asociado.",
        )
        return redirect("panel")

    contacto_form = ContactoApoderadoForm(
        request.POST if request.method == "POST" else None,
        instance=apoderado,
    )
    if request.method == "POST" and contacto_form.is_valid():
        with transaction.atomic():
            jugador = Jugador.objects.select_for_update().filter(usuario=request.user).first()
            usuario = Usuario.objects.select_for_update().get(pk=request.user.pk)
            correo_anterior = usuario.email
            apoderado = contacto_form.save(commit=False)
            apoderado.save(update_fields=["telefono", "email", "updated_at"])
            if "email" in contacto_form.changed_data:
                usuario.email = apoderado.email
                usuario.save(update_fields=["email"])
                if (
                    jugador is not None and correo_anterior
                    and jugador.email.casefold() == correo_anterior.casefold()
                ):
                    jugador.email = usuario.email
                    jugador.save(update_fields=["email"])
        messages.success(request, "Tus datos de contacto fueron actualizados correctamente.")
        return redirect("panel" if request.resolver_match.url_name == "panel" else "perfil_apoderado")

    vinculos = (
        ApoderadoJugador.objects
        .filter(
            apoderado=apoderado,
            activo=True,
        )
        .select_related(
            "jugador",
            "jugador__categoria_actual",
        )
        .prefetch_related(
            Prefetch(
                "jugador__solicitudes_inscripcion",
                queryset=(
                    SolicitudInscripcion.objects
                    .order_by("-fecha_solicitud")
                ),
                to_attr="solicitudes_ordenadas",
            ),
        )
        .order_by(
            "-es_principal",
            "jugador__apellidos",
            "jugador__nombres",
        )
    )

    for vinculo in vinculos:
        vinculo.jugador.asistencia_mes = resumen_asistencia_mes(vinculo.jugador)

    return render(
        request,
        "usuarios/perfil_apoderado.html",
        {
            "apoderado": apoderado,
            "contacto_form": contacto_form,
            "vinculos": vinculos,
        },
    )
