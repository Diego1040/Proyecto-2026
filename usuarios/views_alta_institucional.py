from django import forms
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import Group
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, OperationalError, transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST

from .eligibilidad_institucional import PERMISOS_POR_ROL, identidad_en_ficha, puede_dar_alta, rol_seguro
from .forms import ATRIBUTOS_NOMBRE
from .models import Usuario
from .navegacion_gestion import url_listado
from .services import registrar_auditoria
from .services_envio_activacion_administrativa import programar_envio_administrativo
from .validators import ATRIBUTOS_RUT, normalizar_rut, validar_nombre_persona, validar_rut
from .views import informar_envio_activacion_administrativa


class AltaInstitucionalForm(forms.Form):
    rut = forms.CharField(label="RUT", max_length=12, widget=forms.TextInput(attrs={**ATRIBUTOS_RUT, "data-rut-aviso": "id_rut_aviso", "data-rut-estricto": ""}))
    nombres = forms.CharField(label="Nombres", max_length=50, widget=forms.TextInput(attrs={**ATRIBUTOS_NOMBRE, "autocomplete": "off"}))
    apellidos = forms.CharField(label="Apellidos", max_length=50, widget=forms.TextInput(attrs={**ATRIBUTOS_NOMBRE, "autocomplete": "off"}))
    email = forms.EmailField(label="Correo electrónico", max_length=254, widget=forms.EmailInput(attrs={"autocomplete": "off"}))
    rol = forms.ChoiceField(label="Rol institucional", choices=[("", "Seleccionar rol autorizado"),
                           *((rol, rol) for rol in PERMISOS_POR_ROL)])
    verificado = forms.BooleanField(label="Confirmo que los datos y el rol asignado son correctos.")

    def clean_rut(self):
        rut = normalizar_rut(self.cleaned_data["rut"])
        validar_rut(rut)
        if not 7 <= len(rut.split("-")[0]) <= 8:
            raise ValidationError("Ingrese un RUT válido.")
        return rut

    def clean_nombres(self):
        return validar_nombre_persona(self.cleaned_data["nombres"])

    def clean_apellidos(self):
        return validar_nombre_persona(self.cleaned_data["apellidos"])

    def clean_rol(self):
        if len(self.data.getlist("rol")) != 1:
            raise ValidationError("Selecciona un único rol.")
        return self.cleaned_data["rol"]


def _enviar(request, cuenta, accion, confirmado):
    programar_envio_administrativo(
        perfil=cuenta, usuario=request.user, accion=accion, correo_confirmado=confirmado,
        validar_destino=lambda pk, actual, correo: (
            pk == actual.pk and bool(actual.rol_activacion_institucional) and actual.email == correo
        ),
        request=request, informar=lambda resultado: informar_envio_activacion_administrativa(request, resultado, institucional=True),
    )


@transaction.atomic
def _crear(request, datos):
    if not puede_dar_alta(request.user):
        raise PermissionDenied
    grupo = Group.objects.select_for_update().filter(name=datos["rol"]).first()
    if not rol_seguro(grupo):
        raise ValidationError({"rol": "El grupo requiere revisión de su configuración."})
    rut, correo = datos["rut"], datos["email"]
    if Usuario.objects.filter(rut=rut).exists() or identidad_en_ficha(rut):
        raise ValidationError({"rut": "El RUT ya pertenece a una cuenta o ficha. Requiere revisión."})
    if Usuario.objects.filter(email__iexact=correo).exists():
        raise ValidationError({"email": "El correo ya pertenece a otra cuenta. Requiere revisión."})
    cuenta = Usuario.objects.create_user(
        rut=rut, email=correo, first_name=datos["nombres"], last_name=datos["apellidos"],
        is_active=False, rol_activacion_institucional=grupo.name,
    )
    cuenta.groups.add(grupo)
    registrar_auditoria(usuario=request.user, accion="ALTA_INSTITUCIONAL", entidad="Usuario",
                        entidad_id=cuenta.pk, detalle={"rol_inicial": grupo.name})
    _enviar(request, cuenta, "ENVIO_ACTIVACION_INSTITUCIONAL", correo)
    return cuenta


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def crear(request):
    if not puede_dar_alta(request.user):
        raise PermissionDenied
    volver = url_listado(request.GET.get("volver", ""), "gestion_usuarios")
    form = AltaInstitucionalForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        try:
            cuenta = _crear(request, form.cleaned_data)
        except ValidationError as error:
            form.add_error(None, error)
        except (IntegrityError, OperationalError):
            form.add_error(None, "No se completó el alta. Revisa el listado antes de reintentar.")
        else:
            return redirect(reverse("detalle_usuario", args=[cuenta.pk], query={"volver": volver}))
    return render(request, "usuarios/alta_institucional.html", {"form": form, "volver": volver})


@login_required
@require_POST
def reenviar(request, pk):
    if not puede_dar_alta(request.user):
        raise PermissionDenied
    cuenta = get_object_or_404(Usuario, pk=pk, rol_activacion_institucional__in=PERMISOS_POR_ROL)
    correo = request.POST.get("correo_confirmado", "") if request.POST.get("verificado") == "on" else ""
    _enviar(request, cuenta, "REENVIO_ACTIVACION_INSTITUCIONAL", correo)
    volver = url_listado(request.GET.get("volver", ""), "gestion_usuarios")
    if not cuenta.groups.filter(name__in=(*PERMISOS_POR_ROL, "Administración")).exists():
        return redirect(volver)
    return redirect(reverse("detalle_usuario", args=[pk], query={"volver": volver}))
