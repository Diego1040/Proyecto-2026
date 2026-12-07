from uuid import uuid4

from django import forms
from django.core import signing
from django.core.exceptions import ValidationError
from django.utils import timezone

from ayllubasket.fechas import INICIO_CLUB

from usuarios.models import Jugador, Usuario

from .disciplina import jugadores_elegibles
from .models import DocumentoNormativo, Sancion, VersionDocumentoNormativo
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


class OpcionesPDFMixin:
    version_pdf = "vigente"
    error_reutilizacion = "La reutilización del PDF vigente requiere confirmación expresa."

    def configurar_pdf(self, actual, permite_conservar):
        base = "actual" if actual else "sin_pdf"
        opciones = [(base, "Conservar PDF actual del borrador" if actual else "Continuar sin PDF")]
        if permite_conservar:
            opciones.append(("reutilizar", f"Reutilizar PDF de la versión {self.version_pdf}"))
        opciones.append(("adjuntar", "Reemplazar PDF" if actual else "Adjuntar PDF"))
        if actual:
            opciones.append(("quitar", "Quitar PDF del borrador"))
        self.fields["accion_pdf"].choices = opciones
        self.initial["accion_pdf"] = base
        # Admite formularios abiertos antes de la actualización.
        if self.is_bound and "accion_pdf" not in self.data:
            self.data = self.data.copy()
            self.data["accion_pdf"] = ("quitar" if self.data.get("quitar_pdf") else
                                       "reutilizar" if self.data.get("conservar_pdf") else
                                       "adjuntar" if self.files.get("archivo") else base)

    def clean(self):
        datos = super().clean()
        accion = datos.get("accion_pdf")
        if (accion == "adjuntar") != bool(datos.get("archivo")) and "archivo" not in self.errors:
            self.add_error("archivo", "Selecciona un PDF y la opción de adjuntarlo o reemplazarlo.")
        if (accion == "reutilizar") != bool(datos.get("conservar_pdf")):
            self.add_error("accion_pdf", self.error_reutilizacion)
        datos["quitar_pdf"] = accion == "quitar"
        return datos


class VersionDocumentoForm(OpcionesPDFMixin, JustificacionVersionMixin, forms.Form):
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
    accion_pdf = forms.ChoiceField(label="Documento PDF", widget=forms.RadioSelect)

    def __init__(self, *args, vigente=None, borrador=None, **kwargs):
        super().__init__(*args, **kwargs)
        hoy = timezone.localdate()
        self.fields["fecha_documento"].widget.attrs.update(min=INICIO_CLUB.isoformat(), max=hoy.isoformat())
        self.fields["fecha_documento"].help_text = f"Fecha de emisión o aprobación, entre {INICIO_CLUB:%d/%m/%Y} y {hoy:%d/%m/%Y}."
        self.fields["vigente_desde"].widget.attrs.update(min=INICIO_CLUB.isoformat(), max=limite_vigencia_normativa(hoy).isoformat())
        self.fields["vigente_desde"].help_text = "Igual o posterior a la emisión. Una fecha futura permite preparar el borrador."
        if not vigente or not vigente.archivo:
            del self.fields["conservar_pdf"]
        self.configurar_pdf(bool(borrador and borrador.archivo), bool(vigente and vigente.archivo))
        self.order_fields(["tipo", "titulo", "visibilidad", "fecha_documento", "vigente_desde",
                           "motivo_cambio", "accion_pdf", "archivo", "conservar_pdf"])

    def clean(self):
        datos = super().clean()
        validar_fechas_normativa(datos.get("fecha_documento"), datos.get("vigente_desde"))
        return datos

    motivo_cambio = forms.CharField(label="Justificación de la nueva versión", min_length=10, required=False, widget=forms.Textarea(attrs={"rows": 3}))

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
    estado = forms.ChoiceField(required=False, choices=[("", "Todos"), ("BORRADOR", "Borrador"), ("VIGENTE", "Vigente"), ("PENDIENTE", "Vigente con borrador")])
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


class VersionActaForm(OpcionesPDFMixin, JustificacionVersionMixin, forms.Form):
    version_pdf = "finalizada"
    error_reutilizacion = "Confirma que el PDF de la versión finalizada sirve para esta corrección."
    fecha_reunion = forms.DateField(label="Fecha de reunión", widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"))
    titulo = forms.CharField(label="Título de la reunión", max_length=200)
    acuerdos = forms.CharField(min_length=10, label="Acuerdos de la reunión", widget=forms.Textarea(attrs={"rows": 5}))
    archivo = forms.FileField(label="Documento PDF del acta", required=False, widget=forms.FileInput(attrs={"accept": ".pdf,application/pdf"}),
                              help_text="Opcional para guardar un borrador. Obligatorio para publicar. Hasta 5 MiB y 200 páginas.")
    conservar_pdf = forms.BooleanField(label="Confirmo que el PDF de la versión finalizada sigue siendo válido para esta corrección", required=False)
    accion_pdf = forms.ChoiceField(label="Documento PDF", widget=forms.RadioSelect)
    motivo_cambio = forms.CharField(label="Justificación de la corrección", min_length=10, required=False, widget=forms.Textarea(attrs={"rows": 3}))

    def __init__(self, *args, permite_conservar=False, permite_quitar=False, **kwargs):
        super().__init__(*args, **kwargs)
        hoy = timezone.localdate()
        fecha = self.fields["fecha_reunion"]
        fecha.widget.attrs.update(min=INICIO_CLUB.isoformat(), max=hoy.isoformat())
        fecha.help_text = f"Entre {INICIO_CLUB:%d/%m/%Y} y {hoy:%d/%m/%Y}, inclusive."
        if not permite_conservar:
            del self.fields["conservar_pdf"]
        self.configurar_pdf(permite_quitar, permite_conservar)
        self.order_fields(["titulo", "fecha_reunion", "acuerdos", "motivo_cambio", "accion_pdf", "archivo", "conservar_pdf"])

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
    anio = forms.ChoiceField(label="Año de reunión", required=False)
    q = forms.CharField(label="Buscar acta", required=False, max_length=200,
                        widget=forms.TextInput(attrs={"placeholder": "Número o título"}))
    estado = forms.ChoiceField(required=False, choices=[("", "Todos"), ("vigente", "Finalizada"),
        ("borrador", "Borrador"), ("pendiente", "Corrección pendiente")])
    desde = forms.DateField(label="Reunión desde", required=False, widget=forms.DateInput(attrs={"type": "date"}))
    hasta = forms.DateField(label="Reunión hasta", required=False, widget=forms.DateInput(attrs={"type": "date"}))

    def clean(self):
        datos = super().clean()
        if datos.get("desde") and datos.get("hasta") and datos["hasta"] < datos["desde"]:
            self.add_error("hasta", "La fecha final debe ser igual o posterior a la inicial.")
        return datos


class FiltroFechasDisciplina(forms.Form):
    desde = forms.DateField(label="Fecha del incidente desde", required=False, widget=forms.DateInput(attrs={"type": "date"}))
    hasta = forms.DateField(label="Fecha del incidente hasta", required=False, widget=forms.DateInput(attrs={"type": "date"}))

    def clean(self):
        datos = super().clean()
        if datos.get("desde") and datos.get("hasta") and datos["desde"] > datos["hasta"]:
            self.add_error("hasta", "La fecha final debe ser igual o posterior a la inicial.")
        return datos


class DatosIncidenteForm(forms.Form):
    fecha = forms.DateField(label="Fecha del incidente", initial=timezone.localdate,
                            widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"))
    categoria_motivo = forms.ChoiceField(
        label="Categoría del motivo",
        choices=[("", "Selecciona una categoría"), *Sancion.CategoriaMotivo.choices],
    )
    motivo = forms.CharField(
        label="Descripción del incidente", min_length=10,
        widget=forms.Textarea(attrs={"rows": 4}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["fecha"].widget.attrs.update(min=INICIO_CLUB.isoformat(), max=timezone.localdate().isoformat())

    def clean_motivo(self):
        motivo = self.cleaned_data["motivo"].replace("\r\n", "\n").replace("\r", "\n").strip()
        if len(motivo) < 10:
            raise forms.ValidationError("Describe el incidente con al menos 10 caracteres.")
        return motivo

    def clean_fecha(self):
        fecha = self.cleaned_data["fecha"]
        try:
            validar_fecha_registro(fecha, "fecha")
        except ValidationError as error:
            raise ValidationError(error.message_dict["fecha"]) from error
        return fecha


class SelectorJugadorDisciplina(forms.Select):
    def create_option(self, name, value, *args, **kwargs):
        option = super().create_option(name, value, *args, **kwargs)
        jugador = getattr(value, "instance", None)
        if jugador:
            option["attrs"]["data-busqueda"] = f"{jugador.nombres} {jugador.apellidos} {jugador.rut}"
            if jugador.fecha_ingreso:
                option["attrs"]["data-ingreso"] = jugador.fecha_ingreso.isoformat()
        return option


class JugadorDisciplinaField(forms.ModelChoiceField):
    def label_from_instance(self, jugador):
        return f"{jugador.apellidos}, {jugador.nombres} · {jugador.rut} · {jugador.get_estado_display()}"


class SancionNuevaForm(DatosIncidenteForm):
    clave_envio = forms.UUIDField(initial=uuid4, widget=forms.HiddenInput)
    jugador = JugadorDisciplinaField(queryset=Jugador.objects.none(), widget=SelectorJugadorDisciplina, empty_label="Selecciona un jugador")
    confirmar = forms.BooleanField(required=False, label="Confirmo que se trata de otro incidente")
    aviso = forms.CharField(required=False, widget=forms.HiddenInput)
    field_order = ["jugador", "fecha", "categoria_motivo", "motivo", "confirmar"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["jugador"].queryset = jugadores_elegibles().order_by("apellidos", "nombres", "pk")
        self.mostrar_aviso = False

    def clean(self):
        datos = super().clean()
        marca = [str(datos.get("clave_envio")), str(self.data.get("jugador")), str(datos.get("fecha"))]
        try:
            self.mostrar_aviso = signing.loads(datos.get("aviso", ""), salt="rf020-aviso") == marca
        except signing.BadSignature:
            pass
        datos["confirmar"] = self.mostrar_aviso and datos.get("confirmar", False)
        self.marca_aviso = marca
        return datos

    def advertir_coincidencia(self):
        self.mostrar_aviso = True
        self.data = self.data.copy()
        self.data["aviso"] = signing.dumps(self.marca_aviso, salt="rf020-aviso")
        self.data.pop("confirmar", None)


class SancionCorreccionForm(DatosIncidenteForm):
    resolucion = forms.CharField(label="Resolución", help_text="La rectificación conserva el estado Resuelta y queda registrada en la bitácora.", min_length=10, widget=forms.Textarea(attrs={"rows": 4}))
    justificacion = forms.CharField(label="Justificación de la corrección", min_length=10, widget=forms.Textarea(attrs={"rows": 3}))
    revision = forms.IntegerField(widget=forms.HiddenInput, min_value=1)

    def __init__(self, *args, expediente, **kwargs):
        super().__init__(*args, **kwargs)
        self.expediente = expediente
        if expediente.estado != "RESUELTA":
            del self.fields["resolucion"]

    def clean(self):
        datos = super().clean()
        if "jugador" in self.data and self.data["jugador"] != str(self.expediente.jugador_id):
            self.add_error(None, "El jugador queda fijo después del registro.")
        if "resolucion" not in self.fields and self.data.get("resolucion"):
            self.add_error(None, "Usa Resolver expediente para registrar la resolución.")
        return datos


class SancionResolucionForm(forms.Form):
    resolucion = forms.CharField(label="Resolución", min_length=10, widget=forms.Textarea(attrs={"rows": 5}))
    revision = forms.IntegerField(widget=forms.HiddenInput, min_value=1)


class SancionAnulacionForm(forms.Form):
    revision = forms.IntegerField(widget=forms.HiddenInput, min_value=1)
    justificacion = forms.CharField(label="Justificación de la anulación", min_length=10, widget=forms.Textarea(attrs={"rows": 3}))
