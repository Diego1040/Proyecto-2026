from django import forms
from django.core.exceptions import ValidationError

from usuarios.models import Categoria, Usuario
from usuarios.validators import ATRIBUTOS_RUT, ATRIBUTOS_TELEFONO, normalizar_rut, validar_rut, validar_telefono
from .models import AsignacionCuerpoTecnico


class CuerpoTecnicoForm(forms.Form):
    rut = forms.CharField(label="RUT", max_length=12, widget=forms.TextInput(attrs=ATRIBUTOS_RUT))
    first_name = forms.CharField(label="Nombres", max_length=150, required=False)
    last_name = forms.CharField(label="Apellidos", max_length=150, required=False)
    email = forms.EmailField(label="Correo electrónico", required=False)
    telefono = forms.CharField(label="Teléfono", max_length=20, required=False, widget=forms.TextInput(attrs=ATRIBUTOS_TELEFONO))
    categorias = forms.ModelMultipleChoiceField(
        label="Categorías asignadas",
        queryset=Categoria.objects.filter(activa=True).order_by("orden", "nombre"),
        required=True,
        widget=forms.CheckboxSelectMultiple,
        error_messages={"required": "Selecciona al menos una categoría."},
    )

    def __init__(self, *args, **kwargs):
        self.usuario_existente = kwargs.pop("usuario_existente", None)
        super().__init__(*args, **kwargs)

    def clean_rut(self):
        rut = normalizar_rut(self.cleaned_data["rut"])
        validar_rut(rut)
        self.usuario_existente = Usuario.objects.filter(rut=rut).first()
        return rut

    def clean_telefono(self):
        return validar_telefono(self.cleaned_data.get("telefono"))

    def clean(self):
        cleaned = super().clean()
        if "rut" not in cleaned:
            return cleaned
        existente = self.usuario_existente or Usuario.objects.filter(rut=cleaned["rut"]).first()
        self.usuario_existente = existente
        if existente is None:
            for field, label in (("first_name", "los nombres"), ("last_name", "los apellidos"), ("email", "el correo electrónico")):
                if not (cleaned.get(field) or "").strip():
                    self.add_error(field, f"Debes indicar {label} para crear una cuenta nueva.")
        return cleaned


FUNCIONES_CUERPO_TECNICO = AsignacionCuerpoTecnico.Funcion.choices
