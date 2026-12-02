from django import forms

from usuarios.forms_mi_cuenta import MiCuentaForm
from usuarios.models import Categoria
from usuarios.validators import ATRIBUTOS_RUT, PATRON_NOMBRE_HTML, normalizar_rut, validar_rut
from .models import AsignacionCuerpoTecnico

FUNCIONES = AsignacionCuerpoTecnico.Funcion


class IdentificarForm(forms.Form):
    rut = forms.CharField(label="RUT", max_length=12, widget=forms.TextInput(attrs=ATRIBUTOS_RUT))

    def clean_rut(self):
        rut = normalizar_rut(self.cleaned_data["rut"])
        validar_rut(rut)
        return rut


class IdentidadNuevaForm(MiCuentaForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for nombre in ("first_name", "apellido_paterno", "apellido_materno"):
            self.fields[nombre].required = True
            self.fields[nombre].widget.attrs.update(pattern=PATRON_NOMBRE_HTML, maxlength=50)


class AsignacionesForm(forms.Form):
    categorias = forms.ModelMultipleChoiceField(queryset=Categoria.objects.filter(activa=True),
        error_messages={"required": "Selecciona al menos una categoría."})

    def __init__(self, *args, perfil=None, **kwargs):
        super().__init__(*args, **kwargs)
        actuales = {}
        if perfil:
            actuales = dict.fromkeys(perfil.categorias.filter(activa=True).values_list("pk", flat=True), FUNCIONES.SIN_DEFINIR)
            actuales.update(perfil.asignaciones.filter(activa=True).values_list("categoria_id", "funcion"))
        elegidas = set(self.data.getlist("categorias")) if self.is_bound else {str(pk) for pk in actuales}
        self.filas = []
        for categoria in self.fields["categorias"].queryset:
            nombre = f"funcion_{categoria.pk}"
            opciones = [(v, t) for v, t in FUNCIONES.choices if v != FUNCIONES.SIN_DEFINIR or actuales.get(categoria.pk) == v]
            self.fields[nombre] = forms.ChoiceField(label=f"Función en {categoria.nombre}",
                choices=[("", "Selecciona una función"), *opciones], required=False, initial=actuales.get(categoria.pk))
            self.filas.append((categoria, str(categoria.pk) in elegidas, self[nombre]))

    def clean(self):
        datos = super().clean()
        seleccionadas = {c.pk for c in datos.get("categorias", [])}
        for nombre in self.data:
            if nombre.startswith("funcion_") and nombre not in self.fields:
                self.add_error(None, "La función enviada no corresponde a una categoría disponible.")
        for categoria, _, campo in self.filas:
            valores = self.data.getlist(campo.name)
            if len(valores) > 1 or (valores and any(valores) and categoria.pk not in seleccionadas):
                self.add_error(campo.name, "La función debe corresponder a una sola categoría seleccionada.")
            elif categoria.pk in seleccionadas and not datos.get(campo.name) and campo.name not in self.errors:
                self.add_error(campo.name, "Selecciona una función.")
        datos["funciones"] = {pk: datos.get(f"funcion_{pk}") for pk in seleccionadas}
        return datos
