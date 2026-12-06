from datetime import timedelta
from uuid import uuid4

from django import forms
from django.conf import settings
from django.utils import timezone

from usuarios.models import Apoderado, ApoderadoJugador, Jugador, Usuario
from .models import AvisoCobranza, Beca, Cuota, sumar_meses

from django.db.models import Q


class SeleccionJugadorCobranzaForm(forms.Form):
    jugador = forms.ModelChoiceField(
        queryset=Jugador.objects.exclude(estado=Jugador.Estado.RECHAZADO),
        empty_label="Selecciona un jugador",
    )


# RF-024: solo este medio envía un correo; los demás solo dejan el registro.
MEDIO_CORREO = "Correo electrónico"
# RF-024: medios que exigen un teléfono registrado del destinatario.
MEDIOS_TELEFONO = ("Llamada telefónica", "WhatsApp", "Mensaje SMS")


def telefono_contacto(usuario=None, apoderado=None):
    """Teléfono registrado del destinatario (apoderado o jugador adulto)."""
    if apoderado is not None:
        return (apoderado.telefono or "").strip()
    if usuario is None:
        return ""
    for perfil in (getattr(usuario, "apoderado", None), getattr(usuario, "jugador", None)):
        telefono = (getattr(perfil, "telefono", "") or "").strip()
        if telefono:
            return telefono
    return ""


class AvisoCobranzaForm(forms.ModelForm):
    clave_registro = forms.UUIDField(initial=uuid4, widget=forms.HiddenInput)
    usuario_destinatario = forms.ModelChoiceField(
        queryset=Usuario.objects.none(),
        label="Destinatario con cuenta",
        empty_label="Selecciona una cuenta",
        required=False,
    )
    # RF-024: un apoderado sin cuenta también puede ser avisado por teléfono,
    # WhatsApp, SMS o en persona (no por correo ni en Mis cuotas).
    apoderado_sin_cuenta = forms.ModelChoiceField(
        queryset=Apoderado.objects.none(),
        label="Apoderado sin cuenta en Ayllu Basket",
        empty_label="Ninguno",
        required=False,
    )
    medio = forms.ChoiceField(
        label="Medio de contacto",
        choices=(
            ("Llamada telefónica", "Llamada telefónica"),
            ("WhatsApp", "WhatsApp"),
            ("Correo electrónico", "Correo electrónico"),
            ("Mensaje SMS", "Mensaje SMS"),
            ("Comunicación presencial", "Comunicación presencial"),
            ("Otro", "Otro"),
        ),
    )

    class Meta:
        model = AvisoCobranza
        fields = ["fecha_aviso", "usuario_destinatario", "medio", "detalle"]
        widgets = {
            "fecha_aviso": forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}),
        }

    def __init__(self, *args, jugador=None, **kwargs):
        super().__init__(*args, **kwargs)
        destinatarios = Usuario.objects.none()

        if jugador is not None and jugador.edad is not None:
            if jugador.edad >= 18:
                if jugador.usuario_id:
                    destinatarios = Usuario.objects.filter(
                        pk=jugador.usuario_id,
                        is_active=True,
                    )
            else:
                usuarios_vinculados = ApoderadoJugador.objects.filter(
                    jugador=jugador,
                    activo=True,
                    puede_gestionar=True,
                    apoderado__usuario__is_active=True,
                ).values_list("apoderado__usuario_id", flat=True)
                destinatarios = Usuario.objects.filter(
                    pk__in=usuarios_vinculados,
                    is_active=True,
                ).distinct().order_by("last_name", "first_name", "rut")

        self.jugador = jugador
        self.contacto = None
        self.fields["usuario_destinatario"].queryset = destinatarios
        self.fields["usuario_destinatario"].label_from_instance = (
            self.etiqueta_con_contacto
        )
        sin_cuenta = Apoderado.objects.none()
        if jugador is not None and jugador.edad is not None and jugador.edad < 18:
            sin_cuenta = Apoderado.objects.filter(
                vinculos_jugadores__jugador=jugador,
                vinculos_jugadores__activo=True,
                vinculos_jugadores__puede_gestionar=True,
            ).filter(Q(usuario__isnull=True) | Q(usuario__is_active=False)).distinct().order_by("apellidos", "nombres")
        self.fields["apoderado_sin_cuenta"].queryset = sin_cuenta
        if not destinatarios.exists():
            self.fields["apoderado_sin_cuenta"].empty_label = "Selecciona un apoderado"
        self.fields["apoderado_sin_cuenta"].label_from_instance = (
            lambda apoderado: " · ".join(
                parte for parte in (
                    f"{apoderado.nombres} {apoderado.apellidos}".strip(),
                    apoderado.telefono.strip() or "sin teléfono",
                ) if parte
            )
        )

    @property
    def tiene_destinatarios(self):
        return (
            self.fields["usuario_destinatario"].queryset.exists()
            or self.fields["apoderado_sin_cuenta"].queryset.exists()
        )

    def clean(self):
        datos = super().clean()
        usuario = datos.get("usuario_destinatario")
        apoderado = datos.get("apoderado_sin_cuenta")
        medio = datos.get("medio")
        if not usuario and not apoderado:
            self.add_error("usuario_destinatario", "Elige a quién se le avisó.")
            return datos
        if usuario and apoderado:
            self.add_error("apoderado_sin_cuenta", "Elige un solo destinatario: con cuenta o sin cuenta.")
            return datos
        if apoderado:
            nombre = f"{apoderado.nombres} {apoderado.apellidos}".strip()
        else:
            nombre = self.etiqueta_destinatario(usuario)
        dato = ""
        if medio == MEDIO_CORREO:
            if apoderado:
                self.add_error(
                    "medio",
                    "Para avisar por correo, el destinatario necesita una cuenta activa en "
                    "Ayllu Basket. Elige otro medio o un destinatario con cuenta.",
                )
            else:
                from .services import obtener_destinatario_email_finanzas
                dato = obtener_destinatario_email_finanzas(self.jugador, usuario)[1]
                if not dato:
                    self.add_error("medio", "Este destinatario no tiene correo registrado. Elige otro medio.")
        elif medio in MEDIOS_TELEFONO:
            # Se muestra el número registrado para que Tesorería sepa a cuál
            # llamar o escribir; si no hay, el aviso igual se registra.
            dato = telefono_contacto(usuario=usuario, apoderado=apoderado)
        self.contacto = {"usuario": usuario, "nombre": nombre, "dato": dato}
        return datos

    def etiqueta_con_contacto(self, usuario):
        from .services import obtener_destinatario_email_finanzas
        correo = obtener_destinatario_email_finanzas(self.jugador, usuario)[1] if self.jugador else ""
        telefono = telefono_contacto(usuario=usuario)
        return " · ".join([
            self.etiqueta_destinatario(usuario),
            telefono or "sin teléfono",
            correo or "sin correo",
        ])

    @staticmethod
    def etiqueta_destinatario(usuario):
        nombre = usuario.get_full_name().strip()
        if not nombre:
            perfil_apoderado = getattr(usuario, "apoderado", None)
            if perfil_apoderado:
                nombre = f"{perfil_apoderado.nombres} {perfil_apoderado.apellidos}".strip()
        if not nombre:
            perfil_jugador = getattr(usuario, "jugador", None)
            if perfil_jugador:
                nombre = f"{perfil_jugador.nombres} {perfil_jugador.apellidos}".strip()
        return nombre or getattr(usuario, "rut", str(usuario))

    def clean_fecha_aviso(self):
        fecha = self.cleaned_data["fecha_aviso"]
        if fecha > timezone.localdate():
            raise forms.ValidationError("La fecha del aviso no puede ser futura.")
        if fecha < timezone.localdate() - timedelta(days=365):
            raise forms.ValidationError("La fecha del aviso no puede ser de hace más de un año.")
        return fecha

MONTO_MAXIMO_CUOTA = getattr(settings, "AYLLU_MONTO_MAXIMO_CUOTA", 200000)


class JugadorFechaIngresoSelect(forms.Select):
    """Agrega la fecha de ingreso como dato del option para ajustar el rango del mes."""

    def create_option(self, name, value, label, selected, index, subindex=None, attrs=None):
        option = super().create_option(
            name, value, label, selected, index, subindex=subindex, attrs=attrs,
        )
        jugador = getattr(value, "instance", None)
        fecha_ingreso = getattr(jugador, "fecha_ingreso", None)
        option.setdefault("attrs", {})["data-fecha-ingreso"] = (
            fecha_ingreso.isoformat() if fecha_ingreso else ""
        )
        return option


class CuotaForm(forms.ModelForm):
    jugador = forms.ModelChoiceField(
        queryset=Jugador.objects.none(),
        label="Jugador",
        empty_label="Selecciona un jugador",
        widget=JugadorFechaIngresoSelect(),
    )

    periodo = forms.DateField(
        input_formats=["%Y-%m"],
        widget=forms.DateInput(
            attrs={"type": "month"},
            format="%Y-%m",
        ),
        label="Período de la cuota",
    )

    class Meta:
        model = Cuota
        fields = (
            "jugador",
            "concepto",
            "periodo",
            "monto",
            "fecha_vencimiento",
        )
        labels = {
            "concepto": "Concepto",
            "monto": "Monto en pesos chilenos",
            "fecha_vencimiento": "Fecha de vencimiento",
        }
        widgets = {
            "concepto": forms.TextInput(
                attrs={"placeholder": "Cuota mensual"}
            ),
            "monto": forms.NumberInput(
                attrs={"min": "1", "step": "1"}
            ),
            "fecha_vencimiento": forms.DateInput(
                attrs={"type": "date"}
            ),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["jugador"].queryset = Jugador.objects.exclude(
            estado=Jugador.Estado.RECHAZADO,
        ).order_by(
            "apellidos",
            "nombres",
        )

        self.fields["jugador"].widget.attrs.update({
            "data-role": "jugador-cuota",
        })

        hoy = timezone.localdate()
        self.fields["periodo"].widget.attrs.update({
            "data-role": "periodo-cuota",
            "data-mes-actual": hoy.strftime("%Y-%m"),
            "max": (hoy + timedelta(days=365)).strftime("%Y-%m"),
        })
        self.fields["fecha_vencimiento"].widget.attrs.update({
            "data-role": "vencimiento-cuota",
        })
        maximo_monto = int(MONTO_MAXIMO_CUOTA)
        self.fields["monto"].widget.attrs.update({
            "min": "1",
            "max": str(maximo_monto),
            "step": "1",
            "inputmode": "numeric",
            "data-role": "monto-cuota",
            "data-max-digits": str(len(str(maximo_monto))),
        })

    def clean_monto(self):
        monto = self.cleaned_data["monto"]
        texto = str(self.data.get(self.add_prefix("monto"), "")).strip()
        if not texto.isdigit():
            raise forms.ValidationError("Ingresa el monto solo con números, sin puntos ni letras.")
        if monto > MONTO_MAXIMO_CUOTA:
            raise forms.ValidationError(f"El monto no puede superar ${MONTO_MAXIMO_CUOTA:,.0f}.".replace(",", "."))
        return monto

    def clean_periodo(self):
        periodo = self.cleaned_data["periodo"]
        hoy = timezone.localdate()
        if periodo > hoy + timedelta(days=365):
            raise forms.ValidationError("El período puede ser como máximo dentro de un año.")
        return periodo

    def clean(self):
        cleaned_data = super().clean()
        periodo = cleaned_data.get("periodo")
        jugador = cleaned_data.get("jugador")
        vencimiento = cleaned_data.get("fecha_vencimiento")

        if jugador and periodo:
            if jugador.estado == Jugador.Estado.RECHAZADO:
                self.add_error("jugador", "No se pueden crear cuotas para jugadores rechazados.")
            else:
                fecha_ingreso = jugador.fecha_ingreso
                hoy = timezone.localdate()
                primer_dia_actual = hoy.replace(day=1)
                if fecha_ingreso and (periodo.year, periodo.month) < (fecha_ingreso.year, fecha_ingreso.month):
                    self.add_error("periodo", "No se puede crear una cuota anterior al mes de ingreso del jugador.")
                elif not fecha_ingreso and periodo < primer_dia_actual:
                    self.add_error("periodo", "El jugador no tiene fecha de ingreso registrada. Solo se permiten cuotas desde el mes actual.")

        if periodo and vencimiento and vencimiento > sumar_meses(periodo, 3):
            self.add_error("fecha_vencimiento", "El vencimiento debe quedar dentro de los 3 meses siguientes al período.")
        return cleaned_data
    

class PagoManualForm(forms.Form):
    medio_pago = forms.ChoiceField(
        label="Medio de pago",
        choices=(
            ("EFECTIVO", "Efectivo"),
            ("TRANSFERENCIA", "Transferencia"),
            ("POS", "Débito / POS"),
            ("OTRO", "Otro autorizado"),
        ),
    )

    referencia = forms.CharField(
        label="Referencia del comprobante",
        max_length=100,
        required=False,
        widget=forms.TextInput(
            attrs={
                "placeholder": "Número de comprobante (obligatorio en transferencias)"
            }
        ),
    )

    def clean(self):
        cleaned_data = super().clean()
        referencia = (cleaned_data.get("referencia") or "").strip()
        cleaned_data["referencia"] = referencia
        if cleaned_data.get("medio_pago") == "TRANSFERENCIA" and not referencia:
            self.add_error("referencia", "Indica el número de la transferencia.")
        return cleaned_data


class BecaForm(forms.ModelForm):
    jugador = forms.ModelChoiceField(
        queryset=Jugador.objects.none(),
        label="Jugador",
        empty_label="Selecciona un jugador",
    )

    fecha_inicio = forms.DateField(
        label="Fecha de inicio de la beca",
        widget=forms.DateInput(
            attrs={"type": "date"},
        ),
    )

    class Meta:
        model = Beca
        fields = (
            "jugador",
            "fecha_inicio",
            "observaciones",
        )
        labels = {
            "observaciones": "Observaciones administrativas",
        }
        widgets = {
            "observaciones": forms.Textarea(
                attrs={
                    "rows": 3,
                    "placeholder": (
                        "Motivo de la beca o antecedentes "
                        "de la evaluación"
                    ),
                }
            ),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        self.fields["jugador"].queryset = (
            Jugador.objects.filter(
                estado=Jugador.Estado.ACTIVO,
            ).order_by(
                "apellidos",
                "nombres",
            )
        )

    def clean(self):
        cleaned_data = super().clean()

        jugador = cleaned_data.get("jugador")
        fecha_inicio = cleaned_data.get("fecha_inicio")

        if fecha_inicio:
            hoy = timezone.localdate()
            if fecha_inicio < hoy - timedelta(days=365):
                self.add_error("fecha_inicio", "La beca no puede comenzar hace más de un año.")
                return cleaned_data
            if fecha_inicio > hoy + timedelta(days=365):
                self.add_error("fecha_inicio", "La beca puede comenzar como máximo dentro de un año.")
                return cleaned_data

        if not jugador or not fecha_inicio:
            return cleaned_data

        fecha_termino = (
            sumar_meses(fecha_inicio, 6)
            - timedelta(days=1)
        )

        becas_superpuestas = Beca.objects.filter(
             jugador=jugador,
             fecha_inicio__lte=fecha_termino,
             fecha_termino__gte=fecha_inicio,
        ).filter(
        Q(estado__in=[
        Beca.Estado.ACTIVA,
        Beca.Estado.RENOVADA,
    ])
    | Q(
        estado=Beca.Estado.FINALIZADA,
        fecha_finalizacion__isnull=True,
    )
    | Q(
        estado=Beca.Estado.FINALIZADA,
        fecha_finalizacion__gte=fecha_inicio,
    )
)


        if self.instance.pk:
            becas_superpuestas = becas_superpuestas.exclude(
                pk=self.instance.pk,
            )

        if becas_superpuestas.exists():
            self.add_error(
                "jugador",
                (
                    "Este jugador ya tiene una beca activa "
                    "que se superpone con el período seleccionado."
                ),
            )

        return cleaned_data
