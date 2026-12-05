from django.contrib.auth.forms import UserChangeForm, UserCreationForm

from .models import ReglaCategoria, Usuario

from django import forms
from django.core.exceptions import ValidationError
from django.utils import timezone
from datetime import timedelta

from .models import (Apoderado, Jugador, CategoriaAlertaSalud, SubcategoriaAlertaSalud, TemporalidadAlertaSalud, SUBCATEGORIAS_SALUD_POR_CATEGORIA)
from .services import calcular_edad, obtener_parentesco_inicial
from .validators import (
    EDAD_MAXIMA_JUGADOR, EDAD_MINIMA_JUGADOR,
    ERROR_IDENTIDAD_INSCRIPCION, normalizar_rut, validar_identidad_perfil,
    validar_relacion_apoderado_jugador, validar_reutilizacion_apoderado, validar_rut,
    ATRIBUTOS_TELEFONO,
    TelefonoInput,
    OPCIONES_PARENTESCO,
    PATRON_NOMBRE_HTML,
    normalizar_parentesco,
    validar_nombre_persona,
    validar_parentesco,
    validar_telefono,
)


class UsuarioCreationForm(UserCreationForm):
    class Meta:
        model = Usuario
        fields = (
            "rut",
            "email",
        )


class UsuarioChangeForm(UserChangeForm):
    class Meta:
        model = Usuario
        fields = (
            "rut",
            "email",
            "is_active",
            "is_staff",
            "is_superuser",
        )

class ImportacionJugadoresForm(forms.Form):
    archivo = forms.FileField(
        label="Archivo Excel",
        widget=forms.ClearableFileInput(attrs={
            "accept": ".xlsx",
            "aria-describedby": "hu19-archivo-ayuda hu19-archivo-error",
        }),
        help_text="Archivo .xlsx con la hoja Hoja1. Tamaño máximo: 5 MB.",
    )
    temporada = forms.IntegerField(widget=forms.HiddenInput)

    def __init__(self, *args, temporada_actual, **kwargs):
        super().__init__(*args, **kwargs)
        self.temporada_actual = temporada_actual
        self.initial["temporada"] = temporada_actual
        self.temporada_disponible = self.tiene_reglas(temporada_actual)

    @staticmethod
    def tiene_reglas(temporada):
        return ReglaCategoria.objects.filter(
            temporada=temporada, activa=True, categoria__activa=True,
        ).exists()

    def clean_temporada(self):
        if self.cleaned_data["temporada"] != self.temporada_actual:
            raise ValidationError("Solo puedes importar en la temporada vigente.")
        if not self.temporada_disponible:
            raise ValidationError("La temporada vigente no tiene reglas de categoría activas.")
        return self.temporada_actual

    def clean_archivo(self):
        archivo = self.cleaned_data["archivo"]
        if not archivo.name.lower().endswith(".xlsx"):
            raise ValidationError("Selecciona un archivo con extensión .xlsx.")
        if archivo.size > 5 * 1024 * 1024:
            raise ValidationError("El archivo no puede superar los 5 MB.")
        return archivo


# Atributos del campo RUT para el navegador: static/js/rut.js lo formatea
# como 12.345.678-5 mientras se escribe y revisa el dígito verificador.
ATRIBUTOS_RUT = {
    "data-rut": "",
    "placeholder": "12.345.678-5",
    "autocomplete": "off",
    "maxlength": "12",
}

def restar_anios(fecha, anios):
    try:
        return fecha.replace(year=fecha.year - anios)
    except ValueError:
        return fecha.replace(year=fecha.year - anios, day=28)


def unir_apellidos(paterno, materno):
    return " ".join(parte for parte in (paterno, materno) if parte)


ATRIBUTOS_NOMBRE = {
    "pattern": PATRON_NOMBRE_HTML,
    "title": "Solo letras, espacios, guion o apóstrofo",
    "maxlength": "50",
}
CAMPOS_NOMBRE_PERSONA = (
    "nombres",
    "apellido_paterno",
    "apellido_materno",
    "nombres_apoderado",
    "apellido_paterno_apoderado",
    "apellido_materno_apoderado",
    "nombre_contacto_emergencia",
)

class InscripcionForm(forms.Form):
    nombres = forms.CharField(
        label="Nombres",
        max_length=100,
        widget=forms.TextInput(
            attrs={
                "placeholder": "Tomás",
            }
        ),
    )

    apellido_paterno = forms.CharField(
        label="Apellido paterno",
        max_length=50,
        widget=forms.TextInput(attrs={"placeholder": "Vergara"}),
    )

    apellido_materno = forms.CharField(
        label="Apellido materno",
        max_length=50,
        widget=forms.TextInput(attrs={"placeholder": "Cortés"}),
    )

    rut = forms.CharField(
        label="RUT",
        max_length=12,
        widget=forms.TextInput(attrs=ATRIBUTOS_RUT),
    )

    fecha_nacimiento = forms.DateField(
        label="Fecha de nacimiento",
        widget=forms.DateInput(
            attrs={
                "type": "date",
            }
        ),
    )

    # Rangos reales para jugadores de 4 a 60 años (un niño de 4 años pesa ~15 kg y mide ~100 cm)
    peso_kg = forms.DecimalField(
    label="Peso (kg)",
    max_digits=4,
    decimal_places=1,
    min_value=12,
    max_value=150,
    required=False,
    error_messages={
        "min_value": "Revisa el peso: debe estar entre 12 y 150 kg.",
        "max_value": "Revisa el peso: debe estar entre 12 y 150 kg.",
        "max_decimal_places": "Escribe el peso con un decimal como máximo (ej: 58.5).",
        "max_digits": "Revisa el peso: debe estar entre 12 y 150 kg.",
        "invalid": "Escribe el peso en kilos, solo con números (ej: 58.5).",
    },
    widget=forms.NumberInput(
        attrs={
            "placeholder": "Ej: 58.5",
            "step": "0.1",
            "min": "12",
            "max": "150",
        }
    ),
)

    talla_cm = forms.DecimalField(
    label="Talla (cm)",
    max_digits=3,
    decimal_places=0,
    min_value=90,
    max_value=230,
    required=False,
    error_messages={
        "min_value": "Revisa la talla: debe estar entre 90 y 230 cm.",
        "max_value": "Revisa la talla: debe estar entre 90 y 230 cm.",
        "max_decimal_places": "Escribe la talla en centímetros, sin decimales (ej: 165).",
        "max_digits": "Revisa la talla: debe estar entre 90 y 230 cm.",
        "invalid": "Escribe la talla en centímetros, solo con números (ej: 165).",
    },
    widget=forms.NumberInput(
        attrs={
            "placeholder": "Ej: 165",
            "step": "1",
            "min": "90",
            "max": "230",
        }
    ),
)


    rama = forms.ChoiceField(
        label="Sexo",
        choices=[
            ("", "Selecciona el sexo"),
            (Jugador.Rama.DAMAS, "Femenino (rama Damas)"),
            (Jugador.Rama.VARONES, "Masculino (rama Varones)"),
        ]
    )

    parentesco = forms.CharField(
        label="Parentesco con el jugador",
        max_length=50,
        widget=forms.Select(choices=OPCIONES_PARENTESCO),
    )

    procedencia = forms.ChoiceField(
        label="Procedencia",
        choices=Jugador.Procedencia.choices,
    )

    club_anterior = forms.CharField(
        label="Club anterior",
        max_length=150,
        required=False,
        widget=forms.TextInput(
            attrs={
                "placeholder": "Nombre del club anterior",
            }
        ),
    )

    consentimiento = forms.BooleanField(
        required=True,
        label=(
            "Autorizo el tratamiento de los datos de mi pupilo "
            "con fines estrictamente deportivos y de emergencia."
        ),
    )

    def clean_rut(self):
        rut = normalizar_rut(self.cleaned_data["rut"])
        validar_rut(rut)

        if Jugador.objects.filter(rut=rut).exists():
            raise ValidationError(
                "Ya existe un jugador registrado con este RUT."
            )

        validar_identidad_perfil(Jugador(rut=rut))
        return rut
    def clean_nombres(self):
        return validar_nombre_persona(self.cleaned_data.get("nombres"))
    
    def clean_apellido_paterno(self):
        return validar_nombre_persona(self.cleaned_data.get("apellido_paterno"))

    def clean_apellido_materno(self):
        return validar_nombre_persona(self.cleaned_data.get("apellido_materno"))

    def clean_fecha_nacimiento(self):
        fecha = self.cleaned_data["fecha_nacimiento"]
        hoy = timezone.localdate()

        if fecha > hoy:
            raise ValidationError("La fecha de nacimiento no puede estar en el futuro.")

        edad = calcular_edad(fecha, hoy)
        if edad < EDAD_MINIMA_JUGADOR:
            raise ValidationError(f"El jugador debe tener al menos {EDAD_MINIMA_JUGADOR} años.")
        if edad > EDAD_MAXIMA_JUGADOR:
            raise ValidationError(
                f"Revisa la fecha de nacimiento: la edad no puede superar los {EDAD_MAXIMA_JUGADOR} años."
            )

        return fecha

    def clean(self):
        cleaned_data = super().clean()
        cleaned_data["apellidos"] = unir_apellidos(
            cleaned_data.get("apellido_paterno"), cleaned_data.get("apellido_materno")
        )

        procedencia = cleaned_data.get("procedencia")
        club_anterior = cleaned_data.get("club_anterior", "").strip()

        if (
            procedencia == Jugador.Procedencia.OTRO_CLUB
            and not club_anterior
        ):
            self.add_error(
                "club_anterior",
                "Debes indicar el club anterior."
            )

        return cleaned_data


class InscripcionJugadorForm(InscripcionForm):
    telefono = forms.CharField(
        label="Teléfono del jugador",
        max_length=20,
        required=False,
        widget=TelefonoInput(),
    )

    email = forms.EmailField(
        label="Correo del jugador",
        required=False,
        widget=forms.EmailInput(attrs={"autocomplete": "email"}),
    )

    nombre_contacto_emergencia = forms.CharField(
        label="Nombre del contacto de emergencia",
        max_length=150,
        required=False,
    )

    telefono_contacto_emergencia = forms.CharField(
        label="Teléfono del contacto de emergencia",
        max_length=20,
        required=False,
        widget=TelefonoInput(),
    )

    rut_apoderado = forms.CharField(
        label="RUT del apoderado",
        max_length=12,
        required=False,
        widget=forms.TextInput(attrs=ATRIBUTOS_RUT),
    )

    nombres_apoderado = forms.CharField(
        label="Nombres del apoderado",
        max_length=100,
        required=False,
    )

    apellido_paterno_apoderado = forms.CharField(
        label="Apellido paterno del apoderado",
        max_length=50,
        required=False,
    )

    apellido_materno_apoderado = forms.CharField(
        label="Apellido materno del apoderado",
        max_length=50,
        required=False,
    )

    telefono_apoderado = forms.CharField(
        label="Teléfono del apoderado",
        max_length=20,
        required=False,
        widget=TelefonoInput(),
    )

    email_apoderado = forms.EmailField(
        label="Correo del apoderado",
        required=False,
        widget=forms.EmailInput(attrs={"autocomplete": "email"}),
    )

    tiene_alerta_salud = forms.ChoiceField(
        label="¿El jugador tiene alguna alerta de salud relevante?",
        choices=[
            ("NO", "No"),
            ("SI", "Sí"),
        ],
        widget=forms.RadioSelect,
        required=True,
    )

    # Se conserva alerta_tipo como nombre de campo para compatibilidad,
    # pero ahora almacena el código de la categoría seleccionada.
    alerta_tipo = forms.CharField(
        label="Categoría de salud",
        required=False,
        widget=forms.Select(
            choices=[("", "Selecciona una categoría")] + list(CategoriaAlertaSalud.choices)
        ),
        help_text="Selecciona la categoría que mejor describa la consideración de salud.",
    )

    alerta_subtipo = forms.CharField(
        label="Subcategoría",
        required=False,
        widget=forms.Select(
            choices=[("", "Selecciona una subcategoría")] + list(SubcategoriaAlertaSalud.choices)
        ),
    )

    alerta_temporalidad = forms.CharField(
        label="Temporalidad de la lesión",
        required=False,
        widget=forms.Select(
            choices=[("", "Selecciona la temporalidad")] + list(TemporalidadAlertaSalud.choices)
        ),
        help_text="Este campo se solicita para lesiones deportivas.",
    )

    alerta_descripcion = forms.CharField(
        label="Consideración necesaria para el cuidado deportivo",
        max_length=500,
        required=False,
        help_text="No incluyas diagnósticos, historia clínica ni detalles de tratamientos o terapias.",
        widget=forms.Textarea(
            attrs={
                "rows": 3,
                "maxlength": "500",
                "placeholder": (
                    "Indica solamente precauciones o apoyos relevantes "
                    "para la seguridad del jugador."
                ),
            },
        ),
    )

    observaciones = forms.CharField(
        label="Observaciones",
        required=False,
        widget=forms.Textarea(
            attrs={
                "rows": 3,
                "placeholder": (
                    "Agrega aquí cualquier antecedente relevante "
                    "para la solicitud."
                ),
            },
        ),
    )

    def __init__(
        self,
        *args,
        apoderado_existente=None,
        **kwargs,
    ):
        self.apoderado_existente = apoderado_existente
        super().__init__(*args, **kwargs)
        self.fields["parentesco"].required = False
        for nombre_campo in CAMPOS_NOMBRE_PERSONA:
            if nombre_campo in self.fields:
                self.fields[nombre_campo].widget.attrs.update(ATRIBUTOS_NOMBRE)
        hoy = timezone.localdate()
        self.fields["fecha_nacimiento"].widget.attrs.update({
            "min": (restar_anios(hoy, EDAD_MAXIMA_JUGADOR + 1) + timedelta(days=1)).isoformat(),
            "max": restar_anios(hoy, EDAD_MINIMA_JUGADOR).isoformat(),
        })
        self.fields["consentimiento"].label = "Confirmo el consentimiento para enviar la solicitud"

        if apoderado_existente is not None:
            if not self.is_bound:
                self.initial.setdefault(
                    "parentesco",
                    normalizar_parentesco(obtener_parentesco_inicial(apoderado_existente)),
                )
            for nombre_campo in (
                "rut_apoderado",
                "nombres_apoderado",
                "apellido_paterno_apoderado",
                "apellido_materno_apoderado",
                "telefono_apoderado",
                "email_apoderado",
            ):
                self.fields.pop(nombre_campo, None)

    def clean_telefono(self):
        return validar_telefono(self.cleaned_data.get("telefono"))

    def clean_parentesco(self):
        return validar_parentesco(self.cleaned_data.get("parentesco"))

    def clean_nombres_apoderado(self):
        return validar_nombre_persona(self.cleaned_data.get("nombres_apoderado"))

    def clean_apellido_paterno_apoderado(self):
        return validar_nombre_persona(self.cleaned_data.get("apellido_paterno_apoderado"))

    def clean_apellido_materno_apoderado(self):
        return validar_nombre_persona(self.cleaned_data.get("apellido_materno_apoderado"))

    def clean_nombre_contacto_emergencia(self):
        return validar_nombre_persona(self.cleaned_data.get("nombre_contacto_emergencia"))

    def clean_telefono_contacto_emergencia(self):
        return validar_telefono(self.cleaned_data.get("telefono_contacto_emergencia"))

    def clean_telefono_apoderado(self):
        return validar_telefono(self.cleaned_data.get("telefono_apoderado"))

    def clean_rut(self):
        rut = normalizar_rut(
            self.cleaned_data["rut"]
        )
        validar_rut(rut)

        if Jugador.objects.filter(rut=rut).exists():
            raise forms.ValidationError(ERROR_IDENTIDAD_INSCRIPCION)

        validar_identidad_perfil(Jugador(rut=rut))

        return rut

    def clean_rut_apoderado(self):
        rut = self.cleaned_data.get("rut_apoderado")

        if not rut:
            return ""

        rut = normalizar_rut(rut)
        validar_rut(rut)

        return rut

    def clean(self):
        cleaned = super().clean()
        cleaned["apellidos_apoderado"] = unir_apellidos(
            cleaned.get("apellido_paterno_apoderado"), cleaned.get("apellido_materno_apoderado")
        )

        procedencia = cleaned.get("procedencia")

        if procedencia != Jugador.Procedencia.OTRO_CLUB:
            cleaned["club_anterior"] = ""

        tiene_alerta_salud = cleaned.get("tiene_alerta_salud")
        alerta_tipo = (cleaned.get("alerta_tipo") or "").strip()
        alerta_subtipo = (cleaned.get("alerta_subtipo") or "").strip()
        alerta_temporalidad = (cleaned.get("alerta_temporalidad") or "").strip()
        alerta_descripcion = (cleaned.get("alerta_descripcion") or "").strip()

        if tiene_alerta_salud == "SI":
            if alerta_tipo not in CategoriaAlertaSalud.values:
                self.add_error("alerta_tipo", "Selecciona una categoría de salud válida.")

            subcategorias_validas = SUBCATEGORIAS_SALUD_POR_CATEGORIA.get(alerta_tipo, ())
            if alerta_subtipo not in SubcategoriaAlertaSalud.values:
                self.add_error("alerta_subtipo", "Selecciona una subcategoría.")
            elif alerta_tipo in CategoriaAlertaSalud.values and alerta_subtipo not in subcategorias_validas:
                self.add_error("alerta_subtipo", "La subcategoría no corresponde a la categoría seleccionada.")

            if alerta_tipo == CategoriaAlertaSalud.LESIONES:
                if alerta_temporalidad not in TemporalidadAlertaSalud.values:
                    self.add_error("alerta_temporalidad", "Indica si la lesión es aguda, crónica o recurrente.")
            else:
                alerta_temporalidad = ""

            if not alerta_descripcion:
                self.add_error(
                    "alerta_descripcion",
                    "Indica las precauciones necesarias para el cuidado deportivo.",
                )

            cleaned["alerta_tipo"] = alerta_tipo
            cleaned["alerta_subtipo"] = alerta_subtipo
            cleaned["alerta_temporalidad"] = alerta_temporalidad
            cleaned["alerta_descripcion"] = alerta_descripcion
        else:
            cleaned["alerta_tipo"] = ""
            cleaned["alerta_subtipo"] = ""
            cleaned["alerta_temporalidad"] = ""
            cleaned["alerta_descripcion"] = ""

        fecha_nacimiento = cleaned.get("fecha_nacimiento")

        if not fecha_nacimiento:
            return cleaned

        try:
            edad = calcular_edad(
                fecha_nacimiento,
                timezone.localdate(),
            )
        except ValidationError as exc:
            self.add_error(
                "fecha_nacimiento",
                exc,
            )
            return cleaned

        cleaned["edad_calculada"] = edad

        if edad < 18:
            rut_jugador = cleaned.get("rut")
            rut_apoderado = (
                self.apoderado_existente.rut
                if self.apoderado_existente is not None
                else cleaned.get("rut_apoderado")
            )
            if rut_jugador and rut_apoderado:
                try:
                    validar_relacion_apoderado_jugador(
                        jugador=Jugador(rut=rut_jugador, fecha_nacimiento=fecha_nacimiento),
                        apoderado=Apoderado(rut=rut_apoderado),
                    )
                except ValidationError as exc:
                    self.add_error(None, exc)

            if self.apoderado_existente is None:
                campos_requeridos = (
                    ("rut_apoderado", "RUT del apoderado"),
                    (
                        "nombres_apoderado",
                        "nombres del apoderado",
                    ),
                    (
                        "apellido_paterno_apoderado",
                        "apellido paterno del apoderado",
                    ),
                    (
                        "apellido_materno_apoderado",
                        "apellido materno del apoderado",
                    ),
                    (
                        "telefono_apoderado",
                        "teléfono del apoderado",
                    ),
                    ("email_apoderado", "correo del apoderado"),
                    ("parentesco", "parentesco"),
                )

                for campo, etiqueta in campos_requeridos:
                    valor = cleaned.get(campo)
                    if campo in self.errors:
                        # Ya tiene su propio error (por ejemplo, formato inválido).
                        continue

                    if not valor or (
                        isinstance(valor, str)
                        and not valor.strip()
                    ):
                        self.add_error(
                            campo,
                            f"Debe indicar {etiqueta}.",
                        )

                rut_apoderado = cleaned.get("rut_apoderado")

                if rut_apoderado:
                    apoderado = Apoderado.objects.filter(rut=rut_apoderado).first()
                    if apoderado is not None:
                        try:
                            validar_reutilizacion_apoderado(apoderado, cleaned)
                        except ValidationError as exc:
                            self.add_error("rut_apoderado", exc)
                    else:
                        apoderado = Apoderado(rut=rut_apoderado)
                    try:
                        validar_identidad_perfil(apoderado)
                    except ValidationError as exc:
                        self.add_error("rut_apoderado", exc)

            else:
                if not self.apoderado_existente.email:
                    self.add_error(
                        None,
                        "El apoderado debe tener un correo registrado antes de inscribir a un menor.",
                    )
                parentesco = (cleaned.get("parentesco") or "").strip()

                if not parentesco and "parentesco" not in self.errors:
                    self.add_error(
                        "parentesco",
                        "Debe indicar el parentesco.",
                    )

        else:
            if not cleaned.get("email"):
                self.add_error("email", "El correo del jugador adulto es obligatorio.")
            telefono = (cleaned.get("telefono") or "").strip()

            nombre_emergencia = (cleaned.get("nombre_contacto_emergencia") or "").strip()

            telefono_emergencia = (cleaned.get("telefono_contacto_emergencia") or "").strip()

            if not telefono and "telefono" not in self.errors:
                self.add_error(
                    "telefono",
                    (
                        "El teléfono es obligatorio "
                        "para jugadores adultos."
                    ),
                )

            if not nombre_emergencia:
                self.add_error(
                    "nombre_contacto_emergencia",
                    (
                        "Debe indicar un contacto "
                        "de emergencia."
                    ),
                )

            if not telefono_emergencia and "telefono_contacto_emergencia" not in self.errors:
                self.add_error(
                    "telefono_contacto_emergencia",
                    (
                        "Debe indicar el teléfono "
                        "del contacto de emergencia."
                    ),
                )

            if self.apoderado_existente is not None:
                parentesco = (cleaned.get("parentesco") or "").strip()

                if not parentesco and "parentesco" not in self.errors:
                    self.add_error(
                        "parentesco",
                        (
                            "Debe indicar el parentesco "
                            "para asociar este jugador."
                        ),
                    )

        return cleaned


class RechazoSolicitudForm(forms.Form):
    motivo = forms.CharField(
        label="Motivo del rechazo",
        help_text="Indica el motivo de la resolución. No incluyas información de salud ni otros datos sensibles.",
        widget=forms.Textarea(
            attrs={"rows": 4},
        ),
        max_length=2000,
    )

    def clean_motivo(self):
        motivo = self.cleaned_data["motivo"].strip()

        if not motivo:
            raise forms.ValidationError(
                "Debe indicar el motivo del rechazo."
            )

        return motivo


class TelefonoJugadorForm(forms.ModelForm):
    class Meta:
        model = Jugador
        fields = ("telefono",)
        labels = {
            "telefono": "Teléfono",
        }
        widgets = {
            "telefono": TelefonoInput(),
        }


    def clean_telefono(self):
        return validar_telefono(self.cleaned_data.get("telefono"))

class ContactoApoderadoForm(forms.ModelForm):
    class Meta:
        model = Apoderado
        fields = ("telefono", "email")
        labels = {"telefono": "Teléfono", "email": "Correo de contacto"}
        widgets = {
            "telefono": TelefonoInput(),
            "email": forms.EmailInput(attrs={"autocomplete": "email"}),
        }


    def clean_telefono(self):
        return validar_telefono(self.cleaned_data.get("telefono"))

    def clean_email(self):
        # Este correo pasa a ser el de la cuenta: no puede pertenecer a otra cuenta
        # (misma regla que en "Mis datos personales").
        email = (self.cleaned_data.get("email") or "").strip()
        if email and self.instance.usuario_id:
            otras_cuentas = Usuario.objects.filter(email__iexact=email).exclude(pk=self.instance.usuario_id)
            if otras_cuentas.exists():
                raise forms.ValidationError("Este correo ya está registrado en otra cuenta.")
        return email

class SolicitudActivacionForm(forms.Form):
    rut = forms.CharField(label="RUT", max_length=12, widget=forms.TextInput(attrs=ATRIBUTOS_RUT))
    email = forms.EmailField(label="Correo electrónico")

    def clean_rut(self):
        rut = normalizar_rut(self.cleaned_data["rut"])
        validar_rut(rut)
        return rut



class RegistroJugadorAdultoForm(InscripcionJugadorForm):
    """Inscripción pública reservada a jugadores que ya cumplieron 18 años."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for campo in (
            "rut_apoderado",
            "nombres_apoderado",
            "apellido_paterno_apoderado",
            "apellido_materno_apoderado",
            "telefono_apoderado",
            "email_apoderado",
            "parentesco",
        ):
            self.fields.pop(campo, None)
        for campo in (
            "telefono",
            "email",
            "nombre_contacto_emergencia",
            "telefono_contacto_emergencia",
        ):
            self.fields[campo].required = True

    def clean_fecha_nacimiento(self):
        fecha = super().clean_fecha_nacimiento()
        if calcular_edad(fecha, timezone.localdate()) < 18:
            raise ValidationError(
                "Esta opción es solo para personas que tengan 18 años o más. "
                "Los menores deben inscribirse desde la cuenta de su apoderado."
            )
        return fecha


class RegistroApoderadoForm(forms.Form):
    """Registro independiente de una cuenta de apoderado."""

    rut = forms.CharField(
        label="RUT", max_length=12,
        widget=forms.TextInput(attrs=ATRIBUTOS_RUT),
    )
    nombres = forms.CharField(
        label="Nombres", max_length=100,
        widget=forms.TextInput(attrs=ATRIBUTOS_NOMBRE),
    )
    apellido_paterno = forms.CharField(
        label="Apellido paterno", max_length=50,
        widget=forms.TextInput(attrs=ATRIBUTOS_NOMBRE),
    )
    apellido_materno = forms.CharField(
        label="Apellido materno", max_length=50,
        widget=forms.TextInput(attrs=ATRIBUTOS_NOMBRE),
    )
    telefono = forms.CharField(
        label="Teléfono", max_length=20,
        widget=TelefonoInput(),
    )
    email = forms.EmailField(
        label="Correo electrónico",
        widget=forms.EmailInput(attrs={"autocomplete": "email"}),
    )

    def clean_rut(self):
        rut = normalizar_rut(self.cleaned_data["rut"])
        validar_rut(rut)
        return rut

    def clean_nombres(self):
        return validar_nombre_persona(self.cleaned_data.get("nombres"))

    def clean_apellido_paterno(self):
        return validar_nombre_persona(self.cleaned_data.get("apellido_paterno"))

    def clean_apellido_materno(self):
        return validar_nombre_persona(self.cleaned_data.get("apellido_materno"))

    def clean_telefono(self):
        telefono = validar_telefono(self.cleaned_data.get("telefono"))
        if not telefono:
            raise ValidationError("Indica un teléfono de contacto.")
        return telefono

    def clean(self):
        cleaned = super().clean()
        cleaned["apellidos"] = unir_apellidos(
            cleaned.get("apellido_paterno"), cleaned.get("apellido_materno")
        )
        return cleaned
