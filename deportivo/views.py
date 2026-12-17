from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.contrib.auth import get_user_model  #HU-06
from django.utils import timezone
from datetime import date as _date, time as _time, timedelta
from django.http import QueryDict, HttpResponse
import csv

from django.db import transaction
from django.db.models import Q, Count, Case, When, Value, IntegerField
from django.views.decorators.http import require_POST

from .models import Asistencia, Entrenamiento, Evento, Nomina, ReporteLesion
from .avisos import avisos_vigentes, crear_avisos_partido
from usuarios.models import CategoriaAlertaSalud, SubcategoriaAlertaSalud, TemporalidadAlertaSalud
from .nomina_pdf import generar_pdf_nomina
from .permisos import categorias_propias, categorias_visibles, es_administracion, es_entrenador, puede_crear_deportivo
from .services import (
    MAX_JUGADORES_NOMINA,
    minimo_jugadores_nomina,
    asistencia_minima_nomina,
    LUGARES_PARTIDO,
    LUGAR_OTRO,
    lugar_desde_seleccion,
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
    LARGO_MINIMO_OBJETIVO,             #HU-06
    es_entrenamiento_antiguo,
    historial_planificacion,           #HU-06
    datos_de_cuidado,
    es_entrenamiento_futuro,
    entrenamiento_terminado,
    categorias_con_jugadores,
    jugadores_del_entrenamiento,
    LARGO_MAXIMO_JUSTIFICACION,
    justificacion_por_restriccion,
    restricciones_vigentes,
    situacion_reporte,
    TIPOS_ENTRENAMIENTO,
    TIPO_ENTRENAMIENTO_OTRO,
    nombre_desde_tipo,
    puede_editar_planificacion,        #HU-06
    puede_modificar,
    registrar_asistencia,
    responsables_posibles,             #HU-06
    validar_planificacion,             #HU-06
    crear_reporte_lesion,              #HU-08
    jugadores_que_puede_reportar,      #HU-08
    puede_revisar_lesiones,            #HU-08
    reportes_para_revisar,             #HU-08
    reportes_para_validar,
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
        errores_campo = {}
        errores = validar_planificacion(categoria=categoria, por_campo=errores_campo, **datos)

        if errores:
            # Cada error se muestra debajo de su campo; arriba solo un aviso general
            messages.error(request, AVISO_REVISAR_CAMPOS)
            request.session["planificacion_errores"] = errores_campo
            # Se guarda lo escrito para no perderlo al volver al formulario
            request.session["planificacion_previa"] = {
                clave: request.POST.get(clave, "")[:600]
                for clave in ("categoria_id", "tipo", "nombre", "fecha", "hora_inicio", "duracion", "responsable_id", "objetivo")
            }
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

    # Datos del último intento con error (se muestran una sola vez)
    previo = request.session.pop("planificacion_previa", None)
    errores_campo = request.session.pop("planificacion_errores", {})
    nombre_previo = ""
    if previo:
        nombre_previo = previo["tipo"] if previo["tipo"] in TIPOS_ENTRENAMIENTO else previo["nombre"]

    # LISTADO
    ahora = timezone.localtime()
    hoy = timezone.localdate(ahora)
    con_jugadores = categorias_con_jugadores(categorias)

    #HU-06: un entrenamiento que ya terminó (fecha, hora y duración) pasa a "anteriores"
    proximos = [
        {"entrenamiento": e, "tiene_jugadores": e.categoria_id in con_jugadores}
        for e in (
            Entrenamiento.objects
            .filter(categoria__in=categorias, fecha__gte=hoy)
            .select_related("categoria", "responsable")
            .order_by("fecha", "hora_inicio")
        )
        if not entrenamiento_terminado(e, ahora)
    ]

    anteriores = [
        e for e in (
            Entrenamiento.objects
            .filter(categoria__in=categorias, fecha__lte=hoy)
            .select_related("categoria", "responsable")
            .order_by("-fecha", "-hora_inicio")
        )
        if entrenamiento_terminado(e, ahora)
    ]
    pagina, parametros = _paginar(request, anteriores)
    filas = [
        {
            "entrenamiento": e,
            "registradas": e.asistencias.count(),
            "presentes": e.asistencias.filter(estado=Asistencia.Estado.PRESENTE).count(),
            "tiene_jugadores": e.categoria_id in con_jugadores,
            "editable": puede_modificar(usuario, e),
        }
        for e in pagina.object_list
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

    return render(request, "deportivo/entrenamientos.html", {"previo": previo, "nombre_previo": nombre_previo, "errores_campo": errores_campo, "filas": filas, "pagina": pagina, "parametros": parametros, "total_anteriores": len(anteriores), "proximos": proximos, "responsables": responsables, "categorias": categorias, "hoy": hoy, "rol": "Administración" if es_administracion(usuario) else "Entrenador", "elige_responsable": es_administracion(usuario), "puede_crear": puede_crear_deportivo(usuario), "categorias_propias": categorias_propias(usuario), "categorias_con_jugadores": categorias_con_jugadores(categorias_propias(usuario)), **_reglas_planificacion()})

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
        justificaciones = {}
        for clave, valor in request.POST.items():
            for prefijo, destino in (("estado_", estados), ("justificacion_", justificaciones)):
                if clave.startswith(prefijo):
                    numero = clave.removeprefix(prefijo)
                    if numero.isdigit():
                        destino[int(numero)] = valor

        try:
            guardadas = registrar_asistencia(entrenamiento = entrenamiento, usuario = usuario, estados=estados, motivo=request.POST.get("motivo", ""), justificaciones=justificaciones,)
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
    # Alertas de salud y contacto solo de quienes siguen en la categoría:
    # si un jugador se cambió, el entrenador anterior ya no ve sus datos de salud.
    cuidado = datos_de_cuidado(
        [j for j in jugadores if j.categoria_actual_id == entrenamiento.categoria_id]
    )
    # Conexión apoderado → entrenador: una licencia o restricción VALIDADA que cubre
    # el día del entrenamiento deja al jugador sugerido como "Justificado" con el motivo.
    # Solo se sugiere si todavía no hay registro; el entrenador puede cambiarlo.
    restricciones = restricciones_vigentes(jugadores, hoy=entrenamiento.fecha)
    restricciones_por_fila = {}
    for jugador in jugadores:
        reportes = restricciones.get(jugador.pk, [])
        if not reportes:
            continue
        registro = registradas.get(jugador.pk)
        if registro is not None:
            # Un reporte sin fecha de revisión verificable también se trata
            # conservadoramente: nunca se reescribe un registro ya existente.
            reportes_aplicables = [
                reporte for reporte in reportes
                if reporte.revisado_en is not None
                and reporte.revisado_en <= registro.modificado_en
            ]
            if not reportes_aplicables:
                restricciones_por_fila[jugador.pk] = {
                    "historica": True,
                    "bloqueada": False,
                    "reportes": [],
                }
                continue
            reportes = reportes_aplicables
        restricciones_por_fila[jugador.pk] = {
            "historica": False,
            "bloqueada": True,
            "reportes": reportes,
        }
    filas = [
        {
            "jugador": j,
            "estado": (
                registradas[j.pk].estado
                if j.pk in registradas and restricciones_por_fila.get(j.pk, {}).get("historica")
                else "JUSTIFICADO"
                if restricciones_por_fila.get(j.pk, {}).get("bloqueada")
                else registradas[j.pk].estado
                if j.pk in registradas
                else "PRESENTE"
            ),
            "justificacion": (
                registradas[j.pk].justificacion
                if j.pk in registradas and restricciones_por_fila.get(j.pk, {}).get("historica")
                else justificacion_por_restriccion(restricciones_por_fila[j.pk]["reportes"])
                if restricciones_por_fila.get(j.pk, {}).get("bloqueada")
                else registradas[j.pk].justificacion
                if j.pk in registradas
                else ""
            ),
            "sugerido_por_licencia": restricciones_por_fila.get(j.pk, {}).get("bloqueada", False),
            "bloqueada_por_restriccion": restricciones_por_fila.get(j.pk, {}).get("bloqueada", False),
            "registro_historico_protegido": restricciones_por_fila.get(j.pk, {}).get("historica", False),
            "registro": registradas.get(j.pk),
            "cuidado": cuidado.get(j.pk, {"alertas": [], "contacto": None}),
        }
        for j in jugadores
    ]

    # La lista se guarda de una vez: se muestra quién la guardó arriba y,
    # por jugador, solo si otra persona lo corrigió (evita repetir lo mismo 12 veces).
    ultimo_registro = max(registradas.values(), key=lambda a: a.modificado_en, default=None)
    for fila in filas:
        registro = fila["registro"]
        fila["corregido_por_otro"] = bool(
            registro and ultimo_registro and registro.registrado_por_id != ultimo_registro.registrado_por_id
        )

    return render(request, "deportivo/tomar_asistencia.html",
        {
            "ultimo_registro": ultimo_registro,
            "entrenamiento": entrenamiento,
            "filas": filas,
            "estados": Asistencia.Estado.choices,
            "antiguo": es_entrenamiento_antiguo(entrenamiento),
            "futuro": es_entrenamiento_futuro(entrenamiento),
            "puede_modificar": puede_modificar(usuario, entrenamiento),
            "plazo_horas": PLAZO_EDICION_HORAS,
            "rol": "Administración" if es_administracion(usuario) else "Entrenador",
            "ya_registrada": bool(registradas),
            "largo_justificacion": LARGO_MAXIMO_JUSTIFICACION,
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

    # Tipo estandarizado; si no viene (formularios antiguos) se usa el nombre escrito
    tipo = post.get("tipo")
    if tipo is None:
        nombre = post.get("nombre", "").strip()
    else:
        nombre = nombre_desde_tipo(tipo.strip(), post.get("nombre", ""))

    return {
        "nombre": nombre,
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
        "largo_minimo_objetivo": LARGO_MINIMO_OBJETIVO,
        "tipos_entrenamiento": TIPOS_ENTRENAMIENTO,
        "tipo_otro": TIPO_ENTRENAMIENTO_OTRO,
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
        errores_campo = {}
        errores = validar_planificacion(
            categoria=entrenamiento.categoria,
            permitir_pasado=es_administracion(usuario),
            excluir_pk=entrenamiento.pk,
            por_campo=errores_campo,
            **datos,
        )

        if errores:
            # Se vuelve a mostrar el formulario con lo escrito y cada error bajo su campo
            messages.error(request, AVISO_REVISAR_CAMPOS)
            return _render_editar_planificacion(
                request, entrenamiento, puede_editar,
                previo=request.POST, errores_campo=errores_campo,
            )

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

    return _render_editar_planificacion(request, entrenamiento, puede_editar)


def _nombre_previo(previo):
    """Tipo elegido en el formulario, o el nombre escrito en «Otro»."""
    tipo = previo.get("tipo", "")
    return tipo if tipo in TIPOS_ENTRENAMIENTO else previo.get("nombre", "")


def _render_editar_planificacion(request, entrenamiento, puede_editar, previo=None, errores_campo=None):
    usuario = request.user
    # Los registros se consultan desde la asistencia ya guardada; esta sección
    # es exclusivamente informativa y no permite modificar el historial.
    asistencias = list(
        entrenamiento.asistencias
        .select_related("jugador", "registrado_por")
        .order_by("jugador__apellidos", "jugador__nombres", "jugador_id")
    )
    resumen_asistencia = {
        "total": len(asistencias),
        "presentes": sum(a.estado == Asistencia.Estado.PRESENTE for a in asistencias),
        "ausentes": sum(a.estado == Asistencia.Estado.AUSENTE for a in asistencias),
        "justificados": sum(a.estado == Asistencia.Estado.JUSTIFICADO for a in asistencias),
    }
    return render(request, "deportivo/editar_planificacion.html", {
        "entrenamiento": entrenamiento,
        "responsables": responsables_posibles(entrenamiento.categoria),
        "historial": historial_planificacion(entrenamiento),
        "asistencias": asistencias,
        "resumen_asistencia": resumen_asistencia,
        "tiene_asistencia": bool(asistencias),
        "puede_editar": puede_editar,
        "rol": "Administración" if es_administracion(usuario) else "Entrenador",
        "elige_responsable": es_administracion(usuario),
        "previo": previo,
        "nombre_actual": _nombre_previo(previo) if previo else entrenamiento.nombre,
        "errores_campo": errores_campo or {},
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


def _leer_evento(request, usuario):
    """Lee el formulario de evento: (categoria, datos, descripcion, errores)."""
    categoria_pedida = request.POST.get("categoria_id", "")
    categoria = None
    if categoria_pedida.isdigit():
        categoria = categorias_visibles(usuario).filter(pk=int(categoria_pedida)).first()

    # Lugar estandarizado (lista del club + "Otro"); formularios antiguos mandan "lugar"
    if "lugar_tipo" in request.POST:
        lugar, error_lugar = lugar_desde_seleccion(request.POST.get("lugar_tipo"), request.POST.get("lugar_otro"))
    else:
        lugar, error_lugar = lugar_desde_seleccion(None, request.POST.get("lugar", ""))

    datos = {
        "tipo": request.POST.get("tipo", ""),
        "titulo": request.POST.get("titulo", "").strip(),
        "fecha": _leer_fecha(request.POST.get("fecha")),
        "hora": _leer_hora(request.POST.get("hora")),
        "lugar": lugar,
    }
    errores_campo = {}
    errores = validar_evento(
        usuario=usuario,
        categoria=categoria,
        categoria_pedida=categoria_pedida,
        por_campo=errores_campo,
        **datos,
    )
    if error_lugar:
        # El error de la lista de lugares reemplaza al genérico "El lugar es obligatorio."
        errores = [e for e in errores if e not in errores_campo.get("lugar_tipo", [])]
        errores.insert(0, error_lugar)
        errores_campo["lugar_tipo"] = [error_lugar]
    descripcion = request.POST.get("descripcion", "").replace("\r\n", "\n").replace("\r", "\n").strip()
    return categoria, datos, descripcion, errores, errores_campo


def _contexto_form_evento(usuario, previo=None, evento=None):
    """Valores para el formulario de evento (crear o editar)."""
    originales = {}
    if evento is not None:
        originales = {
            "tipo": evento.tipo, "categoria_id": str(evento.categoria_id or ""),
            "titulo": evento.titulo, "fecha": evento.fecha.isoformat(),
            "hora": evento.hora.isoformat() if evento.hora else "",
            "descripcion": evento.descripcion, "lugar": evento.lugar,
        }
    if previo is not None:
        if "lugar_tipo" in previo:
            lugar_actual = previo.get("lugar_otro") if previo.get("lugar_tipo") == LUGAR_OTRO else previo.get("lugar_tipo", "")
        else:
            lugar_actual = previo.get("lugar", "")
        valores = {
            "tipo": previo.get("tipo", ""), "categoria_id": previo.get("categoria_id", ""),
            "titulo": previo.get("titulo", ""), "fecha": previo.get("fecha", ""),
            "hora": previo.get("hora", ""), "descripcion": previo.get("descripcion", ""),
            "lugar": lugar_actual or "",
        }
    else:
        valores = originales
    return {
        "valores": valores,
        "originales_evento": originales,
        "zona_evento": timezone.get_current_timezone_name(),
        "form_evento_enviado": previo is not None,
        "categorias_publicar": categorias_visibles(usuario),
        "es_admin": es_administracion(usuario),
        "tipos": Evento.Tipo.choices,
        "lugares": LUGARES_PARTIDO,
        "lugar_otro": LUGAR_OTRO,
        "hoy": timezone.localdate(),
        "fecha_maxima": timezone.localdate() + timedelta(days=365),
    }


TIPO_FILTRO_ENTRENAMIENTO = "ENTRENAMIENTO"
AVISO_REVISAR_CAMPOS = "Revisa los campos marcados: cada uno indica qué corregir."
POR_PAGINA = 20  # Todos los listados muestran 20 registros por página
POR_PAGINA_CANDIDATOS_NOMINA = 12


def _paginar(request, registros):
    """Devuelve (página, parámetros de los filtros sin "pagina") para los enlaces."""
    pagina = Paginator(registros, POR_PAGINA).get_page(request.GET.get("pagina"))
    # Números de página para la navegación (1 … 4 5 6 … 12).
    pagina.rango = list(pagina.paginator.get_elided_page_range(pagina.number, on_each_side=2, on_ends=1))
    parametros = request.GET.copy()
    parametros.pop("pagina", None)
    return pagina, parametros.urlencode()


@login_required
def calendario(request):
    """Calendario deportivo: todos lo consultan, Administración y entrenadores publican."""
    usuario = request.user
    publicar = puede_publicar_eventos(usuario)
    errores = []
    errores_campo = {}
    previo = None

    # PUBLICAR EVENTO
    if request.method == "POST":
        if not publicar:
            messages.error(request, "No tienes permiso para publicar eventos.")
            return redirect("deportivo:calendario")

        categoria, datos, descripcion, errores, errores_campo = _leer_evento(request, usuario)
        if not errores:
            with transaction.atomic():
                evento = Evento.objects.create(
                    categoria=categoria,
                    descripcion=descripcion,
                    creado_por=usuario,
                    **datos,
                )
                crear_avisos_partido(evento)
                registrar_auditoria(
                    usuario=usuario,
                    accion="EVENTO_CREADO",
                    entidad="Evento",
                    entidad_id=evento.pk,
                    detalle={"titulo": evento.titulo, "fecha": str(evento.fecha)},
                )
            messages.success(request, f"Evento \"{evento.titulo}\" publicado.")
            return redirect("deportivo:calendario")
        # Con errores se vuelve a mostrar el formulario con lo que ya se escribió
        # y cada error debajo de su campo; arriba solo un aviso general
        previo = request.POST
        messages.error(request, AVISO_REVISAR_CAMPOS)

    # CONSULTAR (filtros por categoría, tipo y período; con páginas)
    mis_categorias = categorias_del_usuario(usuario)
    filtro = mis_categorias.filter(pk=_id(request.GET.get("categoria"))).first()

    hoy = timezone.localdate()
    desde = _leer_fecha(request.GET.get("desde") or "")
    if desde is None or desde < hoy:
        desde = hoy
    hasta = _leer_fecha(request.GET.get("hasta") or "")
    tipo = request.GET.get("tipo", "")
    if tipo not in Evento.Tipo.values and tipo != TIPO_FILTRO_ENTRENAMIENTO:
        tipo = ""

    entradas = entradas_calendario(usuario, categoria=filtro, desde=desde, puede_publicar=publicar)
    if hasta:
        entradas = [e for e in entradas if e["actividad"].fecha <= hasta]
    if tipo == TIPO_FILTRO_ENTRENAMIENTO:
        entradas = [e for e in entradas if e.get("es_entrenamiento")]
    elif tipo:
        entradas = [e for e in entradas if not e.get("es_entrenamiento") and e["actividad"].tipo == tipo]

    pagina, parametros = _paginar(request, entradas)

    contexto = {
        "entradas": list(pagina.object_list),
        "pagina": pagina,
        "parametros": parametros,
        "mis_categorias": mis_categorias,
        "filtro": filtro,
        "filtro_tipo": tipo,
        "filtro_desde": desde if request.GET.get("desde") else None,
        "filtro_hasta": hasta,
        "tipos_filtro": list(Evento.Tipo.choices) + [(TIPO_FILTRO_ENTRENAMIENTO, "Entrenamiento")],
        "hay_filtros": bool(filtro or tipo or request.GET.get("desde") or hasta),
        "puede_publicar": publicar,
        "errores": errores,
        "errores_campo": errores_campo,
        "hoy": hoy,
    }
    if publicar:
        contexto.update(_contexto_form_evento(usuario, previo=previo))
    return render(request, "deportivo/calendario.html", contexto)


@login_required
@require_POST
def marcar_aviso_partido_leido(request, pk):
    avisos = avisos_vigentes(request.user)
    aviso = get_object_or_404(avisos, pk=pk)
    avisos.filter(pk=aviso.pk, leido_en__isnull=True).update(leido_en=timezone.now())
    return redirect("panel")


def _evento_editable(request, pk):
    """Evento que el usuario puede modificar o eliminar (None = sin permiso)."""
    evento = get_object_or_404(Evento, pk=pk)
    if not (puede_publicar_eventos(request.user) and puede_eliminar_evento(request.user, evento)):
        messages.error(request, "No tienes permiso para modificar este evento.")
        return None
    return evento


@login_required
def editar_evento(request, pk):
    """Corrige un evento publicado sin tener que eliminarlo y publicarlo de nuevo."""
    evento = _evento_editable(request, pk)
    if evento is None:
        return redirect("deportivo:calendario")
    usuario = request.user
    errores = []
    errores_campo = {}
    previo = None
    sin_cambios = False

    if request.method == "POST":
        categoria, datos, descripcion, errores, errores_campo = _leer_evento(request, usuario)
        if not errores:
            descripcion_original = evento.descripcion.replace("\r\n", "\n").replace("\r", "\n").strip()
            originales = {
                "tipo": evento.tipo, "titulo": evento.titulo.strip(), "fecha": evento.fecha,
                "hora": evento.hora, "lugar": " ".join(evento.lugar.split()),
                "categoria_id": evento.categoria_id, "descripcion": descripcion_original,
            }
            sin_cambios = originales == {
                **datos, "categoria_id": categoria.pk if categoria else None, "descripcion": descripcion,
            }
        if not errores and not sin_cambios:
            antes = {"titulo": evento.titulo, "fecha": str(evento.fecha), "hora": str(evento.hora), "lugar": evento.lugar}
            for campo, valor in datos.items():
                setattr(evento, campo, valor)
            evento.categoria = categoria
            evento.descripcion = descripcion
            with transaction.atomic():
                evento.save()
                if (evento.tipo, evento.categoria_id) != (originales["tipo"], originales["categoria_id"]):
                    evento.avisos.all().delete()
                registrar_auditoria(
                    usuario=usuario,
                    accion="EVENTO_EDITADO",
                    entidad="Evento",
                    entidad_id=evento.pk,
                    detalle={"antes": antes, "despues": {"titulo": evento.titulo, "fecha": str(evento.fecha), "hora": str(evento.hora), "lugar": evento.lugar}},
                )
            messages.success(request, f"Evento \"{evento.titulo}\" actualizado.")
            return redirect("deportivo:calendario")
        previo = request.POST
        if errores:
            messages.error(request, AVISO_REVISAR_CAMPOS)

    contexto = _contexto_form_evento(usuario, previo=previo, evento=evento)
    contexto.update({
        "evento": evento, "errores": errores, "errores_campo": errores_campo,
        "sin_cambios": sin_cambios, "nominas_asociadas": evento.nominas.count(),
    })
    return render(request, "deportivo/editar_evento.html", contexto)


@login_required
def eliminar_evento(request, pk):
    """GET: pide confirmación mostrando el evento. POST: lo elimina."""
    evento = _evento_editable(request, pk)
    if evento is None:
        return redirect("deportivo:calendario")

    if request.method != "POST":
        return render(request, "deportivo/confirmar_eliminar_evento.html", {
            "evento": evento, "nominas_asociadas": evento.nominas.count(),
        })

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
    lista = filtrar_nominas(nominas_visibles(usuario), **filtros).annotate(total_jugadores=Count("integrantes", distinct=True)).order_by("-fecha", "-pk")
    pagina, parametros = _paginar(request, lista)

    return render(request, "deportivo/nominas.html", {
        "nominas": pagina.object_list,
        "pagina": pagina,
        "parametros": parametros,
        "categorias": categorias,
        "filtros": filtros,
        "query": parametros,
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
    evento_id = datos.get("evento")
    evento = partidos.filter(pk=_id(evento_id)).first()
    categoria = evento.categoria if evento else categorias.filter(pk=_id(datos.get("categoria"))).first()

    # Fecha del partido: define qué lesiones siguen vigentes ese día
    hoy = timezone.localdate()
    fecha_enviada = _leer_fecha(datos.get("fecha"))
    fecha_partido = evento.fecha if evento else (fecha_enviada or hoy)

    # Lugar estandarizado (lista del club + "Otro")
    if "lugar_tipo" in datos:
        lugar, error_lugar = lugar_desde_seleccion(datos.get("lugar_tipo"), datos.get("lugar_otro"))
    else:
        lugar, error_lugar = lugar_desde_seleccion(None, datos.get("lugar") or (evento.lugar if evento else ""))
        error_lugar = None

    errores_campo = {}
    if request.method == "POST":
        try:
            if evento_id and evento is None:
                raise ValidationError({"evento": "El partido elegido ya no está disponible para esta nómina."})
            if error_lugar:
                raise ValidationError({"lugar_tipo": [error_lugar]})
            nomina = crear_nomina(
                usuario=usuario,
                categoria=categoria,
                evento=evento,
                titulo=request.POST.get("titulo", "").strip(),
                fecha=fecha_enviada,
                lugar=lugar,
                observaciones=request.POST.get("observaciones", "").strip(),
                jugador_ids=request.POST.getlist("jugadores"),
            )
        except ValidationError as error:
            # Cada error se muestra debajo de su campo; arriba solo un aviso general
            # y los que no tienen campo propio (categoría o partido del calendario).
            errores_campo = error.message_dict if hasattr(error, "error_dict") else {"__all__": error.messages}
            messages.error(request, AVISO_REVISAR_CAMPOS)
            for clave in ("categoria", "evento", "__all__"):
                for mensaje in errores_campo.get(clave, []):
                    messages.error(request, mensaje)
        else:
            cantidad = nomina.integrantes.count()
            integrantes = "jugador" if cantidad == 1 else "jugadores"
            messages.success(request, f'Nómina "{nomina.titulo}" generada con {cantidad} {integrantes}.')
            return redirect("deportivo:ver_nomina", pk=nomina.pk)

    candidatos = candidatos_nomina(categoria, fecha_partido) if categoria else []
    total_disponibles = sum(c["disponible"] for c in candidatos)
    # Alertas de salud sin repetir: las que tienen el mismo título se muestran una vez
    # (el detalle de todas queda en el texto al pasar el cursor).
    for candidato in candidatos:
        unicas = {}
        for alerta in candidato["alertas"]:
            if alerta["titulo"] in unicas:
                unicas[alerta["titulo"]]["detalle"] += " · " + alerta["detalle"]
            else:
                unicas[alerta["titulo"]] = dict(alerta)
        candidato["alertas_unicas"] = list(unicas.values())
    return render(request, "deportivo/nueva_nomina.html", {
        "categorias": categorias,
        "categorias_con_jugadores": categorias_con_jugadores(categorias),
        "partidos": partidos,
        "categoria": categoria,
        "evento": evento,
        "candidatos": candidatos,
        "cantidad_no_disponibles": len(candidatos) - total_disponibles,
        "total_disponibles": total_disponibles,
        "limite_seleccion": min(total_disponibles, MAX_JUGADORES_NOMINA),
        "fecha_maxima": hoy + timedelta(days=365),
        "max_jugadores": MAX_JUGADORES_NOMINA,
        "por_pagina_jugadores": POR_PAGINA_CANDIDATOS_NOMINA,
        "min_jugadores": minimo_jugadores_nomina(),
        "asistencia_minima": asistencia_minima_nomina(),
        "dias_asistencia": DIAS_ASISTENCIA_NOMINA,
        "hoy": hoy,
        "fecha_partido": fecha_partido,
        "lugares": LUGARES_PARTIDO,
        "lugar_otro": LUGAR_OTRO,
        "lugar_actual": lugar,
        "rol": _rol(usuario),
        "seccion": "nominas",
        "previo": request.POST if request.method == "POST" else (request.GET if "titulo" in request.GET else None),
        "seleccionados": request.POST.getlist("jugadores") if request.method == "POST" else [],
        "errores_campo": errores_campo,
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

    # Al volver al historial se conservan los filtros con que se llegó (solo los conocidos)
    volver = QueryDict(mutable=True)
    for clave in ("categoria", "desde", "hasta", "q", "pagina"):
        valor = request.GET.get(clave, "").strip()
        if valor:
            volver[clave] = valor[:100]

    return render(request, "deportivo/ver_nomina.html", {
        "nomina": _nomina_visible(request, pk),
        "rol": _rol(request.user),
        "seccion": "nominas",
        "volver_query": volver.urlencode(),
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
    errores_campo = {}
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
            # Cada error se muestra debajo de su campo; arriba solo un aviso general
            errores = error.messages
            errores_campo = error.message_dict if hasattr(error, "error_dict") else {}
            messages.error(request, AVISO_REVISAR_CAMPOS)
        else:
            messages.success(request, "Reporte enviado. El entrenador lo revisará; puedes ver su estado en el historial.")
            return redirect(f"{reverse('deportivo:mis_lesiones')}?vista=historial")

    # Dos vistas separadas: "Reportar" (formulario) e "Historial" (con filtros y páginas)
    vista = "historial" if request.method == "GET" and request.GET.get("vista") == "historial" else "reportar"
    reportes = ReporteLesion.objects.filter(jugador__in=jugadores).select_related("jugador", "revisado_por")
    total_reportes = reportes.count()
    filtro_jugador = request.GET.get("jugador", "")
    filtro_estado = request.GET.get("estado", "")
    if filtro_jugador.isdigit():
        reportes = reportes.filter(jugador_id=int(filtro_jugador))
    else:
        filtro_jugador = ""
    if filtro_estado in ReporteLesion.Estado.values:
        reportes = reportes.filter(estado=filtro_estado)
    else:
        filtro_estado = ""

    # Historial agrupado por jugador y ordenado por importancia:
    # pendiente → vigente → terminada → rechazada (dentro de cada uno, lo más reciente primero).
    hoy = timezone.localdate()
    validado = ReporteLesion.Estado.VALIDADO
    reportes = reportes.annotate(prioridad=Case(
        When(estado=ReporteLesion.Estado.PENDIENTE, then=Value(0)),
        When(Q(estado=validado) & (Q(fecha_fin__isnull=True) | Q(fecha_fin__gte=hoy)), then=Value(1)),
        When(estado=validado, then=Value(2)),
        default=Value(3), output_field=IntegerField(),
    )).order_by("jugador__apellidos", "jugador__nombres", "jugador_id", "prioridad", "-fecha_inicio", "-pk")
    resumen_jugadores = {
        fila["jugador_id"]: fila
        for fila in reportes.order_by().values("jugador_id").annotate(
            total=Count("pk"),
            pendientes=Count("pk", filter=Q(prioridad=0)),
            vigentes=Count("pk", filter=Q(prioridad=1)),
        )
    }
    pagina, parametros = _paginar(request, reportes)
    for reporte in pagina.object_list:
        reporte.situacion = situacion_reporte(reporte, hoy)
        reporte.resumen_jugador = resumen_jugadores.get(reporte.jugador_id, {})

    return render(request, "deportivo/mis_lesiones.html", {
        "jugadores": jugadores,
        "vista": vista,
        "pagina": pagina,
        "parametros": parametros,
        "reportes": pagina.object_list,
        "total_reportes": total_reportes,
        "estados": ReporteLesion.Estado.choices,
        "filtro_jugador": filtro_jugador,
        "filtro_estado": filtro_estado,
        "hay_filtros": bool(filtro_jugador or filtro_estado),
        # Mismos límites que valida el servidor (crear_reporte_lesion)
        "inicio_min": hoy - timedelta(days=365),
        "inicio_max": hoy + timedelta(days=30),
        "tipos": ReporteLesion.Tipo.choices,
        "categorias_salud": CategoriaAlertaSalud.choices,
        "subcategorias_salud": SubcategoriaAlertaSalud.choices,
        "temporalidades_salud": TemporalidadAlertaSalud.choices,
        "datos": datos,
        "errores": errores,
        "errores_campo": errores_campo,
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
 
    revisados = reportes.exclude(estado=ReporteLesion.Estado.PENDIENTE).order_by("-revisado_en")
    filtro_estado = request.GET.get("estado", "")
    if filtro_estado in (ReporteLesion.Estado.VALIDADO, ReporteLesion.Estado.RECHAZADO):
        revisados = revisados.filter(estado=filtro_estado)
    else:
        filtro_estado = ""
    busqueda = request.GET.get("q", "").strip()[:100]
    if busqueda:
        for palabra in busqueda.split():
            revisados = revisados.filter(Q(jugador__nombres__icontains=palabra) | Q(jugador__apellidos__icontains=palabra))
    pagina, parametros = _paginar(request, revisados)

    return render(request, "deportivo/revisar_lesiones.html", {
        "pendientes": reportes.filter(estado=ReporteLesion.Estado.PENDIENTE).order_by("reportado_en"),
        "revisados": pagina.object_list,
        "pagina": pagina,
        "parametros": parametros,
        "filtro_estado": filtro_estado,
        "busqueda": busqueda,
        "rol": _rol(usuario),
        "seccion": "lesiones",
        "puede_validar": puede_validar_lesiones(usuario),
        # Solo se decide sobre reportes de las categorías que el usuario dirige
        "validables": set(reportes_para_validar(usuario).values_list("pk", flat=True)),
    })
# HU-08 FINAL
