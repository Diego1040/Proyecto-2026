from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.shortcuts import get_object_or_404, redirect, render
from django.contrib.auth import get_user_model  #HU-06
from django.utils import timezone
from datetime import date as _date, time as _time
from django.http import HttpResponse
import csv

from django.db.models import Count
from django.views.decorators.http import require_POST

from .models import Asistencia, Entrenamiento, Evento, Nomina, ReporteLesion
from usuarios.models import CategoriaAlertaSalud, SubcategoriaAlertaSalud, TemporalidadAlertaSalud
from .nomina_pdf import generar_pdf_nomina
from .permisos import categorias_propias, categorias_visibles, es_administracion, es_entrenador, puede_crear_deportivo
from .services import (
    MAX_JUGADORES_NOMINA,
    minimo_jugadores_nomina,
    DIAS_ASISTENCIA_NOMINA,
    candidatos_nomina,
    crear_nomina,
    nominas_visibles,
    partidos_para_nomina,
    categorias_del_usuario,
    entradas_calendario,
    filtrar_nominas,
    puede_eliminar_evento,
    puede_publicar_eventos,
    validar_evento,
    PLAZO_EDICION_HORAS,
    actualizar_planificacion,          #HU-06
    DURACION_MAXIMA_ENTRENAMIENTO,     #HU-06
    DURACION_MINIMA_ENTRENAMIENTO,     #HU-06
    LARGO_MAXIMO_NOMBRE_ENTRENAMIENTO, #HU-06
    LARGO_MAXIMO_OBJETIVO,             #HU-06
    es_entrenamiento_antiguo,
    historial_planificacion,           #HU-06
    datos_de_cuidado,
    es_entrenamiento_futuro,
    jugadores_del_entrenamiento,
    puede_editar_planificacion,        #HU-06
    puede_modificar,
    registrar_asistencia,
    responsables_posibles,             #HU-06
    validar_planificacion,             #HU-06
    crear_reporte_lesion,              #HU-08
    jugadores_que_puede_reportar,      #HU-08
    puede_revisar_lesiones,            #HU-08
    reportes_para_revisar,             #HU-08
    revisar_reporte_lesion,            #HU-08
    puede_validar_lesiones,            #HU-08
)
from usuarios.services import registrar_auditoria  # HU-06

# Create your views here.
ERROR_SOLO_ENTRENADOR = "Solo el entrenador de la categoría puede {}."

def _id(valor):
    valor = str(valor or "").strip()
    return int(valor) if valor.isdigit() else None


def _sin_permiso(request):
    messages.error(request, "No tiene permiso para ver registrar asistencia.")
    return redirect("panel")

@login_required
def entrenamientos(request):
    """Lista de entrenamientos y formulario para crear uno nuevo."""
    usuario = request.user

    if not (es_entrenador(usuario) or es_administracion(usuario)):
        return _sin_permiso(request)

    categorias = categorias_visibles(usuario)

    # CREAR ENTRENAMIENTO
    if request.method == "POST":
        if not puede_crear_deportivo(usuario):
            messages.error(request, ERROR_SOLO_ENTRENADOR.format("planificar entrenamientos"))
            return redirect("deportivo:entrenamientos")

        categoria_id = request.POST.get("categoria_id", "")
        categoria = categorias_propias(usuario).filter(pk=categoria_id).first() if categoria_id.isdigit() else None

        #HU-06
        datos = _leer_planificacion(request.POST, usuario)
        errores = validar_planificacion(categoria=categoria, **datos)

        if errores:
            for error in errores:
                messages.error(request, error)
            return redirect("deportivo:entrenamientos")

        entrenamiento = Entrenamiento.objects.create(
            categoria=categoria,
            creado_por=usuario,
            **datos,
        )

        registrar_auditoria(
            usuario=usuario,
            accion="PLANIFICACION_CREADA",
            entidad="Entrenamiento",
            entidad_id=entrenamiento.pk,
            detalle={"nombre": entrenamiento.nombre, "fecha": str(entrenamiento.fecha)},
        )

        messages.success(request, f"Entrenamiento \"{entrenamiento.nombre}\" planificado.")
        return redirect("deportivo:entrenamientos")
        # FIN CAMBIO

    # LISTADO
    lista = (
        Entrenamiento.objects.filter(categoria__in=categorias).select_related("categoria", "responsable")[:30]
    )

    hoy = timezone.localdate()

    #HU-06
    proximos = (
        Entrenamiento.objects
        .filter(categoria__in=categorias, fecha__gte=hoy)
        .select_related("categoria", "responsable")
        .order_by("fecha", "hora_inicio")
    )

    filas = [
        {
            "entrenamiento": e,
            "registradas": e.asistencias.count(),
            "presentes": e.asistencias.filter(estado=Asistencia.Estado.PRESENTE).count(),
        }
        for e in lista
        if e.fecha < hoy
    ]

    # Entrenadores de las categorias visibles (el servidor revisa
    # despues que el elegido sea de la categoria del entrenamiento)
    responsables = (
        get_user_model().objects
        .filter(
            is_active=True,
            groups__name="Entrenador",
            perfil_entrenador__categorias__in=categorias,
        )
        .distinct()
        .order_by("first_name", "last_name", "rut")
    )

    return render(request, "deportivo/entrenamientos.html", {"filas": filas, "proximos": proximos, "responsables": responsables, "categorias": categorias, "hoy": hoy, "rol": "Administración" if es_administracion(usuario) else "Entrenador", "elige_responsable": es_administracion(usuario), "puede_crear": puede_crear_deportivo(usuario), "categorias_propias": categorias_propias(usuario), **_reglas_planificacion()})

@login_required
def tomar_asistencia(request, pk):
    """Pasar lista de un entrenamiento (pensado para celular)"""
    usuario = request.user

    if not (es_entrenador(request.user) or es_administracion(request.user)):
        return _sin_permiso(request)

    entrenamiento = get_object_or_404(Entrenamiento.objects.select_related("categoria"), pk=pk, categoria__in=categorias_visibles(usuario))

    # GUARDAR ASISTENCIA
    if request.method == "POST":
        estados = {}
        for clave, valor in request.POST.items():
            if clave.startswith("estado_"):
                try:
                    estados[int(clave.removeprefix("estado_"))] = valor
                except ValueError:
                    continue

        try:
            guardadas = registrar_asistencia(entrenamiento = entrenamiento, usuario = usuario, estados=estados, motivo=request.POST.get("motivo", ""),)
            messages.success(request, f"Asistencia guardada ({guardadas} jugadores).")
            return redirect("deportivo:entrenamientos")

        except ValidationError as error:
            messages.error(request, " ".join(error.messages))
            return redirect("deportivo:tomar_asistencia", pk=pk)

    registradas = {
        a.jugador_id: a
        for a in entrenamiento.asistencias.select_related("registrado_por")
    }

    jugadores = list(jugadores_del_entrenamiento(entrenamiento))
    cuidado = datos_de_cuidado(jugadores)
    filas = [
        {
            "jugador": j,
            "estado": registradas[j.pk].estado if j.pk in registradas else "PRESENTE",
            "registro": registradas.get(j.pk),
            "cuidado": cuidado[j.pk],
        }
        for j in jugadores
    ]

    return render(request, "deportivo/tomar_asistencia.html",
        {
            "entrenamiento": entrenamiento,
            "filas": filas,
            "estados": Asistencia.Estado.choices,
            "antiguo": es_entrenamiento_antiguo(entrenamiento),
            "futuro": es_entrenamiento_futuro(entrenamiento),
            "puede_modificar": puede_modificar(usuario, entrenamiento),
            "plazo_horas": PLAZO_EDICION_HORAS,
            "rol": "Administración" if es_administracion(usuario) else "Entrenador",
        },
    )


#HU-06
def _leer_planificacion(post, usuario, entrenamiento=None):
    """
    Lee los campos de la planificacion desde el formulario.

    Responsable:
    - Administración lo elige de la lista (planifica para otros).
    - Un entrenador NO lo elige: al crear queda él mismo y al editar
      se mantiene el que ya tenía el entrenamiento.
    """
    try:
        duracion = int(post.get("duracion", "").strip())
    except (TypeError, ValueError):
        duracion = None

    if es_administracion(usuario):
        responsable = (
            get_user_model().objects.filter(pk=post.get("responsable_id")).first()
            if str(post.get("responsable_id", "")).isdigit() else None
        )
    elif entrenamiento is not None:
        responsable = entrenamiento.responsable
    else:
        responsable = usuario

    return {
        "nombre": post.get("nombre", "").strip(),
        "fecha": _leer_fecha(post.get("fecha", "").strip()),
        "hora_inicio": _leer_hora(post.get("hora_inicio", "").strip()),
        "duracion": duracion,
        "objetivo": post.get("objetivo", "").strip(),
        "responsable": responsable,
    }


def _reglas_planificacion():
    """Límites que usa el formulario (frontend) y el servidor (backend)."""
    return {
        "duracion_min": DURACION_MINIMA_ENTRENAMIENTO,
        "duracion_max": DURACION_MAXIMA_ENTRENAMIENTO,
        "largo_nombre": LARGO_MAXIMO_NOMBRE_ENTRENAMIENTO,
        "largo_objetivo": LARGO_MAXIMO_OBJETIVO,
    }


@login_required
def editar_planificacion(request, pk):
    """Modificar la planificacion de un entrenamiento y ver su historial."""
    usuario = request.user

    if not (es_entrenador(usuario) or es_administracion(usuario)):
        return _sin_permiso(request)

    entrenamiento = get_object_or_404(
        Entrenamiento.objects.select_related("categoria", "responsable"),
        pk=pk,
        categoria__in=categorias_visibles(usuario),
    )
    puede_editar = puede_editar_planificacion(usuario, entrenamiento)

    if request.method == "POST":
        datos = _leer_planificacion(request.POST, usuario, entrenamiento)
        errores = validar_planificacion(
            categoria=entrenamiento.categoria,
            permitir_pasado=es_administracion(usuario),
            excluir_pk=entrenamiento.pk,
            **datos,
        )

        if errores:
            for error in errores:
                messages.error(request, error)
            return redirect("deportivo:editar_planificacion", pk=pk)

        try:
            cambios = actualizar_planificacion(
                entrenamiento=entrenamiento,
                usuario=usuario,
                datos=datos,
            )
        except ValidationError as error:
            messages.error(request, " ".join(error.messages))
            return redirect("deportivo:editar_planificacion", pk=pk)

        if cambios:
            messages.success(request, "Planificación actualizada. El cambio quedó en el historial.")
        else:
            messages.success(request, "No había cambios que guardar.")
        return redirect("deportivo:editar_planificacion", pk=pk)

    return render(request, "deportivo/editar_planificacion.html", {
        "entrenamiento": entrenamiento,
        "responsables": responsables_posibles(entrenamiento.categoria),
        "historial": historial_planificacion(entrenamiento),
        "puede_editar": puede_editar,
        "rol": "Administración" if es_administracion(usuario) else "Entrenador",
        "elige_responsable": es_administracion(usuario),
        **_reglas_planificacion(),
    })

def _leer_fecha(texto):
    try:
        return _date.fromisoformat(texto)
    except (TypeError, ValueError):
        return None


def _leer_hora(texto):
    try:
        return _time.fromisoformat(texto)
    except (TypeError, ValueError):
        return None


@login_required
def calendario(request):
    """Calendario deportivo: todos lo consultan, Administración y entrenadores publican."""
    usuario = request.user
    publicar = puede_publicar_eventos(usuario)

    # PUBLICAR EVENTO
    if request.method == "POST":
        if not publicar:
            messages.error(request, "No tienes permiso para publicar eventos.")
            return redirect("deportivo:calendario")

        categoria_pedida = request.POST.get("categoria_id", "")
        categoria = None
        if categoria_pedida:
            categoria = categorias_visibles(usuario).filter(pk=categoria_pedida).first()

        datos = {
            "tipo": request.POST.get("tipo", ""),
            "titulo": request.POST.get("titulo", "").strip(),
            "fecha": _leer_fecha(request.POST.get("fecha")),
            "hora": _leer_hora(request.POST.get("hora")),
            "lugar": request.POST.get("lugar", "").strip(),
        }
        errores = validar_evento(
            usuario=usuario,
            categoria=categoria,
            categoria_pedida=categoria_pedida,
            **datos,
        )
        if errores:
            for error in errores:
                messages.error(request, error)
            return redirect("deportivo:calendario")

        evento = Evento.objects.create(
            categoria=categoria,
            descripcion=request.POST.get("descripcion", "").strip(),
            creado_por=usuario,
            **datos,
        )
        registrar_auditoria(
            usuario=usuario,
            accion="EVENTO_CREADO",
            entidad="Evento",
            entidad_id=evento.pk,
            detalle={"titulo": evento.titulo, "fecha": str(evento.fecha)},
        )
        messages.success(request, f"Evento \"{evento.titulo}\" publicado.")
        return redirect("deportivo:calendario")

    # CONSULTAR (con filtro por categoría)
    mis_categorias = categorias_del_usuario(usuario)
    filtro = mis_categorias.filter(pk=_id(request.GET.get("categoria"))).first()

    hoy = timezone.localdate()
    entradas = entradas_calendario(usuario, categoria=filtro, desde=hoy, puede_publicar=publicar)

    return render(request, "deportivo/calendario.html", {
        "entradas": entradas,
        "mis_categorias": mis_categorias,
        "filtro": filtro,
        "puede_publicar": publicar,
        "categorias_publicar": categorias_visibles(usuario) if publicar else [],
        "es_admin": es_administracion(usuario),
        "tipos": Evento.Tipo.choices,
        "hoy": hoy,
    })


@login_required
@require_POST
def eliminar_evento(request, pk):
    evento = get_object_or_404(Evento, pk=pk)
    if not (puede_publicar_eventos(request.user) and puede_eliminar_evento(request.user, evento)):
        messages.error(request, "No tienes permiso para eliminar este evento.")
        return redirect("deportivo:calendario")

    registrar_auditoria(
        usuario=request.user,
        accion="EVENTO_ELIMINADO",
        entidad="Evento",
        entidad_id=evento.pk,
        detalle={"titulo": evento.titulo, "fecha": str(evento.fecha)},
    )
    evento.delete()
    messages.success(request, "Evento eliminado.")
    return redirect("deportivo:calendario")

def _rol(usuario):
    return "Administración" if es_administracion(usuario) else "Entrenador"


@login_required
def nominas(request):
    """Lista de nóminas generadas."""
    usuario = request.user
    if not (es_entrenador(usuario) or es_administracion(usuario)):
        return _sin_permiso(request)

    categorias = categorias_visibles(usuario)
    filtros = _leer_filtros_nominas(request.GET, categorias)
    lista = filtrar_nominas(nominas_visibles(usuario), **filtros).annotate(total_jugadores=Count("integrantes", distinct=True))

    return render(request, "deportivo/nominas.html", {
        "nominas": lista,
        "categorias": categorias,
        "filtros": filtros,
        "query": request.GET.urlencode(),
        "rol": _rol(usuario),
        "seccion": "nominas",
        "puede_crear": puede_crear_deportivo(usuario),
        "fechas_invertidas": bool(filtros["desde"] and filtros["hasta"] and filtros["desde"] > filtros["hasta"]),
    })

def _leer_filtros_nominas(get, categorias):
    #HU-20
    return {
        "categoria": categorias.filter(pk=_id(get.get("categoria"))).first(),
        "desde": _leer_fecha(get.get("desde")),
        "hasta": _leer_fecha(get.get("hasta")),
        "texto": get.get("q", "").strip(),
    }

@login_required
def exportar_nominas(request):
    #HU-20
    usuario = request.user
    if not (es_entrenador(usuario) or es_administracion(usuario)):
        return _sin_permiso(request)

    filtros = _leer_filtros_nominas(request.GET, categorias_visibles(usuario))
    lista = filtrar_nominas(nominas_visibles(usuario), **filtros).prefetch_related("integrantes__jugador")

    respuesta = HttpResponse(content_type="text/csv; charset=utf-8")
    respuesta["Content-Disposition"] = f'attachment; filename="historial_nominas_{timezone.localdate():%Y%m%d}.csv"'
    respuesta.write("\ufeff")  # BOM: para que Excel lea bien los tildes
    escritor = csv.writer(respuesta, delimiter=";")
    escritor.writerow(["Fecha", "Partido", "Categoría", "Lugar", "Jugador", "RUT", "Asistencia (%)", "Generada por"])
    for nomina in lista:
        creador = nomina.creado_por.get_full_name() or nomina.creado_por.rut
        for integrante in nomina.integrantes.all():
            j = integrante.jugador
            escritor.writerow([
                nomina.fecha.strftime("%d/%m/%Y"),
                nomina.titulo,
                str(nomina.categoria),
                nomina.lugar,
                f"{j.apellidos}, {j.nombres}",
                j.rut,
                "" if integrante.asistencia_porcentaje is None else integrante.asistencia_porcentaje,
                creador,
            ])

    registrar_auditoria(
        usuario=usuario,
        accion="NOMINAS_EXPORTADAS",
        entidad="Nomina",
        detalle={"cantidad": len(lista)},
    )
    return respuesta

@login_required
def nueva_nomina(request):
    """Elegir partido/categoría, seleccionar jugadores y generar la nómina."""
    usuario = request.user
    if not (es_entrenador(usuario) or es_administracion(usuario)):
        return _sin_permiso(request)
    if not puede_crear_deportivo(usuario):
        messages.error(request, ERROR_SOLO_ENTRENADOR.format("generar nóminas"))
        return redirect("deportivo:nominas")

    categorias = categorias_propias(usuario)
    partidos = partidos_para_nomina(categorias)

    # Partido del calendario (opcional) y categoría elegida
    datos = request.POST if request.method == "POST" else request.GET
    evento = partidos.filter(pk=_id(datos.get("evento"))).first()
    categoria = evento.categoria if evento else categorias.filter(pk=_id(datos.get("categoria"))).first()

    if request.method == "POST":
        try:
            nomina = crear_nomina(
                usuario=usuario,
                categoria=categoria,
                evento=evento,
                titulo=request.POST.get("titulo", "").strip(),
                fecha=_leer_fecha(request.POST.get("fecha")),
                lugar=request.POST.get("lugar", "").strip(),
                observaciones=request.POST.get("observaciones", "").strip(),
                jugador_ids=request.POST.getlist("jugadores"),
            )
        except ValidationError as error:
            for mensaje in error.messages:
                messages.error(request, mensaje)
        else:
            cantidad = nomina.integrantes.count()
            integrantes = "jugador" if cantidad == 1 else "jugadores"
            messages.success(request, f'Nómina "{nomina.titulo}" generada con {cantidad} {integrantes}.')
            return redirect("deportivo:ver_nomina", pk=nomina.pk)

    return render(request, "deportivo/nueva_nomina.html", {
        "categorias": categorias,
        "partidos": partidos,
        "categoria": categoria,
        "evento": evento,
        "candidatos": candidatos_nomina(categoria) if categoria else [],
        "max_jugadores": MAX_JUGADORES_NOMINA,
        "min_jugadores": minimo_jugadores_nomina(),
        "dias_asistencia": DIAS_ASISTENCIA_NOMINA,
        "hoy": timezone.localdate(),
        "rol": _rol(usuario),
        "seccion": "nominas",
        "previo": request.POST if request.method == "POST" else None,
        "seleccionados": request.POST.getlist("jugadores") if request.method == "POST" else [],
    })


def _nomina_visible(request, pk):
    return get_object_or_404(
        nominas_visibles(request.user).prefetch_related("integrantes__jugador"),
        pk=pk,
    )


@login_required
def ver_nomina(request, pk):
    if not (es_entrenador(request.user) or es_administracion(request.user)):
        return _sin_permiso(request)

    return render(request, "deportivo/ver_nomina.html", {
        "nomina": _nomina_visible(request, pk),
        "rol": _rol(request.user),
        "seccion": "nominas",
    })

@login_required
def nomina_pdf(request, pk):
    if not (es_entrenador(request.user) or es_administracion(request.user)):
        return _sin_permiso(request)

    nomina = _nomina_visible(request, pk)
    respuesta = HttpResponse(generar_pdf_nomina(nomina), content_type="application/pdf")
    respuesta["Content-Disposition"] = f'inline; filename="nomina_{nomina.pk}_{nomina.fecha:%Y%m%d}.pdf"'
    return respuesta

@login_required
def mis_lesiones(request):
    # El apoderado o jugador adulto informa condiciones de salud y restricciones.
    usuario = request.user
    jugadores = jugadores_que_puede_reportar(usuario)

    if not jugadores.exists():
        messages.error(request, "Tu cuenta no tiene jugadores para los que puedas reportar alertas de salud.")
        return redirect("panel")

    datos = {"fecha_inicio": timezone.localdate().isoformat()}
    errores = []
    if request.method == "POST":
        campos = (
            "jugador_id", "tipo", "categoria_salud", "subcategoria_salud",
            "temporalidad_salud", "descripcion", "fecha_inicio", "fecha_fin",
        )
        datos = {campo: request.POST.get(campo, "") for campo in campos}
        jugador = next((j for j in jugadores if str(j.pk) == datos["jugador_id"]), None)
        try:
            crear_reporte_lesion(
                usuario=usuario,
                jugador=jugador,
                tipo=datos["tipo"],
                categoria_salud=datos["categoria_salud"],
                subcategoria_salud=datos["subcategoria_salud"],
                temporalidad_salud=datos["temporalidad_salud"],
                descripcion=datos["descripcion"].strip(),
                fecha_inicio=_leer_fecha(datos["fecha_inicio"]),
                fecha_fin=_leer_fecha(datos["fecha_fin"]),
            )
        except ValidationError as error:
            errores = error.messages
        else:
            messages.success(request, "Reporte enviado. El cuerpo técnico lo revisará.")
            return redirect("deportivo:mis_lesiones")

    return render(request, "deportivo/mis_lesiones.html", {
        "jugadores": jugadores,
        "reportes": ReporteLesion.objects.filter(jugador__in=jugadores).select_related(
            "jugador", "revisado_por",
        ),
        "tipos": ReporteLesion.Tipo.choices,
        "categorias_salud": CategoriaAlertaSalud.choices,
        "subcategorias_salud": SubcategoriaAlertaSalud.choices,
        "temporalidades_salud": TemporalidadAlertaSalud.choices,
        "datos": datos,
        "errores": errores,
    })



 
 
@login_required
def revisar_lesiones(request):
    """El cuerpo técnico valida o rechaza los reportes de sus categorías."""
    usuario = request.user
    if not puede_revisar_lesiones(usuario):
        return _sin_permiso(request)
 
    reportes = reportes_para_revisar(usuario)
 
    if request.method == "POST":
        reporte = get_object_or_404(reportes, pk=request.POST.get("reporte_id") or None)
        try:
            revisar_reporte_lesion(
                usuario=usuario,
                reporte=reporte,
                decision=request.POST.get("decision", ""),
                comentario=request.POST.get("comentario", "").strip(),
            )
        except ValidationError as error:
            messages.error(request, " ".join(error.messages))
        else:
            messages.success(request, f"Reporte de {reporte.jugador.nombres} {reporte.get_estado_display().lower()}.")
        return redirect("deportivo:revisar_lesiones")
 
    return render(request, "deportivo/revisar_lesiones.html", {
        "pendientes": reportes.filter(estado=ReporteLesion.Estado.PENDIENTE).order_by("reportado_en"),
        "revisados": reportes.exclude(estado=ReporteLesion.Estado.PENDIENTE).order_by("-revisado_en")[:30],
        "rol": _rol(usuario),
        "seccion": "lesiones",
        "puede_validar": puede_validar_lesiones(usuario),
    })
# HU-08 FINAL