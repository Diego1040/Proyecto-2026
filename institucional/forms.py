from django import forms
from django.utils import timezone

from ayllubasket.fechas import INICIO_CLUB

from usuarios.models import Jugador, Usuario

from .models import DocumentoNormativo, VersionDocumentoNormativo
from .validators import limite_vigencia_normativa, validar_fecha_registro, validar_fechas_normativa, validar_pdf


class JustificacionVersionMixin:
    def __init__(self, *args, requiere_justificacion=True, **kwargs):
        super().__init__(*args, **kwargs)
        campo = self.fields["motivo_cambio"]
        campo.required = requiere_justificacion
        if requiere_justificacion:
            campo.help_text = "Obligatoria para una corrección o una versión posterior."
        elif not self.initial.get("motivo_cambio"):
            campo.widget = forms.HiddenInput()
        else:
            campo.label = "Justificación registrada"
            campo.help_text = "Se conserva la justificación de este borrador."

    def clean_motivo_cambio(self):
        if not self.fields["motivo_cambio"].required and "motivo_cambio" not in self.data:
            return self.initial.get("motivo_cambio", "")
        return self.cleaned_data["motivo_cambio"]


class VersionDocumentoForm(JustificacionVersionMixin, forms.Form):
    titulo = forms.CharField(label="Título", max_length=200)
    visibilidad = forms.ChoiceField(
        choices=VersionDocumentoNormativo.Visibilidad.choices,
        initial=VersionDocumentoNormativo.Visibilidad.INTERNO,
        help_text="Interno permite el acceso a miembros habilitados. Público permite el acceso sin iniciar sesión. La selección se aplica al publicar.",
    )
    fecha_documento = forms.DateField(label="Fecha del documento", widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"))
    vigente_desde = forms.DateField(label="Vigente desde", widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"))
    archivo = forms.FileField(label="PDF", required=False, widget=forms.FileInput(attrs={"accept": ".pdf"}), help_text="Opcional en borrador. Obligatorio para publicar. Hasta 5 MiB y 200 páginas.")
    conservar_pdf = forms.BooleanField(required=False, label="Confirmo que el PDF vigente es adecuado para la visibilidad seleccionada")
    quitar_pdf = forms.BooleanField(required=False, label="Quitar el PDF de este borrador")

    def __init__(self, *args, vigente=None, borrador=None, **kwargs):
        super().__init__(*args, **kwargs)
        hoy = timezone.localdate()
        self.fields["fecha_documento"].widget.attrs.update(min=INICIO_CLUB.isoformat(), max=hoy.isoformat())
        self.fields["fecha_documento"].help_text = f"Fecha de emisión o aprobación, entre {INICIO_CLUB:%d/%m/%Y} y {hoy:%d/%m/%Y}."
        self.fields["vigente_desde"].widget.attrs.update(min=INICIO_CLUB.isoformat(), max=limite_vigencia_normativa(hoy).isoformat())
        self.fields["vigente_desde"].help_text = "Igual o posterior a la emisión. Una fecha futura permite preparar el borrador."
        if not vigente or not vigente.archivo:
            del self.fields["conservar_pdf"]
        if not borrador or not borrador.archivo:
            del self.fields["quitar_pdf"]

    def clean(self):
        datos = super().clean()
        validar_fechas_normativa(datos.get("fecha_documento"), datos.get("vigente_desde"))
        return datos

    motivo_cambio = forms.CharField(label="Justificación de la nueva versión", required=False, widget=forms.Textarea(attrs={"rows": 3}))

    def clean_archivo(self):
        archivo = self.cleaned_data.get("archivo")
        if archivo:
            validar_pdf(archivo)
        return archivo


class DocumentoNuevoForm(VersionDocumentoForm):
    tipo = forms.ChoiceField(choices=DocumentoNormativo.Tipo.choices)
    field_order = ["tipo", "titulo", "visibilidad", "fecha_documento", "vigente_desde", "archivo", "motivo_cambio"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, requiere_justificacion=False, **kwargs)


class FiltrosNormativaForm(forms.Form):
    q = forms.CharField(label="Buscar documento", required=False, max_length=200, widget=forms.TextInput(attrs={"placeholder": "Código o título"}))
    tipo = forms.ChoiceField(required=False, choices=[("", "Todos los tipos"), *DocumentoNormativo.Tipo.choices])
    estado = forms.ChoiceField(required=False, choices=[("", "Todos"), ("BORRADOR", "Borrador"), ("VIGENTE", "Vigente"), ("PENDIENTE", "Actualización pendiente")])
    visibilidad = forms.ChoiceField(required=False, choices=[("", "Todas"), *VersionDocumentoNormativo.Visibilidad.choices])


class CuentaChoiceField(forms.ModelChoiceField):
    def label_from_instance(self, cuenta):
        nombre = cuenta.get_full_name()
        return f"{nombre} — {cuenta.rut}" if nombre else cuenta.rut


class MiembroForm(forms.Form):
    destinatario = CuentaChoiceField(label="Cuenta existente", queryset=Usuario.objects.none(), empty_label="Selecciona una cuenta")
    accion = forms.ChoiceField(label="Acción", choices=[("autorizar", "Autorizar consulta institucional"), ("revocar", "Revocar autorización manual")])
    motivo = forms.CharField(label="Motivo y comprobación de pertenencia", widget=forms.Textarea(attrs={"rows": 3}))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["destinatario"].queryset = Usuario.objects.order_by("rut")


class VersionActaForm(JustificacionVersionMixin, forms.Form):
    fecha_reunion = forms.DateField(label="Fecha de reunión", widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"))
    titulo = forms.CharField(label="Título de la reunión", max_length=200)
    acuerdos = forms.CharField(label="Acuerdos de la reunión", widget=forms.Textarea(attrs={"rows": 5}))
    archivo = forms.FileField(label="Documento PDF del acta", required=False, widget=forms.FileInput(attrs={"accept": ".pdf,application/pdf"}),
                              help_text="Opcional para guardar un borrador. Obligatorio para publicar. Hasta 5 MiB y 200 páginas.")
    conservar_pdf = forms.BooleanField(label="Confirmo que el PDF vigente sigue siendo válido para esta corrección", required=False)
    quitar_pdf = forms.BooleanField(label="Quitar el PDF de este borrador", required=False)
    motivo_cambio = forms.CharField(label="Justificación de la corrección", required=False, widget=forms.Textarea(attrs={"rows": 3}))

    def __init__(self, *args, permite_conservar=False, permite_quitar=False, **kwargs):
        super().__init__(*args, **kwargs)
        hoy = timezone.localdate()
        fecha = self.fields["fecha_reunion"]
        fecha.widget.attrs.update(min=INICIO_CLUB.isoformat(), max=hoy.isoformat())
        fecha.help_text = f"Entre {INICIO_CLUB:%d/%m/%Y} y {hoy:%d/%m/%Y}, inclusive."
        if not permite_conservar:
            del self.fields["conservar_pdf"]
        if not permite_quitar:
            del self.fields["quitar_pdf"]

    def clean_fecha_reunion(self):
        fecha = self.cleaned_data["fecha_reunion"]
        try:
            validar_fecha_registro(fecha, "fecha_reunion")
        except forms.ValidationError as error:
            raise forms.ValidationError(error.messages) from error
        return fecha

    def clean_archivo(self):
        archivo = self.cleaned_data.get("archivo")
        if archivo:
            validar_pdf(archivo)
        return archivo


class FiltrosActasForm(forms.Form):
    q = forms.CharField(label="Buscar acta", required=False, max_length=200,
                        widget=forms.TextInput(attrs={"placeholder": "Número o título"}))
    estado = forms.ChoiceField(required=False, choices=[("", "Todos"), ("vigente", "Vigente"),
        ("borrador", "Borrador"), ("pendiente", "Corrección pendiente")])
    desde = forms.DateField(label="Reunión desde", required=False, widget=forms.DateInput(attrs={"type": "date"}))
    hasta = forms.DateField(label="Reunión hasta", required=False, widget=forms.DateInput(attrs={"type": "date"}))

    def clean(self):
        datos = super().clean()
        if datos.get("desde") and datos.get("hasta") and datos["hasta"] < datos["desde"]:
            self.add_error("hasta", "La fecha final debe ser igual o posterior a la inicial.")
        return datos


class SancionNuevaForm(forms.Form):
    jugador = forms.ModelChoiceField(queryset=Jugador.objects.none(), empty_label="Selecciona un jugador")
    fecha = forms.DateField(widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"))
    motivo = forms.CharField(min_length=10, widget=forms.Textarea(attrs={"rows": 5}))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Incluye jugadores inactivos: un expediente no depende de elegibilidad deportiva.
        self.fields["jugador"].queryset = Jugador.objects.exclude(
            estado=Jugador.Estado.RECHAZADO,
        ).order_by("apellidos", "nombres")


class SancionCorreccionForm(SancionNuevaForm):
    def __init__(self, *args, **kwargs):
        inicial = kwargs.get("initial") or {}
        jugador_actual = inicial.get("jugador")
        super().__init__(*args, **kwargs)
        if jugador_actual is not None:
            jugador_id = getattr(jugador_actual, "pk", jugador_actual)
            self.fields["jugador"].queryset = (
                self.fields["jugador"].queryset
                | Jugador.objects.filter(pk=jugador_id)
            )
    resolucion = forms.CharField(label="Texto de resolución", required=False, min_length=10, widget=forms.Textarea(attrs={"rows": 4}), help_text="Corregir este texto no cambia el estado del expediente. Para cerrarlo, utiliza Resolver expediente.")
    justificacion = forms.CharField(label="Justificación de la corrección", min_length=10, widget=forms.Textarea(attrs={"rows": 3}))
    revision = forms.IntegerField(widget=forms.HiddenInput, min_value=1)


class SancionResolucionForm(forms.Form):
    resolucion = forms.CharField(label="Resolución", min_length=10, widget=forms.Textarea(attrs={"rows": 5}))
    revision = forms.IntegerField(widget=forms.HiddenInput, min_value=1)


class SancionAnulacionForm(SancionResolucionForm):
    resolucion = forms.CharField(label="Resolución de anulación", min_length=10, widget=forms.Textarea(attrs={"rows": 5}), help_text="Registra la decisión que deja sin efecto el expediente.")
    justificacion = forms.CharField(label="Justificación de la anulación", min_length=10, widget=forms.Textarea(attrs={"rows": 3}), help_text="Explica el fundamento de la decisión. Ambos campos son obligatorios.")
