from functools import wraps

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import OuterRef, Q, Subquery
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
    FiltrosActasForm, DocumentoNuevoForm, MiembroForm, SancionAnulacionForm,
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


@never_cache
@require_GET
def documentos(request):
    versiones = _normativa_visible(request.user)
    return render(request, "institucional/documentos_lista.html", {"versiones": versiones.order_by("documento__codigo", "-numero")})


@never_cache
@require_GET
def documento_detalle(request, pk):
    versiones = _normativa_visible(request.user).filter(documento_id=pk).select_related("publicado_por")
    lista = list(versiones)
    if not lista:
        raise Http404
    historial = _historial("VersionDocumentoNormativo", lista) if permisos.puede_gestionar_normativa(request.user) else []
    return render(request, "institucional/documento_detalle.html", {
        "documento": lista[0].documento, "versiones": lista, "historial": historial,
        "hay_borrador": any(v.estado == v.Estado.BORRADOR for v in lista),
    })


@acceso_requerido(permisos.puede_gestionar_normativa)
@require_http_methods(["GET", "POST"])
def documento_nuevo(request):
    form = DocumentoNuevoForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        try:
            version = services.crear_documento(usuario=request.user, codigo=form.cleaned_data["codigo"], tipo=form.cleaned_data["tipo"], datos=form.cleaned_data, archivo=form.cleaned_data.get("archivo"))
        except (ValidationError, IntegrityError) as error:
            _error_formulario(form, error)
        else:
            messages.success(request, "Borrador creado. Revisa y publica cuando esté listo.")
            return redirect("institucional:documento_detalle", pk=version.documento_id)
    return render(request, "institucional/formulario.html", {
        "form": form, "titulo": "Nuevo documento normativo", "texto_boton": "Guardar borrador",
        "volver_url": reverse("institucional:documentos"), "volver_texto": "Cancelar y volver a normativa",
    })


@acceso_requerido(permisos.puede_gestionar_normativa)
@require_http_methods(["GET", "POST"])
def documento_version(request, pk=None, version_id=None):
    version = get_object_or_404(VersionDocumentoNormativo, pk=version_id) if version_id else None
    documento = version.documento if version else get_object_or_404(DocumentoNormativo, pk=pk)
    if version and version.estado != version.Estado.BORRADOR:
        raise Http404
    inicial = {campo: getattr(version, campo) for campo in ("titulo", "version", "visibilidad", "fecha_documento", "vigente_desde", "motivo_cambio")} if version else {}
    form = VersionDocumentoForm(request.POST or None, request.FILES or None, initial=inicial,
                                requiere_justificacion=not version or version.numero > 1)
    if request.method == "POST" and form.is_valid():
        try:
            if version:
                services.editar_documento(usuario=request.user, version_id=version.pk, datos=form.cleaned_data, archivo=form.cleaned_data.get("archivo"))
            else:
                services.nueva_version_documento(usuario=request.user, documento_id=documento.pk, datos=form.cleaned_data, archivo=form.cleaned_data.get("archivo"))
        except (ValidationError, IntegrityError) as error:
            _error_formulario(form, error)
        else:
            messages.success(request, "Borrador guardado.")
            return redirect("institucional:documento_detalle", pk=documento.pk)
    return render(request, "institucional/formulario.html", {
        "form": form, "titulo": "Editar borrador normativo" if version else "Nueva versión normativa",
        "archivo_actual": version.archivo_nombre if version else "", "documento_original": documento,
        "version_referencia": version or documento.versiones.first(),
        "texto_boton": "Guardar borrador" if version else "Crear borrador de nueva versión",
        "volver_url": reverse("institucional:documento_detalle", args=[documento.pk]),
        "volver_texto": "Cancelar y volver al documento",
    })


@acceso_requerido(permisos.puede_publicar_normativa)
@require_POST
def documento_publicar(request, version_id):
    version = get_object_or_404(VersionDocumentoNormativo, pk=version_id)
    try:
        services.publicar_documento(usuario=request.user, version_id=version.pk)
    except (ValidationError, IntegrityError) as error:
        messages.error(request, " ".join(error.messages) if isinstance(error, ValidationError) else "Otra versión cambió. Actualiza la página.")
    else:
        messages.success(request, "Documento publicado como versión vigente.")
    return redirect("institucional:documento_detalle", pk=version.documento_id)


def _descargar(version):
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
    respuesta = FileResponse(archivo, as_attachment=True, filename=f"documento-{version.pk}.pdf", content_type="application/pdf")
    respuesta["X-Content-Type-Options"] = "nosniff"
    return respuesta


@never_cache
@require_GET
def documento_descargar(request, version_id):
    versiones = _normativa_visible(request.user)
    return _descargar(get_object_or_404(versiones, pk=version_id))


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


def _historial(entidad, versiones):
    from usuarios.models import Auditoria

    return [{"fecha": registro.fecha, "actor": registro.usuario,
             "accion": registro.accion.replace("_", " ").capitalize()}
            for registro in Auditoria.objects.filter(entidad=entidad, entidad_id__in=[v.pk for v in versiones]).select_related("usuario")]


def _volver_acta(request, acta_id=None):
    if acta_id:
        return reverse("institucional:acta_detalle", args=[acta_id], query=request.GET)
    return reverse("institucional:actas", query=request.GET)


@acceso_requerido(permisos.puede_consultar_actas)
@require_GET
def actas(request):
    gestion = permisos.puede_gestionar_actas(request.user)
    filtros = FiltrosActasForm(request.GET)
    candidatas = VersionActa.objects.filter(acta_id=OuterRef("acta_id"))
    if not gestion:
        del filtros.fields["estado"]
        candidatas = candidatas.filter(estado=VersionActa.Estado.PUBLICADA)
    # PUBLICADA precede a BORRADOR en orden descendente. En cada grupo gana la última versión.
    principal = candidatas.order_by("-estado", "-numero").values("pk")[:1]
    filas = VersionActa.objects.filter(pk=Subquery(principal)).select_related("acta")
    if gestion:
        borradores = candidatas.filter(estado=VersionActa.Estado.BORRADOR)
        filas = filas.annotate(numero_borrador=Subquery(borradores.values("numero")[:1]))
    if filtros.is_valid():
        datos = filtros.cleaned_data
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
    pagina = Paginator(filas.order_by("-fecha_reunion", "-acta_id"), 8).get_page(request.GET.get("page"))
    return render(request, "institucional/actas_lista.html", {"pagina": pagina, "filtros": filtros})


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
        acciones = {"ACTA_BORRADOR_CREADO": "Borrador creado", "ACTA_PUBLICADA": "Versión publicada",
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
    inicial = {c: getattr(referencia, c) for c in services.CAMPOS_ACTA} if referencia else {}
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
        messages.success(request, "Acta publicada.")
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
def acta_descargar(request, version_id):
    versiones = VersionActa.objects.all()
    if not permisos.puede_gestionar_actas(request.user):
        versiones = versiones.filter(estado=VersionActa.Estado.PUBLICADA)
    return _descargar(get_object_or_404(versiones, pk=version_id))


@acceso_requerido(permisos.puede_consultar_sanciones)
@require_GET
def sanciones(request):
    return render(request, "institucional/sanciones_lista.html", {"sanciones": Sancion.objects.select_related("jugador")})


@acceso_requerido(permisos.puede_consultar_sanciones)
@require_GET
def sancion_detalle(request, pk):
    get_object_or_404(Sancion, pk=pk)
    sancion = services.consultar_sancion(usuario=request.user, sancion_id=pk)
    return render(request, "institucional/sancion_detalle.html", {"sancion": sancion, "eventos": sancion.eventos.select_related("actor")})


@acceso_requerido(permisos.puede_registrar_sanciones)
@require_http_methods(["GET", "POST"])
def sancion_nueva(request):
    form = SancionNuevaForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            sancion = services.registrar_sancion(usuario=request.user, **form.cleaned_data)
        except ValidationError as error:
            _error_formulario(form, error)
        else:
            messages.success(request, "Expediente registrado en el área del Comité.")
            return redirect("institucional:sancion_detalle", pk=sancion.pk)
    return render(request, "institucional/formulario.html", {
        "form": form, "titulo": "Registrar sanción", "texto_boton": "Registrar sanción",
        "volver_url": reverse("institucional:sanciones"), "volver_texto": "Cancelar y volver a expedientes",
    })


@acceso_requerido(permisos.puede_consultar_sanciones)
@require_http_methods(["GET", "POST"])
def sancion_accion(request, pk, accion):
    corregir = accion == "corregir"
    services.exigir(permisos.puede_corregir_sanciones(request.user) if corregir else permisos.puede_resolver_sanciones(request.user))
    sancion = get_object_or_404(Sancion.objects.select_related("jugador"), pk=pk)
    if sancion.estado == "ANULADA" or (accion == "resolver" and sancion.estado != "REGISTRADA"):
        raise Http404
    clases = {"corregir": SancionCorreccionForm, "resolver": SancionResolucionForm, "anular": SancionAnulacionForm}
    inicial = {"revision": sancion.revision}
    if corregir:
        inicial.update(jugador=sancion.jugador, fecha=sancion.fecha, motivo=sancion.motivo, resolucion=sancion.resolucion)
    form = clases[accion](request.POST or None, initial=inicial)
    if corregir and sancion.estado == "RESUELTA":
        form.fields["resolucion"].required = True
        form.fields["resolucion"].help_text = "Obligatoria en un expediente resuelto. La corrección conserva su estado."
    if request.method == "POST" and form.is_valid():
        operacion = {"corregir": services.corregir_sancion, "resolver": services.resolver_sancion, "anular": services.anular_sancion}[accion]
        try:
            operacion(usuario=request.user, sancion_id=pk, **form.cleaned_data)
        except ValidationError as error:
            _error_formulario(form, error)
        else:
            messages.success(request, "Cambio registrado en la bitácora privada.")
            return redirect("institucional:sancion_detalle", pk=pk)
    titulos = {"corregir": "Corregir expediente", "resolver": "Resolver expediente", "anular": "Anular expediente"}
    botones = {"corregir": "Guardar corrección", "resolver": "Resolver expediente", "anular": "Anular expediente"}
    return render(request, "institucional/formulario.html", {
        "form": form, "titulo": titulos[accion], "texto_boton": botones[accion], "expediente": sancion,
        "resolucion_opcional": corregir and sancion.estado == "REGISTRADA",
        "volver_url": reverse("institucional:sancion_detalle", args=[pk]),
        "volver_texto": "Cancelar y volver al expediente",
    })
