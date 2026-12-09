import logging
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction

from django.db.models import Count, Exists, OuterRef, Prefetch, Q

from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_datetime, parse_date
from urllib.parse import urlencode
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods, require_POST

from usuarios.models import ApoderadoJugador, Jugador

from .models import AvisoCobranza, Beca, Cuota, Pago, NotificacionFinanciera, sumar_meses

from .webpay_service import (
    obtener_transaccion_webpay,
    URL_WEBPAY_INTEGRACION,
)

from datetime import date, timedelta
from .webpay_service import obtener_transaccion_webpay


from django.core.paginator import Paginator
from django.db import IntegrityError
from django.db.models import Sum
from django.db.models.functions import Coalesce

from .forms import MEDIO_CORREO, AvisoCobranzaForm, BecaForm, CuotaForm, PagoManualForm, SeleccionJugadorCobranzaForm

from .permissions import becas_required, tesoreria_required


from io import BytesIO
from xml.sax.saxutils import escape as xml_escape

from django.http import Http404, HttpResponse

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import cm
from reportlab.platypus import (
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)


from .services import (
    MESES_IMPAGOS_PARA_BLOQUEO,
    obtener_resumen_morosidad,
    enviar_email_nueva_cuota,
    enviar_email_aviso_cobranza,
)



logger = logging.getLogger(__name__)


def _agrupar_cuotas_por_jugador(cuotas, fecha=None):
    """Agrupa cuotas por jugador y calcula su estado visual sin modificar la BD."""
    if fecha is None:
        fecha = timezone.localdate()

    grupos = {}
    for cuota in cuotas:
        cuota.esta_vencida = (
            cuota.estado == Cuota.Estado.PENDIENTE
            and cuota.fecha_vencimiento < fecha
        )
        cuota.estado_visual = (
            "VENCIDA" if cuota.esta_vencida else cuota.estado
        )
        cuota.estado_visual_display = (
            "Vencida" if cuota.esta_vencida else cuota.get_estado_display()
        )

        grupo = grupos.get(cuota.jugador_id)
        if grupo is None:
            grupo = {
                "jugador": cuota.jugador,
                "cuotas": [],
                "cuotas_pendientes": [],
                "cuotas_vencidas": [],
                "cuotas_por_vencer": [],
                "total_pendiente": Decimal("0"),
                "total_vencido": Decimal("0"),
                "total_pendiente_por_vencer": Decimal("0"),
            }
            grupos[cuota.jugador_id] = grupo

        grupo["cuotas"].append(cuota)
        if cuota.estado == Cuota.Estado.PENDIENTE:
            grupo["cuotas_pendientes"].append(cuota)
            grupo["total_pendiente"] += cuota.monto
            if cuota.esta_vencida:
                grupo["cuotas_vencidas"].append(cuota)
                grupo["total_vencido"] += cuota.monto
            else:
                grupo["cuotas_por_vencer"].append(cuota)
                grupo["total_pendiente_por_vencer"] += cuota.monto

    def prioridad(cuota):
        if cuota.estado_visual == "VENCIDA":
            return 0
        if cuota.estado_visual == Cuota.Estado.PENDIENTE:
            return 1
        if cuota.estado_visual == Cuota.Estado.PAGADA:
            return 2
        return 3

    resultado = list(grupos.values())
    for grupo in resultado:
        grupo["cuotas"].sort(
            key=lambda cuota: (prioridad(cuota), -cuota.periodo.toordinal())
        )

    resultado.sort(
        key=lambda grupo: (
            min(prioridad(cuota) for cuota in grupo["cuotas"]),
            grupo["jugador"].apellidos.casefold(),
            grupo["jugador"].nombres.casefold(),
        )
    )
    return resultado



def usuario_puede_pagar_cuota(usuario, cuota):
    """Comprueba que el usuario sea el jugador o su apoderado autorizado."""

    if cuota.jugador.usuario_id == usuario.pk:
        return True

    return ApoderadoJugador.objects.filter(
        jugador_id=cuota.jugador_id,
        apoderado__usuario_id=usuario.pk,
        activo=True,
        puede_gestionar=True,
    ).exists()


def obtener_usuario_destinatario_cobranza(jugador):
    """Devuelve la cuenta que debe recibir el aviso según la edad del jugador."""
    edad = jugador.edad
    if edad is None:
        return None

    if edad >= 18:
        usuario = getattr(jugador, "usuario", None)
        return usuario if usuario and usuario.is_active else None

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
    return vinculo.apoderado.usuario if vinculo else None


def nombre_destinatario_cobranza(usuario):
    nombre = usuario.get_full_name().strip()
    if not nombre:
        perfil_apoderado = getattr(usuario, "apoderado", None)
        if perfil_apoderado:
            nombre = f"{perfil_apoderado.nombres} {perfil_apoderado.apellidos}".strip()
    if not nombre:
        perfil_jugador = getattr(usuario, "jugador", None)
        if perfil_jugador:
            nombre = f"{perfil_jugador.nombres} {perfil_jugador.apellidos}".strip()
    return nombre or getattr(usuario, "rut", str(usuario))


def _jugadores_autorizados_para_cuotas(usuario):
    return Jugador.objects.filter(
        Q(usuario_id=usuario.pk)
        | Q(
            vinculos_apoderados__apoderado__usuario_id=usuario.pk,
            vinculos_apoderados__activo=True,
            vinculos_apoderados__puede_gestionar=True,
        )
    ).distinct()


def avisos_cobranza_para_usuario(usuario):
    """Conserva los avisos del destinatario y limita los saldos al acceso vigente."""
    jugadores_autorizados = _jugadores_autorizados_para_cuotas(usuario)
    return (
        AvisoCobranza.objects.filter(usuario_destinatario=usuario)
        .annotate(acceso_cuotas_actuales=Exists(jugadores_autorizados.filter(pk=OuterRef("jugador_id"))))
        .select_related("jugador", "responsable")
        .prefetch_related(
            Prefetch(
                "jugador__cuotas",
                queryset=Cuota.objects.filter(
                    estado=Cuota.Estado.PENDIENTE,
                    jugador__in=jugadores_autorizados,
                ).order_by("-periodo"),
                to_attr="cuotas_pendientes_aviso",
            )
        )
        .order_by("-fecha_aviso", "-pk")
    )


@login_required
@login_required
def mis_cuotas(request):
    """Muestra cuotas autorizadas, resumen de deuda y alertas de morosidad."""
    hoy = timezone.localdate()

    pago_en_curso = Pago.objects.filter(
        cuota_id=OuterRef("pk"),
        estado=Pago.Estado.INICIADO,
    )

    cuotas = (
        Cuota.objects.select_related("jugador")
        .prefetch_related(
            Prefetch(
                "pagos",
                queryset=Pago.objects.filter(
                    estado=Pago.Estado.CONFIRMADO,
                ).order_by(
                    "-fecha_transaccion",
                    "-creado_en",
                ),
                to_attr="pagos_confirmados",
            )
        )
        .filter(jugador__in=_jugadores_autorizados_para_cuotas(request.user))
        .annotate(pago_en_curso=Exists(pago_en_curso))
    )

    # Los importes se calculan sobre todas las cuotas autorizadas, sin depender
    # de los filtros visuales que el usuario aplique más abajo.
    deuda_vencida_total = (
        cuotas.filter(
            estado=Cuota.Estado.PENDIENTE,
            fecha_vencimiento__lt=hoy,
        ).aggregate(total=Sum("monto"))["total"]
        or Decimal("0")
    )
    pendiente_por_vencer_total = (
        cuotas.filter(
            estado=Cuota.Estado.PENDIENTE,
            fecha_vencimiento__gte=hoy,
        ).aggregate(total=Sum("monto"))["total"]
        or Decimal("0")
    )

    # RF-014: lo ya pagado también es parte del estado de cuenta.
    pagos_confirmados = Pago.objects.filter(
        cuota__in=cuotas,
        estado=Pago.Estado.CONFIRMADO,
    )
    pagado_total = pagos_confirmados.aggregate(total=Sum("monto"))["total"] or Decimal("0")
    cantidad_pagadas = cuotas.filter(estado=Cuota.Estado.PAGADA).count()

    cantidad_vencidas = cuotas.filter(
        estado=Cuota.Estado.PENDIENTE,
        fecha_vencimiento__lt=hoy,
    ).count()
    cantidad_por_vencer = cuotas.filter(
        estado=Cuota.Estado.PENDIENTE,
        fecha_vencimiento__gte=hoy,
    ).count()

    jugadores_cuotas = (
        Jugador.objects.filter(pk__in=cuotas.values("jugador_id"))
        .order_by("nombres", "apellidos")
    )
    jugadores_autorizados = set(
        jugadores_cuotas.values_list("pk", flat=True)
    )

    # Se reutiliza el servicio central: conserva el umbral de dos períodos
    # vencidos y la exclusión de jugadores con beca vigente.
    alertas_morosidad = [
        registro
        for registro in obtener_resumen_morosidad(fecha=hoy)
        if registro["jugador"].pk in jugadores_autorizados
    ]

    filtro_jugador = request.GET.get("jugador", "").strip()
    filtro_estado = request.GET.get("estado", "").strip()
    cuotas_autorizadas = cuotas

    if filtro_jugador.isdigit():
        cuotas = cuotas.filter(jugador_id=int(filtro_jugador))
    else:
        filtro_jugador = ""

    estados_validos = set(Cuota.Estado.values) | {"VENCIDA"}
    if filtro_estado not in estados_validos:
        filtro_estado = ""

    if filtro_estado == "VENCIDA":
        cuotas = cuotas.filter(
            estado=Cuota.Estado.PENDIENTE,
            fecha_vencimiento__lt=hoy,
        )
    elif filtro_estado == Cuota.Estado.PENDIENTE:
        cuotas = cuotas.filter(
            estado=Cuota.Estado.PENDIENTE,
            fecha_vencimiento__gte=hoy,
        )
    elif filtro_estado:
        cuotas = cuotas.filter(estado=filtro_estado)

    jugadores_agrupados = _agrupar_cuotas_por_jugador(
        cuotas.order_by(
            "jugador__apellidos",
            "jugador__nombres",
            "-periodo",
        ),
        fecha=hoy,
    )
    # El filtro de estado solo cambia las filas del historial del jugador.
    pendientes = Q(estado=Cuota.Estado.PENDIENTE)
    resumen_historial_por_jugador = {
        resumen["jugador_id"]: resumen
        for resumen in cuotas_autorizadas.filter(
            jugador_id__in=[grupo["jugador"].pk for grupo in jugadores_agrupados]
        ).order_by().values("jugador_id").annotate(
            cantidad=Count("pk"),
            vencidas=Count("pk", filter=pendientes & Q(fecha_vencimiento__lt=hoy)),
            por_vencer=Count("pk", filter=pendientes & Q(fecha_vencimiento__gte=hoy)),
            total_pendiente=Sum("monto", filter=pendientes, default=Decimal("0")),
        )
    }
    for grupo in jugadores_agrupados:
        grupo["resumen"] = resumen_historial_por_jugador[grupo["jugador"].pk]
    pagina_jugadores = Paginator(jugadores_agrupados, 20).get_page(
        request.GET.get("page")
    )

    filtros_query = urlencode(
        {
            clave: valor
            for clave, valor in {
                "jugador": filtro_jugador,
                "estado": filtro_estado,
            }.items()
            if valor
        }
    )

    # RF-012: panel con todas las cuotas por pagar (respetando los filtros),
    # de la más antigua a la más nueva, para pagar una o varias juntas.
    # Agrupadas por jugador y, dentro de cada jugador, de la más antigua a la
    # más nueva.
    cuotas_por_pagar = list(
        cuotas.filter(estado=Cuota.Estado.PENDIENTE).order_by(
            "jugador__nombres",
            "jugador__apellidos",
            "jugador_id",
            "fecha_vencimiento",
            "pk",
        )
    )
    resumen_por_jugador = {}
    for cuota in cuotas_por_pagar:
        cuota.esta_vencida = cuota.fecha_vencimiento < hoy
        cuota.dias_atraso = (hoy - cuota.fecha_vencimiento).days
        resumen = resumen_por_jugador.setdefault(
            cuota.jugador_id, {"cantidad": 0, "total": Decimal("0")}
        )
        resumen["cantidad"] += 1
        resumen["total"] += cuota.monto
    for cuota in cuotas_por_pagar:
        cuota.resumen_jugador = resumen_por_jugador[cuota.jugador_id]
    cuotas_pagables = [c for c in cuotas_por_pagar if not c.pago_en_curso]
    pagina_pendientes = Paginator(cuotas_por_pagar, 10).get_page(
        request.GET.get("pendientes")
    )

    # RF-012: agrupar las cuotas pendientes por jugador antes de paginar.
    # Así, todas las mensualidades de un jugador permanecen juntas en una página.
    grupos_pendientes_por_jugador = {}
    for cuota in cuotas_por_pagar:
        grupo = grupos_pendientes_por_jugador.get(cuota.jugador_id)
        if grupo is None:
            grupo = {
                "jugador": cuota.jugador,
                "cuotas": [],
                "cantidad": 0,
                "total": Decimal("0"),
            }
            grupos_pendientes_por_jugador[cuota.jugador_id] = grupo
        grupo["cuotas"].append(cuota)
        grupo["cantidad"] += 1
        grupo["total"] += cuota.monto

    grupos_pendientes = list(grupos_pendientes_por_jugador.values())
    pagina_grupos_pendientes = Paginator(grupos_pendientes, 10).get_page(
        request.GET.get("pendientes")
    )

    # Se conserva el contexto "cuotas" y el listado completo de grupos para no
    # romper pruebas ni consumidores existentes. La plantilla utiliza la página.
    return render(
        request,
        "finanzas/mis_cuotas.html",
        {
            "hoy": hoy,
            "cuotas": cuotas,
            "jugadores_agrupados": jugadores_agrupados,
            "pagina_jugadores": pagina_jugadores,
            "jugadores_cuotas": jugadores_cuotas,
            "estados_cuota": [("VENCIDA", "Vencida"), *Cuota.Estado.choices],
            "filtro_jugador": filtro_jugador,
            "filtro_estado": filtro_estado,
            "filtros_query": filtros_query,
            "hay_filtros": bool(filtro_jugador or filtro_estado),
            "deuda_vencida_total": deuda_vencida_total,
            "pagado_total": pagado_total,
            "cantidad_pagadas": cantidad_pagadas,
            "pendiente_por_vencer_total": pendiente_por_vencer_total,
            "alertas_morosidad": alertas_morosidad,
            "pagina_pendientes": pagina_pendientes,
            "pagina_grupos_pendientes": pagina_grupos_pendientes,
            "cuotas_pagables": cuotas_pagables,
            "total_pagable": sum(
                (c.monto for c in cuotas_pagables), Decimal("0")
            ),
            "cantidad_vencidas": cantidad_vencidas,
            "cantidad_por_vencer": cantidad_por_vencer,
            "maximo_cuotas_por_pago": MAXIMO_CUOTAS_POR_PAGO,
        },
    )




@login_required
def historial_avisos_cobranza(request):
    """Agrupa el historial de avisos por jugador y pagina por alumno."""
    todos_los_avisos = avisos_cobranza_para_usuario(request.user)
    avisos_cobranza_total = todos_los_avisos.count()
    avisos_cobranza_no_leidos = todos_los_avisos.filter(
        fecha_lectura__isnull=True
    ).count()

    grupos_por_jugador = {}
    for aviso in todos_los_avisos:
        grupo = grupos_por_jugador.setdefault(
            aviso.jugador_id,
            {
                "jugador": aviso.jugador,
                "avisos": [],
                "acceso_cuotas_actuales": aviso.acceso_cuotas_actuales,
            },
        )
        grupo["avisos"].append(aviso)

    grupos_avisos = list(grupos_por_jugador.values())
    for grupo in grupos_avisos:
        grupo["total"] = len(grupo["avisos"])
        grupo["no_leidos"] = sum(
            1 for aviso in grupo["avisos"] if aviso.fecha_lectura is None
        )
        grupo["fecha_reciente"] = grupo["avisos"][0].fecha_aviso

    pagina_jugadores = Paginator(grupos_avisos, 10).get_page(
        request.GET.get("page")
    )

    return render(
        request,
        "finanzas/historial_avisos_cobranza.html",
        {
            "pagina_jugadores": pagina_jugadores,
            "avisos_cobranza_total": avisos_cobranza_total,
            "avisos_cobranza_no_leidos": avisos_cobranza_no_leidos,
        },
    )




@login_required
@require_POST
def marcar_aviso_cobranza_leido(request, aviso_id):
    """Marca como leído un aviso dirigido exclusivamente al usuario autenticado."""
    aviso = get_object_or_404(
        AvisoCobranza,
        pk=aviso_id,
        usuario_destinatario=request.user,
    )
    if aviso.fecha_lectura is None:
        AvisoCobranza.objects.filter(
            pk=aviso.pk,
            usuario_destinatario=request.user,
            fecha_lectura__isnull=True,
        ).update(fecha_lectura=timezone.now())
    messages.success(request, "Aviso marcado como leído.")

    if request.POST.get("volver_a_historial") == "1":
        try:
            numero_pagina = max(1, int(request.POST.get("pagina_regreso", "1")))
        except (TypeError, ValueError):
            numero_pagina = 1
        return redirect(
            f"{reverse('finanzas:historial_avisos_cobranza')}?page={numero_pagina}"
        )

    return redirect("finanzas:mis_cuotas")



@login_required
def comprobante_pago(request, pago_id):
    """Muestra el comprobante de un pago confirmado y autorizado."""

    pagos_autorizados = (
        Pago.objects.filter(
            estado=Pago.Estado.CONFIRMADO,
        )
        .filter(cuota__jugador__in=_jugadores_autorizados_para_cuotas(request.user))
        .select_related("cuota", "cuota__jugador", "usuario")
    )

    pago = get_object_or_404(
        pagos_autorizados,
        pk=pago_id,
    )

    principal_id = pago.pago_principal_id or pago.pk
    grupo_autorizado = list(
        pagos_autorizados.filter(Q(pk=principal_id) | Q(pago_principal_id=principal_id)).order_by("pk")
    )
    return render(
        request,
        "finanzas/comprobante_pago.html",
        {"pago": pago, **_contexto_grupo(grupo_autorizado)},
    )


@login_required
def descargar_comprobante_pdf(request, pago_id):
    """Genera y descarga el PDF de un pago confirmado y autorizado."""

    pagos_autorizados = (
        Pago.objects.filter(
            estado=Pago.Estado.CONFIRMADO,
        )
        .filter(cuota__jugador__in=_jugadores_autorizados_para_cuotas(request.user))
        .select_related("cuota", "cuota__jugador")
    )

    pago = get_object_or_404(
        pagos_autorizados,
        pk=pago_id,
    )

    buffer = BytesIO()

    documento = SimpleDocTemplate(
        buffer,
        pagesize=letter,
        rightMargin=2 * cm,
        leftMargin=2 * cm,
        topMargin=2 * cm,
        bottomMargin=2 * cm,
        title="Comprobante de pago - Ayllu Basket",
        author="Club Deportivo Ayllu Basket",
    )

    estilos = getSampleStyleSheet()

    estilo_titulo = ParagraphStyle(
        "TituloAyllu",
        parent=estilos["Title"],
        fontName="Helvetica-Bold",
        fontSize=20,
        leading=24,
        textColor=colors.HexColor("#E8552A"),
        alignment=TA_CENTER,
        spaceAfter=6,
    )

    estilo_subtitulo = ParagraphStyle(
        "SubtituloAyllu",
        parent=estilos["Normal"],
        fontSize=11,
        alignment=TA_CENTER,
        spaceAfter=18,
    )

    estilo_seccion = ParagraphStyle(
        "SeccionAyllu",
        parent=estilos["Heading2"],
        fontSize=12,
        leading=16,
        textColor=colors.HexColor("#E8552A"),
        spaceBefore=14,
        spaceAfter=8,
    )

    estilo_texto = ParagraphStyle(
        "TextoAyllu",
        parent=estilos["BodyText"],
        fontName="Helvetica",
        fontSize=10,
        leading=14,
    )

    def celda(valor, negrita=False):
        texto = xml_escape(
            str(valor) if valor not in (None, "") else "No registrado"
        )
        if negrita:
            texto = f"<b>{texto}</b>"
        return Paragraph(texto, estilo_texto)

    def crear_tabla(datos):
        tabla = Table(
            [
                [celda(etiqueta, True), celda(valor)]
                for etiqueta, valor in datos
            ],
            colWidths=[5 * cm, 12.5 * cm],
            hAlign="LEFT",
        )

        tabla.setStyle(
            TableStyle(
                [
                    (
                        "BACKGROUND",
                        (0, 0),
                        (0, -1),
                        colors.HexColor("#F4F4F4"),
                    ),
                    (
                        "LINEBELOW",
                        (0, 0),
                        (-1, -1),
                        0.4,
                        colors.HexColor("#DDDDDD"),
                    ),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("LEFTPADDING", (0, 0), (-1, -1), 8),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 8),
                    ("TOPPADDING", (0, 0), (-1, -1), 8),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
                ]
            )
        )
        return tabla

    fecha_pago = pago.fecha_transaccion or pago.creado_en
    fecha_local = timezone.localtime(fecha_pago)
    monto = f"${pago.monto:,.0f}".replace(",", ".")

    historia = [
        Paragraph("AYLLU BASKET", estilo_titulo),
        Paragraph("COMPROBANTE INTERNO DE PAGO", estilo_subtitulo),
        Paragraph(
            "<b>Estado del pago:</b> Confirmado",
            estilo_texto,
        ),
        Spacer(1, 0.4 * cm),
        Paragraph("Datos del pago", estilo_seccion),
        crear_tabla(
            [
                ("Folio interno", pago.orden_compra),
                (
                    "Fecha del pago",
                    fecha_local.strftime("%d/%m/%Y %H:%M"),
                ),
                ("Medio de pago", pago.get_medio_pago_display()),
                ("Monto pagado", monto),
            ]
        ),
        Paragraph("Datos del jugador y la cuota", estilo_seccion),
        crear_tabla(
            [
                (
                    "Jugador",
                    f"{pago.cuota.jugador.nombres} "
                    f"{pago.cuota.jugador.apellidos}",
                ),
                ("Concepto", pago.cuota.concepto or "Mensualidad"),
                (
                    "Período pagado",
                    pago.cuota.periodo.strftime("%m/%Y"),
                ),
                (
                    "Estado de la cuota",
                    pago.cuota.get_estado_display(),
                ),
                ("Referencia", pago.referencia),
                ("Tipo de pago", pago.detalle_tarjeta),
                ("Código de autorización", pago.codigo_autorizacion),
            ]
        ),
        Spacer(1, 0.7 * cm),
        Paragraph(
            "Documento interno generado por el sistema de gestión "
            "del Club Deportivo Ayllu Basket a partir del registro "
            "de un pago confirmado. No sustituye un comprobante "
            "tributario ni el comprobante original del proveedor de pago.",
            estilos["Italic"],
        ),
    ]

    documento.build(historia)
    contenido_pdf = buffer.getvalue()
    buffer.close()

    respuesta = HttpResponse(
        contenido_pdf,
        content_type="application/pdf",
    )
    respuesta["Content-Disposition"] = (
        f'attachment; filename="comprobante_ayllu_pago_{pago.pk}.pdf"'
    )
    respuesta["X-Content-Type-Options"] = "nosniff"

    return respuesta



MINUTOS_INTENTO_SIN_TOKEN = 5


def liberar_intentos_sin_token(cuota):
    """
    Un intento INICIADO sin token nunca llegó al formulario de Webpay, así que
    con él no se pudo cobrar (por ejemplo, si el servidor se detuvo a mitad).
    Pasados unos minutos se marca EXPIRADO para no dejar la cuota trabada:
    se puede volver a pagar o registrar un pago externo.
    """
    limite = timezone.now() - timedelta(minutes=MINUTOS_INTENTO_SIN_TOKEN)
    return Pago.objects.filter(
        cuota=cuota,
        estado=Pago.Estado.INICIADO,
        token_ws="",
        creado_en__lt=limite,
    ).update(estado=Pago.Estado.EXPIRADO, actualizado_en=timezone.now())


MAXIMO_CUOTAS_POR_PAGO = 24


def _contexto_grupo(grupo):
    """Datos para mostrar en el resultado un pago de varias cuotas."""
    if len(grupo) <= 1:
        return {}
    return {
        "pagos_grupo": grupo,
        "monto_total": sum((item.monto for item in grupo), Decimal("0")),
    }


def _crear_transaccion_webpay(request, pagos):
    """
    Solicita a Webpay una transacción por el total de los pagos indicados.

    El primer pago es el principal: su orden de compra y su sesión son las que
    viajan a Webpay. Todos los pagos guardan el mismo token para que ninguno
    se considere un intento abandonado. Devuelve (url, token) o None si falla.
    """
    principal = pagos[0]
    total = sum((item.monto for item in pagos), Decimal("0"))
    url_retorno = request.build_absolute_uri(
        reverse("finanzas:retorno_webpay")
    )

    try:
        respuesta = obtener_transaccion_webpay().create(
            principal.orden_compra,
            principal.session_id,
            int(total),
            url_retorno,
        )
        token_ws = respuesta.get("token")
        webpay_url = respuesta.get("url")

        if (
            not isinstance(token_ws, str)
            or not token_ws
            or not isinstance(webpay_url, str)
            or not webpay_url.startswith("https://webpay3gint.transbank.cl/")
        ):
            raise ValueError("La respuesta de creación de Webpay no es válida.")
    except Exception:
        logger.exception(
            "No se pudo iniciar el pago %s",
            principal.orden_compra,
        )
        Pago.objects.filter(pk__in=[item.pk for item in pagos]).update(
            estado=Pago.Estado.ERROR,
            actualizado_en=timezone.now(),
        )
        return None

    Pago.objects.filter(pk__in=[item.pk for item in pagos]).update(
        token_ws=token_ws,
        actualizado_en=timezone.now(),
    )
    return webpay_url, token_ws


@login_required
@require_POST
def iniciar_pago_varias(request):
    """Paga varias cuotas en una sola transacción de Webpay (RF-012)."""
    ids = []
    for valor in request.POST.getlist("cuotas"):
        valor = valor.strip()
        if not valor.isdigit():
            messages.error(request, "La selección de cuotas no es válida.")
            return redirect("finanzas:mis_cuotas")
        if int(valor) not in ids:
            ids.append(int(valor))

    if not ids:
        messages.error(request, "Selecciona al menos una cuota para pagar.")
        return redirect("finanzas:mis_cuotas")

    if len(ids) > MAXIMO_CUOTAS_POR_PAGO:
        messages.error(
            request,
            f"Puedes pagar hasta {MAXIMO_CUOTAS_POR_PAGO} cuotas en una "
            "misma operación.",
        )
        return redirect("finanzas:mis_cuotas")

    with transaction.atomic():
        cuotas = list(
            Cuota.objects.select_for_update()
            .select_related("jugador")
            .filter(pk__in=ids)
            .order_by("fecha_vencimiento", "periodo", "pk")
        )

        if len(cuotas) != len(ids) or not all(
            usuario_puede_pagar_cuota(request.user, cuota) for cuota in cuotas
        ):
            messages.error(
                request,
                "No tienes autorización para pagar alguna de las cuotas "
                "seleccionadas.",
            )
            return redirect("finanzas:mis_cuotas")

        for cuota in cuotas:
            nombre = f"{cuota.periodo:%m/%Y} de {cuota.jugador.nombres}"
            if cuota.estado != Cuota.Estado.PENDIENTE or Pago.objects.filter(
                cuota=cuota,
                estado=Pago.Estado.CONFIRMADO,
            ).exists():
                messages.warning(
                    request,
                    f"La cuota {nombre} ya no está pendiente. "
                    "Revisa tu selección.",
                )
                return redirect("finanzas:mis_cuotas")

            liberar_intentos_sin_token(cuota)
            if Pago.objects.filter(
                cuota=cuota,
                estado=Pago.Estado.INICIADO,
            ).exists():
                messages.warning(
                    request,
                    f"La cuota {nombre} tiene un pago en curso. "
                    "No vuelvas a pagarla hasta verificar su estado.",
                )
                return redirect("finanzas:mis_cuotas")

        # Los montos se toman de la base de datos, nunca del formulario.
        principal = Pago.objects.create(
            cuota=cuotas[0],
            usuario=request.user,
            monto=cuotas[0].monto,
        )
        pagos = [principal] + [
            Pago.objects.create(
                cuota=cuota,
                usuario=request.user,
                monto=cuota.monto,
                pago_principal=principal,
            )
            for cuota in cuotas[1:]
        ]

    resultado = _crear_transaccion_webpay(request, pagos)
    if resultado is None:
        messages.error(
            request,
            "No se pudo iniciar el pago. Las cuotas siguen pendientes; "
            "puedes intentarlo nuevamente.",
        )
        return redirect("finanzas:mis_cuotas")

    webpay_url, token_ws = resultado
    return render(
        request,
        "finanzas/redirigir_webpay.html",
        {
            "webpay_url": webpay_url,
            "token_ws": token_ws,
        },
    )


@login_required
@require_POST
def iniciar_pago(request, cuota_id):
    """Crea un intento de pago y solicita una transacción a Webpay Plus."""

    cuota = get_object_or_404(
        Cuota.objects.select_related("jugador"),
        pk=cuota_id,
    )

    if not usuario_puede_pagar_cuota(request.user, cuota):
        messages.error(request, "No tienes autorización para pagar esta cuota.")
        return redirect("finanzas:mis_cuotas")

    if cuota.estado != Cuota.Estado.PENDIENTE:
        messages.warning(request, "Esta cuota no está pendiente de pago.")
        return redirect("finanzas:mis_cuotas")

    if Pago.objects.filter(
        cuota=cuota,
        estado=Pago.Estado.CONFIRMADO,
    ).exists():
        messages.warning(request, "Esta cuota ya tiene un pago confirmado.")
        return redirect("finanzas:mis_cuotas")

    liberar_intentos_sin_token(cuota)
    if Pago.objects.filter(
        cuota=cuota,
        estado=Pago.Estado.INICIADO,
    ).exists():
        messages.warning(
            request,
            "Ya existe un intento de pago en curso para esta cuota. "
            "No vuelvas a pagar hasta verificar su estado.",
        )
        return redirect("finanzas:mis_cuotas")

    # El monto se toma de la base de datos, nunca del formulario.
    pago = Pago.objects.create(
        cuota=cuota,
        usuario=request.user,
        monto=cuota.monto,
    )

    url_retorno = request.build_absolute_uri(
        reverse("finanzas:retorno_webpay")
    )

    try:
        tx = obtener_transaccion_webpay()

        respuesta = tx.create(
            pago.orden_compra,
            pago.session_id,
            int(pago.monto),
            url_retorno,
        )

        token_ws = respuesta.get("token")
        webpay_url = respuesta.get("url")

        if (
            not isinstance(token_ws, str)
            or not token_ws
            or not isinstance(webpay_url, str)
            or not webpay_url.startswith("https://webpay3gint.transbank.cl/")
        ):
            raise ValueError("La respuesta de creación de Webpay no es válida.")

        pago.token_ws = token_ws
        pago.save(update_fields=["token_ws", "actualizado_en"])

    except Exception:
        logger.exception(
            "No se pudo iniciar el pago %s",
            pago.orden_compra,
        )

        pago.estado = Pago.Estado.ERROR
        pago.save(update_fields=["estado", "actualizado_en"])

        messages.error(
            request,
            "No se pudo iniciar el pago. Puedes consultar su estado "
            "antes de intentar nuevamente.",
        )
        return redirect("finanzas:mis_cuotas")

    return render(
        request,
        "finanzas/redirigir_webpay.html",
        {
            "webpay_url": webpay_url,
            "token_ws": token_ws,
        },
    )

@login_required
@require_POST
def reanudar_pago(request, cuota_id):
    cuota = get_object_or_404(
        Cuota.objects.select_related("jugador"),
        pk=cuota_id,
    )

    if not usuario_puede_pagar_cuota(request.user, cuota):
        messages.error(
            request,
            "No tienes autorización para gestionar esta cuota.",
        )
        return redirect("finanzas:mis_cuotas")

    if cuota.estado != Cuota.Estado.PENDIENTE:
        messages.warning(
            request,
            "La cuota ya no está pendiente.",
        )
        return redirect("finanzas:mis_cuotas")

    if Pago.objects.filter(
        cuota=cuota,
        estado=Pago.Estado.CONFIRMADO,
    ).exists():
        messages.warning(
            request,
            "La cuota ya tiene un pago confirmado.",
        )
        return redirect("finanzas:mis_cuotas")

    pago = (
        Pago.objects.filter(
            cuota=cuota,
            estado=Pago.Estado.INICIADO,
        )
        .exclude(token_ws="")
        .order_by("-creado_en")
        .first()
    )

    if pago is None:
        messages.warning(
            request,
            "No existe un intento de pago que se pueda recuperar.",
        )
        return redirect("finanzas:mis_cuotas")

    if len(pago.pagos_de_la_transaccion()) > 1:
        return _reanudar_pago_varias(request, pago.pago_de_la_transaccion)

    # Consultar el estado real de la transacción en Transbank.
    try:
        respuesta_estado = obtener_transaccion_webpay().status(
            pago.token_ws
        )

        monto_transbank = Decimal(
            str(respuesta_estado.get("amount"))
        )

        datos_coinciden = (
            monto_transbank == pago.monto
            and respuesta_estado.get("buy_order") == pago.orden_compra
            and respuesta_estado.get("session_id") == pago.session_id
        )

    except Exception:
        logger.exception(
            "No se pudo consultar el intento %s",
            pago.orden_compra,
        )
        messages.error(
            request,
            "No se pudo verificar el estado en Transbank. "
            "No se iniciará otro pago.",
        )
        return redirect("finanzas:mis_cuotas")

    if not datos_coinciden:
        messages.error(
            request,
            "Los datos de la transacción no coinciden. "
            "Se requiere revisión antes de continuar.",
        )
        return redirect("finanzas:mis_cuotas")

    estado_transbank = respuesta_estado.get("status")

    # No crear otro intento si Transbank informa un estado diferente.
    if estado_transbank != "INITIALIZED":
        messages.warning(
            request,
            "Transbank informa un estado distinto de INITIALIZED. "
            "No se creará otra transacción automáticamente.",
        )
        return redirect("finanzas:mis_cuotas")

    antiguedad = timezone.now() - pago.creado_en

    # Si el intento es reciente, no reutilizar automáticamente su token.
    if antiguedad < timedelta(minutes=5):
        messages.warning(
            request,
            "El intento de pago todavía está dentro de su ventana "
            "de vigencia. Espera al menos cinco minutos desde su inicio "
            "y vuelve a verificar su estado.",
        )
        return redirect("finanzas:mis_cuotas")

    # El intento antiguo sigue INITIALIZED.
    # Conservamos el registro y lo marcamos como expirado.
    pago.estado = Pago.Estado.EXPIRADO
    pago.save(
        update_fields=["estado", "actualizado_en"]
    )

    # Crear un nuevo intento con orden y sesión nuevos.
    nuevo_pago = Pago.objects.create(
        cuota=cuota,
        usuario=request.user,
        monto=cuota.monto,
    )

    try:
        url_retorno = request.build_absolute_uri(
            reverse("finanzas:retorno_webpay")
        )

        respuesta_nueva = obtener_transaccion_webpay().create(
            nuevo_pago.orden_compra,
            nuevo_pago.session_id,
            int(nuevo_pago.monto),
            url_retorno,
        )

        nuevo_token = respuesta_nueva.get("token")
        nueva_url = respuesta_nueva.get("url")

        if (
            not isinstance(nuevo_token, str)
            or not nuevo_token
            or not isinstance(nueva_url, str)
            or not nueva_url.startswith(
                "https://webpay3gint.transbank.cl/"
            )
        ):
            raise ValueError(
                "Transbank no devolvió una URL o un token válido."
            )

        nuevo_pago.token_ws = nuevo_token
        nuevo_pago.save(
            update_fields=["token_ws", "actualizado_en"]
        )

    except Exception:
        logger.exception(
            "No se pudo crear un nuevo intento para la cuota %s",
            cuota.pk,
        )

        nuevo_pago.estado = Pago.Estado.ERROR
        nuevo_pago.save(
            update_fields=["estado", "actualizado_en"]
        )

        messages.error(
            request,
            "No se pudo generar un nuevo intento de pago. "
            "La cuota sigue pendiente.",
        )
        return redirect("finanzas:mis_cuotas")

    return render(
        request,
        "finanzas/redirigir_webpay.html",
        {
            "webpay_url": nueva_url,
            "token_ws": nuevo_token,
        },
    )


def _reanudar_pago_varias(request, principal):
    """
    Revisa un pago de varias cuotas que quedó sin terminar.

    No se reutiliza su token: si Transbank confirma que sigue sin pagar y ya
    pasó la ventana de vigencia, se cierra el grupo completo (EXPIRADO) y las
    cuotas quedan libres para pagarlas de nuevo, juntas o una por una.
    """
    grupo = principal.pagos_de_la_transaccion()
    monto_total = sum((item.monto for item in grupo), Decimal("0"))

    try:
        respuesta_estado = obtener_transaccion_webpay().status(
            principal.token_ws
        )
        datos_coinciden = (
            Decimal(str(respuesta_estado.get("amount"))) == monto_total
            and respuesta_estado.get("buy_order") == principal.orden_compra
            and respuesta_estado.get("session_id") == principal.session_id
        )
    except Exception:
        logger.exception(
            "No se pudo consultar el intento %s",
            principal.orden_compra,
        )
        messages.error(
            request,
            "No se pudo verificar el estado en Transbank. "
            "No se iniciará otro pago.",
        )
        return redirect("finanzas:mis_cuotas")

    if not datos_coinciden:
        messages.error(
            request,
            "Los datos de la transacción no coinciden. "
            "Se requiere revisión antes de continuar.",
        )
        return redirect("finanzas:mis_cuotas")

    if respuesta_estado.get("status") != "INITIALIZED":
        messages.warning(
            request,
            "Transbank informa un estado distinto de INITIALIZED. "
            "No se creará otra transacción automáticamente.",
        )
        return redirect("finanzas:mis_cuotas")

    if timezone.now() - principal.creado_en < timedelta(minutes=5):
        messages.warning(
            request,
            "El intento de pago todavía está dentro de su ventana "
            "de vigencia. Espera al menos cinco minutos desde su inicio "
            "y vuelve a verificar su estado.",
        )
        return redirect("finanzas:mis_cuotas")

    Pago.objects.filter(
        pk__in=[item.pk for item in grupo],
        estado=Pago.Estado.INICIADO,
    ).update(estado=Pago.Estado.EXPIRADO, actualizado_en=timezone.now())

    messages.info(
        request,
        f"El pago de {len(grupo)} cuotas no se completó y se cerró. "
        "Las cuotas siguen pendientes: puedes volver a pagarlas.",
    )
    return redirect("finanzas:mis_cuotas")


def _guardar_detalle_tarjeta(pago, respuesta):
    tipo = respuesta.get("payment_type_code") or ""
    if tipo in Pago.TipoPagoTarjeta.values:
        pago.tipo_pago_tarjeta = tipo
    try:
        cuotas = int(respuesta.get("installments_number") or 0)
    except (TypeError, ValueError):
        cuotas = 0
    pago.cuotas_tarjeta = cuotas if 0 < cuotas <= 48 else None


@csrf_exempt
@require_http_methods(["GET", "POST"])
def retorno_webpay(request):
    """
    Recibe el retorno de Webpay.

    Una cuota solo se marca pagada después de confirmar la transacción
    y verificar estado, importe, orden de compra y sesión.
    """

    token_ws = (
        request.POST.get("token_ws")
        or request.GET.get("token_ws")
    )

    # El comprador pudo cancelar la operación.
    token_cancelacion = (
        request.POST.get("TBK_TOKEN")
        or request.GET.get("TBK_TOKEN")
    )

    if not token_ws and token_cancelacion:
        pago = Pago.objects.filter(
            token_ws=token_cancelacion,
            pago_principal__isnull=True,
        ).first()
        grupo = pago.pagos_de_la_transaccion() if pago else []

        if pago and pago.estado == Pago.Estado.INICIADO:
            Pago.objects.filter(
                pk__in=[p.pk for p in grupo],
                estado=Pago.Estado.INICIADO,
            ).update(estado=Pago.Estado.ANULADO, actualizado_en=timezone.now())
            pago.refresh_from_db()

        return render(
            request,
            "finanzas/resultado_pago.html",
            {
                "resultado": "cancelado",
                "mensaje": (
                    "El pago fue cancelado. Las cuotas siguen pendientes."
                    if len(grupo) > 1
                    else "El pago fue cancelado. La cuota sigue pendiente."
                ),
                "pago": pago,
                **_contexto_grupo(grupo),
            },
        )

    if not token_ws:
        return render(
            request,
            "finanzas/resultado_pago.html",
            {
                "resultado": "error",
                "mensaje": (
                    "No se recibió un identificador válido de la transacción."
                ),
                "pago": None,
            },
            status=400,
        )

    pago = Pago.objects.select_related("cuota", "cuota__jugador").filter(
        token_ws=token_ws,
        pago_principal__isnull=True,
    ).first()

    if pago is None:
        return render(
            request,
            "finanzas/resultado_pago.html",
            {
                "resultado": "error",
                "mensaje": "No encontramos el intento de pago correspondiente.",
                "pago": None,
            },
            status=400,
        )

    # Hacer el retorno idempotente: no confirmar dos veces un pago registrado.
    if pago.estado == Pago.Estado.CONFIRMADO:
        return render(
            request,
            "finanzas/resultado_pago.html",
            {
                "resultado": "confirmado",
                "mensaje": "Este pago ya fue confirmado.",
                "pago": pago,
            },
        )

    if pago.estado != Pago.Estado.INICIADO:
        return render(
            request,
            "finanzas/resultado_pago.html",
            {
                "resultado": "error",
                "mensaje": (
                    "Este intento ya no está en estado de pago iniciado. "
                    "Consulta su estado antes de volver a pagar."
                ),
                "pago": pago,
            },
        )

    try:
        respuesta = obtener_transaccion_webpay().commit(token_ws)
    except Exception:
        logger.exception(
            "No se pudo confirmar el pago %s",
            pago.orden_compra,
        )

        # Se deja INICIADO para impedir otro intento potencialmente duplicado.
        return render(
            request,
            "finanzas/resultado_pago.html",
            {
                "resultado": "pendiente",
                "mensaje": (
                    "No pudimos verificar la respuesta de Webpay. "
                    "Por seguridad, no vuelvas a pagar todavía. "
                    "Consulta el estado de la operación."
                ),
                "pago": pago,
            },
        )

    try:
        codigo_respuesta = int(respuesta.get("response_code"))
    except (TypeError, ValueError):
        codigo_respuesta = None

    try:
        monto_respuesta = Decimal(str(respuesta.get("amount")))
    except (InvalidOperation, TypeError, ValueError):
        monto_respuesta = None

    grupo = pago.pagos_de_la_transaccion()
    monto_total = sum((p.monto for p in grupo), Decimal("0"))

    estado_respuesta = respuesta.get("status")
    autorizado = (
        estado_respuesta == "AUTHORIZED"
        and codigo_respuesta == 0
    )

    datos_coinciden = (
        monto_respuesta == monto_total
        and respuesta.get("buy_order") == pago.orden_compra
        and respuesta.get("session_id") == pago.session_id
    )

    fecha = parse_datetime(respuesta.get("transaction_date", "") or "")

    if fecha is not None and timezone.is_naive(fecha):
        fecha = timezone.make_aware(
            fecha,
            timezone.get_current_timezone(),
        )

    fecha = fecha or timezone.now()

    varias = len(grupo) > 1

    def _marcar_grupo(estado, **extra):
        for item in grupo:
            item.estado = estado
            item.codigo_respuesta = codigo_respuesta
            item.fecha_transaccion = fecha
            for campo, valor in extra.items():
                setattr(item, campo, valor)
            item.save(
                update_fields=[
                    "estado",
                    "codigo_respuesta",
                    "fecha_transaccion",
                    "actualizado_en",
                    *extra.keys(),
                ]
            )

    if not autorizado:
        _marcar_grupo(Pago.Estado.RECHAZADO)

        return render(
            request,
            "finanzas/resultado_pago.html",
            {
                "resultado": "rechazado",
                "mensaje": (
                    "Webpay no autorizó el pago. Las cuotas continúan pendientes."
                    if varias
                    else "Webpay no autorizó el pago. La cuota continúa pendiente."
                ),
                "pago": pago,
                **_contexto_grupo(grupo),
            },
        )

    if not datos_coinciden:
        logger.error(
            "Datos de retorno no coinciden para el pago %s",
            pago.orden_compra,
        )

        _marcar_grupo(Pago.Estado.ERROR)

        return render(
            request,
            "finanzas/resultado_pago.html",
            {
                "resultado": "error",
                "mensaje": (
                    "La respuesta no coincide con los datos del pago. "
                    "La operación requiere revisión antes de actualizar la cuota."
                ),
                "pago": pago,
                **_contexto_grupo(grupo),
            },
        )

    codigo_autorizacion = respuesta.get("authorization_code", "") or ""

    with transaction.atomic():
        # Se bloquean todos los pagos y cuotas de la transacción: o se
        # confirman todas las cuotas, o ninguna.
        pagos_actuales = list(
            Pago.objects.select_for_update()
            .filter(pk__in=[item.pk for item in grupo])
            .order_by("pk")
        )
        cuotas_actuales = {
            cuota.pk: cuota
            for cuota in Cuota.objects.select_for_update().filter(
                pk__in=[item.cuota_id for item in pagos_actuales]
            )
        }
        principal_actual = next(
            item for item in pagos_actuales if item.pk == pago.pk
        )

        def _cuota_incompatible(item):
            cuota_actual = cuotas_actuales[item.cuota_id]
            return (
                cuota_actual.estado != Cuota.Estado.PENDIENTE
                or Pago.objects.filter(
                    cuota=cuota_actual,
                    estado=Pago.Estado.CONFIRMADO,
                ).exclude(pk=item.pk).exists()
            )

        if principal_actual.estado == Pago.Estado.CONFIRMADO:
            resultado = "confirmado"
            mensaje = "Este pago ya fue confirmado."

        elif any(_cuota_incompatible(item) for item in pagos_actuales):
            # Webpay respondió autorización, pero existe una inconsistencia local.
            # No marcamos ninguna cuota pagada automáticamente.
            for item in pagos_actuales:
                item.estado = Pago.Estado.ERROR
                item.codigo_respuesta = codigo_respuesta
                item.codigo_autorizacion = codigo_autorizacion
                _guardar_detalle_tarjeta(item, respuesta)
                item.fecha_transaccion = fecha
                item.save()

            resultado = "error"
            mensaje = (
                "Webpay autorizó la operación, pero "
                + (
                    "alguna de las cuotas tiene"
                    if varias
                    else "la cuota tiene"
                )
                + " un estado incompatible. Se requiere una revisión "
                "administrativa."
            )

        else:
            for item in pagos_actuales:
                item.estado = Pago.Estado.CONFIRMADO
                item.codigo_respuesta = codigo_respuesta
                item.codigo_autorizacion = codigo_autorizacion
                _guardar_detalle_tarjeta(item, respuesta)
                item.fecha_transaccion = fecha
                item.save()

                cuota_actual = cuotas_actuales[item.cuota_id]
                cuota_actual.estado = Cuota.Estado.PAGADA
                cuota_actual.save(
                    update_fields=["estado", "actualizado_en"]
                )

            resultado = "confirmado"
            mensaje = (
                f"El pago fue confirmado correctamente. Se pagaron "
                f"{len(pagos_actuales)} cuotas."
                if varias
                else "El pago fue confirmado correctamente."
            )

    pago.refresh_from_db()
    grupo = pago.pagos_de_la_transaccion()

    return render(
        request,
        "finanzas/resultado_pago.html",
        {
            "resultado": resultado,
            "mensaje": mensaje,
            "pago": pago,
            **_contexto_grupo(grupo),
        },
    )


def contexto_tesoreria(request):
    hoy = timezone.localdate()
    inicio_mes = hoy.replace(day=1)

    pagos_mes = Pago.objects.filter(
        estado=Pago.Estado.CONFIRMADO,
        fecha_transaccion__date__gte=inicio_mes,
        fecha_transaccion__date__lte=hoy,
    )

    recaudado_mes = (
        pagos_mes.aggregate(total=Sum("monto"))["total"]
        or Decimal("0")
    )

    cuotas_pendientes = Cuota.objects.filter(
        estado=Cuota.Estado.PENDIENTE
    ).count()

    pagos_webpay_mes = pagos_mes.filter(medio_pago="WEBPAY").count()
    pagos_manuales_mes = pagos_mes.exclude(medio_pago="WEBPAY").count()

    intentos_en_curso = Pago.objects.filter(
        cuota_id=OuterRef("pk"),
        estado=Pago.Estado.INICIADO,
    )

    filtro_buscar = request.GET.get("buscar", "").strip()[:100]
    filtro_estado = request.GET.get("estado", "").strip()
    filtro_periodo = request.GET.get("periodo", "").strip()

    estados_validos = dict(Cuota.Estado.choices)
    estados_validos["VENCIDA"] = "Vencida"
    if filtro_estado not in estados_validos:
        filtro_estado = ""

    try:
        fecha_periodo = (
            parse_date(f"{filtro_periodo}-01") if filtro_periodo else None
        )
    except (TypeError, ValueError):
        fecha_periodo = None
    if fecha_periodo is None:
        filtro_periodo = ""

    lista_cuotas = (
        Cuota.objects.select_related("jugador")
        .prefetch_related("pagos")
        .annotate(tiene_pago_iniciado=Exists(intentos_en_curso))
        .order_by(
            "-periodo",
            "jugador__apellidos",
            "jugador__nombres",
        )
    )

    if filtro_buscar:
        # Nombre completo ("Sofía Morales"): cada palabra debe aparecer en el
        # nombre, en los apellidos o en el RUT (con o sin puntos y guion).
        for palabra in filtro_buscar.split():
            rut = palabra.replace(".", "").upper()
            if "-" not in rut and len(rut) > 1 and rut[:-1].isdigit():
                rut = f"{rut[:-1]}-{rut[-1]}"
            lista_cuotas = lista_cuotas.filter(
                Q(jugador__nombres__icontains=palabra)
                | Q(jugador__apellidos__icontains=palabra)
                | Q(jugador__rut__icontains=palabra.replace(".", ""))
                | Q(jugador__rut__iexact=rut)
            )

    if filtro_estado == "VENCIDA":
        lista_cuotas = lista_cuotas.filter(
            estado=Cuota.Estado.PENDIENTE,
            fecha_vencimiento__lt=hoy,
        )
    elif filtro_estado == Cuota.Estado.PENDIENTE:
        lista_cuotas = lista_cuotas.filter(
            estado=Cuota.Estado.PENDIENTE,
            fecha_vencimiento__gte=hoy,
        )
    elif filtro_estado:
        lista_cuotas = lista_cuotas.filter(estado=filtro_estado)

    if fecha_periodo:
        lista_cuotas = lista_cuotas.filter(
            periodo__year=fecha_periodo.year,
            periodo__month=fecha_periodo.month,
        )

    filtros_query = urlencode(
        {
            clave: valor
            for clave, valor in {
                "buscar": filtro_buscar,
                "estado": filtro_estado,
                "periodo": filtro_periodo,
            }.items()
            if valor
        }
    )
    filtros_activos = bool(filtro_buscar or filtro_estado or filtro_periodo)

    # "pagina" se conserva como contexto de compatibilidad; la interfaz usa
    # pagina_jugadores, también limitada a 20 alumnos por página.
    pagina = Paginator(lista_cuotas, 20).get_page(request.GET.get("page"))

    grupos_jugadores = _agrupar_cuotas_por_jugador(
        lista_cuotas.order_by(
            "jugador__apellidos",
            "jugador__nombres",
            "-periodo",
        ),
        fecha=hoy,
    )
    pagina_jugadores = Paginator(grupos_jugadores, 20).get_page(
        request.GET.get("page")
    )

    # RF-013 y RF-023: historial de movimientos con filtros por medio, estado
    # y día del pago. Las fechas inválidas o invertidas se informan junto al
    # campo y no se aplican.
    filtro_medio = request.GET.get("medio_mov", "").strip()
    if filtro_medio not in Pago.MedioPago.values:
        filtro_medio = ""
    filtro_estado_mov = request.GET.get("estado_mov", "").strip()
    if filtro_estado_mov not in Pago.Estado.values:
        filtro_estado_mov = ""
    errores_mov = {}
    fechas_mov = {}
    for clave in ("mov_desde", "mov_hasta"):
        texto = request.GET.get(clave, "").strip()[:10]
        if not texto:
            continue
        try:
            fechas_mov[clave] = date.fromisoformat(texto)
        except ValueError:
            errores_mov[clave] = "Ingresa una fecha válida."
    if (
        "mov_desde" in fechas_mov and "mov_hasta" in fechas_mov
        and fechas_mov["mov_desde"] > fechas_mov["mov_hasta"]
    ):
        errores_mov["mov_hasta"] = "La fecha hasta no puede ser anterior a la fecha desde."
        fechas_mov.pop("mov_hasta")
    movimientos = Pago.objects.select_related("cuota__jugador", "usuario").annotate(
        fecha_movimiento=Coalesce("fecha_transaccion", "creado_en"),
    )
    if filtro_medio:
        movimientos = movimientos.filter(medio_pago=filtro_medio)
    if filtro_estado_mov:
        movimientos = movimientos.filter(estado=filtro_estado_mov)
    if "mov_desde" in fechas_mov:
        movimientos = movimientos.filter(fecha_movimiento__date__gte=fechas_mov["mov_desde"])
    if "mov_hasta" in fechas_mov:
        movimientos = movimientos.filter(fecha_movimiento__date__lte=fechas_mov["mov_hasta"])
    movimientos = movimientos.order_by("-fecha_movimiento", "-pk")
    pagina_movimientos = Paginator(movimientos, 10).get_page(request.GET.get("mov_page"))
    filtros_mov = {
        clave: request.GET.get(clave, "").strip()[:10]
        for clave in ("medio_mov", "estado_mov", "mov_desde", "mov_hasta")
        if request.GET.get(clave, "").strip()
    }
    # Al paginar los movimientos se conservan también los filtros de cuotas.
    parametros_mov = request.GET.copy()
    parametros_mov.pop("mov_page", None)

    morosos = obtener_resumen_morosidad(fecha=hoy)

    return {
        "hoy": hoy,
        "recaudado_mes": recaudado_mes,
        "cuotas_pendientes": cuotas_pendientes,
        "pagos_webpay_mes": pagos_webpay_mes,
        "pagos_manuales_mes": pagos_manuales_mes,
        "pagina": pagina,
        "pagina_jugadores": pagina_jugadores,
        "total_jugadores_cuotas": len(grupos_jugadores),
        "ultimos_pagos": pagina_movimientos,
        "pagina_movimientos": pagina_movimientos,
        "parametros_mov": parametros_mov.urlencode(),
        "filtro_medio": filtro_medio,
        "filtro_estado_mov": filtro_estado_mov,
        "filtro_mov_desde": request.GET.get("mov_desde", "").strip()[:10],
        "filtro_mov_hasta": request.GET.get("mov_hasta", "").strip()[:10],
        "errores_mov": errores_mov,
        "hay_filtros_mov": bool(filtros_mov),
        "estados_pago_mov": [
            (Pago.Estado.CONFIRMADO, "Confirmado"),
            (Pago.Estado.ANULADO, "Anulado"),
            (Pago.Estado.RECHAZADO, "Rechazado"),
            (Pago.Estado.INICIADO, "En curso"),
            (Pago.Estado.EXPIRADO, "Expirado"),
            (Pago.Estado.ERROR, "Con error"),
        ],
        "medios_pago": Pago.MedioPago.choices,
        "morosos": morosos,
        "seleccion_cobranza": SeleccionJugadorCobranzaForm(),
        "umbral_morosidad": MESES_IMPAGOS_PARA_BLOQUEO,
        "filtro_buscar": filtro_buscar,
        "filtro_estado": filtro_estado,
        "filtro_periodo": filtro_periodo,
        "estados_cuota": [("VENCIDA", "Vencida"), *Cuota.Estado.choices],
        "filtros_query": filtros_query,
        "filtros_activos": filtros_activos,
        "pagina_actual": request.GET.get("page", ""),
        "medios_pago_manual": PagoManualForm.base_fields["medio_pago"].choices,
        **_pago_previo(request),
    }


def _pago_previo(request):
    """Cuota a reabrir con lo que se había escrito cuando el pago manual tuvo un error."""
    abrir = request.GET.get("abrir", "")
    if not abrir.isdigit():
        return {"abrir_cuota": None, "abrir_jugador": None, "medio_previo": "", "referencia_previa": ""}
    cuota = Cuota.objects.filter(pk=int(abrir)).only("jugador_id").first()
    return {
        "abrir_cuota": cuota.pk if cuota else None,
        "abrir_jugador": cuota.jugador_id if cuota else None,
        "medio_previo": request.GET.get("medio", "")[:20],
        "referencia_previa": request.GET.get("ref", "")[:100],
    }


def _volver_tesoreria(request, cuota_id=None, conservar_formulario=False):
    """Vuelve a Tesorería conservando filtros y página; tras un error, reabre la cuota con lo escrito."""
    parametros = {
        clave: request.POST.get(f"volver_{clave}", "").strip()[:100]
        for clave in ("buscar", "estado", "periodo", "page")
    }
    parametros = {clave: valor for clave, valor in parametros.items() if valor}
    ancla = "#lista-pagos"
    if conservar_formulario and cuota_id:
        parametros.update({
            "abrir": cuota_id,
            "medio": request.POST.get("medio_pago", "")[:20],
            "ref": request.POST.get("referencia", "")[:100],
        })
        ancla = f"#cuota-{cuota_id}"
    consulta = f"?{urlencode(parametros)}" if parametros else ""
    return redirect(f"{reverse('finanzas:tesoreria')}{consulta}{ancla}")




@login_required
@tesoreria_required
@require_http_methods(["GET", "POST"])
def cobranza_jugador(request):
    # Sin jugador seleccionado, mostrar el selector de seguimiento.
    if request.method == "GET" and "jugador" not in request.GET:
        return render(
            request,
            "finanzas/seguimiento_cobranza.html",
            {"seleccion_cobranza": SeleccionJugadorCobranzaForm()},
        )

    seleccion = SeleccionJugadorCobranzaForm(request.GET)
    if not seleccion.is_valid():
        raise Http404("Jugador no encontrado.")
    jugador = seleccion.cleaned_data["jugador"]
    form = AvisoCobranzaForm(
        request.POST if request.method == "POST" else None,
        jugador=jugador,
    )
    tiene_destinatarios = form.tiene_destinatarios

    if request.method == "POST" and form.is_valid():
        datos = form.cleaned_data
        contacto = form.contacto
        usuario_destinatario = contacto["usuario"]
        # RF-024: el historial guarda a quién y a qué dato se avisó.
        destinatario_label = contacto["nombre"][:150]
        defaults = {
            "fecha_aviso": datos["fecha_aviso"],
            "medio": datos["medio"],
            "destinatario": destinatario_label,
            "usuario_destinatario": usuario_destinatario,
            "detalle": datos.get("detalle", ""),
        }
        aviso, creado = AvisoCobranza.objects.get_or_create(
            jugador=jugador,
            responsable=request.user,
            clave_registro=datos["clave_registro"],
            defaults=defaults,
        )
        if creado and aviso.medio != MEDIO_CORREO:
            # RF-024: el aviso por WhatsApp, llamada, SMS o en persona solo se
            # registra; si el destinatario tiene cuenta, también lo ve en Mis cuotas.
            if usuario_destinatario:
                mensaje = (
                    f"Aviso por {aviso.medio.lower()} registrado. El destinatario lo verá "
                    "en Mis cuotas; no se envió correo porque el medio no es correo electrónico."
                )
            else:
                mensaje = (
                    f"Aviso por {aviso.medio.lower()} registrado en el historial del jugador. "
                    "El apoderado no tiene cuenta, así que no lo verá en Mis cuotas."
                )
            messages.success(request, mensaje)
        elif creado:
            correo = enviar_email_aviso_cobranza(aviso)
            if correo.estado == NotificacionFinanciera.Estado.ENVIADO:
                messages.success(
                    request,
                    f"Aviso registrado en Mis cuotas y correo enviado a {correo.destinatario_email}.",
                )
            else:
                messages.warning(
                    request,
                    "El aviso quedó registrado en el sistema, pero el correo no se pudo enviar. "
                    "Revisa el historial de correos de Tesorería.",
                )
        else:
            messages.info(request, "Este aviso ya estaba registrado; no se duplicó el correo.")
        return redirect(
            reverse("finanzas:cobranza_jugador", query={"jugador": jugador.pk})
        )

    historial = jugador.avisos_cobranza.select_related(
        "responsable", "usuario_destinatario"
    ).prefetch_related("notificaciones_email")
    return render(
        request,
        "finanzas/cobranza_jugador.html",
        {
            "jugador": jugador,
            "form": form,
            "historial": historial,
            "tiene_destinatarios": tiene_destinatarios,
        },
    )


@login_required
@tesoreria_required
def panel_tesoreria(request):
    contexto = contexto_tesoreria(request)
    contexto["notificaciones_financieras_recientes"] = (
        NotificacionFinanciera.objects.select_related("jugador")[:10]
    )
    return render(request, "finanzas/pagos.html", contexto)


@login_required
@tesoreria_required
def morosidad_tesoreria(request):
    contexto = contexto_tesoreria(request)

    correos = (
        NotificacionFinanciera.objects.select_related("jugador")
        .order_by("-creado_en", "-pk")
    )
    pagina_correos = Paginator(correos, 10).get_page(
        request.GET.get("correos_page")
    )
    total_paginas = pagina_correos.paginator.num_pages

    contexto["pagina_correos"] = pagina_correos
    # Se conserva el nombre anterior del contexto para que el bucle
    # actual de la plantilla siga funcionando con la página seleccionada.
    contexto["notificaciones_financieras_recientes"] = pagina_correos
    contexto["correos_paginas"] = range(
        max(1, pagina_correos.number - 2),
        min(total_paginas, pagina_correos.number + 2) + 1,
    )
    contexto["correos_mostrar_primera"] = pagina_correos.number > 3
    contexto["correos_mostrar_ultima"] = pagina_correos.number < total_paginas - 2

    return render(request, "finanzas/morosidad.html", contexto)


@login_required
@tesoreria_required
def crear_cuota(request):
    if request.method == "POST":
        form = CuotaForm(request.POST)
        if form.is_valid():
            try:
                with transaction.atomic():
                    cuota = form.save()
            except IntegrityError:
                form.add_error(
                    None,
                    "Ya existe una cuota para ese jugador y período.",
                )
            else:
                correo = enviar_email_nueva_cuota(cuota)
                if correo.estado == NotificacionFinanciera.Estado.ENVIADO:
                    messages.success(
                        request,
                        f"Se creó la cuota de {cuota.jugador.nombres} "
                        f"{cuota.jugador.apellidos} y se envió el correo a "
                        f"{correo.destinatario_email}.",
                    )
                else:
                    messages.warning(
                        request,
                        f"La cuota de {cuota.jugador.nombres} {cuota.jugador.apellidos} "
                        "se creó correctamente, pero el correo quedó pendiente. "
                        "Revisa el historial de correos de Tesorería.",
                    )
                return redirect("finanzas:tesoreria")
    else:
        form = CuotaForm()
    return render(
        request,
        "finanzas/crear_cuota.html",
        {"form": form},
    )


@login_required
@tesoreria_required
@require_POST
def registrar_pago_manual(request, cuota_id):
    form = PagoManualForm(request.POST)

    if not form.is_valid():
        errores = "; ".join(
            error
            for errores_campo in form.errors.values()
            for error in errores_campo
        )
        messages.error(
            request,
            f"Revisa los datos del pago: {errores}",
        )
        return _volver_tesoreria(request, cuota_id, conservar_formulario=True)

    try:
        with transaction.atomic():
            cuota = get_object_or_404(
                Cuota.objects.select_for_update(),
                pk=cuota_id,
            )

            if cuota.estado != Cuota.Estado.PENDIENTE:
                messages.warning(
                    request,
                    "La cuota ya no está pendiente.",
                )
                return _volver_tesoreria(request)

            if Pago.objects.filter(
                cuota=cuota,
                estado=Pago.Estado.CONFIRMADO,
            ).exists():
                messages.warning(
                    request,
                    "La cuota ya tiene un pago confirmado.",
                )
                return _volver_tesoreria(request)

            liberar_intentos_sin_token(cuota)
            if Pago.objects.filter(
                cuota=cuota,
                estado=Pago.Estado.INICIADO,
            ).exists():
                messages.error(
                    request,
                    "Existe un intento de Webpay sin resolver. "
                    "Verifica su estado antes de registrar un pago manual.",
                )
                return _volver_tesoreria(request)

            pago = Pago.objects.create(
                cuota=cuota,
                usuario=request.user,
                monto=cuota.monto,
                estado=Pago.Estado.CONFIRMADO,
                medio_pago=form.cleaned_data["medio_pago"],
                referencia=form.cleaned_data["referencia"].strip(),
                fecha_transaccion=timezone.now(),
            )

            cuota.estado = Cuota.Estado.PAGADA
            cuota.save(
                update_fields=["estado", "actualizado_en"]
            )

    except IntegrityError:
        messages.error(
            request,
            "No se pudo registrar el pago porque existe "
            "una operación incompatible. Revisa el estado de la cuota.",
        )
        return _volver_tesoreria(request)

    messages.success(
        request,
        # Monto en formato chileno: $15.000
        f"Pago manual de ${pago.monto:,.0f} registrado correctamente.".replace(",", "."),
    )
    return _volver_tesoreria(request)


@login_required
@becas_required
def listar_becas(request):
    becas = (
        Beca.objects
        .select_related("jugador")
        .order_by("-fecha_inicio", "jugador__apellidos")
    )

    # Búsqueda por nombre, apellido o RUT y filtro por estado
    texto = request.GET.get("q", "").strip()[:100]
    if texto:
        # El RUT se guarda como 12345678-9: se acepta con o sin puntos y guion
        rut = texto.replace(".", "").replace(" ", "").upper()
        if "-" not in rut and len(rut) > 1:
            rut = f"{rut[:-1]}-{rut[-1]}"
        becas = becas.filter(
            Q(jugador__nombres__icontains=texto)
            | Q(jugador__apellidos__icontains=texto)
            | Q(jugador__rut__icontains=texto)
            | Q(jugador__rut__icontains=texto.replace(".", ""))
            | Q(jugador__rut__iexact=rut)
        )
    estado = request.GET.get("estado", "")
    if estado in Beca.Estado.values:
        becas = becas.filter(estado=estado)
    else:
        estado = ""

    # 20 becas por página, conservando los filtros en los enlaces
    pagina = Paginator(becas, 20).get_page(request.GET.get("pagina"))
    parametros = request.GET.copy()
    parametros.pop("pagina", None)

    return render(
        request,
        "finanzas/listar_becas.html",
        {
            "becas": pagina.object_list,
            "pagina": pagina,
            "parametros": parametros.urlencode(),
            "texto": texto,
            "estado_actual": estado,
            "estados": Beca.Estado.choices,
            "hay_filtros": bool(texto or estado),
            "hoy": timezone.localdate(),
        },
    )


@login_required
@becas_required
def crear_beca(request):
    if request.method == "POST":
        form = BecaForm(request.POST)

        if form.is_valid():
            beca = form.save(commit=False)
            beca.estado = Beca.Estado.ACTIVA
            beca.save()

            messages.success(
                request,
                "La beca se registró correctamente.",
            )
            return redirect("finanzas:listar_becas")
    else:
        form = BecaForm()

    return render(
        request,
        "finanzas/crear_beca.html",
        {"form": form},
    )


@login_required
@becas_required
@require_POST
def finalizar_beca(request, beca_id):
    beca = get_object_or_404(
        Beca,
        pk=beca_id,
        estado=Beca.Estado.ACTIVA,
    )

    motivo = (request.POST.get("motivo_finalizacion") or "").strip()
    if len(motivo) < 10:
        messages.error(
            request,
            "Debes indicar un motivo de al menos 10 caracteres para finalizar la beca.",
        )
        return redirect("finanzas:listar_becas")
    if len(motivo) > 500:
        messages.error(
            request,
            "El motivo de finalización no puede superar los 500 caracteres.",
        )
        return redirect("finanzas:listar_becas")

    beca.estado = Beca.Estado.FINALIZADA
    beca.fecha_finalizacion = timezone.localdate()
    beca.motivo_finalizacion = motivo
    beca.finalizada_por = request.user
    beca.save(
        update_fields=[
            "estado",
            "fecha_finalizacion",
            "motivo_finalizacion",
            "finalizada_por",
            "actualizado_en",
        ]
    )

    messages.success(
        request,
        "La beca se finalizó correctamente. Se guardaron el motivo, la fecha y el responsable. "
        "Los registros históricos de cuotas y pagos no se modificaron.",
    )
    return redirect("finanzas:listar_becas")


@login_required
@becas_required
@require_POST
def renovar_beca(request, beca_id):
    beca_anterior = get_object_or_404(
        Beca,
        pk=beca_id,
    )

    if beca_anterior.estado != Beca.Estado.ACTIVA:
        messages.error(
            request,
            "Solo se pueden renovar becas que estén activas.",
        )
        return redirect("finanzas:listar_becas")

    hoy = timezone.localdate()

    if beca_anterior.fecha_termino >= hoy:
        messages.error(
            request,
            "La beca todavía está vigente. "
            "La renovación debe realizarse al terminar el período.",
        )
        return redirect("finanzas:listar_becas")

    nueva_fecha_inicio = beca_anterior.fecha_termino + timedelta(days=1)

    # Comprobar que no exista otra beca que se superponga.

    nueva_fecha_termino = (
        sumar_meses(nueva_fecha_inicio, 6) - timedelta(days=1)
    )

    becas_superpuestas = Beca.objects.filter(
        jugador=beca_anterior.jugador,
        fecha_inicio__lte=nueva_fecha_termino,
        fecha_termino__gte=nueva_fecha_inicio,
    ).exclude(
        pk=beca_anterior.pk,
    ).filter(
        estado__in=[
            Beca.Estado.ACTIVA,
            Beca.Estado.RENOVADA,
        ],
    )

    if becas_superpuestas.exists():
        messages.error(
            request,
            "No se puede renovar la beca porque existe otro "
            "período que se superpone con la renovación.",
        )
        return redirect("finanzas:listar_becas")

    # Guardar ambos cambios juntos para evitar estados parciales.
    from django.db import transaction

    with transaction.atomic():
        beca_anterior.estado = Beca.Estado.RENOVADA
        beca_anterior.save(
            update_fields=["estado", "actualizado_en"]
        )

        Beca.objects.create(
            jugador=beca_anterior.jugador,
            fecha_inicio=nueva_fecha_inicio,
            estado=Beca.Estado.ACTIVA,
            observaciones=(
                "Renovación de la beca anterior. "
                "Evaluación autorizada por administración."
            ),
        )

    messages.success(
        request,
        "La beca se renovó por un nuevo período de seis meses.",
    )
    return redirect("finanzas:listar_becas")
