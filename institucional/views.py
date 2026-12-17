from functools import wraps

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import BigIntegerField, OuterRef, Q, Subquery, Value
from django.db.models.functions import Cast, Lower, Replace, Substr
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from . import permisos, services
from .forms import (
    FiltroFechasDisciplina, FiltrosActasForm, FiltrosNormativaForm, DocumentoNuevoForm, MiembroForm, SancionAnulacionForm,
    SancionCorreccionForm, SancionNuevaForm, SancionResolucionForm,
    VersionActaForm, VersionDocumentoForm,
)
from .models import Acta, DocumentoNormativo, Sancion, VersionActa, VersionDocumentoNormativo
from .validators import validar_pdf


def acceso_requerido(comprobar):
    def decorar(vista):
        @never_cache
        @login_required
        @wraps(vista)
        def protegida(request, *args, **kwargs):
            if not comprobar(request.user):
                raise PermissionDenied
            return vista(request, *args, **kwargs)
        return protegida
    return decorar


def _error_formulario(form, error):
    if isinstance(error, ValidationError):
        if hasattr(error, "error_dict"):
            for campo, errores in error.error_dict.items():
                form.add_error(campo if campo in form.fields else None, errores)
        else:
            for mensaje in error.messages:
                form.add_error(None, mensaje)
    else:
        form.add_error(None, "La versión o el código ya existe, o hubo un cambio simultáneo. Actualiza y vuelve a intentarlo.")


@acceso_requerido(permisos.puede_acceder)
@require_GET
def inicio(request):
    return render(request, "institucional/inicio.html")


def _normativa_visible(usuario):
    versiones = VersionDocumentoNormativo.objects.select_related("documento")
    if permisos.puede_gestionar_normativa(usuario):
        return versiones
    versiones = versiones.filter(
        estado=VersionDocumentoNormativo.Estado.VIGENTE,
        vigente_desde__lte=timezone.localdate(), publicado_en__lte=timezone.now(),
    )
    if not permisos.puede_consultar_normativa(usuario):
        versiones = versiones.filter(visibilidad=VersionDocumentoNormativo.Visibilidad.PUBLICO)
    return versiones


def _ruta_normativa(request, documento_id=None):
    if documento_id:
        return reverse("institucional:documento_detalle", args=[documento_id], query=request.GET)
    return reverse("institucional:documentos", query=request.GET)


def errores_normativa(vista):
    @never_cache
    @wraps(vista)
    def respuesta(request, *args, **kwargs):
        try:
            return vista(request, *args, **kwargs)
        except (Http404, PermissionDenied) as error:
            return render(request, "institucional/normativa_no_disponible.html",
                          status=403 if isinstance(error, PermissionDenied) else 404)
    return respuesta


@never_cache
@require_GET
def documentos(request):
    gestion = permisos.puede_gestionar_normativa(request.user)
    filtros = FiltrosNormativaForm(request.GET)
    filas = _normativa_visible(request.user)
    if gestion:
        candidatas = VersionDocumentoNormativo.objects.filter(documento_id=OuterRef("documento_id")).exclude(estado="HISTORICA")
        principal = candidatas.order_by("-estado", "-numero").values("pk")[:1]
        borrador = candidatas.filter(estado="BORRADOR").values("numero")[:1]
        filas = filas.filter(pk=Subquery(principal)).annotate(pendiente=Subquery(borrador))
    else:
        del filtros.fields["estado"]
        if not permisos.puede_consultar_normativa(request.user):
            del filtros.fields["visibilidad"]
    if filtros.is_valid():
        datos = filtros.cleaned_data
        if datos["q"]:
            filas = filas.filter(Q(documento__codigo__icontains=datos["q"]) | Q(titulo__icontains=datos["q"]))
        if datos["tipo"]:
            filas = filas.filter(documento__tipo=datos["tipo"])
        if datos.get("visibilidad"):
            filas = filas.filter(visibilidad=datos["visibilidad"])
        estado = datos.get("estado")
        if estado == "BORRADOR":
            filas = filas.filter(estado=estado)
        elif estado:
            filas = filas.filter(estado="VIGENTE", pendiente__isnull=estado == "VIGENTE")
    else:
        filas = filas.none()
    pagina = Paginator(filas.order_by("-documento_id"), 8).get_page(request.GET.get("page"))
    return render(request, "institucional/documentos_lista.html", {"pagina": pagina, "filtros": filtros})


@errores_normativa
@require_GET
def documento_detalle(request, pk):
    from usuarios.models import Auditoria

    gestion = permisos.puede_gestionar_normativa(request.user)
    lista = list(_normativa_visible(request.user).filter(documento_id=pk))
    if not lista:
        raise Http404
    vigente = next((v for v in lista if v.estado == "VIGENTE"), None)
    borrador = next((v for v in lista if v.estado == "BORRADOR"), None)
    historial = []
    bloqueo = ""
    if gestion:
        if borrador:
            try:
                services.validar_publicacion_normativa(borrador)
            except ValidationError as error:
                bloqueo = " ".join(error.messages)
        numeros = {v.pk: v.numero for v in lista}
        acciones = {"NORMATIVA_BORRADOR_CREADO": "Borrador creado", "NORMATIVA_BORRADOR_MODIFICADO": "Borrador modificado",
                    "NORMATIVA_PUBLICADA": "Versión publicada", "NORMATIVA_VIGENCIA_FINALIZADA": "Fin de vigencia",
                    "NORMATIVA_BORRADOR_DESCARTADO": "Borrador descartado"}
        registros = Auditoria.objects.filter(Q(detalle__despues__documento_id=pk) | Q(entidad_id__in=numeros),
                                             entidad="VersionDocumentoNormativo").select_related("usuario").order_by("-fecha", "-pk")
        for registro in registros:
            numero = registro.detalle.get("despues", {}).get("numero", numeros.get(registro.entidad_id))
            accion = acciones.get(registro.accion, registro.accion)
            if registro.detalle.get("campos_modificados") == ["archivo"]:
                accion = "PDF actualizado" if registro.detalle["despues"].get("archivo_sha256") else "PDF retirado"
            historial.append((registro, accion, numero))
    return render(request, "institucional/documento_detalle.html", {
        "documento": lista[0].documento, "principal": vigente or borrador or lista[0], "vigente": vigente,
        "historicas": [v for v in lista if v.estado == "HISTORICA"], "borrador": borrador,
        "bloqueo": bloqueo, "historial": historial, "gestion": gestion,
    })


@errores_normativa
@acceso_requerido(permisos.puede_gestionar_normativa)
@require_http_methods(["GET", "POST"])
def documento_version(request, pk=None, version_id=None):
    version = get_object_or_404(VersionDocumentoNormativo, pk=version_id, estado="BORRADOR") if version_id else None
    documento = version.documento if version else None
    if pk:
        documento = get_object_or_404(DocumentoNormativo, pk=pk)
    vigente = documento.versiones.filter(estado="VIGENTE").first() if documento else None
    referencia = version or vigente
    inicial = {"fecha_documento": timezone.localdate(), "vigente_desde": timezone.localdate(),
               "tipo": "REGLAMENTO", "visibilidad": "INTERNO", "motivo_cambio": ""}
    if referencia:
        inicial.update({c: getattr(referencia, c) for c in services.CAMPOS_NORMATIVA})
        inicial["motivo_cambio"] = version.motivo_cambio if version else ""
    if pk and not vigente and not documento.versiones.exists():
        raise Http404
    argumentos = {"data": request.POST if request.method == "POST" else None, "files": request.FILES or None, "initial": inicial}
    if documento:
        form = VersionDocumentoForm(**argumentos, vigente=vigente, borrador=version,
                                    requiere_justificacion=not version or version.numero > 1)
    else:
        form = DocumentoNuevoForm(**argumentos)
    if request.method == "POST" and form.is_valid():
        datos = form.cleaned_data
        args = dict(usuario=request.user, datos=datos, archivo=datos.get("archivo"))
        try:
            if version:
                resultado = services.editar_documento(**args, version_id=version.pk, conservar_pdf=datos.get("conservar_pdf"),
                                                      quitar_pdf=datos.get("quitar_pdf"), revision=request.POST.get("revision"))
            elif documento:
                resultado = services.nueva_version_documento(**args, documento_id=pk, conservar_pdf=datos.get("conservar_pdf"),
                                                             origen_id=request.POST.get("origen_id"))
            else:
                resultado = services.crear_documento(**args, tipo=datos["tipo"])
        except (ValidationError, IntegrityError) as error:
            _error_formulario(form, error)
        else:
            messages.success(request, "Borrador guardado." if form.has_changed() else "El borrador ya estaba actualizado.")
            return redirect(_ruta_normativa(request, resultado.documento_id))
    elif pk and request.method == "GET" and (not vigente or documento.versiones.filter(estado="BORRADOR").exists()):
        raise Http404
    siguiente = documento.versiones.order_by("-numero").first() if documento else None
    return render(request, "institucional/normativa_formulario.html", {
        "form": form, "inicial": inicial, "documento": documento, "version": version, "vigente": vigente,
        "modo": "editar" if version else "actualizar" if documento else "crear",
        "numero": version.numero if version else siguiente.numero + 1 if siguiente else 1,
        "codigo": documento.codigo if documento else services.codigo_referencial_normativa(),
        "volver": _ruta_normativa(request, documento.pk if documento else None),
    })


@errores_normativa
@acceso_requerido(permisos.puede_publicar_normativa)
@require_POST
def documento_publicar(request, version_id):
    version = get_object_or_404(VersionDocumentoNormativo, pk=version_id)
    try:
        services.publicar_documento(usuario=request.user, version_id=version.pk, revision=request.POST.get("revision"))
    except (ValidationError, IntegrityError) as error:
        messages.error(request, " ".join(error.messages) if isinstance(error, ValidationError) else "Otra versión cambió. Actualiza la página.")
    else:
        messages.success(request, "Documento publicado como versión vigente.")
    return redirect(_ruta_normativa(request, version.documento_id))


@errores_normativa
@acceso_requerido(permisos.puede_gestionar_normativa)
@require_POST
def documento_borrador(request, version_id, operacion):
    version = get_object_or_404(VersionDocumentoNormativo, pk=version_id, estado="BORRADOR")
    destino = version.documento_id
    args = dict(usuario=request.user, version_id=version_id, revision=request.POST.get("revision"))
    try:
        if operacion == "descartar":
            if request.POST.get("confirmar") != "si":
                raise ValidationError("Confirma el descarte del borrador.")
            services.descartar_documento(**args)
            if version.numero == 1:
                destino = None
            mensaje = "Borrador descartado."
        else:
            quitar = request.POST.get("accion") == "quitar"
            archivo = request.FILES.get("archivo")
            if not archivo and not quitar:
                raise ValidationError("Selecciona el PDF que deseas adjuntar.")
            services.editar_documento(**args, archivo=archivo, quitar_pdf=quitar)
            mensaje = "PDF retirado del borrador." if quitar else "PDF guardado."
    except ValidationError as error:
        messages.error(request, " ".join(error.messages))
    else:
        messages.success(request, mensaje)
    return redirect(_ruta_normativa(request, destino))


def _descargar(version, *, adjunto=True):
    if not version.archivo:
        raise Http404
    try:
        archivo = version.archivo.open("rb")
    except FileNotFoundError:
        raise Http404("Archivo no disponible.")
    try:
        datos = validar_pdf(archivo)
        if datos["sha256"] != version.archivo_sha256:
            raise ValidationError("Archivo alterado.")
    except ValidationError:
        archivo.close()
        raise Http404("Archivo no disponible.")
    respuesta = FileResponse(archivo, as_attachment=adjunto, filename=f"documento-{version.pk}.pdf", content_type="application/pdf")
    respuesta["X-Content-Type-Options"] = "nosniff"
    return respuesta


@errores_normativa
@require_GET
def documento_descargar(request, version_id, visualizar=False):
    versiones = _normativa_visible(request.user)
    respuesta = _descargar(get_object_or_404(versiones, pk=version_id), adjunto=not visualizar)
    if visualizar:
        respuesta["Content-Security-Policy"] = "default-src 'none'; base-uri 'none'; frame-ancestors 'none'"
    return respuesta


@acceso_requerido(permisos.puede_gestionar_miembros)
@require_http_methods(["GET", "POST"])
def miembros(request):
    from usuarios.models import Usuario

    form = MiembroForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            services.autorizar_miembro(usuario=request.user, destinatario=form.cleaned_data["destinatario"], autorizar=form.cleaned_data["accion"] == "autorizar", motivo=form.cleaned_data["motivo"])
        except ValidationError as error:
            _error_formulario(form, error)
        else:
            messages.success(request, "Autorización actualizada y registrada.")
            return redirect("institucional:miembros")
    cuentas = Usuario.objects.filter(groups__name=permisos.GRUPO_MIEMBROS)
    return render(request, "institucional/miembros.html", {"form": form, "cuentas": cuentas})


def _volver_acta(request, acta_id=None):
    if acta_id:
        return reverse("institucional:acta_detalle", args=[acta_id], query=request.GET)
    return reverse("institucional:actas", query=request.GET)


@acceso_requerido(permisos.puede_consultar_actas)
@require_GET
def actas(request):
    gestion = permisos.puede_gestionar_actas(request.user)
    actual = timezone.localdate().year
    parametros = request.GET.copy()
    parametros.setdefault("anio", str(actual))
    filtros = FiltrosActasForm(parametros)
    candidatas = VersionActa.objects.filter(acta_id=OuterRef("acta_id"))
    if not gestion:
        del filtros.fields["estado"]
        candidatas = candidatas.filter(estado=VersionActa.Estado.PUBLICADA)
    # PUBLICADA precede a BORRADOR en orden descendente. En cada grupo gana la última versión.
    principal = candidatas.order_by("-estado", "-numero").values("pk")[:1]
    filas = VersionActa.objects.filter(pk=Subquery(principal)).select_related("acta")
    anios = {actual, *(fecha.year for fecha in filas.dates("fecha_reunion", "year"))}
    filtros.fields["anio"].choices = [("", "Todos los años"), *((str(a), str(a)) for a in sorted(anios, reverse=True))]
    if gestion:
        borradores = candidatas.filter(estado=VersionActa.Estado.BORRADOR)
        filas = filas.annotate(numero_borrador=Subquery(borradores.values("numero")[:1]))
    if filtros.is_valid():
        datos = filtros.cleaned_data
        if datos["anio"]:
            filas = filas.filter(fecha_reunion__year=int(datos["anio"]))
        if datos["q"]:
            filas = filas.filter(Q(acta__codigo__icontains=datos["q"]) | Q(titulo__icontains=datos["q"]))
        if datos.get("estado") == "borrador":
            filas = filas.filter(estado=VersionActa.Estado.BORRADOR)
        if datos.get("estado") in ("vigente", "pendiente"):
            filas = filas.filter(estado=VersionActa.Estado.PUBLICADA)
            if datos["estado"] == "pendiente":
                filas = filas.filter(numero_borrador__isnull=False)
        if datos["desde"]:
            filas = filas.filter(fecha_reunion__gte=datos["desde"])
        if datos["hasta"]:
            filas = filas.filter(fecha_reunion__lte=datos["hasta"])
    else:
        filas = filas.none()
    columnas = {"codigo": "codigo_numerico", "titulo": "titulo_normalizado", "fecha": "fecha_reunion"}
    orden = request.GET.get("orden", "-fecha")
    if orden not in {*columnas, *("-" + clave for clave in columnas)}:
        orden = "-fecha"
    filas = filas.alias(codigo_numerico=Cast(Substr("acta__codigo", 5), BigIntegerField()),
                        titulo_normalizado=Lower("titulo"))
    campo = columnas[orden.lstrip("-")]
    filas = filas.order_by(("-" if orden.startswith("-") else "") + campo, "-acta_id")
    pagina = Paginator(filas, 12).get_page(request.GET.get("page"))
    cabeceras = []
    for clave, etiqueta in (("codigo", "Código"), ("titulo", "Título"), ("fecha", "Fecha de reunión")):
        direccion = "ascending" if clave == orden else "descending" if orden == "-" + clave else ""
        cabeceras.append((etiqueta, "-" + clave if clave == orden else clave, direccion))
    return render(request, "institucional/actas_lista.html", {
        "pagina": pagina, "filtros": filtros, "orden": orden, "cabeceras": cabeceras,
        "numeros": pagina.paginator.get_elided_page_range(pagina.number),
    })


@acceso_requerido(permisos.puede_consultar_actas)
@require_GET
def acta_detalle(request, pk):
    from usuarios.models import Auditoria

    gestion = permisos.puede_gestionar_actas(request.user)
    versiones = VersionActa.objects.filter(acta_id=pk).select_related("acta")
    if not gestion:
        versiones = versiones.filter(estado=VersionActa.Estado.PUBLICADA)
    lista = list(versiones)
    if not lista:
        raise Http404
    publicadas = [v for v in lista if v.estado == v.Estado.PUBLICADA]
    vigente = next(iter(publicadas), None)
    borrador = next((v for v in lista if v.estado == v.Estado.BORRADOR), None)
    bloqueo = ""
    if borrador:
        try:
            services.validar_publicacion_acta(borrador)
        except ValidationError as error:
            bloqueo = " ".join(error.messages)
    historial = []
    if gestion:
        registros = Auditoria.objects.filter(Q(detalle__despues__acta_id=pk) | Q(entidad_id__in=[v.pk for v in lista]),
                                             entidad="VersionActa").select_related("usuario").order_by("-fecha", "-pk")
        numeros = {v.pk: v.numero for v in lista}
        acciones = {"ACTA_BORRADOR_CREADO": "Borrador creado", "ACTA_PUBLICADA": "Versión finalizada y publicada",
                    "ACTA_BORRADOR_MODIFICADO": "Borrador modificado", "ACTA_BORRADOR_DESCARTADO": "Borrador descartado"}
        for registro in registros:
            detalle = registro.detalle or {}
            accion = acciones.get(registro.accion, registro.accion.replace("_", " ").capitalize())
            if registro.accion == "ACTA_BORRADOR_MODIFICADO" and detalle.get("campos_modificados") == ["archivo"]:
                accion = "PDF actualizado" if detalle["despues"].get("archivo_sha256") else "PDF retirado"
            historial.append((registro, accion, detalle.get("despues", {}).get("numero", numeros.get(registro.entidad_id))))
    return render(request, "institucional/acta_detalle.html", {
        "acta": lista[0].acta, "principal": vigente or borrador, "vigente": vigente,
        "borrador": borrador, "anteriores": publicadas[1:], "historial": historial, "bloqueo": bloqueo,
    })


@acceso_requerido(permisos.puede_gestionar_actas)
@require_http_methods(["GET", "POST"])
def acta_version(request, pk=None, version_id=None):
    version = get_object_or_404(VersionActa, pk=version_id, estado=VersionActa.Estado.BORRADOR) if version_id else None
    acta = version.acta if version else None
    if pk:
        acta = get_object_or_404(Acta, pk=pk)
    vigente = acta.versiones.filter(estado=VersionActa.Estado.PUBLICADA).first() if acta else None
    modo = "editar" if version else "corregir" if acta else "crear"
    if modo == "corregir" and (not vigente or acta.versiones.filter(estado=VersionActa.Estado.BORRADOR).exists()):
        if request.method == "GET":
            raise Http404
        return render(request, "institucional/acta_operacion.html", {
            "mensaje": "Primero termina el borrador existente." if acta.versiones.exists() else "No hay una versión publicada.",
            "volver": _volver_acta(request, pk) if acta.versiones.exists() else _volver_acta(request)})
    referencia = version or vigente
    inicial = {c: getattr(referencia, c) for c in services.CAMPOS_ACTA} if referencia else {"fecha_reunion": timezone.localdate()}
    inicial["motivo_cambio"] = version.motivo_cambio if version else ""
    form = VersionActaForm(request.POST if request.method == "POST" else None, request.FILES or None, initial=inicial,
                           requiere_justificacion=modo == "corregir" or bool(version and version.numero > 1),
                           permite_conservar=bool(vigente and vigente.archivo and
                               (not version or version.archivo.name != vigente.archivo.name)),
                           permite_quitar=bool(version and version.archivo))
    if request.method == "POST" and form.is_valid():
        datos = form.cleaned_data
        args = dict(usuario=request.user, datos=datos, archivo=datos.get("archivo"))
        try:
            if version:
                resultado = services.editar_acta(version_id=version.pk, quitar_pdf=datos.get("quitar_pdf"),
                                                  conservar_pdf=datos.get("conservar_pdf"), **args)
            elif acta:
                resultado = services.nueva_version_acta(acta_id=pk, conservar_pdf=datos.get("conservar_pdf"),
                                                        origen_id=request.POST.get("origen_id"), **args)
            else:
                resultado = services.crear_acta(**args)
        except (ValidationError, IntegrityError) as error:
            _error_formulario(form, error)
        else:
            messages.success(request, "Borrador guardado." if form.has_changed() else "El borrador ya estaba actualizado.")
            return redirect(_volver_acta(request, resultado.acta_id))
    return render(request, "institucional/acta_formulario.html", {
        "form": form, "modo": modo, "acta": acta, "referencia": referencia, "vigente": vigente, "version": version,
        "codigo": acta.codigo if acta else services.numero_referencial_acta(),
        "inicial": inicial, "volver": _volver_acta(request, acta.pk if acta else None),
    })


@acceso_requerido(permisos.puede_publicar_actas)
@require_POST
def acta_publicar(request, version_id):
    version = get_object_or_404(VersionActa, pk=version_id)
    try:
        services.publicar_acta(usuario=request.user, version_id=version_id)
    except ValidationError as error:
        messages.error(request, " ".join(error.messages))
    else:
        messages.success(request, "Acta finalizada y publicada.")
    return redirect(_volver_acta(request, version.acta_id))


@acceso_requerido(permisos.puede_gestionar_actas)
@require_POST
def acta_pdf(request, version_id):
    version = get_object_or_404(VersionActa, pk=version_id, estado=VersionActa.Estado.BORRADOR)
    quitar = request.POST.get("accion") == "quitar"
    archivo = request.FILES.get("archivo")
    try:
        if not quitar and not archivo:
            raise ValidationError("Selecciona el PDF que deseas adjuntar.")
        services.editar_acta(usuario=request.user, version_id=version_id, archivo=archivo, quitar_pdf=quitar)
    except ValidationError as error:
        messages.error(request, " ".join(error.messages))
    else:
        messages.success(request, "PDF retirado del borrador." if quitar else "PDF del borrador actualizado.")
    return redirect(_volver_acta(request, version.acta_id))


@acceso_requerido(permisos.puede_gestionar_actas)
@require_POST
def acta_descartar(request, version_id):
    version = get_object_or_404(VersionActa, pk=version_id, estado=VersionActa.Estado.BORRADOR)
    if request.POST.get("confirmar") != "si":
        messages.error(request, "Confirma el descarte del borrador.")
    else:
        try:
            services.descartar_acta(usuario=request.user, version_id=version_id)
        except ValidationError as error:
            messages.error(request, " ".join(error.messages))
        else:
            messages.success(request, "Borrador descartado.")
            if version.numero == 1:
                return redirect(_volver_acta(request))
    return redirect(_volver_acta(request, version.acta_id))


@acceso_requerido(permisos.puede_consultar_actas)
@require_GET
def acta_descargar(request, version_id, adjunto=True):
    versiones = VersionActa.objects.all()
    if not permisos.puede_gestionar_actas(request.user):
        versiones = versiones.filter(estado=VersionActa.Estado.PUBLICADA)
    return _descargar(get_object_or_404(versiones, pk=version_id), adjunto=adjunto)


@acceso_requerido(permisos.puede_consultar_sanciones)
@require_GET
def sanciones(request):
    queryset = Sancion.objects.select_related("jugador")
    busqueda = request.GET.get("q", "").strip()
    for termino in busqueda.split():
        numero = termino.upper().removeprefix("EXP-")
        if termino.upper().startswith("EXP-") and numero.isascii() and numero.isdigit():
            queryset = queryset.filter(pk=int(numero)) if len(numero) <= 18 else queryset.none()
            continue
        rut_simple = termino.replace(".", "").replace("-", "")
        queryset = queryset.alias(
            rut_simple=Replace(Replace("jugador__rut", Value("."), Value("")), Value("-"), Value(""))
        ).filter(
            Q(jugador__nombres__icontains=termino)
            | Q(jugador__apellidos__icontains=termino)
            | Q(rut_simple__icontains=rut_simple)
        )

    estado = request.GET.get("estado", "").strip()
    estados_validos = {valor for valor, _ in Sancion.Estado.choices}
    if estado in estados_validos:
        queryset = queryset.filter(estado=estado)

    categoria = request.GET.get("categoria", "")
    if categoria == "historica":
        queryset = queryset.filter(categoria_motivo="")
    elif categoria in Sancion.CategoriaMotivo.values:
        queryset = queryset.filter(categoria_motivo=categoria)
    else:
        categoria = ""

    fechas = FiltroFechasDisciplina(request.GET)
    if fechas.is_valid():
        for campo, operador in (("desde", "gte"), ("hasta", "lte")):
            if valor := fechas.cleaned_data[campo]:
                queryset = queryset.filter(**{f"fecha__{operador}": valor})
    else:
        queryset = queryset.none()
    encabezados = {
        "folio": ("Folio", ("pk",)),
        "jugador": ("Jugador", ("apellidos_orden", "nombres_orden")),
        "incidente": ("Fecha del incidente", ("fecha",)),
        "registro": ("Fecha de registro", ("creada_en",)),
    }
    orden = request.GET.get("orden", "-incidente")
    if orden.lstrip("-") not in encabezados or orden.startswith("--"):
        orden = "-incidente"
    campo = orden.lstrip("-")
    prefijo = "-" if orden.startswith("-") else ""
    if campo == "jugador":
        queryset = queryset.alias(apellidos_orden=Lower("jugador__apellidos"), nombres_orden=Lower("jugador__nombres"))
    criterios = [prefijo + campo_orden for campo_orden in encabezados[campo][1]]
    if campo != "folio":
        criterios.append("-pk")
    pagina = Paginator(queryset.order_by(*criterios), 12).get_page(request.GET.get("pagina"))
    pagina.rango = pagina.paginator.get_elided_page_range(pagina.number)
    cabeceras = [
        (etiqueta, "-" + clave if orden == clave else clave,
         "ascending" if orden == clave else "descending" if orden == "-" + clave else "")
        for clave, (etiqueta, _) in encabezados.items()
    ]
    parametros = request.GET.copy()
    parametros.pop("pagina", None)
    return render(request, "institucional/sanciones_lista.html", {
        "sanciones": pagina.object_list,
        "pagina": pagina,
        "parametros": parametros.urlencode(),
        "busqueda": busqueda, "fechas": fechas, "orden": orden, "cabeceras": cabeceras,
        "categoria_seleccionada": categoria,
        "categorias": [*Sancion.CategoriaMotivo.choices, ("historica", "Sin clasificar (históricos)")],
        "estado_seleccionado": estado if estado in estados_validos else "",
        "estados": Sancion.Estado.choices,
    })


@acceso_requerido(permisos.puede_consultar_sanciones)
@require_GET
def sancion_detalle(request, pk):
    get_object_or_404(Sancion, pk=pk)
    sancion = services.consultar_sancion(usuario=request.user, sancion_id=pk)
    return _render_sancion_detalle(request, sancion)


def _render_sancion_detalle(request, sancion, *, accion="", form=None):
    contexto = {"sancion": sancion, "eventos": sancion.eventos.select_related("actor"), "modal_abierto": accion}
    if permisos.puede_resolver_sanciones(request.user) and sancion.estado != Sancion.Estado.ANULADA:
        inicial = {"revision": sancion.revision}
        contexto["form_anular"] = form if accion == "anular" else SancionAnulacionForm(initial=inicial)
        if sancion.estado == Sancion.Estado.REGISTRADA:
            contexto["form_resolver"] = form if accion == "resolver" else SancionResolucionForm(initial=inicial)
    return render(request, "institucional/sancion_detalle.html", contexto)


@acceso_requerido(permisos.puede_registrar_sanciones)
@require_http_methods(["GET", "POST"])
def sancion_nueva(request):
    form = SancionNuevaForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        try:
            datos = {k: v for k, v in form.cleaned_data.items() if k != "aviso"}
            sancion, creado = services.registrar_sancion_con_resultado(usuario=request.user, **datos)
        except ValidationError as error:
            _error_formulario(form, error)
            if "confirmar" in form.errors:
                form.advertir_coincidencia()
        else:
            if creado:
                messages.success(request, f"Expediente {sancion.folio} registrado correctamente.")
            return redirect(reverse("institucional:sancion_detalle", args=[sancion.pk], query=request.GET))
    return render(request, "institucional/sancion_form.html", {
        "form": form, "accion": "registrar", "titulo": "Registrar expediente", "texto_boton": "Registrar expediente",
        "volver_url": reverse("institucional:sanciones", query=request.GET), "volver_texto": "Cancelar y volver a expedientes",
    })


@acceso_requerido(permisos.puede_consultar_sanciones)
@require_http_methods(["GET", "POST"])
def sancion_accion(request, pk, accion):
    corregir = accion == "corregir"
    services.exigir(permisos.puede_corregir_sanciones(request.user) if corregir else permisos.puede_resolver_sanciones(request.user))
    try:
        sancion = services.obtener_sancion_con_reintento(pk=pk)
    except Sancion.DoesNotExist as error:
        raise Http404("No existe el expediente disciplinario solicitado.") from error
    if sancion.estado == "ANULADA" or (accion == "resolver" and sancion.estado != "REGISTRADA"):
        messages.info(request, "Esta acción ya no está disponible para el estado actual del expediente.")
        return redirect(reverse("institucional:sancion_detalle", args=[pk], query=request.GET))
    clases = {"corregir": SancionCorreccionForm, "resolver": SancionResolucionForm, "anular": SancionAnulacionForm}
    inicial = {"revision": sancion.revision}
    if corregir:
        inicial.update(jugador=sancion.jugador, fecha=sancion.fecha, categoria_motivo=sancion.categoria_motivo,
                       motivo=sancion.motivo, resolucion=sancion.resolucion)
    form = clases[accion](request.POST if request.method == "POST" else None, initial=inicial,
                          **({"expediente": sancion} if corregir else {}))
    if request.method == "POST" and form.is_valid():
        operacion = {"corregir": services.corregir_sancion, "resolver": services.resolver_sancion, "anular": services.anular_sancion}[accion]
        try:
            operacion(usuario=request.user, sancion_id=pk, **form.cleaned_data)
        except ValidationError as error:
            _error_formulario(form, error)
        else:
            messages.success(request, "Cambio registrado en la bitácora privada.")
            return redirect(reverse("institucional:sancion_detalle", args=[pk], query=request.GET))
    if not corregir and request.POST.get("desde_modal") == "1":
        return _render_sancion_detalle(request, sancion, accion=accion, form=form)
    titulos = {"corregir": "Corregir datos", "resolver": "Resolver expediente", "anular": "Anular expediente"}
    botones = {"corregir": "Guardar corrección", "resolver": "Resolver expediente", "anular": "Anular expediente"}
    return render(request, "institucional/sancion_form.html", {
        "originales": {"fecha": sancion.fecha.isoformat(), "categoria_motivo": sancion.categoria_motivo,
                      "motivo": sancion.motivo, "resolucion": sancion.resolucion},
        "accion": accion, "form": form, "titulo": titulos[accion], "texto_boton": botones[accion], "expediente": sancion,
        "volver_url": reverse("institucional:sancion_detalle", args=[pk], query=request.GET),
        "volver_texto": "Cancelar y volver al expediente",
    })
