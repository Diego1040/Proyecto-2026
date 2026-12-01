from django import forms
from .models import Usuario
from .validators import ATRIBUTOS_TELEFONO, validar_nombre_persona, validar_telefono

PARTICULAS_APELLIDO = {"de", "del", "la", "las", "los", "y", "san", "santa", "van", "von", "da", "di", "mac", "mc"}


def separar_apellidos(apellidos):
    partes, actual = [], []
    for palabra in (apellidos or "").split():
        actual.append(palabra)
        if palabra.lower() not in PARTICULAS_APELLIDO:
            partes.append(" ".join(actual))
            actual = []
    if actual:
        partes.append(" ".join(actual))
    if not partes:
        return "", ""
    return partes[0], " ".join(partes[1:])


ERROR_CORREO_OBLIGATORIO = (
    "El correo es obligatorio: lo usamos para recuperar tu contraseña y enviarte avisos del club."
)


class MiCuentaForm(forms.ModelForm):
    """Formulario limitado a los datos generales de la cuenta autenticada."""

    apellido_paterno = forms.CharField(
        label="Apellido paterno",
        max_length=50,
        widget=forms.TextInput(attrs={"autocomplete": "family-name", "placeholder": "Vergara"}),
    )
    apellido_materno = forms.CharField(
        label="Apellido materno",
        max_length=50,
        widget=forms.TextInput(attrs={"placeholder": "Cortés"}),
    )

    field_order = ("first_name", "apellido_paterno", "apellido_materno", "email", "telefono")

    class Meta:
        model = Usuario
        fields = ("first_name", "email", "telefono")
        labels = {
            "first_name": "Nombres",
            "email": "Correo electrónico",
            "telefono": "Teléfono personal",
        }
        widgets = {
            "first_name": forms.TextInput(attrs={
                "autocomplete": "given-name",
                "placeholder": "Tus nombres",
            }),
            "email": forms.EmailInput(attrs={
                "autocomplete": "email",
                "placeholder": "nombre@correo.cl",
            }),
            "telefono": forms.TextInput(attrs=ATRIBUTOS_TELEFONO),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["email"].required = True
        self.fields["email"].error_messages["required"] = ERROR_CORREO_OBLIGATORIO
        self.fields["telefono"].required = True
        self.fields["telefono"].error_messages["required"] = "Ingresa tu teléfono personal."
        if not self.is_bound and self.instance.pk:
            paterno, materno = separar_apellidos(self.instance.last_name)
            self.initial.setdefault("apellido_paterno", paterno)
            self.initial.setdefault("apellido_materno", materno)

    def clean_first_name(self):
        return validar_nombre_persona(self.cleaned_data["first_name"])

    def clean_apellido_paterno(self):
        return validar_nombre_persona(self.cleaned_data["apellido_paterno"])

    def clean_apellido_materno(self):
        return validar_nombre_persona(self.cleaned_data["apellido_materno"])

    def clean(self):
        cleaned_data = super().clean()
        cleaned_data["last_name"] = " ".join(
            parte for parte in (cleaned_data.get("apellido_paterno"), cleaned_data.get("apellido_materno")) if parte
        )
        self.instance.last_name = cleaned_data["last_name"]
        return cleaned_data

    def clean_email(self):
        email = self.cleaned_data["email"].strip()
        otras_cuentas = Usuario.objects.filter(email__iexact=email)
        if self.instance.pk:
            otras_cuentas = otras_cuentas.exclude(pk=self.instance.pk)
        if otras_cuentas.exists():
            raise forms.ValidationError("Este correo ya está registrado en otra cuenta.")
        return email

    def clean_telefono(self):
        return validar_telefono(self.cleaned_data["telefono"])
