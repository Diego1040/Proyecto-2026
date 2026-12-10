from django.conf import settings
from django.db import models
from django.utils import timezone

from usuarios.models import (Categoria, Jugador, CategoriaAlertaSalud, SubcategoriaAlertaSalud, TemporalidadAlertaSalud)

# Create your models here.
class Entrenamiento(models.Model):
    categoria = models.ForeignKey(Categoria, on_delete=models.PROTECT, related_name='entrenamientos',)
    nombre = models.CharField(max_length=100)
    descripcion = models.TextField(blank=True)
    duracion = models.IntegerField(help_text="Duración en minutos")
    fecha = models.DateField()
    creado_por = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='entrenamientos_creados')
    creado_en = models.DateTimeField(auto_now_add=True)
    #HU-06
    hora_inicio = models.TimeField(null=True, blank=True)
    objetivo = models.TextField(blank=True)
    responsable = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='entrenamiento_a_cargo',
    )

    class Meta:
        ordering = ['-fecha', '-creado_en']

    def __str__(self):
        return f"{self.nombre} - {self.categoria.nombre} - {self.fecha:%d-%m-%Y}"

class Asistencia(models.Model):
    class Estado(models.TextChoices):
        PRESENTE = 'PRESENTE', 'Presente'
        AUSENTE = 'AUSENTE', 'Ausente'
        JUSTIFICADO = 'JUSTIFICADO', 'Justificado'

    entrenamiento = models.ForeignKey(Entrenamiento, on_delete=models.PROTECT, related_name='asistencias')
    jugador = models.ForeignKey(Jugador, on_delete=models.PROTECT, related_name='asistencias')
    estado = models.CharField(max_length=20, choices=Estado.choices, default=Estado.PRESENTE)
    registrado_por = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='asistencias_registradas')
    registrado_en = models.DateTimeField(auto_now_add=True)
    modificado_en = models.DateTimeField(auto_now=True)
    motivo_modificacion = models.TextField(blank=True)
    # Motivo de la ausencia cuando el estado es "Justificado"
    justificacion = models.CharField(max_length=200, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['entrenamiento', 'jugador'], name='asistencia_unica_por_asistencia')
        ]

    def __str__(self):
        return f"{self.jugador.nombres} - {self.entrenamiento.nombre} - {self.get_estado_display()}"

class PerfilEntrenador(models.Model):
    usuario = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='perfil_entrenador')
    categorias = models.ManyToManyField(Categoria, blank=True, related_name='entrenadores')

    class Meta:
        verbose_name = 'Perfil de Entrenador'
        verbose_name_plural = 'Perfiles de Entrenadores'

    def __str__(self):
        return f"Entrenador: {self.usuario.get_full_name() or self.usuario.rut}"

class AsignacionCuerpoTecnico(models.Model):
    """Función que cumple una persona del cuerpo técnico en una categoría."""

    class Funcion(models.TextChoices):
        ENTRENADOR_PRINCIPAL = "ENTRENADOR_PRINCIPAL", "Entrenador principal"
        ASISTENTE = "ASISTENTE", "Asistente"
        GENERAL = "GENERAL", "Entrenador general"
        SIN_DEFINIR = "SIN_DEFINIR", "Función por definir"

    perfil = models.ForeignKey(
        PerfilEntrenador,
        on_delete=models.PROTECT,
        related_name="asignaciones",
    )
    categoria = models.ForeignKey(
        Categoria,
        on_delete=models.PROTECT,
        related_name="asignaciones_cuerpo_tecnico",
    )
    funcion = models.CharField(
        max_length=24,
        choices=Funcion.choices,
        default=Funcion.SIN_DEFINIR,
    )
    activa = models.BooleanField(default=True)
    fecha_asignacion = models.DateTimeField(auto_now_add=True)
    fecha_retiro = models.DateTimeField(null=True, blank=True)
    asignada_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="asignaciones_cuerpo_tecnico_creadas",
    )

    class Meta:
        verbose_name = "asignación del cuerpo técnico"
        verbose_name_plural = "asignaciones del cuerpo técnico"
        ordering = ["categoria__orden", "categoria__nombre", "-fecha_asignacion"]
        constraints = [
            models.UniqueConstraint(
                fields=["perfil", "categoria"],
                condition=models.Q(activa=True),
                name="asignacion_activa_unica_por_categoria",
            ),
        ]

    def __str__(self):
        return f"{self.perfil.usuario} · {self.categoria} · {self.get_funcion_display()}"


class InvitacionCuerpoTecnico(models.Model):
    """Invitación de un integrante nuevo para activar su cuenta."""

    usuario = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="invitacion_cuerpo_tecnico",
    )
    creada_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="invitaciones_cuerpo_tecnico_creadas",
    )
    creada_en = models.DateTimeField(auto_now_add=True)
    expira_en = models.DateTimeField()
    usada_en = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "invitación del cuerpo técnico"
        verbose_name_plural = "invitaciones del cuerpo técnico"

    def __str__(self):
        return f"Invitación para {self.usuario}"


class Evento(models.Model):
    class Tipo(models.TextChoices):
        PARTIDO = "PARTIDO", "Partido"
        VIAJE = "VIAJE", "Viaje"
        CAMPEONATO = "CAMPEONATO", "Campeonato"
        CLUB = "CLUB", "Actividad del club"

    tipo = models.CharField(max_length=20, choices=Tipo.choices)
    titulo = models.CharField(max_length=150)
    categoria = models.ForeignKey(
        Categoria,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="eventos",
    )
    fecha = models.DateField()
    hora = models.TimeField()
    lugar = models.CharField(max_length=200)
    descripcion = models.TextField(blank=True)
    creado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="eventos_creados",
    )
    creado_en = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["fecha", "hora"]

    def __str__(self):
        return f"{self.get_tipo_display()} - {self.titulo} ({self.fecha:%d-%m-%Y})"

class AvisoPartido(models.Model):
    evento = models.ForeignKey(Evento, on_delete=models.CASCADE, related_name="avisos")
    destinatario = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="avisos_partidos",
    )
    leido_en = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["destinatario", "evento"], name="deportivo_aviso_partido_unico",
            ),
        ]


class Nomina(models.Model):
    categoria = models.ForeignKey(
        Categoria,
        on_delete=models.PROTECT,
        related_name="nominas",
    )
    # Partido o campeonato del calendario (opcional)
    evento = models.ForeignKey(
        Evento,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="nominas",
    )
    titulo = models.CharField(max_length=150)
    fecha = models.DateField()
    lugar = models.CharField(max_length=200, blank=True)
    observaciones = models.TextField(blank=True)
    creado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="nominas_creadas",
    )
    creado_en = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-fecha", "-creado_en"]

    def __str__(self):
        return f"Nómina {self.titulo} - {self.categoria} ({self.fecha:%d-%m-%Y})"


class NominaJugador(models.Model):
    nomina = models.ForeignKey(
        Nomina,
        on_delete=models.CASCADE,
        related_name="integrantes",
    )
    jugador = models.ForeignKey(
        Jugador,
        on_delete=models.PROTECT,
        related_name="nominas",
    )
    # Foto del momento: la asistencia que tenía cuando se generó la nómina
    asistencia_porcentaje = models.PositiveSmallIntegerField(null=True, blank=True)

    class Meta:
        ordering = ["jugador__apellidos", "jugador__nombres"]
        constraints = [
            models.UniqueConstraint(
                fields=["nomina", "jugador"],
                name="jugador_unico_por_nomina",
            )
        ]

    def __str__(self):
        return f"{self.jugador} en {self.nomina}"

# HU-08
class ReporteLesion(models.Model):
    class Tipo(models.TextChoices):
        LESION = "LESION", "Lesión"
        LICENCIA = "LICENCIA", "Licencia médica"
        RESTRICCION = "RESTRICCION", "Restricción temporal"
 
    class Estado(models.TextChoices):
        PENDIENTE = "PENDIENTE", "Pendiente de revisión"
        VALIDADO = "VALIDADO", "Validado"
        RECHAZADO = "RECHAZADO", "Rechazado"
 
    jugador = models.ForeignKey(
        Jugador,
        on_delete=models.PROTECT,
        related_name="reportes_lesion",
    )
    tipo = models.CharField(max_length=20, choices=Tipo.choices)
    # Clasificación compartida con la ficha de salud de inscripción.
    # Se permiten valores vacíos para conservar reportes históricos.
    categoria_salud = models.CharField(
        max_length=20, choices=CategoriaAlertaSalud.choices, blank=True, default="",
    )
    subcategoria_salud = models.CharField(
        max_length=35, choices=SubcategoriaAlertaSalud.choices, blank=True, default="",
    )
    temporalidad_salud = models.CharField(
        max_length=12, choices=TemporalidadAlertaSalud.choices, blank=True, default="",
    )
    # Solo precauciones para el entorno deportivo; no diagnósticos clínicos.
    descripcion = models.TextField(max_length=500)
    fecha_inicio = models.DateField()
    fecha_fin = models.DateField(null=True, blank=True, help_text="Fecha estimada de término")
    estado = models.CharField(max_length=20, choices=Estado.choices, default=Estado.PENDIENTE)
    reportado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="lesiones_reportadas",
    )
    reportado_en = models.DateTimeField(auto_now_add=True)
    revisado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="lesiones_revisadas",
    )
    revisado_en = models.DateTimeField(null=True, blank=True)
    comentario_revision = models.TextField(blank=True)
 
    class Meta:
        ordering = ["-reportado_en"]
 
    def __str__(self):
        return f"{self.get_tipo_display()} - {self.jugador} ({self.get_estado_display()})"
# HU-08 FINAL
