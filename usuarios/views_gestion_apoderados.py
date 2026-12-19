import re

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db import IntegrityError, OperationalError, connection, transaction
from django.db.models import Count, Exists, F, OuterRef, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST, require_http_methods

from .forms_gestion_apoderados import AntecedentesApoderadoForm, FiltrosApoderados, RegistroAdministrativoApoderadoForm
from .forms_gestion_jugadores import ACCESOS, ACCESOS_CORTOS
from .models import Apoderado, ApoderadoJugador
from .navegacion_gestion import enlace_ficha_relacionada, navegacion_ficha
from .permisos import administracion_requerida
from .services import ResultadoEnvioActivacion, registrar_auditoria
from .services_registro_apoderados import (
    puede_reenviar_activacion_apoderado, reenviar_activacion_apoderado, registrar_apoderado_administrativo,
)
from .views_categorias import buscar_jugador
from .views_gestion_jugadores import estado_cuenta, sin_separadores, telefono_visible


def consulta_apoderados():
    vinculos = ApoderadoJugador.objects.filter(apoderado_id=OuterRef("pk"))
    return Apoderado.objects.select_related("usuario").annotate(
        estado_cuenta=estado_cuenta("usuario__"),
        tiene_activos=Exists(vinculos.filter(activo=True)),
        tiene_historicos=Exists(vinculos.filter(activo=False)),
        cantidad_activos=Count("vinculos_jugadores", filter=Q(vinculos_jugadores__activo=True)),
    ).order_by("apellidos", "nombres", "pk")


@never_cache
@administracion_requerida
@require_GET
def listado(request):
    apoderados = consulta_apoderados()
    indicadores = apoderados.aggregate(
        total=Count("pk"), activas=Count("pk", filter=Q(estado_cuenta="activa")),
        sin_vinculos=Count("pk", filter=Q(tiene_activos=False)),
    )
    form = FiltrosApoderados(request.GET)
    form.is_valid()
    filtros = form.cleaned_data
    texto = filtros.get("q", "")
    numero = re.sub(r"[+\s().-]", "", texto)
    if numero.isascii() and numero.isdigit():
        por_rut = buscar_jugador(Apoderado.objects.all(), numero)
        apoderados = apoderados.alias(numero=sin_separadores("telefono")).filter(
            Q(pk__in=por_rut.values("pk")) | Q(numero__contains=numero),
        )
    else:
        apoderados = buscar_jugador(apoderados, texto)
    if filtros.get("cuenta"):
        apoderados = apoderados.filter(estado_cuenta=filtros["cuenta"])
    vinculacion = filtros.get("vinculacion")
    if vinculacion == "activa":
        apoderados = apoderados.filter(tiene_activos=True)
    elif vinculacion == "sin_activa":
        apoderados = apoderados.filter(tiene_activos=False)
    elif vinculacion == "historica":
        apoderados = apoderados.filter(tiene_historicos=True)
    pagina = Paginator(apoderados, 12).get_page(request.GET.get("page"))
    pagina.rango = pagina.paginator.get_elided_page_range(pagina.number)
    for apoderado in pagina:
        apoderado.cuenta_etiqueta = ACCESOS_CORTOS[apoderado.estado_cuenta]
        apoderado.telefono_visible = telefono_visible(apoderado.telefono)
    return render(request, "usuarios/gestion_apoderados/listado.html", {
        "pagina": pagina, "form": form, "seccion": "apoderados", **indicadores,
    })


def contexto_ficha(request, apoderado):
    navegacion = navegacion_ficha(
        request, pk=apoderado.pk, listado="gestion_apoderados", ficha="detalle_gestion_apoderado",
        listado_relacionado="gestion_jugadores", ficha_relacionada="detalle_gestion_jugador",
    )
    vinculos = apoderado.vinculos_jugadores.select_related("jugador", "jugador__categoria_actual").order_by(
        "-activo", "-es_principal", "jugador__apellidos", "jugador__nombres", "pk",
    )
    for vinculo in vinculos:
        vinculo.url_ficha_relacionada = enlace_ficha_relacionada("detalle_gestion_jugador", vinculo.jugador_id, navegacion)
    return {
        "apoderado": apoderado, "vinculos": vinculos, "seccion": "apoderados", **navegacion,
        "volver_etiqueta": "Volver a apoderados" if navegacion["desde_listado"] else "Volver al jugador",
        "url_edicion": reverse("editar_gestion_apoderado", args=[apoderado.pk]),
        "cuenta_etiqueta": ACCESOS[apoderado.estado_cuenta],
        "telefono_visible": telefono_visible(apoderado.telefono),
        "puede_reenviar_activacion": puede_reenviar_activacion_apoderado(apoderado),
    }


def _informar_activacion(request, resultado):
    if resultado == ResultadoEnvioActivacion.ACEPTADO:
        messages.success(request, "El correo de activación fue aceptado para envío.")
    elif resultado == ResultadoEnvioActivacion.FALLO:
        messages.warning(request, "No se pudo enviar el correo. La ficha y la cuenta se conservaron. Puedes reintentar luego de cinco minutos.")
    elif resultado == ResultadoEnvioActivacion.EN_ESPERA:
        messages.info(request, "Ya hubo un intento reciente. Espera cinco minutos desde ese intento para reenviar.")
    else:
        messages.warning(request, "No se envió el correo. Revisa que la cuenta esté pendiente y que su identidad y correo coincidan con los de la ficha.")


@never_cache
@administracion_requerida
@require_http_methods(["GET", "POST"])
def registrar(request):
    form = RegistroAdministrativoApoderadoForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        try:
            apoderado = registrar_apoderado_administrativo(
                usuario=request.user, datos=form.cleaned_data, request=request,
                informar=lambda resultado: _informar_activacion(request, resultado),
            )
        except ValidationError as error:
            aviso = {
                "cuenta_existente": "Ese RUT ya tiene una cuenta. Busca su ficha para revisar el estado y la opción de reenvío.",
                "identidad_discrepante": "Los datos no coinciden con la ficha existente. Requieren revisión administrativa.",
            }.get(getattr(error, "code", None))
            form.add_error(None, aviso or ValidationError(error.messages))
        except IntegrityError:
            form.add_error(None, "No se pudo completar el registro. Revisa si el RUT ya está registrado.")
        except OperationalError as error:
            if "locked" not in str(error).lower():
                raise
            form.add_error(None, "Hay otra operación en curso. Revisa el listado antes de volver a intentar.")
        else:
            messages.success(request, "Ficha y cuenta de apoderado registradas. La cuenta está pendiente de activación.")
            return redirect("detalle_gestion_apoderado", pk=apoderado.pk)
    return render(request, "usuarios/gestion_apoderados/registro.html", {"form": form, "seccion": "apoderados"})


@never_cache
@administracion_requerida
@require_POST
def reenviar_activacion(request, pk):
    apoderado = get_object_or_404(Apoderado.objects.select_related("usuario"), pk=pk)
    reenviar_activacion_apoderado(
        usuario=request.user, apoderado=apoderado, request=request,
        correo_confirmado=request.POST.get("correo_confirmado") if request.POST.get("verificado") == "on" else None,
        informar=lambda resultado: _informar_activacion(request, resultado),
    )
    return redirect("detalle_gestion_apoderado", pk=pk)


@never_cache
@administracion_requerida
@require_GET
def detalle(request, pk):
    apoderado = get_object_or_404(consulta_apoderados(), pk=pk)
    contexto = contexto_ficha(request, apoderado)
    contexto["form"] = AntecedentesApoderadoForm(persona=apoderado)
    return render(request, "usuarios/gestion_apoderados/detalle.html", contexto)


@never_cache
@administracion_requerida
@require_http_methods(["GET", "POST"])
def editar(request, pk):
    apoderado = get_object_or_404(consulta_apoderados(), pk=pk)
    contexto = contexto_ficha(request, apoderado)
    form = AntecedentesApoderadoForm(persona=apoderado)
    if request.method == "POST":
        try:
            with transaction.atomic():
                if connection.vendor == "sqlite":
                    Apoderado.objects.filter(pk=pk).update(telefono=F("telefono"))
                actual = get_object_or_404(Apoderado.objects.select_for_update(), pk=pk)
                form = AntecedentesApoderadoForm(request.POST, persona=actual)
                if form.is_valid():
                    cambios = form.cambios_efectivos()
                    if cambios:
                        for campo, valor in cambios.items():
                            setattr(actual, campo, valor)
                        actual.save(update_fields=[*cambios, "updated_at"])
                        registrar_auditoria(
                            usuario=request.user, accion="ACTUALIZACION_ANTECEDENTES_APODERADO",
                            entidad="Apoderado", entidad_id=actual.pk, detalle={"campos_actualizados": list(cambios)},
                        )
                    messages.success(request, "Antecedentes actualizados." if cambios else "La ficha ya contiene estos antecedentes.")
                    return redirect(contexto["url_detalle"])
        except ValidationError as error:
            form.add_error(None, ValidationError(error.messages))
        except OperationalError as error:
            if "locked" not in str(error).lower():
                raise
            messages.warning(request, "Hay otra operación en curso. Revisa la ficha y vuelve a intentar.")
            return redirect(contexto["url_detalle"])
    if request.method == "POST" and request.GET.get("modal") == "1":
        return render(request, "usuarios/gestion_apoderados/detalle.html", {**contexto, "form": form, "abrir_edicion": True})
    return render(request, "usuarios/gestion_apoderados/editar.html", {**contexto, "form": form})
