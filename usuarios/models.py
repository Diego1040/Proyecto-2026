from django.conf import settings
from django.contrib.auth.models import AbstractUser, BaseUserManager
from django.core.exceptions import ValidationError
from datetime import date, timedelta

from django.db import models, transaction
from django.utils import timezone

from ayllubasket.fechas import INICIO_CLUB

from .validators import (
    normalizar_rut,
    validar_identidad_perfil,
    validar_relacion_apoderado_jugador,
    validar_rut,
)


class UsuarioManager(BaseUserManager):
    """
    Manager personalizado para Usuario.

    El RUT reemplaza al username como identificador
    de autenticación.
    """

    use_in_migrations = True

    def get_by_natural_key(self, rut):
        return super().get_by_natural_key(normalizar_rut(rut))

    async def aget_by_natural_key(self, rut):
        return await super().aget_by_natural_key(normalizar_rut(rut))

    def create_user(self, rut, password=None, **extra_fields):
        if not rut:
            raise ValueError("El usuario debe tener un RUT.")

        rut = normalizar_rut(rut)
        validar_rut(rut)

        usuario = self.model(
            rut=rut,
            **extra_fields,
        )

        if password:
            usuario.set_password(password)
        else:
            usuario.set_unusable_password()

        usuario.save(using=self._db)

        return usuario

    def create_superuser(self, rut, password=None, **extra_fields):
        extra_fields.setdefault("is_staff", True)
        extra_fields.setdefault("is_superuser", True)
        extra_fields.setdefault("is_active", True)

        if extra_fields.get("is_staff") is not True:
            raise ValueError(
                "El superusuario debe tener is_staff=True."
            )

        if extra_fields.get("is_superuser") is not True:
            raise ValueError(
                "El superusuario debe tener is_superuser=True."
            )

        if not password:
            raise ValueError(
                "El superusuario debe tener una contraseña."
            )

        return self.create_user(
            rut=rut,
            password=password,
            **extra_fields,
        )


class Usuario(AbstractUser):
    """
    Usuario utilizado exclusivamente para autenticación,
    autorización y acceso al sistema.

    Los datos deportivos pertenecen a modelos como
    Jugador y Apoderado.
    """

    username = None

    rut = models.CharField(
        "RUT",
        max_length=12,
        unique=True,
        validators=[validar_rut],
        help_text="RUT sin puntos. Ejemplo: 12345678-5",
    )

    updated_at = models.DateTimeField(
        auto_now=True,
    )

    activado_en = models.DateTimeField(
        null=True,
        blank=True,
        editable=False,
    )

    telefono = models.CharField(
    "Teléfono personal",
    max_length=20,
    blank=True,
    default="",
    db_default="",
)

    objects = UsuarioManager()

    USERNAME_FIELD = "rut"
    REQUIRED_FIELDS = []

    class Meta:
        verbose_name = "usuario"
        verbose_name_plural = "usuarios"
        ordering = ["rut"]
        permissions = [
            ("gestionar_estado_usuario", "Puede activar e inactivar cuentas de usuario"),
        ]

    def clean(self):
        super().clean()

        if self.rut:
            self.rut = normalizar_rut(self.rut)
            validar_rut(self.rut)

        self._validar_rut_vinculado()

    def _validar_rut_vinculado(self, using=None):
        if self._state.adding:
            return

        alias = using or self._state.db
        ruts_perfiles = [
            *Jugador.objects.using(alias).filter(
                usuario_id=self.pk,
            ).values_list("rut", flat=True),
            *Apoderado.objects.using(alias).filter(
                usuario_id=self.pk,
            ).values_list("rut", flat=True),
        ]
        if not ruts_perfiles:
            return

        rut_original = type(self).objects.using(alias).values_list(
            "rut", flat=True,
        ).get(pk=self.pk)
        if normalizar_rut(rut_original) != self.rut or any(
            normalizar_rut(rut) != self.rut for rut in ruts_perfiles
        ):
            raise ValidationError({
                "rut": (
                    "El RUT de una cuenta vinculada no se puede modificar. "
                    "Solicita una corrección administrativa de identidad."
                ),
            })

    def save(self, *args, **kwargs):
        if self.rut:
            self.rut = normalizar_rut(self.rut)
            validar_rut(self.rut)

        self._validar_rut_vinculado(using=kwargs.get("using"))
        super().save(*args, **kwargs)

    def __str__(self):
        return self.rut

class Categoria(models.Model):
    class Rama(models.TextChoices):
        MIXTO = "MIXTO", "Mixto"
        DAMAS = "DAMAS", "Damas"
        VARONES = "VARONES", "Varones"

    nombre = models.CharField(
        max_length=50,
        unique=True,
    )

    rama = models.CharField(
        max_length=10,
        choices=Rama.choices,
    )

    activa = models.BooleanField(
        default=True,
    )

    orden = models.PositiveSmallIntegerField()

    class Meta:
        verbose_name = "categoría"
        verbose_name_plural = "categorías"
        ordering = ["orden", "nombre"]

    def __str__(self):
        return self.nombre

class ReglaCategoria(models.Model):
    categoria = models.ForeignKey(
        Categoria,
        on_delete=models.PROTECT,
        related_name="reglas",
    )

    edad_min = models.PositiveSmallIntegerField()

    edad_max = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
    )

    temporada = models.PositiveSmallIntegerField()

    activa = models.BooleanField(
        default=True,
    )

    class Meta:
        verbose_name = "regla de categoría"
        verbose_name_plural = "reglas de categorías"

        ordering = [
            "temporada",
            "edad_min",
            "categoria_id",
        ]

        constraints = [
            models.UniqueConstraint(
                fields=["categoria", "temporada"],
                name="unique_categoria_temporada",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(edad_max__isnull=True)
                    | models.Q(edad_max__gte=models.F("edad_min"))
                ),
                name="edad_max_mayor_igual_edad_min",
            ),
        ]

    def __str__(self):
        if self.edad_max is None:
            rango = f"{self.edad_min}+"
        else:
            rango = f"{self.edad_min}-{self.edad_max}"

        return (
            f"{self.categoria.nombre} "
            f"({rango}) - {self.temporada}"
        )

class Jugador(models.Model):
    class Rama(models.TextChoices):
        DAMAS = "DAMAS", "Damas"
        VARONES = "VARONES", "Varones"

    class Estado(models.TextChoices):
        PENDIENTE = "PENDIENTE", "Pendiente"
        ACTIVO = "ACTIVO", "Activo"
        INACTIVO = "INACTIVO", "Inactivo"
        RECHAZADO = "RECHAZADO", "Rechazado"

    class Procedencia(models.TextChoices):
        INDEPENDIENTE = "INDEPENDIENTE", "Independiente"
        OTRO_CLUB = "OTRO_CLUB", "Otro club"

    usuario = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="jugador",
    )

    becado = models.BooleanField(
    default=False,
    verbose_name="Beca completa",
    help_text=(
        "Si está activada, el jugador queda exento "
        "de la mensualidad."
    )
    )

    rut = models.CharField(
        max_length=12,
        unique=True,
        validators=[validar_rut],
    )

    nombres = models.CharField(
        max_length=100,
    )

    apellidos = models.CharField(
        max_length=100,
    )

    email = models.EmailField(blank=True, default="")

    fecha_nacimiento = models.DateField()

    rama = models.CharField(
        max_length=10,
        choices=Rama.choices,
    )

    telefono = models.CharField(
        max_length=20,
        blank=True,
    )

    nombre_contacto_emergencia = models.CharField(
        max_length=150,
        blank=True,
    )

    telefono_contacto_emergencia = models.CharField(
        max_length=20,
        blank=True,
    )

    estado = models.CharField(
        max_length=10,
        choices=Estado.choices,
        default=Estado.PENDIENTE,
    )

    categoria_actual = models.ForeignKey(
        Categoria,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="jugadores",
    )

    fecha_ingreso = models.DateField(
        null=True,
        blank=True,
    )

    procedencia = models.CharField(
        max_length=20,
        choices=Procedencia.choices,
        default=Procedencia.INDEPENDIENTE,
        blank=True,
    )

    club_anterior = models.CharField(
        max_length=150,
        blank=True,
    )

    peso_kg = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        null=True,
        blank=True,
    )

    talla_cm = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        null=True,
        blank=True,
    )

    created_at = models.DateTimeField(
        auto_now_add=True,
    )

    updated_at = models.DateTimeField(
        auto_now=True,
    )

    class Meta:
        verbose_name = "jugador"
        verbose_name_plural = "jugadores"
        ordering = ["apellidos", "nombres"]

    def __str__(self):
        return f"{self.nombres} {self.apellidos} ({self.rut})"

    @property
    def edad(self):
        if not self.fecha_nacimiento:
            return None

        hoy = timezone.localdate()

        return (
            hoy.year
            - self.fecha_nacimiento.year
            - (
                (hoy.month, hoy.day)
                < (
                    self.fecha_nacimiento.month,
                    self.fecha_nacimiento.day,
                )
            )
        )

    def clean(self):
        super().clean()

        errores = {}

        if self.rut:
            self.rut = normalizar_rut(self.rut)
        
        if (
            self.usuario
            and normalizar_rut(self.usuario.rut) != self.rut
        ):
            errores["usuario"] = (
                "El RUT de la cuenta debe coincidir "
                "con el RUT del jugador."
            )

        if (
            self.fecha_nacimiento
            and self.fecha_nacimiento > timezone.localdate()
        ):
            errores["fecha_nacimiento"] = (
                "La fecha de nacimiento no puede estar en el futuro."
            )

        if (
            self.procedencia == self.Procedencia.OTRO_CLUB
            and not self.club_anterior.strip()
        ):
            errores["club_anterior"] = (
                "Debe indicar el club anterior."
            )

        if errores:
            raise ValidationError(errores)

        validar_identidad_perfil(self)

    def save(self, *args, **kwargs):
        if self.rut:
            self.rut = normalizar_rut(self.rut)
            validar_rut(self.rut)

        validar_identidad_perfil(self)
        super().save(*args, **kwargs)

class Apoderado(models.Model):
    """
    Datos de la persona responsable de uno o más jugadores.
    """
    usuario = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="apoderado",
    )

    rut = models.CharField(
        max_length=12,
        unique=True,
        validators=[validar_rut],
    )

    nombres = models.CharField(
        max_length=100,
    )

    apellidos = models.CharField(
        max_length=100,
    )

    email = models.EmailField(blank=True, default="")

    telefono = models.CharField(
        max_length=20,
    )

    created_at = models.DateTimeField(
        auto_now_add=True,
    )

    updated_at = models.DateTimeField(
        auto_now=True,
    )

    class Meta:
        verbose_name = "apoderado"
        verbose_name_plural = "apoderados"
        ordering = ["apellidos", "nombres"]

    def __str__(self):
        return f"{self.nombres} {self.apellidos} ({self.rut})"

    def clean(self):
        super().clean()

        if self.rut:
            self.rut = normalizar_rut(self.rut)

        if (
            self.usuario
            and normalizar_rut(self.usuario.rut) != self.rut
        ):
            raise ValidationError({
                "usuario": (
                    "El RUT de la cuenta debe coincidir "
                    "con el RUT del apoderado."
                )
            })

        validar_identidad_perfil(self)

    def save(self, *args, **kwargs):
        if self.rut:
            self.rut = normalizar_rut(self.rut)
            validar_rut(self.rut)

        validar_identidad_perfil(self)
        super().save(*args, **kwargs)

class ApoderadoJugador(models.Model):
    apoderado = models.ForeignKey(
        Apoderado,
        on_delete=models.CASCADE,
        related_name="vinculos_jugadores",
    )

    jugador = models.ForeignKey(
        Jugador,
        on_delete=models.CASCADE,
        related_name="vinculos_apoderados",
    )

    parentesco = models.CharField(
        max_length=50,
    )

    es_principal = models.BooleanField(
        default=False,
    )

    puede_gestionar = models.BooleanField(
        default=True,
    )

    activo = models.BooleanField(
        default=True,
    )

    created_at = models.DateTimeField(
        auto_now_add=True,
    )

    class Meta:
        verbose_name = "relacion apoderado-jugador"
        verbose_name_plural = "relaciones apoderado-jugador"

        constraints = [
            models.UniqueConstraint(
                fields=["apoderado", "jugador"],
                name="unique_apoderado_jugador",
            ),
        ]

    def __str__(self):
        return f"{self.apoderado} → {self.jugador}"

    def clean(self):
        super().clean()

        if self.jugador_id and self.apoderado_id:
            validar_relacion_apoderado_jugador(
                jugador=self.jugador,
                apoderado=self.apoderado,
            )

        errores = {}

        if self.es_principal and not self.activo:
            errores["es_principal"] = (
                "Un apoderado principal debe estar activo."
            )

        if (
            self.es_principal
            and self.activo
            and self.jugador_id
        ):
            principales = ApoderadoJugador.objects.filter(
                jugador_id=self.jugador_id,
                es_principal=True,
                activo=True,
            )

            if self.pk:
                principales = principales.exclude(pk=self.pk)

            if principales.exists():
                errores["es_principal"] = (
                    "El jugador ya tiene un apoderado principal activo."
                )

        if errores:
            raise ValidationError(errores)

    def save(self, *args, **kwargs):
        validar_relacion_apoderado_jugador(
            jugador=self.jugador,
            apoderado=self.apoderado,
        )
        super().save(*args, **kwargs)

class SolicitudInscripcion(models.Model):
    class Estado(models.TextChoices):
        PENDIENTE = "PENDIENTE", "Pendiente"
        EN_REVISION = "EN_REVISION", "En revision"
        APROBADA = "APROBADA", "Aprobada"
        RECHAZADA = "RECHAZADA", "Rechazada"

    jugador = models.ForeignKey(
        Jugador,
        on_delete=models.PROTECT,
        related_name="solicitudes_inscripcion",
    )

    solicitante = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="solicitudes_realizadas",
    )

    fecha_solicitud = models.DateTimeField(
        auto_now_add=True,
    )

    estado = models.CharField(
        max_length=20,
        choices=Estado.choices,
        default=Estado.PENDIENTE,
    )

    procedencia = models.CharField(
        max_length=20,
        choices=Jugador.Procedencia.choices,
    )

    club_anterior = models.CharField(
        max_length=150,
        blank=True,
    )

    observaciones = models.TextField(
        blank=True,
    )

    consentimiento = models.BooleanField(
        default=False,
    )

    revisado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="solicitudes_revisadas",
    )

    usuario_autorizado = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="solicitudes_autorizadoras",
    )

    fecha_revision = models.DateTimeField(
        null=True,
        blank=True,
    )

    motivo_rechazo = models.TextField(
        blank=True,
    )

    class Meta:
        verbose_name = "solicitud de inscripcion"
        verbose_name_plural = "solicitudes de inscripcion"
        ordering = ["-fecha_solicitud"]

    def __str__(self):
        return (
            f"Solicitud #{self.pk} - "
            f"{self.jugador} - "
            f"{self.get_estado_display()}"
        )

    def clean(self):
        super().clean()

        errores = {}

        if (
            self.procedencia == Jugador.Procedencia.OTRO_CLUB
            and not self.club_anterior.strip()
        ):
            errores["club_anterior"] = (
                "Debe indicar el club anterior."
            )

        if not self.consentimiento:
            errores["consentimiento"] = (
                "Debe existir consentimiento para enviar la solicitud."
            )

        if self.estado == self.Estado.RECHAZADA:
            if not self.motivo_rechazo.strip():
                errores["motivo_rechazo"] = (
                    "Debe indicar el motivo del rechazo."
                )

            if not self.revisado_por:
                errores["revisado_por"] = (
                    "Debe indicar quien reviso la solicitud."
                )

            if not self.fecha_revision:
                errores["fecha_revision"] = (
                    "Debe registrar la fecha de revision."
                )

        if self.estado == self.Estado.APROBADA:
            if not self.revisado_por:
                errores["revisado_por"] = (
                    "Debe indicar quien aprobo la solicitud."
                )

            if not self.fecha_revision:
                errores["fecha_revision"] = (
                    "Debe registrar la fecha de revision."
                )

        if errores:
            raise ValidationError(errores)

class HistorialCategoria(models.Model):
    class TipoCambio(models.TextChoices):
        AUTOMATICO = "AUTOMATICO", "Asignación automática"
        RESTAURACION = "RESTAURACION", "Restauración"
        EXCEPCION_MANUAL = (
            "EXCEPCION_MANUAL",
            "Excepción deportiva",
        )
        CAMBIO_TEMPORADA = (
            "CAMBIO_TEMPORADA",
            "Cambio de temporada",
        )

    jugador = models.ForeignKey(
        Jugador,
        on_delete=models.CASCADE,
        related_name="historial_categorias",
    )

    categoria_anterior = models.ForeignKey(
        Categoria,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="historial_como_anterior",
    )

    categoria_nueva = models.ForeignKey(
        Categoria,
        on_delete=models.PROTECT,
        related_name="historial_como_nueva",
    )

    tipo_cambio = models.CharField(
        max_length=20,
        choices=TipoCambio.choices,
    )

    motivo = models.TextField(
        blank=True,
    )

    cambiado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="cambios_categoria_realizados",
    )

    fecha = models.DateTimeField(
        auto_now_add=True,
    )

    class Meta:
        verbose_name = "historial de categoria"
        verbose_name_plural = "historiales de categorias"
        ordering = ["-fecha"]

    def __str__(self):
        return (
            f"{self.jugador} → "
            f"{self.categoria_nueva} "
            f"({self.get_tipo_cambio_display()})"
        )

    def clean(self):
        super().clean()

        errores = {}

        if (
            self.tipo_cambio in (self.TipoCambio.EXCEPCION_MANUAL, self.TipoCambio.RESTAURACION)
        ):
            if not self.motivo.strip():
                errores["motivo"] = (
                    "Indica el motivo del cambio."
                )

            if not self.cambiado_por:
                errores["cambiado_por"] = (
                    "Indica quién realizó el cambio."
                )

        if (
            self.categoria_anterior_id
            and self.categoria_anterior_id
            == self.categoria_nueva_id
        ):
            errores["categoria_nueva"] = (
                "La categoria nueva debe ser distinta "
                "de la categoria anterior."
            )

        if errores:
            raise ValidationError(errores)


class CategoriaAlertaSalud(models.TextChoices):
    LESIONES = "LESIONES", "Lesiones deportivas"
    RESPIRATORIA = "RESPIRATORIA", "Enfermedades respiratorias"
    CARDIOVASCULAR = "CARDIOVASCULAR", "Salud cardiovascular"
    SALUD_MENTAL = "SALUD_MENTAL", "Salud mental y bienestar psicológico"
    QUIRURGICA = "QUIRURGICA", "Antecedentes quirúrgicos"
    OTRA = "OTRA", "Otras condiciones de salud"


class SubcategoriaAlertaSalud(models.TextChoices):
    MUSCULAR = "MUSCULAR", "Muscular"
    ARTICULAR_LIGAMENTOSA = "ARTICULAR_LIGAMENTOSA", "Articular y ligamentosa"
    TENDINOSA = "TENDINOSA", "Tendinosa"
    OSEA = "OSEA", "Ósea"
    OTRA_LESION = "OTRA_LESION", "Otra lesión deportiva"
    ASMA = "ASMA", "Asma"
    OTRA_RESPIRATORIA = "OTRA_RESPIRATORIA", "Otra condición respiratoria"
    CONDICION_CARDIOVASCULAR = "CONDICION_CARDIOVASCULAR", "Condición cardiovascular relevante"
    BIENESTAR_EMOCIONAL = "BIENESTAR_EMOCIONAL", "Consideración de bienestar emocional"
    ANTECEDENTE_QUIRURGICO = "ANTECEDENTE_QUIRURGICO", "Antecedente quirúrgico"
    RECUPERACION_POSTOPERATORIA = "RECUPERACION_POSTOPERATORIA", "Recuperación postoperatoria"
    OTRA_CONDICION = "OTRA_CONDICION", "Otra condición"


class TemporalidadAlertaSalud(models.TextChoices):
    AGUDA = "AGUDA", "Aguda"
    CRONICA = "CRONICA", "Crónica"
    RECURRENTE = "RECURRENTE", "Recurrente"


SUBCATEGORIAS_SALUD_POR_CATEGORIA = {
    CategoriaAlertaSalud.LESIONES: (
        SubcategoriaAlertaSalud.MUSCULAR,
        SubcategoriaAlertaSalud.ARTICULAR_LIGAMENTOSA,
        SubcategoriaAlertaSalud.TENDINOSA,
        SubcategoriaAlertaSalud.OSEA,
        SubcategoriaAlertaSalud.OTRA_LESION,
    ),
    CategoriaAlertaSalud.RESPIRATORIA: (
        SubcategoriaAlertaSalud.ASMA,
        SubcategoriaAlertaSalud.OTRA_RESPIRATORIA,
    ),
    CategoriaAlertaSalud.CARDIOVASCULAR: (
        SubcategoriaAlertaSalud.CONDICION_CARDIOVASCULAR,
    ),
    CategoriaAlertaSalud.SALUD_MENTAL: (
        SubcategoriaAlertaSalud.BIENESTAR_EMOCIONAL,
    ),
    CategoriaAlertaSalud.QUIRURGICA: (
        SubcategoriaAlertaSalud.ANTECEDENTE_QUIRURGICO,
        SubcategoriaAlertaSalud.RECUPERACION_POSTOPERATORIA,
    ),
    CategoriaAlertaSalud.OTRA: (
        SubcategoriaAlertaSalud.OTRA_CONDICION,
    ),
}


class AlertaSalud(models.Model):
    jugador = models.ForeignKey(
        Jugador,
        on_delete=models.CASCADE,
        related_name="alertas_salud",
    )

    # Se conservan tipo y descripcion para compatibilidad con registros históricos.
    categoria = models.CharField(
        max_length=20, choices=CategoriaAlertaSalud.choices, blank=True, default="",
    )
    subcategoria = models.CharField(
        max_length=35, choices=SubcategoriaAlertaSalud.choices, blank=True, default="",
    )
    temporalidad = models.CharField(
        max_length=12, choices=TemporalidadAlertaSalud.choices, blank=True, default="",
    )

    tipo = models.CharField(
        max_length=100,
    )

    descripcion = models.TextField()

    activa = models.BooleanField(
        default=True,
    )

    created_at = models.DateTimeField(
        auto_now_add=True,
    )

    updated_at = models.DateTimeField(
        auto_now=True,
    )

    class Meta:
        verbose_name = "alerta de salud"
        verbose_name_plural = "alertas de salud"
        ordering = ["-activa", "tipo"]

    def __str__(self):
        return f"{self.jugador} - {self.tipo}"

class Auditoria(models.Model):
    usuario = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="acciones_auditoria",
    )

    accion = models.CharField(
        max_length=100,
    )

    entidad = models.CharField(
        max_length=100,
    )

    entidad_id = models.PositiveBigIntegerField(
        null=True,
        blank=True,
    )

    detalle = models.JSONField(
        default=dict,
        blank=True,
    )

    fecha = models.DateTimeField(
        auto_now_add=True,
    )

    class Meta:
        verbose_name = "auditoria"
        verbose_name_plural = "auditorias"
        ordering = ["-fecha"]

    def __str__(self):
        return (
            f"{self.accion} - "
            f"{self.entidad} #{self.entidad_id}"
        )


class PeriodoInactividad(models.Model):
    class Motivo(models.TextChoices):
        SALUD = "SALUD", "Salud o recuperación médica"
        LESION = "LESION", "Lesión"
        ENFERMEDAD = "ENFERMEDAD", "Enfermedad o recuperación médica"
        ESTUDIOS = "ESTUDIOS", "Estudios"
        VIAJE = "VIAJE", "Viaje o ausencia prolongada"
        PERSONAL_FAMILIAR = "PERSONAL_FAMILIAR", "Motivos personales o familiares"
        RECESO_PERSONAL = "RECESO_PERSONAL", "Receso personal"  # Valor histórico
        OTRO = "OTRO", "Otro"

    jugador = models.ForeignKey(
        Jugador,
        on_delete=models.PROTECT,
        related_name="periodos_inactividad",
    )

    motivo = models.CharField(
        max_length=20,
        choices=Motivo.choices,
    )

    fecha_inicio = models.DateField()
    fecha_prevista = models.DateField(null=True, blank=True)
    iniciado = models.BooleanField(default=True)
    cancelado = models.BooleanField(default=False)
    cierre_automatico = models.BooleanField(default=False)
    version = models.PositiveIntegerField(default=0)

    @property
    def estado_periodo(self):
        if self.cancelado:
            return "Cancelado"
        if self.fecha_reactivacion:
            return "Finalizado"
        return "Vigente" if self.iniciado else "Programado"

    @property
    def revision(self):
        return f"{self.pk}:{self.version}" if self.version else str(self.pk)

    @property
    def duracion(self):
        fin = self.fecha_reactivacion or self.fecha_prevista
        return (fin - self.fecha_inicio).days if fin else None

    @property
    def primera_reincorporacion_manual(self):
        return max(self.fecha_inicio, timezone.localtime(self.creado_en).date())

    @property
    def duracion_prevista(self):
        if self.fecha_prevista:
            return (self.fecha_prevista - self.fecha_inicio).days
        return None

    @property
    def duracion_efectiva(self):
        if self.fecha_reactivacion:
            return (self.fecha_reactivacion - self.fecha_inicio).days
        return None

    @property
    def finalizacion_anticipada(self):
        return (self.fecha_reactivacion and self.fecha_prevista
                and self.fecha_reactivacion < self.fecha_prevista)

    @property
    def ultimo_dia_inactivo(self):
        fin = self.fecha_reactivacion or self.fecha_prevista
        if not self.cancelado and fin and fin > self.fecha_inicio:
            return fin - timedelta(days=1)
        return None

    @property
    def restantes(self):
        if self.fecha_prevista and self.estado_periodo == "Vigente":
            return max(0, (self.fecha_prevista - timezone.localdate()).days)
        return None

    fecha_reactivacion = models.DateField(
        null=True,
        blank=True,
        help_text=(
            "Fecha efectiva de reincorporación. "
            "Déjala vacía mientras siga inactivo."
        ),
    )

    observaciones = models.TextField(
        blank=True,
        default="",
    )

    registrado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="inactividades_registradas",
    )

    reactivado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="inactividades_reactivadas",
    )

    creado_en = models.DateTimeField(auto_now_add=True)
    actualizado_en = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "periodo de inactividad"
        verbose_name_plural = "periodos de inactividad"
        ordering = ["-fecha_inicio"]

        constraints = [
            models.UniqueConstraint(
                fields=["jugador"],
                condition=models.Q(
                    fecha_reactivacion__isnull=True, cancelado=False
                ),
                name="un_periodo_abierto_por_jugador",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(fecha_reactivacion__isnull=True)
                    | models.Q(
                        fecha_reactivacion__gte=models.F(
                            "fecha_inicio"
                        )
                    )
                ),
                name="fecha_reactivacion_valida",
            ),
        ]

    def clean(self):
        super().clean()
        errores = {}

        hoy = timezone.localdate()

        if self.jugador_id and self.fecha_inicio:
            limite = max(INICIO_CLUB, self.jugador.fecha_nacimiento)
            if self.jugador.fecha_ingreso:
                limite = max(limite, self.jugador.fecha_ingreso)
            if self.fecha_inicio < limite:
                # Un inicio histórico de solo lectura no impide cerrar el período.
                mismo_inicio = self.pk and type(self).objects.filter(pk=self.pk, fecha_inicio=self.fecha_inicio).exists()
                if not mismo_inicio:
                    errores["fecha_inicio"] = f"El inicio debe ser el {limite:%d/%m/%Y} o posterior."
            if self.fecha_reactivacion and self.fecha_reactivacion < limite:
                errores["fecha_reactivacion"] = f"La reincorporación debe ser el {limite:%d/%m/%Y} o posterior."

        if self.fecha_prevista and self.fecha_inicio and not 1 <= (self.fecha_prevista - self.fecha_inicio).days <= 365:
            errores["fecha_prevista"] = "La duración debe ser de 1 a 365 días."
        if self._state.adding and self.fecha_prevista and self.fecha_prevista <= hoy:
            errores["fecha_prevista"] = "Selecciona una reincorporación posterior a hoy."
        if self.fecha_inicio and self.fecha_inicio > hoy + timedelta(days=30):
            errores["fecha_inicio"] = (
                "Puedes programar el inicio hasta 30 días desde hoy."
            )

        if (
            self.fecha_reactivacion
            and self.fecha_reactivacion > hoy
        ):
            errores["fecha_reactivacion"] = (
                "La reactivación debe registrarse cuando "
                "el jugador efectivamente se reincorpore."
            )

        if (
            self.fecha_inicio
            and self.fecha_reactivacion
            and self.fecha_reactivacion < self.fecha_inicio
        ):
            errores["fecha_reactivacion"] = (
                "La fecha de reactivación no puede ser anterior "
                "a la fecha de inicio."
            )

        if self._state.adding and self.fecha_reactivacion:
            errores["fecha_reactivacion"] = (
                "Primero registra la inactividad. "
                "La reincorporación se registra después."
            )

        if self._state.adding and self.jugador_id:
            if self.jugador.estado in (Jugador.Estado.PENDIENTE, Jugador.Estado.RECHAZADO):
                errores["jugador"] = (
                    "Solo se puede registrar inactividad "
                    "para un jugador ya aprobado."
                )

        if self.jugador_id and self.fecha_inicio and not self.cancelado:
            fin_nuevo = self.fecha_reactivacion or date.max

            existentes = (
                type(self).objects.filter(
                    jugador_id=self.jugador_id, cancelado=False
                )
                .exclude(pk=self.pk)
            )

            for existente in existentes:
                fin_existente = (
                    existente.fecha_reactivacion or date.max
                )

                se_superponen = (
                    self.fecha_inicio <= fin_existente
                    and existente.fecha_inicio <= fin_nuevo
                )

                if se_superponen:
                    mensaje = f"El inicio se superpone con el período del {existente.fecha_inicio:%d/%m/%Y}"
                    if existente.fecha_reactivacion:
                        siguiente = existente.fecha_reactivacion + timedelta(days=1)
                        mensaje += f" al {existente.fecha_reactivacion:%d/%m/%Y}. Primera fecha posterior: {siguiente:%d/%m/%Y}."
                    else:
                        mensaje += ", que aún está abierto."
                    errores["fecha_inicio"] = mensaje
                    break

        if errores:
            raise ValidationError(errores)

    def save(self, *args, **kwargs):
        using = (
            kwargs.get("using")
            or self._state.db
            or "default"
        )

        with transaction.atomic(using=using):
            jugadores = Jugador.objects.using(using).filter(pk=self.jugador_id)
            jugadores.select_for_update().get()
            anterior = None if self._state.adding else type(self).objects.using(using).get(pk=self.pk)
            if self._state.adding:
                self.iniciado = self.fecha_inicio <= timezone.localdate()
            self.full_clean()
            super().save(*args, **kwargs)
            if self.estado_periodo == "Vigente" and (not anterior or not anterior.iniciado):
                jugadores.filter(estado=Jugador.Estado.ACTIVO).update(estado=Jugador.Estado.INACTIVO)
            elif anterior and anterior.estado_periodo == "Vigente" and self.fecha_reactivacion:
                jugadores.filter(estado=Jugador.Estado.INACTIVO).update(estado=Jugador.Estado.ACTIVO)

    def __str__(self):
        return (
            f"{self.jugador} - {self.get_motivo_display()} "
            f"({self.fecha_inicio:%d/%m/%Y})"
        )

class EventoInactividad(models.Model):
    periodo = models.ForeignKey(PeriodoInactividad, on_delete=models.PROTECT, related_name="eventos")
    accion = models.CharField(max_length=40)
    responsable = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT)
    fecha = models.DateTimeField(auto_now_add=True)
    anterior = models.JSONField(default=dict)
    nuevo = models.JSONField(default=dict)
    motivo = models.TextField(blank=True)
    correo = models.CharField(max_length=24, default="Pendiente")

    class Meta:
        ordering = ["-fecha", "-pk"]

    @property
    def cambios(self):
        if not self.anterior:
            return []
        fechas = {"Inicio", "Reincorporación prevista", "Reincorporación efectiva"}

        def mostrar(campo, valor):
            if campo in fechas and valor:
                return date.fromisoformat(valor).strftime("%d/%m/%Y")
            return valor

        return [(campo, mostrar(campo, antes), mostrar(campo, self.nuevo.get(campo)))
                for campo, antes in self.anterior.items() if antes != self.nuevo.get(campo)]

    @property
    def fecha_efectiva(self):
        if self.accion in ("Registro", "Inicio automático"):
            valor = self.nuevo.get("Inicio")
        elif self.accion.startswith("Reincorporación"):
            valor = self.nuevo.get("Reincorporación efectiva")
        else:
            return None
        return date.fromisoformat(valor) if valor else None
