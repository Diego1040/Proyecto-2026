import uuid
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import Q

from usuarios.models import Jugador

from calendar import monthrange
from datetime import date, timedelta
from django.utils import timezone


class AvisoCobranza(models.Model):
    jugador = models.ForeignKey(Jugador, on_delete=models.PROTECT, related_name="avisos_cobranza")
    responsable = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    fecha_aviso = models.DateField("Fecha del aviso", default=timezone.localdate)
    medio = models.CharField("Medio de contacto", max_length=60)
    destinatario = models.CharField("Destinatario", max_length=150)
    usuario_destinatario = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="avisos_cobranza_recibidos",
    )
    fecha_lectura = models.DateTimeField(null=True, blank=True)
    detalle = models.CharField("Detalle (opcional)", max_length=300, blank=True)
    clave_registro = models.UUIDField(default=uuid.uuid4, editable=False)

    class Meta:
        ordering = ["-fecha_aviso", "-pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["jugador", "responsable", "clave_registro"],
                name="finanzas_aviso_envio_unico",
            )
        ]



def generar_orden_compra():
    """Genera un identificador único para la transacción Webpay."""
    return uuid.uuid4().hex[:26]


def generar_session_id():
    """Genera un identificador para la sesión de pago."""
    return uuid.uuid4().hex

def sumar_meses(fecha, meses):
    """Suma meses calendario sin exceder el último día del mes."""
    total_meses = fecha.month - 1 + meses
    anio = fecha.year + total_meses // 12
    mes = total_meses % 12 + 1
    dia = min(fecha.day, monthrange(anio, mes)[1])

    return date(anio, mes, dia)


class Cuota(models.Model):
    class Estado(models.TextChoices):
        PENDIENTE = "PENDIENTE", "Pendiente"
        PAGADA = "PAGADA", "Pagada"
        ANULADA = "ANULADA", "Anulada"

    jugador = models.ForeignKey(
        Jugador,
        on_delete=models.PROTECT,
        related_name="cuotas",
    )

    concepto = models.CharField(
        max_length=100,
        default="Cuota mensual",
    )

    # Utilizaremos el primer día del mes como período.
    # Ejemplo: 2026-10-01 representa octubre de 2026.
    periodo = models.DateField(
        help_text="Indica el primer día del mes de la cuota.",
    )

    monto = models.DecimalField(
        max_digits=10,
        decimal_places=0,
        validators=[MinValueValidator(Decimal("1"))],
    )

    fecha_vencimiento = models.DateField()

    estado = models.CharField(
        max_length=10,
        choices=Estado.choices,
        default=Estado.PENDIENTE,
    )

    creado_en = models.DateTimeField(auto_now_add=True)
    actualizado_en = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-periodo", "jugador__apellidos"]
        constraints = [
            models.UniqueConstraint(
                fields=["jugador", "periodo"],
                name="finanzas_una_cuota_por_jugador_mes",
            ),
        ]

    def clean(self):
        super().clean()

        if self.periodo and self.periodo.day != 1:
            raise ValidationError({
                "periodo": (
                    "El período debe comenzar el primer día del mes."
                )
            })

        if (
            self.fecha_vencimiento
            and self.periodo
            and self.fecha_vencimiento < self.periodo
        ):
            raise ValidationError({
                "fecha_vencimiento": (
                    "El vencimiento no puede ser anterior al período."
                )
            })

        if not self.jugador_id or not self.periodo:
            return

        # Las reglas de ingreso y rechazo aplican solo a cuotas nuevas.
        # Las cuotas históricas existentes se conservan sin alteraciones.
        if self._state.adding:
            jugador = self.jugador
            if jugador.estado == Jugador.Estado.RECHAZADO:
                raise ValidationError({
                    "jugador": "No se pueden crear cuotas para jugadores rechazados."
                })

            fecha_ingreso = jugador.fecha_ingreso
            hoy = timezone.localdate()
            primer_dia_actual = hoy.replace(day=1)
            if fecha_ingreso:
                if (self.periodo.year, self.periodo.month) < (fecha_ingreso.year, fecha_ingreso.month):
                    raise ValidationError({
                        "periodo": "No se puede crear una cuota anterior al mes de ingreso del jugador."
                    })
            elif self.periodo < primer_dia_actual:
                raise ValidationError({
                    "periodo": "El jugador no tiene fecha de ingreso registrada. Solo se permiten cuotas desde el mes actual."
                })

        # Una beca o un receso posterior no invalida una cuota ya registrada.
        if not self._state.adding and Cuota.objects.filter(
            pk=self.pk, jugador_id=self.jugador_id, periodo=self.periodo,
        ).exists():
            return

        from .services import jugadores_con_cobertura_mensual

        cobertura = jugadores_con_cobertura_mensual(self.periodo).filter(
            pk=self.jugador_id,
        ).values("tiene_beca_en_periodo", "tiene_inactividad_en_periodo").first()
        if cobertura and cobertura["tiene_beca_en_periodo"]:
            raise ValidationError({"periodo": "Una beca cubre esta mensualidad. Elige otro período."})
        if cobertura and cobertura["tiene_inactividad_en_periodo"]:
            raise ValidationError({"periodo": "La mensualidad está congelada por inactividad en este período."})

    def __str__(self):
        return (
            f"{self.jugador.nombres} {self.jugador.apellidos} - "
            f"{self.periodo:%m/%Y} - ${self.monto}"
        )


class Pago(models.Model):
    class Estado(models.TextChoices):
     INICIADO = "INICIADO", "Pago iniciado"
     CONFIRMADO = "CONFIRMADO", "Pago confirmado"
     RECHAZADO = "RECHAZADO", "Pago rechazado"
     ANULADO = "ANULADO", "Pago anulado"
     ERROR = "ERROR", "Error de pago"
     EXPIRADO = "EXPIRADO", "Token expirado"

    class MedioPago(models.TextChoices):
        WEBPAY = "WEBPAY", "Webpay"
        EFECTIVO = "EFECTIVO", "Efectivo"
        TRANSFERENCIA = "TRANSFERENCIA", "Transferencia"
        POS = "POS", "Débito / POS"
        OTRO = "OTRO", "Otro autorizado"

    medio_pago = models.CharField(
        max_length=20,
        choices=MedioPago.choices,
        default=MedioPago.WEBPAY,
    )

    referencia = models.CharField(
        max_length=100,
        blank=True,
        default="",
        help_text="Número de comprobante o referencia del pago manual.",
    )

###
    cuota = models.ForeignKey(
        Cuota,
        on_delete=models.PROTECT,
        related_name="pagos",
    )



    # Pago de varias cuotas en una sola transacción de Webpay: cada cuota
    # conserva su propio Pago (y su comprobante), y todos apuntan al pago
    # principal, que es el que guarda la orden de compra enviada a Webpay.
    pago_principal = models.ForeignKey(
        "self",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="pagos_agrupados",
        help_text="Pago que cobró esta cuota junto con otras en Webpay.",
    )

    # Usuario que inició el pago.
    # Puede ser el apoderado autorizado o el propio jugador adulto.
    usuario = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="pagos_iniciados",
    )

    orden_compra = models.CharField(
        max_length=26,
        unique=True,
        default=generar_orden_compra,
    )

    session_id = models.CharField(
        max_length=61,
        default=generar_session_id,
    )

    # Token entregado por Webpay durante la creación.
    # Nunca almacenamos números de tarjeta ni códigos de seguridad.
    token_ws = models.CharField(
        max_length=128,
        blank=True,
    )

    # Copia del importe al iniciar el pago.
    monto = models.DecimalField(
        max_digits=10,
        decimal_places=0,
        validators=[MinValueValidator(Decimal("1"))],
    )

    estado = models.CharField(
        max_length=12,
        choices=Estado.choices,
        default=Estado.INICIADO,
    )

    codigo_autorizacion = models.CharField(
        max_length=20,
        blank=True,
    )

    codigo_respuesta = models.IntegerField(
        null=True,
        blank=True,
    )

    class TipoPagoTarjeta(models.TextChoices):
        VD = "VD", "Débito"
        VP = "VP", "Prepago"
        VN = "VN", "Crédito sin cuotas"
        VC = "VC", "Crédito en cuotas"
        SI = "SI", "3 cuotas sin interés"
        S2 = "S2", "2 cuotas sin interés"
        NC = "NC", "Cuotas sin interés"

    tipo_pago_tarjeta = models.CharField(
        max_length=2,
        choices=TipoPagoTarjeta.choices,
        blank=True,
        default="",
    )

    cuotas_tarjeta = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
    )

    fecha_transaccion = models.DateTimeField(
        null=True,
        blank=True,
    )

    creado_en = models.DateTimeField(auto_now_add=True)
    actualizado_en = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-creado_en"]
        constraints = [
            models.UniqueConstraint(
                fields=["cuota"],
                condition=Q(estado="CONFIRMADO"),
                name="finanzas_un_pago_confirmado_por_cuota",
            ),
        ]

    @property
    def pago_de_la_transaccion(self):
        """Pago que guarda el token de Webpay (él mismo si no está agrupado)."""
        return self.pago_principal or self

    def pagos_de_la_transaccion(self):
        """Todos los pagos cobrados en la misma transacción de Webpay."""
        principal = self.pago_de_la_transaccion
        return [principal, *principal.pagos_agrupados.order_by("pk")]

    @property
    def detalle_tarjeta(self):
        if not self.tipo_pago_tarjeta:
            return ""
        detalle = self.get_tipo_pago_tarjeta_display()
        if self.tipo_pago_tarjeta in ("VC", "NC") and self.cuotas_tarjeta and self.cuotas_tarjeta > 1:
            detalle += f" · {self.cuotas_tarjeta} cuotas"
        return detalle

    def __str__(self):
        return (
            f"Pago {self.orden_compra} - "
            f"${self.monto} - {self.get_estado_display()}"
        )



class Beca(models.Model):
    class Estado(models.TextChoices):
        ACTIVA = "ACTIVA", "Activa"
        RENOVADA = "RENOVADA", "Renovada"
        FINALIZADA = "FINALIZADA", "Finalizada"

    jugador = models.ForeignKey(
        Jugador,
        on_delete=models.PROTECT,
        related_name="becas",
    )

    fecha_inicio = models.DateField(
        default=timezone.localdate,
    )

    fecha_termino = models.DateField(
        editable=False,
    )

    fecha_finalizacion = models.DateField(
        null=True,
        blank=True,
        editable=False,
        help_text="Fecha efectiva en que se finalizó la beca.",
    )

    motivo_finalizacion = models.TextField(
        blank=True,
        default="",
        help_text="Justificación obligatoria al finalizar la beca.",
    )

    finalizada_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="becas_finalizadas",
    )

    estado = models.CharField(
        max_length=12,
        choices=Estado.choices,
        default=Estado.ACTIVA,
    )

    observaciones = models.TextField(
        blank=True,
        default="",
        help_text="Motivo de la beca o evaluación de su renovación.",
    )

    creado_en = models.DateTimeField(auto_now_add=True)
    actualizado_en = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-fecha_inicio", "jugador__apellidos"]
        verbose_name = "beca"
        verbose_name_plural = "becas"

    def save(self, *args, **kwargs):
        self.fecha_termino = (
            sumar_meses(self.fecha_inicio, 6)
            - timedelta(days=1)
        )
        super().save(*args, **kwargs)

    def vigente_en(self, fecha):
        if not self.fecha_inicio <= fecha <= self.fecha_termino:
          return False

        if (
        self.fecha_finalizacion is not None
        and fecha >= self.fecha_finalizacion
    ):
         return False

        return self.estado in (
        self.Estado.ACTIVA,
        self.Estado.RENOVADA,
        self.Estado.FINALIZADA,
    )


class NotificacionFinanciera(models.Model):
    class Tipo(models.TextChoices):
        NUEVA_CUOTA = "NUEVA_CUOTA", "Nueva cuota"
        AVISO_COBRANZA = "AVISO_COBRANZA", "Aviso de cobranza"
        RECORDATORIO_PREVIO = "RECORDATORIO_PREVIO", "Recordatorio previo al vencimiento"
        RECORDATORIO_VENCIDO = "RECORDATORIO_VENCIDO", "Recordatorio de cuota vencida"
        MOROSIDAD = "MOROSIDAD", "Alerta de morosidad"

    class Estado(models.TextChoices):
        PENDIENTE = "PENDIENTE", "Pendiente"
        ENVIADO = "ENVIADO", "Aceptado por el servidor SMTP; entrega no confirmada"
        NO_VERIFICADO = "NO_VERIFICADO", "Correo pendiente de verificación"
        REINTENTOS_AGOTADOS = "REINTENTOS_AGOTADOS", "Límite de reintentos alcanzado"
        ERROR = "ERROR", "Error de envío"
        SIN_DESTINATARIO = "SIN_DESTINATARIO", "Sin correo registrado"
        MODO_CONSOLA = "MODO_CONSOLA", "Modo de prueba: no enviado al destinatario"

    clave_unica = models.CharField(max_length=180, unique=True)
    tipo = models.CharField(max_length=30, choices=Tipo.choices)
    jugador = models.ForeignKey(
        Jugador, on_delete=models.PROTECT, related_name="notificaciones_financieras"
    )
    cuota = models.ForeignKey(
        Cuota, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="notificaciones_email",
    )
    aviso_cobranza = models.ForeignKey(
        AvisoCobranza, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="notificaciones_email",
    )
    usuario_destinatario = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name="notificaciones_financieras_email",
    )
    destinatario_email = models.EmailField(blank=True, default="")
    asunto = models.CharField(max_length=255)
    contenido = models.TextField()
    estado = models.CharField(
        max_length=20, choices=Estado.choices, default=Estado.PENDIENTE
    )
    intentos = models.PositiveIntegerField(default=0)
    error = models.TextField(blank=True, default="")
    fecha_ultimo_intento = models.DateTimeField(null=True, blank=True)
    fecha_envio = models.DateTimeField(null=True, blank=True)
    creado_en = models.DateTimeField(auto_now_add=True)
    actualizado_en = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-creado_en", "-pk"]
        verbose_name = "notificación financiera por correo"
        verbose_name_plural = "notificaciones financieras por correo"

    def __str__(self):
        return f"{self.get_tipo_display()} · {self.jugador} · {self.get_estado_display()}"

class CorreoFinanzasVerificado(models.Model):
    """Dirección autorizada para notificaciones financieras, validada por el club.

    El registro debe crearse desde Administración solo después de confirmar
    por un canal independiente que la dirección pertenece al apoderado o jugador.
    """

    usuario = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="correos_finanzas_verificados",
    )
    correo = models.EmailField(
        help_text="Dirección confirmada con el titular. No registrar correos de prueba o ficticios."
    )
    activo = models.BooleanField(default=True)
    verificado_en = models.DateTimeField(auto_now_add=True)
    verificado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="verificaciones_correos_finanzas_realizadas",
    )

    class Meta:
        ordering = ["usuario__last_name", "usuario__first_name", "correo"]
        constraints = [
            models.UniqueConstraint(
                fields=["usuario", "correo"],
                name="finanzas_correo_usuario_unico",
            )
        ]
        verbose_name = "correo financiero verificado"
        verbose_name_plural = "correos financieros verificados"

    def save(self, *args, **kwargs):
        self.correo = (self.correo or "").strip().lower()
        super().save(*args, **kwargs)

    def __str__(self):
        estado = "activo" if self.activo else "inactivo"
        return f"{self.usuario} · {self.correo} ({estado})"
