from django import forms
from django.core.exceptions import ValidationError

from .forms import RegistroApoderadoForm
from .forms_gestion_jugadores import ACCESOS_CORTOS, AntecedentesPersonaForm
from .services_vinculos import revision_vinculo
from .validators import OPCIONES_PARENTESCO, validar_parentesco, validar_telefono


class RegistroAdministrativoApoderadoForm(RegistroApoderadoForm):
    verificado = forms.BooleanField(label="Confirmo que verifiqué la identidad y el correo de destino.")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["telefono"].widget.attrs["data-telefono"] = "cl-estricto"
        self.fields["rut"].widget.attrs["data-rut-aviso"] = "id_rut_aviso"


class FiltrosApoderados(forms.Form):
    q = forms.CharField(label="Nombre, RUT o teléfono", max_length=100, required=False)
    cuenta = forms.ChoiceField(label="Estado de cuenta", required=False, choices=[
        ("", "Todos"), *[(clave, ACCESOS_CORTOS[clave]) for clave in (
            "activa", "pendiente", "desactivada", "sin_cuenta", "sin_credenciales")],
    ])
    vinculacion = forms.ChoiceField(label="Vinculación", required=False, choices=[
        ("", "Todas"), ("activa", "Con vínculos activos"), ("sin_activa", "Sin vínculos activos"),
        ("historica", "Con vínculos históricos"),
    ])


class AntecedentesApoderadoForm(AntecedentesPersonaForm):
    telefono = forms.CharField(
        label="Teléfono del apoderado", max_length=20, required=True, validators=[validar_telefono],
    )


class VinculoForm(forms.Form):
    parentesco = forms.ChoiceField(label="Parentesco", choices=OPCIONES_PARENTESCO)
    es_principal = forms.BooleanField(label="Apoderado principal", required=False)
    confirmar_sustitucion = forms.BooleanField(label="Confirmo sustituir al apoderado principal actual.", required=False)
    puede_gestionar = forms.BooleanField(label="Autorizar gestión", required=False)
    verificado = forms.BooleanField(label="Confirmo que Administración verificó la identidad y representación del menor.")
    principal_actual = forms.IntegerField(min_value=0, widget=forms.HiddenInput)
    revision = forms.CharField(required=False, widget=forms.HiddenInput)
    seleccionado = forms.IntegerField(min_value=1, required=False, widget=forms.HiddenInput)
    confirmar_baja = forms.BooleanField(label="Confirmo desactivar este vínculo.")

    def __init__(self, *args, accion, vinculo=None, seleccionado=None, principal=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.accion = accion
        self.exige_verificacion_gestion = accion == "editar" and not vinculo.puede_gestionar
        self.initial.update(
            principal_actual=principal.pk if principal else 0,
            revision=revision_vinculo(vinculo),
            seleccionado=seleccionado,
        )
        if accion != "crear":
            self.fields.pop("seleccionado")
        else:
            self.fields["seleccionado"].required = True
            self.initial["puede_gestionar"] = True
        if accion == "desvincular":
            for campo in ("parentesco", "es_principal", "puede_gestionar", "verificado", "confirmar_sustitucion", "principal_actual"):
                self.fields.pop(campo)
        else:
            self.fields.pop("confirmar_baja")
            if accion == "editar":
                if self.exige_verificacion_gestion:
                    self.fields["verificado"].required = False
                    self.fields["verificado"].help_text = "Requerida al habilitar la autorización de gestión."
                else:
                    self.fields.pop("verificado")
            if vinculo:
                try:
                    self.initial["parentesco"] = validar_parentesco(vinculo.parentesco)
                except ValidationError:
                    pass
                if accion == "editar":
                    self.initial.update(es_principal=vinculo.es_principal, puede_gestionar=vinculo.puede_gestionar)

    @property
    def valores_editables(self):
        return {
            campo: self.initial.get(campo, "" if campo == "parentesco" else False)
            for campo in ("parentesco", "es_principal", "puede_gestionar")
        } if self.accion == "editar" else None

    def clean(self):
        datos = super().clean()
        if set(self.data) - {"csrfmiddlewaretoken", *self.fields}:
            raise ValidationError("La solicitud contiene campos no autorizados.")
        if datos.get("es_principal") and datos.get("principal_actual") and not datos.get("confirmar_sustitucion"):
            self.add_error("confirmar_sustitucion", "Confirma el cambio de apoderado principal.")
        if self.exige_verificacion_gestion and datos.get("puede_gestionar") and not datos.get("verificado"):
            self.add_error("verificado", "Confirma la representación antes de autorizar la gestión.")
        return datos
