from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import IntegrityError, OperationalError
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from .forms_gestion_apoderados import VinculoForm
from .models import Apoderado, ApoderadoJugador, Jugador
from .permisos import administracion_requerida
from .services_vinculos import gestionar_vinculo, otro_principal
from .views_categorias import buscar_jugador, regreso
from .views_gestion_jugadores import consulta_jugadores


TITULOS = {
    "crear": "Vincular", "editar": "Editar vínculo",
    "desvincular": "Desvincular", "rehabilitar": "Rehabilitar vínculo",
}


@never_cache
@administracion_requerida
@require_http_methods(["GET", "POST"])
def operacion(request, origen, pk, accion, vinculo_id=None):
    if origen not in ("jugador", "apoderado") or accion not in TITULOS or (accion == "crear") != (vinculo_id is None):
        raise Http404
    desde_jugador = origen == "jugador"
    modelo = Jugador if desde_jugador else Apoderado
    persona = get_object_or_404(modelo, pk=pk)
    ruta_detalle = f"detalle_gestion_{origen}"
    detalle = reverse(ruta_detalle, args=[pk])
    volver = regreso(request, detalle, {ruta_detalle})
    if volver.split("?", 1)[0] != detalle:
        volver = detalle
    argumentos = [origen, pk, accion] + ([vinculo_id] if vinculo_id is not None else [])
    ruta = "gestion_vinculo_existente" if vinculo_id is not None else "gestion_vinculo_nuevo"
    url = reverse(ruta, args=argumentos, query={"volver": volver})
    vinculo = None
    seleccionado = None
    form = None
    resultados = []
    consulta = ""
    hay_mas = False
    principal = None
    if vinculo_id is not None:
        vinculo = get_object_or_404(
            ApoderadoJugador.objects.select_related("jugador", "apoderado"),
            pk=vinculo_id, **{f"{origen}_id": pk},
        )
        jugador, apoderado = vinculo.jugador, vinculo.apoderado
        seleccionado = apoderado if desde_jugador else jugador
    else:
        if desde_jugador and (persona.edad is None or persona.edad >= 18):
            raise Http404
        posibles = Apoderado.objects.all() if desde_jugador else consulta_jugadores().filter(es_menor=True)
        identificador = request.POST.get("seleccionado") if request.method == "POST" else request.GET.get("seleccionado")
        if identificador:
            try:
                seleccionado = get_object_or_404(posibles, pk=int(identificador))
            except (ValueError, OverflowError):
                raise Http404
            jugador, apoderado = (persona, seleccionado) if desde_jugador else (seleccionado, persona)
            vinculo = ApoderadoJugador.objects.filter(jugador=jugador, apoderado=apoderado).first()
        elif request.method == "GET":
            consulta = request.GET.get("q", "").strip()[:100]
            if len(consulta) >= 2:
                resultados = list(buscar_jugador(posibles, consulta).order_by("apellidos", "nombres", "pk")[:9])
                hay_mas = len(resultados) > 8
                resultados = resultados[:8]
                campo_otro = "apoderado_id" if desde_jugador else "jugador_id"
                estados = dict(ApoderadoJugador.objects.filter(
                    **{f"{origen}_id": pk, f"{campo_otro}__in": [registro.pk for registro in resultados]},
                ).values_list(campo_otro, "activo"))
                for registro in resultados:
                    registro.estado_vinculo = {True: "Vínculo activo", False: "Vínculo histórico"}.get(estados.get(registro.pk))
            if request.GET.get("resultados") == "1":
                return render(request, "usuarios/gestion_vinculos/resultados.html", {
                    "resultados": resultados, "consulta": consulta, "hay_mas": hay_mas, "origen": origen, "url": url,
                })
        else:
            form = VinculoForm(request.POST, accion=accion)
            form.is_valid()
            form.add_error("seleccionado", "Selecciona una ficha existente.")

    url_existente = None
    accion_existente = None
    if seleccionado:
        if accion == "crear" and vinculo and request.method == "GET":
            accion_existente = "Editar vínculo" if vinculo.activo else "Rehabilitar vínculo"
            url_existente = reverse("gestion_vinculo_existente", args=[
                origen, pk, "editar" if vinculo.activo else "rehabilitar", vinculo.pk,
            ], query={"volver": volver})
        else:
            principal = otro_principal(jugador.pk, apoderado.pk)
            form = VinculoForm(
                request.POST if request.method == "POST" else None, accion=accion,
                vinculo=vinculo, seleccionado=seleccionado.pk, principal=principal,
            )
            if request.method == "POST" and form.is_valid():
                try:
                    _, cambiado = gestionar_vinculo(
                        usuario=request.user, accion=accion, jugador_id=jugador.pk,
                        apoderado_id=apoderado.pk, datos=form.cleaned_data,
                    )
                except ValidationError as error:
                    form.add_error(None, ValidationError(error.messages))
                except IntegrityError:
                    form.add_error(None, "Otra operación cambió el vínculo o el apoderado principal. Revisa la ficha.")
                except OperationalError as error:
                    if "locked" not in str(error).lower():
                        raise
                    form.add_error(None, "Hay otra operación en curso. Vuelve a abrir el formulario.")
                else:
                    messages.success(request, "Vínculo actualizado correctamente." if cambiado else "El vínculo ya contiene estos antecedentes.")
                    return redirect(volver)

    titulo = TITULOS[accion]
    if accion == "crear":
        titulo += " apoderado" if desde_jugador else " jugador"
    return render(
        request,
        "usuarios/gestion_vinculos/contenido.html" if request.GET.get("fragmento") == "1" else "usuarios/gestion_vinculos/operacion.html",
        {
            "titulo": titulo, "origen": origen, "persona": persona, "accion": accion,
            "form": form, "seleccionado": seleccionado, "principal": principal,
            "resultados": resultados, "consulta": consulta, "hay_mas": hay_mas,
            "url": url, "volver": volver, "url_existente": url_existente,
            "accion_existente": accion_existente,
            "seccion": "jugadores" if desde_jugador else "apoderados",
        },
    )
