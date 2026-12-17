
from calendar import monthrange
from datetime import date, timedelta

from django.utils import timezone

from .models import (
    Beca, Cuota, NotificacionFinanciera, CorreoFinanzasVerificado,
)

from django.db.models import Count, Exists, F, OuterRef, Q, Sum
from usuarios.models import Jugador, PeriodoInactividad


MESES_IMPAGOS_PARA_BLOQUEO = 2



def jugadores_con_cobertura_mensual(periodo):
    """Anota los períodos de beca e inactividad que usa el cobro mensual."""
    inicio = periodo.replace(day=1)
    fin = periodo.replace(day=monthrange(periodo.year, periodo.month)[1])
    becas = Beca.objects.filter(
        jugador_id=OuterRef("pk"), fecha_inicio__lte=fin, fecha_termino__gte=inicio,
    ).filter(
        Q(estado__in=[Beca.Estado.ACTIVA, Beca.Estado.RENOVADA])
        | Q(estado=Beca.Estado.FINALIZADA, fecha_finalizacion__gt=fin)
        # Cerrar después del término conserva la cobertura del período original,
        # incluso si la decisión se registra en el mismo mes del término.
        | Q(estado=Beca.Estado.FINALIZADA, fecha_finalizacion__gt=F("fecha_termino"))
    )
    inactividades = PeriodoInactividad.objects.filter(
        jugador_id=OuterRef("pk"), fecha_inicio__lte=fin,
    ).filter(Q(fecha_reactivacion__isnull=True) | Q(fecha_reactivacion__gte=inicio))
    return Jugador.objects.annotate(
        tiene_beca_en_periodo=Exists(becas),
        tiene_inactividad_en_periodo=Exists(inactividades),
    )


def jugador_bloqueado_por_morosidad(jugador, fecha=None):
    """
    Retorna True si el jugador no tiene una beca completa vigente
    y acumula dos o más períodos mensuales vencidos e impagos.

    Las becas tienen una duración de seis meses y su vigencia
    se determina mediante los registros de Tesorería.
    """
    if fecha is None:
        fecha = timezone.localdate()

    # Comprobar si el jugador tiene alguna beca vigente.
    becas = Beca.objects.filter(
        jugador=jugador
    ).only(
        "fecha_inicio",
        "fecha_termino",
        "fecha_finalizacion",
        "estado",
    )

    if any(beca.vigente_en(fecha) for beca in becas):
        return False

    # Buscar cuotas vencidas que continúan pendientes.
    cuotas_vencidas = Cuota.objects.filter(
        jugador=jugador,
        estado=Cuota.Estado.PENDIENTE,
        fecha_vencimiento__lt=fecha,
    ).order_by("periodo")

    periodos_impagos = set()

    for cuota in cuotas_vencidas:
        periodos_impagos.add(cuota.periodo)

        if len(periodos_impagos) >= MESES_IMPAGOS_PARA_BLOQUEO:
            return True

    return False


def obtener_resumen_morosidad(fecha=None, jugadores=None):
    """
    Obtiene los jugadores con dos o más períodos vencidos e impagos,
    excluyendo a quienes tienen una beca completa vigente.
    """
    if fecha is None:
        fecha = timezone.localdate()

    # Agrupar las cuotas vencidas por jugador.
    cuotas = Cuota.objects.filter(estado=Cuota.Estado.PENDIENTE, fecha_vencimiento__lt=fecha)
    if jugadores is not None:
        cuotas = cuotas.filter(jugador_id__in=jugadores)
    resumenes = list(
        cuotas
        .values("jugador_id")
        .annotate(
            meses_impagos=Count("periodo", distinct=True),
            deuda_vencida=Sum("monto"),
        )
        .filter(
            meses_impagos__gte=MESES_IMPAGOS_PARA_BLOQUEO
        )
        .order_by("-meses_impagos", "-deuda_vencida")
    )

    if not resumenes:
        return []

    # Identificar las becas que realmente están vigentes.
    becas_candidatas = Beca.objects.filter(
        fecha_inicio__lte=fecha,
        fecha_termino__gte=fecha,
    ).only(
        "jugador_id",
        "fecha_inicio",
        "fecha_termino",
        "fecha_finalizacion",
        "estado",
    )

    jugadores_con_beca = {
        beca.jugador_id
        for beca in becas_candidatas
        if beca.vigente_en(fecha)
    }

    # Excluir jugadores con beca completa vigente.
    resumenes = [
        registro
        for registro in resumenes
        if registro["jugador_id"] not in jugadores_con_beca
    ]

    if not resumenes:
        return []

    # Recuperar los datos de los jugadores en una consulta.
    jugadores = Jugador.objects.filter(
        pk__in=[registro["jugador_id"] for registro in resumenes]
    ).select_related("categoria_actual").in_bulk()

    return [
        {
            "jugador": jugadores[registro["jugador_id"]],
            "meses_impagos": registro["meses_impagos"],
            "deuda_vencida": registro["deuda_vencida"],
        }
        for registro in resumenes
        if registro["jugador_id"] in jugadores
    ]

# ---------------------------------------------------------------------------
# Notificaciones de cuotas y cobranza por correo electrónico
# ---------------------------------------------------------------------------
from django.conf import settings
from django.core.mail import send_mail
from usuarios.models import ApoderadoJugador


def obtener_destinatario_email_finanzas(jugador, usuario_destinatario=None):
    """Obtiene el correo vigente de la cuenta autorizada, sin cambiar su prioridad."""
    usuario = usuario_destinatario
    perfil_apoderado = None

    if usuario is not None:
        if not usuario.is_active:
            return None, ""
        perfil_apoderado = getattr(usuario, "apoderado", None)
    else:
        edad = getattr(jugador, "edad", None)
        if edad is None:
            return None, ""
        if edad >= 18:
            usuario = getattr(jugador, "usuario", None)
            if usuario is None or not usuario.is_active:
                return None, ""
        else:
            vinculo = (
                ApoderadoJugador.objects.select_related("apoderado__usuario")
                .filter(
                    jugador=jugador,
                    activo=True,
                    puede_gestionar=True,
                    apoderado__usuario__is_active=True,
                )
                .order_by("-es_principal", "pk")
                .first()
            )
            if vinculo:
                perfil_apoderado = vinculo.apoderado
                usuario = vinculo.apoderado.usuario

    if usuario is None:
        return None, ""

    correo = (getattr(usuario, "email", "") or "").strip().lower()
    if not correo:
        if perfil_apoderado is None:
            perfil_apoderado = getattr(usuario, "apoderado", None)
        correo = (getattr(perfil_apoderado, "email", "") or "").strip().lower()
    if not correo and getattr(jugador, "edad", None) is not None and jugador.edad >= 18:
        correo = (getattr(jugador, "email", "") or "").strip().lower()

    return usuario, correo


def _intentar_envio_notificacion_financiera(notificacion):
    """Envía una notificación verificada y aplica límites de reintentos."""
    backend_configurado = (
        getattr(settings, "MAILERS", {})
        .get("default", {})
        .get("BACKEND", "")
        .lower()
    )
    if notificacion.estado in (
        NotificacionFinanciera.Estado.ENVIADO,
        NotificacionFinanciera.Estado.REINTENTOS_AGOTADOS,
    ):
        return notificacion

    if (
        notificacion.estado == NotificacionFinanciera.Estado.MODO_CONSOLA
        and "console" in backend_configurado
    ):
        return notificacion

    usuario, correo = obtener_destinatario_email_finanzas(
        notificacion.jugador,
        notificacion.usuario_destinatario,
    )
    notificacion.usuario_destinatario = usuario
    notificacion.destinatario_email = correo

    if not correo:
        notificacion.estado = NotificacionFinanciera.Estado.SIN_DESTINATARIO
        notificacion.error = (
            "No existe un correo electrónico registrado para la cuenta autorizada."
        )
        notificacion.save(update_fields=[
            "usuario_destinatario", "destinatario_email", "estado", "error", "actualizado_en",
        ])
        return notificacion

    verificado = CorreoFinanzasVerificado.objects.filter(
        usuario=usuario, correo__iexact=correo, activo=True,
    ).exists()
    if not verificado:
        notificacion.estado = NotificacionFinanciera.Estado.NO_VERIFICADO
        notificacion.error = (
            "Dirección no verificada por el club. No se envió ningún correo. "
            "Administración debe confirmar la dirección antes de habilitarla."
        )
        notificacion.save(update_fields=[
            "usuario_destinatario", "destinatario_email", "estado", "error", "actualizado_en",
        ])
        return notificacion

    ahora = timezone.now()
    if notificacion.estado == NotificacionFinanciera.Estado.ERROR:
        if notificacion.intentos >= 5:
            notificacion.estado = NotificacionFinanciera.Estado.REINTENTOS_AGOTADOS
            notificacion.error = (
                "Se alcanzó el máximo de cinco intentos automáticos. "
                "Tesorería debe revisar la dirección y el error SMTP."
            )
            notificacion.save(update_fields=["estado", "error", "actualizado_en"])
            return notificacion
        if notificacion.fecha_ultimo_intento:
            espera_horas = min(24 * (2 ** max(notificacion.intentos - 1, 0)), 168)
            if ahora - notificacion.fecha_ultimo_intento < timedelta(hours=espera_horas):
                return notificacion

    notificacion.intentos += 1
    notificacion.fecha_ultimo_intento = ahora
    notificacion.error = ""
    try:
        cantidad = send_mail(
            subject=notificacion.asunto,
            message=notificacion.contenido,
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=[correo],
            fail_silently=False,
        )
        if cantidad != 1:
            raise RuntimeError("El servidor de correo no confirmó la aceptación del mensaje.")
    except Exception as exc:  # El fallo del correo no debe anular la cuota/aviso.
        notificacion.estado = NotificacionFinanciera.Estado.ERROR
        notificacion.error = str(exc)[:2000]
        notificacion.fecha_envio = None
    else:
        if "console" in backend_configurado:
            notificacion.estado = NotificacionFinanciera.Estado.MODO_CONSOLA
            notificacion.fecha_envio = None
            notificacion.error = (
                "El mensaje se mostró en la consola de desarrollo, pero no se entregó por email."
            )
        else:
            # Aceptación SMTP no equivale a confirmación de entrega en bandeja.
            notificacion.estado = NotificacionFinanciera.Estado.ENVIADO
            notificacion.fecha_envio = timezone.now()
            notificacion.error = ""

    notificacion.save(update_fields=[
        "usuario_destinatario", "destinatario_email", "estado", "intentos",
        "fecha_ultimo_intento", "fecha_envio", "error", "actualizado_en",
    ])
    return notificacion


def _crear_y_enviar_notificacion_financiera(
    *, clave_unica, tipo, jugador, asunto, contenido,
    cuota=None, aviso_cobranza=None, usuario_destinatario=None,
):
    """Registra un evento una sola vez y envía/reintenta su correo."""
    usuario, correo = obtener_destinatario_email_finanzas(
        jugador,
        usuario_destinatario,
    )
    notificacion, creada = NotificacionFinanciera.objects.get_or_create(
        clave_unica=clave_unica,
        defaults={
            "tipo": tipo,
            "jugador": jugador,
            "cuota": cuota,
            "aviso_cobranza": aviso_cobranza,
            "usuario_destinatario": usuario,
            "destinatario_email": correo,
            "asunto": asunto,
            "contenido": contenido,
        },
    )
    if not creada and notificacion.estado != NotificacionFinanciera.Estado.ENVIADO:
        notificacion.tipo = tipo
        notificacion.jugador = jugador
        notificacion.cuota = cuota
        notificacion.aviso_cobranza = aviso_cobranza
        notificacion.usuario_destinatario = usuario
        notificacion.destinatario_email = correo
        notificacion.asunto = asunto
        notificacion.contenido = contenido
        notificacion.save(update_fields=[
            "tipo", "jugador", "cuota", "aviso_cobranza", "usuario_destinatario",
            "destinatario_email", "asunto", "contenido", "actualizado_en",
        ])
    return _intentar_envio_notificacion_financiera(notificacion)


def enviar_email_nueva_cuota(cuota):
    jugador = cuota.jugador
    asunto = f"Nueva cuota mensual · {cuota.periodo:%m/%Y} · Ayllu Basket"
    contenido = (
        f"Hola,\n\nSe ha registrado una nueva cuota para "
        f"{jugador.nombres} {jugador.apellidos}.\n\n"
        f"Concepto: {cuota.concepto}\n"
        f"Período: {cuota.periodo:%m/%Y}\n"
        f"Monto: ${cuota.monto:,.0f} CLP\n"
        f"Fecha de vencimiento: {cuota.fecha_vencimiento:%d/%m/%Y}\n\n"
        "Puedes consultar el detalle y los medios de pago ingresando a "
        "Ayllu Basket, en la sección Mis cuotas.\n\n"
        "Este correo es informativo y no confirma un pago.\n"
        "Club Deportivo Ayllu Basket"
    )
    return _crear_y_enviar_notificacion_financiera(
        clave_unica=f"cuota:{cuota.pk}:nueva",
        tipo=NotificacionFinanciera.Tipo.NUEVA_CUOTA,
        jugador=jugador,
        cuota=cuota,
        asunto=asunto,
        contenido=contenido,
    )


def enviar_email_aviso_cobranza(aviso):
    jugador = aviso.jugador
    asunto = f"Aviso de Tesorería · {jugador.nombres} {jugador.apellidos} · Ayllu Basket"
    detalle = aviso.detalle.strip() or "Sin detalle adicional."
    contenido = (
        f"Hola,\n\nTesorería registró un aviso de cobranza relacionado con "
        f"{jugador.nombres} {jugador.apellidos}.\n\n"
        f"Fecha del contacto: {aviso.fecha_aviso:%d/%m/%Y}\n"
        f"Medio registrado: {aviso.medio}\n"
        f"Detalle: {detalle}\n\n"
        "El aviso también está disponible dentro de Ayllu Basket, en "
        "Mis cuotas. Este correo no registra ni confirma un pago.\n\n"
        "Club Deportivo Ayllu Basket"
    )
    return _crear_y_enviar_notificacion_financiera(
        clave_unica=f"aviso:{aviso.pk}:cobranza",
        tipo=NotificacionFinanciera.Tipo.AVISO_COBRANZA,
        jugador=jugador,
        aviso_cobranza=aviso,
        usuario_destinatario=aviso.usuario_destinatario,
        asunto=asunto,
        contenido=contenido,
    )


def enviar_email_recordatorio_cuota(cuota, tipo):
    jugador = cuota.jugador
    if tipo == NotificacionFinanciera.Tipo.RECORDATORIO_PREVIO:
        asunto = f"Recordatorio de pago · vence {cuota.fecha_vencimiento:%d/%m/%Y}"
        mensaje_estado = "La fecha de vencimiento de esta cuota se aproxima."
        clave = f"cuota:{cuota.pk}:recordatorio-previo"
    else:
        asunto = f"Cuota vencida · Ayllu Basket · {cuota.periodo:%m/%Y}"
        mensaje_estado = "La fecha de vencimiento ya pasó y la cuota continúa pendiente."
        clave = f"cuota:{cuota.pk}:recordatorio-vencido"

    contenido = (
        f"Hola,\n\n{mensaje_estado}\n\n"
        f"Jugador: {jugador.nombres} {jugador.apellidos}\n"
        f"Período: {cuota.periodo:%m/%Y}\n"
        f"Monto: ${cuota.monto:,.0f} CLP\n"
        f"Vencimiento: {cuota.fecha_vencimiento:%d/%m/%Y}\n\n"
        "Consulta el estado y las opciones de pago en Ayllu Basket, "
        "sección Mis cuotas. Si ya pagaste, puedes ignorar este recordatorio "
        "si el pago ya fue registrado por Tesorería.\n\n"
        "Club Deportivo Ayllu Basket"
    )
    return _crear_y_enviar_notificacion_financiera(
        clave_unica=clave,
        tipo=tipo,
        jugador=jugador,
        cuota=cuota,
        asunto=asunto,
        contenido=contenido,
    )


def enviar_email_alerta_morosidad(jugador, meses_impagos, deuda_vencida, periodo_alerta):
    asunto = f"Aviso de morosidad · {jugador.nombres} {jugador.apellidos}"
    contenido = (
        f"Hola,\n\nEl estado de cuenta de {jugador.nombres} "
        f"{jugador.apellidos} registra {meses_impagos} mensualidades vencidas "
        f"e impagas, por un total de ${deuda_vencida:,.0f} CLP.\n\n"
        "Según las reglas del club, al alcanzar dos mensualidades vencidas "
        "sin pagar puede restringirse la inclusión del jugador en nóminas "
        "deportivas. Esto no impide asistir a los entrenamientos. Las becas "
        "completas vigentes están exentas.\n\n"
        "Revisa el detalle en Ayllu Basket, sección Mis cuotas, o contacta a Tesorería.\n\n"
        "Club Deportivo Ayllu Basket"
    )
    return _crear_y_enviar_notificacion_financiera(
        clave_unica=f"morosidad:{jugador.pk}:{periodo_alerta:%Y-%m}",
        tipo=NotificacionFinanciera.Tipo.MOROSIDAD,
        jugador=jugador,
        asunto=asunto,
        contenido=contenido,
    )


def reintentar_emails_finanzas(limite=100):
    """Revisa pendientes, errores y direcciones que aún no se han verificado."""
    estados_reintentables = [
        NotificacionFinanciera.Estado.PENDIENTE,
        NotificacionFinanciera.Estado.ERROR,
        NotificacionFinanciera.Estado.SIN_DESTINATARIO,
        NotificacionFinanciera.Estado.NO_VERIFICADO,
    ]
    backend = (
        getattr(settings, "MAILERS", {})
        .get("default", {})
        .get("BACKEND", "")
        .lower()
    )
    if "console" not in backend:
        estados_reintentables.append(NotificacionFinanciera.Estado.MODO_CONSOLA)

    pendientes = NotificacionFinanciera.objects.filter(
        estado__in=estados_reintentables,
    ).select_related("jugador", "usuario_destinatario").order_by(
        "fecha_ultimo_intento", "creado_en"
    )[:limite]
    enviados = 0
    fallidos = 0
    for notificacion in pendientes:
        estado_anterior = notificacion.estado
        resultado = _intentar_envio_notificacion_financiera(notificacion)
        if (
            estado_anterior != NotificacionFinanciera.Estado.ENVIADO
            and resultado.estado == NotificacionFinanciera.Estado.ENVIADO
        ):
            enviados += 1
        elif resultado.estado == NotificacionFinanciera.Estado.ERROR:
            fallidos += 1
    return enviados, fallidos
