"""Operaciones autorizadas y atómicas del área institucional."""

from functools import wraps
from time import sleep
from uuid import uuid4

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, OperationalError, connection, transaction
from django.db.models import F, Max
from django.utils import timezone

from usuarios.services import registrar_auditoria

from .disciplina import jugadores_elegibles
from .models import Acta, CorrelativoActa, CorrelativoNormativa, DocumentoNormativo, EventoDisciplinario, Sancion, VersionActa, VersionDocumentoNormativo
from .permisos import (
    GRUPO_MIEMBROS, puede_gestionar_miembros, puede_gestionar_normativa,
    puede_publicar_normativa,
    puede_gestionar_actas, puede_publicar_actas,
    puede_consultar_sanciones, puede_corregir_sanciones,
    puede_registrar_sanciones, puede_resolver_sanciones,
)
from .validators import validar_fecha_registro, validar_pdf


def exigir(condicion):
    if not condicion:
        raise PermissionDenied


MINIMO_TEXTO_DISCIPLINARIO = 10


def _validar_texto_sancion(valor, etiqueta, obligatorio=True):
    texto = (valor or "").strip()
    if obligatorio and len(texto) < MINIMO_TEXTO_DISCIPLINARIO:
        raise ValidationError(f"{etiqueta} debe contener al menos {MINIMO_TEXTO_DISCIPLINARIO} caracteres.")
    if not obligatorio and texto and len(texto) < MINIMO_TEXTO_DISCIPLINARIO:
        raise ValidationError(f"{etiqueta} debe contener al menos {MINIMO_TEXTO_DISCIPLINARIO} caracteres.")
    return texto


def verificar_adjunto(version, obligatorio=False):
    if not version.archivo:
        if obligatorio:
            raise ValidationError("Adjunta el PDF antes de publicar.")
        return
    try:
        with version.archivo.open("rb") as archivo:
            datos = validar_pdf(archivo)
    except FileNotFoundError as error:
        raise ValidationError("El PDF no está disponible. Vuelve a adjuntarlo en el borrador.") from error
    if datos["sha256"] != version.archivo_sha256:
        raise ValidationError("El PDF cambió desde su registro. Vuelve a adjuntarlo en el borrador.")


def _foto_version(version):
    """Sólo metadatos: los textos de las actas permanecen en sus versiones."""
    campos = ("estado", "archivo_sha256", "archivo_tamano", "numero", "publicado_por_id")
    datos = {campo: getattr(version, campo) for campo in campos}
    if isinstance(version, VersionActa):
        datos["acta_id"] = version.acta_id
        campos = ("fecha_reunion", "publicado_en")
    else:
        datos["documento_id"] = version.documento_id
        campos = ("titulo", "motivo_cambio", "archivo_nombre", "version", "visibilidad", "fecha_documento", "vigente_desde", "publicado_en")
    for campo in campos:
        valor = getattr(version, campo)
        datos[campo] = valor.isoformat() if hasattr(valor, "isoformat") else valor
    return datos


def _detalle_version(version, antes=None, campos_modificados=None):
    despues = _foto_version(version)
    antes = antes or {}
    if campos_modificados is None:
        campos_modificados = [campo for campo, valor in despues.items() if antes.get(campo) != valor]
    return {"version_id": version.pk, "campos_modificados": sorted(set(campos_modificados)),
            "antes": antes, "despues": despues}


def _guardar_version(version, archivo, usuario, accion, antes=None, campos_modificados=None):
    """Si falla la escritura en BD o la auditoría, descarta sólo el archivo nuevo."""
    nuevo = None
    anterior = version.archivo.name if version.archivo else None
    try:
        if archivo:
            datos = validar_pdf(archivo)
            version.archivo_nombre = datos["nombre"]
            version.archivo_sha256 = datos["sha256"]
            version.archivo_tamano = datos["tamano"]
        version.full_clean(exclude=["archivo"])
        if archivo:
            version.archivo.save(datos["nombre"], archivo, save=False)
            nuevo = version.archivo.name
        version.save()
        detalle = _detalle_version(version, antes, campos_modificados)
        if archivo:
            detalle["campos_modificados"] = sorted(set(detalle["campos_modificados"]) | {"archivo"})
        registrar_auditoria(
            usuario=usuario, accion=accion, entidad=version._meta.object_name,
            entidad_id=version.pk, detalle=detalle,
        )
    except Exception:
        if nuevo:
            version.archivo.storage.delete(nuevo)
        raise
    if nuevo and anterior and anterior != nuevo:
        if isinstance(version, VersionActa):
            _liberar_pdf_acta(version, anterior)
        else:
            _liberar_pdf_normativa(version, anterior)
    return version


CAMPOS_NORMATIVA = ("titulo", "visibilidad", "fecha_documento", "vigente_desde")


def codigo_referencial_normativa():
    return f"NOR-{CorrelativoNormativa.objects.get(pk=1).ultimo + 1:03d}"


def _datos_normativa(datos, visibilidad):
    return {
        "titulo": datos["titulo"].strip(), "visibilidad": datos.get("visibilidad", visibilidad),
        "fecha_documento": datos["fecha_documento"], "vigente_desde": datos["vigente_desde"],
        "motivo_cambio": datos.get("motivo_cambio", "").replace("\r\n", "\n").strip(),
    }


def crear_documento(*, usuario, tipo, datos, archivo=None, codigo=None):
    exigir(puede_gestionar_normativa(usuario))
    with transaction.atomic():
        CorrelativoNormativa.objects.filter(pk=1).update(ultimo=F("ultimo") + 1)
        numero = CorrelativoNormativa.objects.get(pk=1).ultimo
        documento = DocumentoNormativo(codigo=f"NOR-{numero:03d}", tipo=tipo, creado_por=usuario)
        documento.full_clean()
        documento.save()
        version = VersionDocumentoNormativo(documento=documento, numero=1, version="1", creada_por=usuario,
                                            **_datos_normativa(datos, VersionDocumentoNormativo.Visibilidad.INTERNO))
        return _guardar_version(version, archivo, usuario, "NORMATIVA_BORRADOR_CREADO")


def _vigente_normativa(documento_id):
    return VersionDocumentoNormativo.objects.filter(documento_id=documento_id, estado="VIGENTE").first()


def _cambia_normativa(version, vigente):
    return any(getattr(version, campo) != getattr(vigente, campo) for campo in CAMPOS_NORMATIVA)


def _liberar_pdf_normativa(version, nombre):
    def limpiar():
        if nombre and not VersionDocumentoNormativo.objects.filter(archivo=nombre).exists():
            version.archivo.storage.delete(nombre)
    transaction.on_commit(limpiar)


def nueva_version_documento(*, usuario, documento_id, datos, archivo=None, conservar_pdf=False, origen_id=None):
    exigir(puede_gestionar_normativa(usuario))
    with transaction.atomic():
        DocumentoNormativo.objects.filter(pk=documento_id).update(codigo=F("codigo"))
        versiones = VersionDocumentoNormativo.objects.filter(documento_id=documento_id)
        if versiones.filter(estado="BORRADOR").exists():
            raise ValidationError("Primero termina el borrador existente.")
        vigente = _vigente_normativa(documento_id)
        if not vigente or (origen_id is not None and str(vigente.pk) != str(origen_id)):
            raise ValidationError("Consulta la versión vigente antes de preparar la actualización.")
        numero = versiones.aggregate(n=Max("numero"))["n"] + 1
        version = VersionDocumentoNormativo(documento_id=documento_id, numero=numero, version=str(numero),
                                            creada_por=usuario, **_datos_normativa(datos, vigente.visibilidad))
        if len(version.motivo_cambio.strip()) < 10:
            raise ValidationError({"motivo_cambio": "Justifica la nueva versión con al menos 10 caracteres."})
        if not archivo and not _cambia_normativa(version, vigente):
            raise ValidationError("Modifica un dato del documento o adjunta otro PDF.")
        if conservar_pdf:
            _conservar_pdf(version, vigente, archivo)
        return _guardar_version(version, archivo, usuario, "NORMATIVA_BORRADOR_CREADO")


def _borrador_normativa(version_id, revision=None):
    borradores = VersionDocumentoNormativo.objects.filter(pk=version_id, estado="BORRADOR")
    if not borradores.update(numero=F("numero")):
        raise ValidationError("El borrador ya no está disponible.")
    version = borradores.get()
    if revision and revision != version.actualizada_en.isoformat():
        raise ValidationError("El borrador cambió. Revisa la información actual antes de confirmar.")
    return version


def editar_documento(*, usuario, version_id, datos=None, archivo=None, quitar_pdf=False, conservar_pdf=False, revision=None):
    exigir(puede_gestionar_normativa(usuario))
    with transaction.atomic():
        version = _borrador_normativa(version_id, revision)
        antes = _foto_version(version)
        anterior = version.archivo.name
        cambios = []
        if datos is not None:
            for campo, valor in _datos_normativa(datos, version.visibilidad).items():
                if valor != getattr(version, campo):
                    setattr(version, campo, valor)
                    cambios.append(campo)
        if version.numero > 1 and len(version.motivo_cambio.strip()) < 10:
            raise ValidationError({"motivo_cambio": "La nueva versión requiere una justificación de al menos 10 caracteres."})
        if sum(map(bool, (archivo, quitar_pdf, conservar_pdf))) > 1:
            raise ValidationError("Elige una sola acción para el documento PDF.")
        vigente = _vigente_normativa(version.documento_id)
        if conservar_pdf:
            _conservar_pdf(version, vigente, archivo)
        elif quitar_pdf:
            version.archivo = version.archivo_nombre = version.archivo_sha256 = ""
            version.archivo_tamano = 0
        elif not archivo and "visibilidad" in cambios and anterior and vigente and vigente.archivo.name == anterior:
            raise ValidationError("Confirma que el PDF vigente es adecuado para la nueva visibilidad o reemplázalo.")
        if version.archivo.name != anterior:
            cambios.append("archivo")
        if not archivo and not cambios:
            return version
        resultado = _guardar_version(version, archivo, usuario, "NORMATIVA_BORRADOR_MODIFICADO", antes, cambios)
        if anterior and (conservar_pdf or quitar_pdf):
            _liberar_pdf_normativa(version, anterior)
        return resultado


def descartar_documento(*, usuario, version_id, revision=None):
    exigir(puede_gestionar_normativa(usuario))
    with transaction.atomic():
        version = _borrador_normativa(version_id, revision)
        registrar_auditoria(usuario=usuario, accion="NORMATIVA_BORRADOR_DESCARTADO", entidad="VersionDocumentoNormativo",
                            entidad_id=version.pk, detalle=_detalle_version(version))
        VersionDocumentoNormativo.objects.filter(pk=version.pk, estado="BORRADOR").delete()
        _liberar_pdf_normativa(version, version.archivo.name)


def validar_publicacion_normativa(version):
    errores = []
    try:
        verificar_adjunto(version, obligatorio=True)
    except ValidationError as error:
        errores.extend(error.messages if version.archivo else ["Falta adjuntar el PDF obligatorio para publicar."])
    if version.vigente_desde > timezone.localdate():
        errores.append(f"Podrás publicar desde el {version.vigente_desde:%d/%m/%Y}.")
    try:
        version.clean()
    except ValidationError as error:
        errores.extend(error.messages)
    vigente = _vigente_normativa(version.documento_id)
    if vigente and len(version.motivo_cambio.strip()) < 10:
        errores.append("La nueva versión requiere una justificación de al menos 10 caracteres.")
    if vigente and not _cambia_normativa(version, vigente) and version.archivo.name == vigente.archivo.name:
        errores.append("Modifica un dato o reemplaza el PDF antes de publicar.")
    if errores:
        raise ValidationError(errores)


def publicar_documento(*, usuario, version_id, revision=None):
    exigir(puede_publicar_normativa(usuario))
    with transaction.atomic():
        version = _borrador_normativa(version_id, revision)
        validar_publicacion_normativa(version)
        return _publicar_normativa(version, usuario)


def _publicar_normativa(version, usuario):
    antes = _foto_version(version)
    for vigente in version.documento.versiones.filter(estado=version.Estado.VIGENTE):
        antes_vigente = _foto_version(vigente)
        vigente.estado = version.Estado.HISTORICA
        vigente.save(update_fields=["estado", "actualizada_en"])
        detalle = _detalle_version(vigente, antes_vigente, ["estado"])
        detalle["reemplazada_por"] = version.pk
        registrar_auditoria(usuario=usuario, accion="NORMATIVA_VIGENCIA_FINALIZADA",
                            entidad="VersionDocumentoNormativo", entidad_id=vigente.pk,
                            detalle=detalle)
    version.estado = version.Estado.VIGENTE
    version.publicado_por = usuario
    version.publicado_en = timezone.now()
    version.full_clean()
    version.save()
    registrar_auditoria(usuario=usuario, accion="NORMATIVA_PUBLICADA", entidad="VersionDocumentoNormativo",
                        entidad_id=version.pk, detalle=_detalle_version(version, antes, ["estado", "publicado_por", "publicado_en"]))
    return version


@transaction.atomic
def autorizar_miembro(*, usuario, destinatario, autorizar, motivo):
    from django.contrib.auth.models import Group

    exigir(puede_gestionar_miembros(usuario))
    if not motivo.strip():
        raise ValidationError("Registra el motivo de la autorización o revocación.")
    if autorizar and not destinatario.is_active:
        raise ValidationError("La cuenta debe estar activa antes de autorizarla.")
    grupo = Group.objects.get(name=GRUPO_MIEMBROS)
    antes = destinatario.groups.filter(pk=grupo.pk).exists()
    if antes == autorizar:
        raise ValidationError("La cuenta ya tiene ese estado de autorización.")
    if autorizar:
        destinatario.groups.add(grupo)
    else:
        destinatario.groups.remove(grupo)
    registrar_auditoria(usuario=usuario, accion="MIEMBRO_AUTORIZADO" if autorizar else "MIEMBRO_REVOCADO",
                        entidad="Usuario", entidad_id=destinatario.pk,
                        detalle={"grupo": GRUPO_MIEMBROS, "antes": antes, "despues": autorizar, "motivo": motivo})


CAMPOS_ACTA = ("titulo", "fecha_reunion", "acuerdos")


def numero_referencial_acta():
    return f"ACT-{CorrelativoActa.objects.get(pk=1).ultimo + 1:03d}"


def _liberar_pdf_acta(version, nombre):
    def limpiar():
        if nombre and not VersionActa.objects.filter(archivo=nombre).exists():
            version.archivo.storage.delete(nombre)
    transaction.on_commit(limpiar)


def _valor_acta(valor):
    return valor.replace("\r\n", "\n").strip() if isinstance(valor, str) else valor


def _contenido_acta(datos):
    contenido = {campo: _valor_acta(datos[campo]) for campo in (*CAMPOS_ACTA, "motivo_cambio")}
    if len(contenido["acuerdos"]) < 10:
        raise ValidationError({"acuerdos": "Escribe al menos 10 caracteres en los acuerdos."})
    return contenido


def crear_acta(*, usuario, datos, archivo=None, codigo=None):
    exigir(puede_gestionar_actas(usuario))
    # Primero escribir: SQLite serializa las reservas sin promocionar un bloqueo de lectura.
    with transaction.atomic():
        CorrelativoActa.objects.filter(pk=1).update(ultimo=F("ultimo") + 1)
        numero = CorrelativoActa.objects.get(pk=1).ultimo
        acta = Acta.objects.create(codigo=f"ACT-{numero:03d}", creado_por=usuario)
        version = VersionActa(acta=acta, numero=1, creada_por=usuario, **_contenido_acta(datos))
        return _guardar_version(version, archivo, usuario, "ACTA_BORRADOR_CREADO")


def _contenido_distinto(version, anterior):
    return any(_valor_acta(getattr(version, campo)) != _valor_acta(getattr(anterior, campo)) for campo in CAMPOS_ACTA)


def _vigente(acta_id):
    return VersionActa.objects.filter(acta_id=acta_id, estado=VersionActa.Estado.PUBLICADA).first()


def nueva_version_acta(*, usuario, acta_id, datos, archivo=None, conservar_pdf=False, origen_id=None):
    exigir(puede_gestionar_actas(usuario))
    with transaction.atomic():
        # También serializa la creación de dos correcciones sobre SQLite.
        Acta.objects.filter(pk=acta_id).update(codigo=F("codigo"))
        if VersionActa.objects.filter(acta_id=acta_id, estado=VersionActa.Estado.BORRADOR).exists():
            raise ValidationError("Primero termina el borrador existente.")
        anterior = _vigente(acta_id)
        if not anterior:
            raise ValidationError("La corrección requiere una versión publicada.")
        if origen_id is not None and str(anterior.pk) != str(origen_id):
            raise ValidationError("Se publicó otra versión mientras preparabas la corrección. Vuelve al acta y revisa la última versión finalizada.")
        version = VersionActa(acta_id=acta_id, numero=anterior.numero + 1, creada_por=usuario, **_contenido_acta(datos))
        if len(version.motivo_cambio.strip()) < 10:
            raise ValidationError({"motivo_cambio": "Justifica la corrección con al menos 10 caracteres."})
        if not archivo and not _contenido_distinto(version, anterior):
            raise ValidationError("Modifica el contenido o adjunta otro PDF. La justificación por sí sola no cambia el acta.")
        if conservar_pdf:
            _conservar_pdf(version, anterior, archivo)
        return _guardar_version(version, archivo, usuario, "ACTA_BORRADOR_CREADO")


def _conservar_pdf(version, anterior, archivo):
    if archivo or not anterior or not anterior.archivo:
        raise ValidationError("Selecciona un único documento disponible para la corrección.")
    verificar_adjunto(anterior, obligatorio=True)
    for campo in ("archivo", "archivo_nombre", "archivo_sha256", "archivo_tamano"):
        setattr(version, campo, getattr(anterior, campo))


def _bloquear_borrador(version_id):
    borradores = VersionActa.objects.filter(pk=version_id, estado=VersionActa.Estado.BORRADOR)
    if not borradores.update(numero=F("numero")):
        raise ValidationError("Este borrador ya no está disponible. Consulta la versión finalizada.")
    return borradores.get()


def editar_acta(*, usuario, version_id, datos=None, archivo=None, quitar_pdf=False, conservar_pdf=False):
    exigir(puede_gestionar_actas(usuario))
    with transaction.atomic():
        version = _bloquear_borrador(version_id)
        antes = _foto_version(version)
        anterior = version.archivo.name
        modificados = []
        if datos is not None:
            for campo, valor in _contenido_acta(datos).items():
                if valor != _valor_acta(getattr(version, campo)):
                    setattr(version, campo, valor)
                    modificados.append(campo)
        if version.numero > 1 and len(version.motivo_cambio.strip()) < 10:
            raise ValidationError({"motivo_cambio": "Justifica la corrección con al menos 10 caracteres."})
        if sum(map(bool, (archivo, quitar_pdf, conservar_pdf))) > 1:
            raise ValidationError("Elige una sola acción para el PDF.")
        if quitar_pdf and anterior:
            version.archivo = version.archivo_nombre = version.archivo_sha256 = ""
            version.archivo_tamano = 0
        if conservar_pdf:
            if version.numero == 1:
                raise ValidationError("Solo una corrección puede conservar el PDF publicado.")
            _conservar_pdf(version, _vigente(version.acta_id), archivo)
        if anterior != version.archivo.name:
            modificados.append("archivo")
        if not archivo and not modificados:
            return version
        resultado = _guardar_version(version, archivo, usuario, "ACTA_BORRADOR_MODIFICADO", antes, modificados)
        if anterior and (quitar_pdf or conservar_pdf):
            _liberar_pdf_acta(version, anterior)
        return resultado


def validar_publicacion_acta(version):
    if len(version.acuerdos.strip()) < 10:
        raise ValidationError({"acuerdos": "Escribe al menos 10 caracteres en los acuerdos."})
    if not version.archivo:
        raise ValidationError("Debes adjuntar un PDF antes de publicar")
    verificar_adjunto(version)
    if version.numero > 1:
        anterior = _vigente(version.acta_id)
        if len(version.motivo_cambio.strip()) < 10:
            raise ValidationError("Justifica la corrección con al menos 10 caracteres.")
        if anterior and not _contenido_distinto(version, anterior) and anterior.archivo.name == version.archivo.name:
            raise ValidationError("La corrección requiere un cambio de contenido o el reemplazo del PDF.")


def publicar_acta(*, usuario, version_id):
    exigir(puede_publicar_actas(usuario))
    with transaction.atomic():
        version = _bloquear_borrador(version_id)
        validar_publicacion_acta(version)
        antes = _foto_version(version)
        version.estado = version.Estado.PUBLICADA
        version.publicado_en = timezone.now()
        version.publicado_por = usuario
        version.full_clean()
        version.save()
        registrar_auditoria(usuario=usuario, accion="ACTA_PUBLICADA", entidad="VersionActa", entidad_id=version.pk,
                            detalle=_detalle_version(version, antes, ["estado", "publicado_por", "publicado_en"]))
        return version


def descartar_acta(*, usuario, version_id):
    exigir(puede_gestionar_actas(usuario))
    with transaction.atomic():
        version = _bloquear_borrador(version_id)
        registrar_auditoria(usuario=usuario, accion="ACTA_BORRADOR_DESCARTADO", entidad="VersionActa",
                            entidad_id=version.pk, detalle=_detalle_version(version, campos_modificados=[]))
        VersionActa.objects.filter(pk=version.pk, estado=VersionActa.Estado.BORRADOR).delete()
        _liberar_pdf_acta(version, version.archivo.name)
        return version


def _foto_sancion(sancion):
    return {"jugador_id": sancion.jugador_id, "jugador": str(sancion.jugador),
            "fecha": sancion.fecha.isoformat(), "categoria_motivo": sancion.categoria_motivo,
            "motivo": sancion.motivo, "resolucion": sancion.resolucion, "estado": sancion.estado,
            "decision_anulacion": sancion.decision_anulacion, "revision": sancion.revision}


def _evento_privado(sancion, usuario, accion, *, antes=None, justificacion=""):
    # Nunca enviar contenido ni referencias de expedientes a la auditoría general.
    return EventoDisciplinario.objects.create(
        sancion=sancion, actor=usuario, accion=accion, justificacion=justificacion,
        antes=antes or {}, despues=_foto_sancion(sancion) if accion != "CONSULTADA" else {},
    )


def _reintentar_bloqueo_sqlite(operacion):
    @wraps(operacion)
    def ejecutar(*args, **kwargs):
        for intento in range(6):
            try:
                return operacion(*args, **kwargs)
            except OperationalError as error:
                if connection.vendor != "sqlite" or "locked" not in str(error).lower():
                    raise
                if intento == 5:
                    raise ValidationError("Hay otra operación en curso. Vuelve a enviar este formulario.") from error
                sleep(0.025 * (2 ** intento))
    return ejecutar


def _validar_categoria_motivo(categoria_motivo):
    categoria = str(categoria_motivo or "").strip()
    if categoria not in dict(Sancion.CategoriaMotivo.choices):
        raise ValidationError({"categoria_motivo": "Selecciona una categoría válida para el motivo de la sanción."})
    return categoria


@_reintentar_bloqueo_sqlite
def obtener_sancion_con_reintento(*, pk):
    """Obtiene una sanción reintentando si SQLite mantiene la tabla bloqueada."""
    return Sancion.objects.select_related("jugador").get(pk=pk)

def registrar_sancion(**datos):
    sancion, _ = registrar_sancion_con_resultado(**datos)
    return sancion


@_reintentar_bloqueo_sqlite
def registrar_sancion_con_resultado(*, usuario, jugador, fecha, categoria_motivo, motivo, clave_envio=None, confirmar=False):
    exigir(puede_registrar_sanciones(usuario))
    categoria_motivo = _validar_categoria_motivo(categoria_motivo)
    motivo = _validar_texto_sancion(motivo, "La descripción del incidente")
    fecha = Sancion._meta.get_field("fecha").clean(fecha, None)
    validar_fecha_registro(fecha, "fecha")
    clave = clave_envio or uuid4()
    with transaction.atomic():
        # La primera operación es una escritura. SQLite serializa escritores;
        # en PostgreSQL el bloqueo por jugador ordena los incidentes distintos.
        try:
            with transaction.atomic():
                sancion = Sancion.objects.create(clave_envio=clave, jugador=jugador, fecha=fecha,
                    categoria_motivo=categoria_motivo, motivo=motivo, creada_por=usuario, actualizada_por=usuario)
        except IntegrityError:
            anterior = Sancion.objects.filter(clave_envio=clave, creada_por=usuario).first()
            if anterior is None:
                raise ValidationError("No se pudo registrar este envío. Abre un formulario nuevo.")
            original = anterior.eventos.get(accion="REGISTRADA").despues
            if (original["jugador_id"], original["fecha"], original.get("categoria_motivo", ""), original["motivo"]) != (jugador.pk, fecha.isoformat(), categoria_motivo, motivo):
                raise ValidationError("El envío ya fue utilizado para otros datos. Abre un formulario nuevo.")
            return anterior, False
        elegible = jugadores_elegibles().select_for_update(no_key=True).filter(pk=jugador.pk).first()
        if not elegible:
            raise ValidationError({"jugador": "Selecciona un jugador con pertenencia acreditada al club."})
        if elegible.fecha_ingreso and fecha < elegible.fecha_ingreso:
            raise ValidationError({"fecha": "El incidente es anterior a la fecha de ingreso registrada."})
        if not confirmar and Sancion.objects.filter(jugador=jugador, fecha=fecha).exclude(
            pk=sancion.pk).exclude(estado=Sancion.Estado.ANULADA).exists():
            raise ValidationError({"confirmar": "Ya existe un expediente sin anular para este jugador y fecha. Confirma si corresponde a un incidente diferente."})
        _evento_privado(sancion, usuario, "REGISTRADA")
        return sancion, True


def _sancion_actual(sancion_id, revision):
    sancion = Sancion.objects.select_for_update().select_related("jugador").get(pk=sancion_id)
    if sancion.revision != revision:
        raise ValidationError("El expediente cambió desde que abriste el formulario. Actualiza antes de continuar.")
    if sancion.estado == Sancion.Estado.ANULADA:
        raise ValidationError("El expediente anulado se conserva sin nuevas modificaciones.")
    return sancion


def _guardar_sancion(sancion, usuario, accion, antes, justificacion=""):
    revision = sancion.revision
    sancion.revision += 1
    sancion.actualizada_por = usuario
    sancion.actualizada_en = timezone.now()
    sancion.full_clean()
    if accion == "CORREGIDA":
        validar_fecha_registro(sancion.fecha, "fecha")
    campos = ("anulada_en", "anulada_por_id", "decision_anulacion", "fecha", "categoria_motivo", "motivo", "resolucion", "estado", "resuelta_por_id", "resuelta_en", "revision", "actualizada_por_id", "actualizada_en")
    # La comparación de revisión también evita escrituras obsoletas en SQLite,
    # donde select_for_update no proporciona un bloqueo de fila.
    actualizadas = Sancion.objects.filter(pk=sancion.pk, revision=revision).update(**{campo: getattr(sancion, campo) for campo in campos})
    if actualizadas != 1:
        raise ValidationError("Otro integrante modificó el expediente. Actualiza antes de continuar.")
    _evento_privado(sancion, usuario, accion, antes=antes, justificacion=justificacion)
    return sancion


def _rectificar_texto(anterior, nuevo):
    # Los textarea convierten saltos LF a CRLF al enviar el formulario.
    def comparable(texto):
        return texto.replace("\r\n", "\n").replace("\r", "\n").strip()
    return anterior if comparable(anterior) == comparable(nuevo) else nuevo


@_reintentar_bloqueo_sqlite
@transaction.atomic
def corregir_sancion(*, usuario, sancion_id, revision, fecha, motivo, justificacion, jugador=None, resolucion=None, categoria_motivo=None):
    exigir(puede_corregir_sanciones(usuario))
    justificacion = _validar_texto_sancion(justificacion, "La justificación")
    motivo = _validar_texto_sancion(motivo, "La descripción del incidente")
    sancion = _sancion_actual(sancion_id, revision)
    categoria_motivo = sancion.categoria_motivo if categoria_motivo is None else _validar_categoria_motivo(categoria_motivo)
    if jugador is not None and jugador.pk != sancion.jugador_id:
        raise ValidationError("El jugador queda fijo después del registro.")
    antes = _foto_sancion(sancion)
    if sancion.estado == Sancion.Estado.REGISTRADA:
        if resolucion:
            raise ValidationError("Usa Resolver expediente para registrar la resolución.")
    else:
        sancion.resolucion = _rectificar_texto(sancion.resolucion, _validar_texto_sancion(resolucion, "La resolución"))
    fecha = Sancion._meta.get_field("fecha").clean(fecha, sancion)
    if fecha != sancion.fecha and sancion.jugador.fecha_ingreso and fecha < sancion.jugador.fecha_ingreso:
        raise ValidationError({"fecha": "El incidente es anterior a la fecha de ingreso registrada."})
    sancion.fecha = fecha
    sancion.categoria_motivo = categoria_motivo
    sancion.motivo = _rectificar_texto(sancion.motivo, motivo)
    if antes == _foto_sancion(sancion):
        raise ValidationError("Modifica al menos un dato del expediente antes de guardar la corrección.")
    return _guardar_sancion(sancion, usuario, "CORREGIDA", antes, justificacion)


@_reintentar_bloqueo_sqlite
@transaction.atomic
def resolver_sancion(*, usuario, sancion_id, revision, resolucion):
    exigir(puede_resolver_sanciones(usuario))
    resolucion = _validar_texto_sancion(resolucion, "La resolución")
    sancion = _sancion_actual(sancion_id, revision)
    if sancion.estado != Sancion.Estado.REGISTRADA:
        raise ValidationError("Sólo se puede resolver un expediente registrado.")
    antes = _foto_sancion(sancion)
    sancion.estado, sancion.resolucion = Sancion.Estado.RESUELTA, resolucion
    sancion.resuelta_por, sancion.resuelta_en = usuario, timezone.now()
    return _guardar_sancion(sancion, usuario, "RESUELTA", antes)


@_reintentar_bloqueo_sqlite
@transaction.atomic
def anular_sancion(*, usuario, sancion_id, revision, justificacion):
    exigir(puede_resolver_sanciones(usuario))
    justificacion = _validar_texto_sancion(justificacion, "La justificación")
    sancion = _sancion_actual(sancion_id, revision)
    antes = _foto_sancion(sancion)
    sancion.estado, sancion.decision_anulacion = Sancion.Estado.ANULADA, "Expediente anulado"
    sancion.anulada_por, sancion.anulada_en = usuario, timezone.now()
    return _guardar_sancion(sancion, usuario, "ANULADA", antes, justificacion)


def consultar_sancion(*, usuario, sancion_id):
    exigir(puede_consultar_sanciones(usuario))
    return Sancion.objects.select_related("jugador", "creada_por", "actualizada_por", "resuelta_por").get(pk=sancion_id)
