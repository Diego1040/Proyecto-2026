from django import forms
from django.core.exceptions import ValidationError

from .models import Categoria, Jugador, Usuario
from .validators import CARACTERES_NOMBRE, TelefonoInput, validar_nombre_persona, validar_telefono


ACCESOS = {
    "sin_cuenta": "Sin cuenta personal",
    "pendiente": "Cuenta pendiente de activación",
    "activa": "Cuenta activa",
    "desactivada": "Cuenta desactivada",
    "sin_credenciales": "Cuenta activa sin credenciales utilizables",
    "sin_vinculo": "Sin apoderado vinculado",
    "vinculo_sin_acceso": "Apoderado sin acceso",
    "apoderado_activo": "Apoderado autorizado",
    "consulta_apoderado": "Apoderado · Solo consulta",
}
ACCESOS_HABILITADOS = ("activa", "apoderado_activo", "consulta_apoderado")
ACCESOS_CORTOS = {
    "sin_cuenta": "Sin cuenta",
    "pendiente": "Pendiente de activación",
    "activa": "Cuenta activa",
    "desactivada": "Cuenta desactivada",
    "sin_credenciales": "Sin credenciales",
    **{clave: ACCESOS[clave] for clave in ("sin_vinculo", "vinculo_sin_acceso", "apoderado_activo", "consulta_apoderado")},
}
ACCESOS_GENERALES = [
    ("", "Todos"), ("habilitado", "Con acceso habilitado"), ("sin_habilitar", "Sin acceso habilitado"),
]
ACCESOS_POR_EDAD = {
    "": ACCESOS_GENERALES,
    "menor": ACCESOS_GENERALES + [(clave, ACCESOS_CORTOS[clave]) for clave in (
        "sin_vinculo", "vinculo_sin_acceso", "apoderado_activo", "consulta_apoderado"
    )],
    "adulto": ACCESOS_GENERALES + [(clave, ACCESOS_CORTOS[clave]) for clave in (
        "sin_cuenta", "pendiente", "activa", "desactivada", "sin_credenciales"
    )],
}


class HabilitarAccesoJugadorForm(forms.Form):
    telefono = forms.CharField(
        label="Teléfono personal", required=False, max_length=20,
        widget=TelefonoInput(attrs={"data-telefono": "cl-estricto"}),
    )
    email = forms.EmailField(
        label="Correo electrónico", max_length=Usuario._meta.get_field("email").max_length,
        widget=forms.EmailInput(attrs={"autocomplete": "email"}),
    )
    verificado = forms.BooleanField(label="Confirmo que verifiqué la identidad y el correo de destino.")
    revision = forms.CharField(widget=forms.HiddenInput)

    def __init__(self, *args, jugador, **kwargs):
        super().__init__(*args, **kwargs)
        self.initial.update(telefono=jugador.telefono, email=jugador.email, revision=jugador.updated_at.isoformat())

    def clean_telefono(self):
        return validar_telefono(self.cleaned_data["telefono"])


class FiltrosJugadores(forms.Form):
    q = forms.CharField(label="Nombre, RUT o teléfono", max_length=100, required=False)
    categoria = forms.ModelChoiceField(
        label="Categoría", queryset=Categoria.objects.all(), empty_label="Todas", required=False,
    )
    estado = forms.ChoiceField(
        label="Estado deportivo", choices=[("", "Todos"), *Jugador.Estado.choices], required=False,
    )
    edad = forms.ChoiceField(
        label="Grupo de edad", choices=[("", "Todos"), ("menor", "Menores de edad"), ("adulto", "Adultos")],
        required=False,
    )
    acceso = forms.ChoiceField(label="Estado de acceso", choices=ACCESOS_GENERALES, required=False)

    def __init__(self, data=None, **kwargs):
        opciones = ACCESOS_POR_EDAD.get(data.get("edad", "") if data is not None else "", ACCESOS_GENERALES)
        if data is not None and data.get("acceso") in ACCESOS and data["acceso"] not in dict(opciones):
            data = data.copy()
            data["acceso"] = ""
        super().__init__(data, **kwargs)
        self.fields["acceso"].choices = opciones


class AntecedentesPersonaForm(forms.Form):
    nombres = forms.CharField(label="Nombres", max_length=100, min_length=2)
    apellidos = forms.CharField(label="Apellidos", max_length=100, min_length=2)
    telefono = forms.CharField(
        label="Teléfono personal del jugador", max_length=20, required=False,
        validators=[validar_telefono],
    )
    revision = forms.CharField(widget=forms.HiddenInput)

    def __init__(self, *args, persona, omitir=(), **kwargs):
        self.persona = persona
        self.revision = persona.updated_at.isoformat()
        super().__init__(*args, **kwargs)
        if persona.usuario_id:
            self.fields.pop("nombres")
            self.fields.pop("apellidos")
        for nombre in omitir:
            self.fields.pop(nombre)
        for nombre, campo in self.fields.items():
            if nombre == "revision":
                self.initial[nombre] = self.revision
                continue
            valor = getattr(persona, nombre)
            if nombre in ("nombres", "apellidos"):
                self.initial[nombre] = valor
                campo.widget.attrs.update(pattern=CARACTERES_NOMBRE + "{2,100}", title="Usa letras, espacios, guiones o apóstrofes.")
            else:
                campo.widget = TelefonoInput(attrs={"data-telefono": "cl-estricto", "data-gj-telefono": ""})
                try:
                    valor = validar_telefono(valor)
                except ValidationError:
                    pass
                self.initial[nombre] = valor

    @property
    def titulo_edicion(self):
        return "Editar teléfono" if len(self.fields) == 2 else "Editar antecedentes"

    @property
    def valores_iniciales(self):
        return {nombre: valor for nombre, valor in self.initial.items() if nombre != "revision"}

    def clean_nombres(self):
        return validar_nombre_persona(self.cleaned_data["nombres"], longitud_maxima=100)

    def clean_apellidos(self):
        return validar_nombre_persona(self.cleaned_data["apellidos"], longitud_maxima=100)

    def clean_telefono(self):
        return validar_telefono(self.cleaned_data["telefono"])

    def clean(self):
        datos = super().clean()
        if set(self.data) - {"csrfmiddlewaretoken", *self.fields}:
            raise ValidationError("La solicitud contiene antecedentes que no se pueden editar desde esta ficha.")
        if set(self.fields) - set(self.data):
            raise ValidationError("El formulario está incompleto. Revisa los antecedentes antes de guardar.")
        if datos.get("revision") != self.revision:
            raise ValidationError("La ficha cambió desde que abriste el formulario. Vuelve a cargarla y revisa los antecedentes.")
        return datos

    def cambios_efectivos(self):
        cambios = {}
        for nombre, valor in self.cleaned_data.items():
            if nombre == "revision":
                continue
            anterior = getattr(self.persona, nombre)
            if nombre.startswith("telefono"):
                try:
                    anterior = validar_telefono(anterior)
                except ValidationError:
                    pass
            if anterior != valor:
                cambios[nombre] = valor
        return cambios


class AntecedentesJugadorForm(AntecedentesPersonaForm):
    telefono_contacto_apoderado_importado = forms.CharField(
        label="Teléfono de contacto del apoderado importado",
        max_length=20, required=False, validators=[validar_telefono],
        help_text="Antecedente informado por el club, pendiente de verificar su identidad y representación.",
    )

    def __init__(self, *args, jugador, es_menor, **kwargs):
        omitir = ("telefono" if es_menor else "telefono_contacto_apoderado_importado",)
        super().__init__(*args, persona=jugador, omitir=omitir, **kwargs)

    def clean_telefono_contacto_apoderado_importado(self):
        return validar_telefono(self.cleaned_data["telefono_contacto_apoderado_importado"])
