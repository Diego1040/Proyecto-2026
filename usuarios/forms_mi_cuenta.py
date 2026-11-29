from django import forms
from .models import Usuario
from .validators import ATRIBUTOS_TELEFONO, validar_nombre_persona, validar_telefono

ERROR_CORREO_OBLIGATORIO = (
    "El correo es obligatorio: lo usamos para recuperar tu contraseña y enviarte avisos del club."
)


class MiCuentaForm(forms.ModelForm):
    """Formulario limitado a los datos generales de la cuenta autenticada."""

    class Meta:
        model = Usuario
        fields = ("first_name", "last_name", "email", "telefono")
        labels = {
            "first_name": "Nombres",
            "last_name": "Apellidos",
            "email": "Correo electrónico",
            "telefono": "Teléfono personal",
        }
        widgets = {
            "first_name": forms.TextInput(attrs={
                "autocomplete": "given-name",
                "placeholder": "Tus nombres",
            }),
            "last_name": forms.TextInput(attrs={
                "autocomplete": "family-name",
                "placeholder": "Tus apellidos",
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

    def clean_first_name(self):
        return validar_nombre_persona(self.cleaned_data["first_name"])

    def clean_last_name(self):
        return validar_nombre_persona(self.cleaned_data["last_name"])

    def clean_email(self):
        return self.cleaned_data["email"].strip()

    def clean_telefono(self):
        return validar_telefono(self.cleaned_data["telefono"])
