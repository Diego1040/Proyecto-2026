import re

from django.contrib import messages
from django.contrib.auth.hashers import UNUSABLE_PASSWORD_PREFIX
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db import IntegrityError, OperationalError, transaction
from django.db.models import Case, Count, Exists, F, OuterRef, Q, Value, When
from django.db.models.functions import Replace
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST, require_http_methods

from .forms import restar_anios
from .forms_gestion_jugadores import (
    ACCESOS, ACCESOS_CORTOS, ACCESOS_HABILITADOS, ACCESOS_POR_EDAD,
    AntecedentesJugadorForm, FiltrosJugadores, HabilitarAccesoJugadorForm,
)
from .models import ApoderadoJugador, Jugador
from .navegacion_gestion import enlace_ficha_relacionada, navegacion_ficha
from .permisos import administracion_requerida
from .services import registrar_auditoria
from .services_acceso_jugadores import (
    habilitar_acceso_jugador, puede_habilitar_acceso_jugador,
    puede_reenviar_activacion_jugador, reenviar_activacion_jugador,
)
from .validators import validar_telefono
from .views import informar_envio_activacion_administrativa
from .views_categorias import buscar_jugador
from .views_inactividad import jugadores_operativos


def credenciales_utilizables(prefijo):
    return ~Q(**{prefijo + "password__startswith": UNUSABLE_PASSWORD_PREFIX}) & ~Q(**{prefijo + "password": ""})


def estado_cuenta(prefijo):
    activa = Q(**{prefijo + "is_active": True})
    utilizable = credenciales_utilizables(prefijo)
    return Case(
        When(Q(**{prefijo + "isnull": True}), then=Value("sin_cuenta")),
        When(activa & utilizable, then=Value("activa")),
        When(activa, then=Value("sin_credenciales")),
        When(Q(**{prefijo + "activado_en__isnull": True}) & ~utilizable, then=Value("pendiente")),
        default=Value("desactivada"),
    )


def consulta_jugadores():
    limite_adulto = restar_anios(timezone.localdate(), 18)
    menor = Q(fecha_nacimiento__gt=limite_adulto)
    vinculos = ApoderadoJugador.objects.filter(jugador_id=OuterRef("pk"), activo=True)
    habilitados = vinculos.filter(
        credenciales_utilizables("apoderado__usuario__"), apoderado__usuario__is_active=True,
    )
    return Jugador.objects.select_related("categoria_actual", "usuario").annotate(
        es_menor=Case(When(menor, then=Value(True)), default=Value(False)),
        estado_cuenta_propia=estado_cuenta("usuario__"),
        estado_acceso=Case(
            When(menor & Exists(habilitados.filter(puede_gestionar=True)), then=Value("apoderado_activo")),
            When(menor & Exists(habilitados), then=Value("consulta_apoderado")),
            When(menor & Exists(vinculos), then=Value("vinculo_sin_acceso")),
            When(menor, then=Value("sin_vinculo")),
            default=F("estado_cuenta_propia"),
        ),
    ).order_by("apellidos", "nombres", "pk")


def sin_separadores(campo):
    expresion = F(campo)
    for caracter in "+ -().":
        expresion = Replace(expresion, Value(caracter), Value(""))
    return expresion


def buscar_por_contacto(registros, texto):
    numero = re.sub(r"[+\s().-]", "", texto)
    if not numero.isascii() or not numero.isdigit():
        return buscar_jugador(registros, texto)
    por_rut = buscar_jugador(Jugador.objects.all(), numero)
    contactos = ApoderadoJugador.objects.filter(
        jugador_id=OuterRef("pk"), activo=True,
    ).alias(numero=sin_separadores("apoderado__telefono")).filter(numero__contains=numero)
    return registros.alias(
        telefono_busqueda=sin_separadores("telefono"),
        contacto_busqueda=sin_separadores("telefono_contacto_apoderado_importado"),
    ).filter(
        Q(pk__in=por_rut.values("pk")) | Q(telefono_busqueda__contains=numero)
        | Q(contacto_busqueda__contains=numero) | Exists(contactos),
    )


@never_cache
@administracion_requerida
@require_GET
def listado(request):
    jugadores = consulta_jugadores()
    indicadores = jugadores.aggregate(
        total=Count("pk"),
        activos=Count("pk", filter=Q(estado=Jugador.Estado.ACTIVO)),
        sin_acceso=Count("pk", filter=~Q(estado_acceso__in=ACCESOS_HABILITADOS)),
    )
    form = FiltrosJugadores(request.GET)
    form.is_valid()
    filtros = form.cleaned_data
    jugadores = buscar_por_contacto(jugadores, filtros.get("q", ""))
    for campo in ("categoria", "estado"):
        if filtros.get(campo):
            jugadores = jugadores.filter(**{"categoria_actual" if campo == "categoria" else campo: filtros[campo]})
    acceso = filtros.get("acceso")
    if acceso == "habilitado":
        jugadores = jugadores.filter(estado_acceso__in=ACCESOS_HABILITADOS)
    elif acceso == "sin_habilitar":
        jugadores = jugadores.exclude(estado_acceso__in=ACCESOS_HABILITADOS)
    elif acceso:
        jugadores = jugadores.filter(estado_acceso=acceso)
    if filtros.get("edad"):
        jugadores = jugadores.filter(es_menor=filtros["edad"] == "menor")
    pagina = Paginator(jugadores, 12).get_page(request.GET.get("page"))
    pagina.rango = pagina.paginator.get_elided_page_range(pagina.number)
    for jugador in pagina:
        jugador.acceso_etiqueta = ACCESOS_CORTOS[jugador.estado_acceso]
        jugador.acceso_habilitado = jugador.estado_acceso in ACCESOS_HABILITADOS
    return render(request, "usuarios/gestion_jugadores/listado.html", {
        "pagina": pagina, "form": form, "opciones_acceso": ACCESOS_POR_EDAD, **indicadores,
    })


def _navegacion_jugador(request, jugador):
    return navegacion_ficha(
        request, pk=jugador.pk, listado="gestion_jugadores", ficha="detalle_gestion_jugador",
        listado_relacionado="gestion_apoderados", ficha_relacionada="detalle_gestion_apoderado",
    )


def contexto_ficha(request, jugador):
    navegacion = _navegacion_jugador(request, jugador)
    vinculos = jugador.vinculos_apoderados.select_related("apoderado__usuario").annotate(
        estado_cuenta=estado_cuenta("apoderado__usuario__"),
    ).order_by("-activo", "-es_principal", "apoderado__apellidos", "apoderado__nombres", "pk")
    for vinculo in vinculos:
        vinculo.url_ficha_relacionada = enlace_ficha_relacionada("detalle_gestion_apoderado", vinculo.apoderado_id, navegacion)
        vinculo.cuenta_etiqueta = ACCESOS[vinculo.estado_cuenta]
        vinculo.telefono_visible = telefono_visible(vinculo.apoderado.telefono)
    operable = jugadores_operativos().filter(pk=jugador.pk).exists()
    puede_inactividad = (
        request.user.has_perm("usuarios.view_periodoinactividad") or
        request.user.has_perm("usuarios.change_periodoinactividad")
    ) and (operable or jugador.periodos_inactividad.exists())
    return {
        "jugador": jugador, "vinculos": vinculos, **navegacion,
        "url_edicion": reverse("editar_gestion_jugador", args=[jugador.pk]),
        "volver_etiqueta": "Volver a jugadores" if navegacion["desde_listado"] else "Volver al apoderado",
        "seccion": "jugadores",
        "acceso_etiqueta": ACCESOS[jugador.estado_acceso],
        "cuenta_etiqueta": ACCESOS[jugador.estado_cuenta_propia],
        "acceso_habilitado": jugador.estado_acceso in ACCESOS_HABILITADOS,
        "puede_habilitar_acceso": puede_habilitar_acceso_jugador(jugador),
        "puede_reenviar_activacion": puede_reenviar_activacion_jugador(jugador),
        "puede_categorias": operable or jugador.historial_categorias.exists(),
        "puede_inactividad": puede_inactividad,
        "solicitud": jugador.solicitudes_inscripcion.order_by("-fecha_solicitud", "-pk").first(),
        "telefono_personal": telefono_visible(jugador.telefono),
        "telefono_importado": telefono_visible(jugador.telefono_contacto_apoderado_importado),
    }


def telefono_visible(valor):
    try:
        return validar_telefono(valor)
    except ValidationError:
        return valor


@never_cache
@administracion_requerida
@require_GET
def detalle(request, pk):
    jugador = get_object_or_404(consulta_jugadores(), pk=pk)
    contexto = contexto_ficha(request, jugador)
    contexto["form"] = AntecedentesJugadorForm(jugador=jugador, es_menor=jugador.es_menor)
    return render(request, "usuarios/gestion_jugadores/detalle.html", contexto)


@never_cache
@administracion_requerida
@require_http_methods(["GET", "POST"])
def habilitar_acceso(request, pk):
    jugador = get_object_or_404(Jugador, pk=pk)
    navegacion = _navegacion_jugador(request, jugador)
    if not puede_habilitar_acceso_jugador(jugador):
        messages.warning(request, "Solo puedes habilitar fichas de adultos activos sin cuenta ni solicitudes pendientes de resolución.")
        return redirect(navegacion["url_detalle"])
    form = HabilitarAccesoJugadorForm(request.POST if request.method == "POST" else None, jugador=jugador)
    if request.method == "POST" and form.is_valid():
        try:
            habilitar_acceso_jugador(
                usuario=request.user, jugador_id=pk, datos=form.cleaned_data, request=request,
                informar=lambda resultado: informar_envio_activacion_administrativa(request, resultado),
            )
        except ValidationError as error:
            form.add_error(None, ValidationError(error.messages))
        except IntegrityError:
            form.add_error(None, "No se pudo habilitar el acceso. Revisa si el RUT ya tiene cuenta.")
        except OperationalError as error:
            if "locked" not in str(error).lower():
                raise
            form.add_error(None, "Hay otra operación en curso. Revisa la ficha antes de volver a intentar.")
        else:
            messages.success(request, "Cuenta de jugador creada y pendiente de activación.")
            return redirect(navegacion["url_detalle"])
    return render(request, "usuarios/gestion_jugadores/habilitar_acceso.html", {
        "form": form, "jugador": jugador, "seccion": "jugadores", **navegacion,
    })


@never_cache
@administracion_requerida
@require_POST
def reenviar_activacion(request, pk):
    jugador = get_object_or_404(Jugador.objects.select_related("usuario"), pk=pk)
    reenviar_activacion_jugador(
        usuario=request.user, jugador=jugador, request=request,
        correo_confirmado=request.POST.get("correo_confirmado") if request.POST.get("verificado") == "on" else None,
        informar=lambda resultado: informar_envio_activacion_administrativa(request, resultado),
    )
    return redirect(_navegacion_jugador(request, jugador)["url_detalle"])


@never_cache
@administracion_requerida
@require_http_methods(["GET", "POST"])
def editar(request, pk):
    jugador = get_object_or_404(consulta_jugadores(), pk=pk)
    contexto = contexto_ficha(request, jugador)
    form = AntecedentesJugadorForm(jugador=jugador, es_menor=jugador.es_menor)
    if request.method == "POST":
        try:
            with transaction.atomic():
                actual = get_object_or_404(Jugador.objects.select_for_update(), pk=pk)
                form = AntecedentesJugadorForm(request.POST, jugador=actual, es_menor=actual.edad < 18)
                if form.is_valid():
                    cambios = form.cambios_efectivos()
                    if cambios:
                        for campo, valor in cambios.items():
                            setattr(actual, campo, valor)
                        actual.save(update_fields=[*cambios, "updated_at"])
                        registrar_auditoria(
                            usuario=request.user, accion="ACTUALIZACION_ANTECEDENTES_JUGADOR",
                            entidad="Jugador", entidad_id=actual.pk,
                            detalle={"campos_actualizados": list(cambios)},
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
        return render(request, "usuarios/gestion_jugadores/detalle.html", {**contexto, "form": form, "abrir_edicion": True})
    return render(request, "usuarios/gestion_jugadores/editar.html", {**contexto, "form": form})
