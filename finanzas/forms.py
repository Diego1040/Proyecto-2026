from datetime import timedelta
from uuid import uuid4

from django import forms
from django.conf import settings
from django.utils import timezone

from usuarios.models import Apoderado, ApoderadoJugador, Jugador, Usuario
from .becas import jugadores_elegibles, periodo_superpuesto, termino_beca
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
    detalle = forms.CharField(label="Mensaje para el destinatario", max_length=300,
                              widget=forms.Textarea(attrs={"rows": 3, "maxlength": 300}))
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

        hoy = timezone.localdate()
        self.fields["fecha_aviso"].widget.attrs.update(min=(hoy - timedelta(days=365)).isoformat(), max=hoy.isoformat())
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
        if medio == MEDIO_CORREO and datos.get("fecha_aviso") and datos["fecha_aviso"] != timezone.localdate():
            self.add_error("fecha_aviso", "El correo se envía hoy. Usa la fecha actual.")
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


class CuotaForm(forms.ModelForm):
    jugador = forms.ModelChoiceField(
        queryset=Jugador.objects.none(),
        label="Jugador",
        empty_label="Selecciona un jugador",
        widget=forms.HiddenInput(),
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
            "monto": forms.NumberInput(
                attrs={"min": "1", "step": "1"}
            ),
            "fecha_vencimiento": forms.DateInput(
                attrs={"type": "date"}, format="%Y-%m-%d"
            ),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["concepto"].disabled = True
        self.fields["jugador"].queryset = Jugador.objects.exclude(
            estado=Jugador.Estado.RECHAZADO,
        ).order_by(
            "apellidos",
            "nombres",
        )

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
        if self.instance._state.adding:
            self.initial["concepto"] = Cuota._meta.get_field("concepto").get_default()
            self.initial.setdefault("monto", min(19000, maximo_monto))
        self.fields["monto"].widget.attrs.update({
            "min": "1",
            "max": str(maximo_monto),
            "step": "1",
            "inputmode": "numeric",
            "data-role": "monto-cuota",
            "data-max-digits": str(len(str(maximo_monto))),
            "aria-describedby": "monto-ayuda monto-error",
        })

    def clean_monto(self):
        monto = self.cleaned_data["monto"]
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
        monto = str(self.data.get(self.add_prefix("monto"), "")).strip()
        if monto and not (monto.isascii() and monto.isdecimal()):
            self.errors.pop("monto", None)
            self.add_error("monto", "Ingresa el monto solo con números, sin puntos ni letras.")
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
    jugador = forms.ModelChoiceField(queryset=Jugador.objects.none(), widget=forms.HiddenInput)
    fecha_inicio = forms.DateField(
        label="Fecha de inicio", widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}),
    )
    observaciones = forms.CharField(
        label="Motivo de otorgamiento", min_length=10, max_length=500,
        widget=forms.Textarea(attrs={"rows": 4}),
    )

    class Meta:
        model = Beca
        fields = ("jugador", "fecha_inicio", "observaciones")

    def __init__(self, *args, hoy=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.hoy = hoy or timezone.localdate()
        self.fields["jugador"].queryset = jugadores_elegibles()
        self.minimo = self.hoy - timedelta(days=365)
        self.maximo = self.hoy + timedelta(days=365)
        self.fields["fecha_inicio"].widget.attrs.update(
            min=self.minimo.isoformat(), max=self.maximo.isoformat(),
        )

    def clean_fecha_inicio(self):
        inicio = self.cleaned_data["fecha_inicio"]
        if inicio < self.minimo:
            raise forms.ValidationError("La beca no puede comenzar hace más de un año.")
        if inicio > self.maximo:
            raise forms.ValidationError("La beca puede comenzar como máximo dentro de un año.")
        return inicio

    def clean(self):
        datos = super().clean()
        jugador = datos.get("jugador")
        inicio = datos.get("fecha_inicio")
        if jugador and inicio and periodo_superpuesto(jugador.becas.all(), inicio, termino_beca(inicio)):
            self.add_error("fecha_inicio", "El período se superpone con otra beca de este jugador.")
        return datos
