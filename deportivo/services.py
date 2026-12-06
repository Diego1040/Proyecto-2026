"""Regla de negocio de la asistencia"""

from datetime import datetime, time, timedelta
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone
from django.db.models import Q
from usuarios.models import (AlertaSalud, Categoria, CategoriaAlertaSalud, SubcategoriaAlertaSalud, TemporalidadAlertaSalud, SUBCATEGORIAS_SALUD_POR_CATEGORIA)
from .models import Entrenamiento, Evento
from .permisos import categorias_propias, categorias_visibles, es_entrenador
from usuarios.models import ApoderadoJugador, Jugador
from usuarios.services import registrar_auditoria

from finanzas.services import (
    jugador_bloqueado_por_morosidad,
    obtener_resumen_morosidad,
)

from .models import Asistencia, Nomina, NominaJugador, ReporteLesion
from .permisos import es_administracion


PLAZO_EDICION_HORAS = 48

def es_entrenamiento_antiguo(entrenamiento, ahora=None):
    """True si ya paso el plazo para que el entrenador edite."""
    if ahora is None:
        ahora = timezone.localtime()

    fin_del_dia = timezone.make_aware(datetime.combine(entrenamiento.fecha, time.max))
    return ahora > fin_del_dia + timedelta(hours=PLAZO_EDICION_HORAS)

def es_entrenamiento_futuro(entrenamiento, hoy=None):
    return entrenamiento.fecha > (hoy or timezone.localdate())


def entrenamiento_terminado(entrenamiento, ahora=None):
    """
    True si el entrenamiento ya terminó (fecha + hora de inicio + duración).
    Ej.: uno de hoy a las 10:00 por 90 min ya terminó a las 20:00.
    """
    ahora = ahora or timezone.localtime()
    hoy = timezone.localdate(ahora)
    if entrenamiento.fecha != hoy:
        return entrenamiento.fecha < hoy
    if entrenamiento.hora_inicio is None:
        return False
    fin = timezone.make_aware(
        datetime.combine(entrenamiento.fecha, entrenamiento.hora_inicio)
    ) + timedelta(minutes=entrenamiento.duracion or 0)
    return ahora >= fin


def categorias_con_jugadores(categorias, fecha=None):
    """Sin fecha, ofrecer también categorías con un retorno previsto para poder planificar."""
    jugadores = (jugadores_activos_en(fecha) if fecha else Jugador.objects.filter(
        Q(estado=Jugador.Estado.ACTIVO) | Q(estado=Jugador.Estado.INACTIVO,
          periodos_inactividad__cancelado=False, periodos_inactividad__iniciado=True,
          periodos_inactividad__fecha_reactivacion__isnull=True, periodos_inactividad__fecha_prevista__isnull=False)))
    return set(
        jugadores.filter(categoria_actual__in=categorias)
        .values_list("categoria_actual_id", flat=True)
        .distinct()
    )

def puede_modificar(usuario, entrenamiento):
    """El entrenador edita dentro del plazo; Administracion siempre puede."""
    if es_entrenamiento_futuro(entrenamiento):
        return False
    if es_administracion(usuario):
        return True
    return not es_entrenamiento_antiguo(entrenamiento)

def jugadores_activos_en(fecha):
    from usuarios.inactividad import jugadores_operativos
    from usuarios.models import PeriodoInactividad
    periodos = PeriodoInactividad.objects.filter(cancelado=False)
    cubiertos = periodos.filter(fecha_inicio__lte=fecha).filter(
        Q(fecha_reactivacion__gt=fecha) | Q(fecha_reactivacion__isnull=True, fecha_prevista__gt=fecha)
        | Q(fecha_reactivacion__isnull=True, fecha_prevista__isnull=True))
    con_retorno = periodos.filter(iniciado=True, fecha_reactivacion__isnull=True, fecha_prevista__lte=fecha)
    return jugadores_operativos().filter(Q(estado=Jugador.Estado.ACTIVO) |
        Q(pk__in=con_retorno.values("jugador_id"))).exclude(pk__in=cubiertos.values("jugador_id"))


def jugadores_del_entrenamiento(entrenamiento):
    """Jugadores activos de la categoría y los que ya tienen asistencia en la sesión."""
    return (
        Jugador.objects.filter(
            Q(categoria_actual=entrenamiento.categoria, pk__in=jugadores_activos_en(entrenamiento.fecha))
            | Q(asistencias__entrenamiento=entrenamiento)
        )
        .distinct()
        .order_by("nombres", "apellidos")
    )

def datos_de_cuidado(jugadores):
    jugadores = list(jugadores)
    ids = [j.pk for j in jugadores]
    vencidas = {
        (r.jugador_id, r.get_tipo_display(), _descripcion_alerta_lesion(r))
        for r in ReporteLesion.objects.filter(
            jugador_id__in=ids,
            estado=ReporteLesion.Estado.VALIDADO,
            fecha_fin__lt=timezone.localdate(),
        )
    }
    alertas = {}
    for alerta in AlertaSalud.objects.filter(jugador_id__in=ids, activa=True).order_by("created_at"):
        if (alerta.jugador_id, alerta.tipo, alerta.descripcion) in vencidas:
            continue
        if alerta.subcategoria:
            titulo = alerta.get_subcategoria_display()
        elif alerta.categoria:
            titulo = alerta.get_categoria_display()
        else:
            titulo = alerta.tipo
        alertas.setdefault(alerta.jugador_id, []).append(
            {"titulo": titulo, "detalle": alerta.descripcion}
        )

    vinculos = {}
    for vinculo in (
        ApoderadoJugador.objects.filter(jugador_id__in=ids, activo=True)
        .select_related("apoderado")
        .order_by("-es_principal", "created_at")
    ):
        vinculos.setdefault(vinculo.jugador_id, vinculo)

    datos = {}
    for jugador in jugadores:
        vinculo = vinculos.get(jugador.pk)
        es_menor = jugador.edad is not None and jugador.edad < 18
        if es_menor and vinculo:
            contacto = {
                "nombre": f"{vinculo.apoderado.nombres} {vinculo.apoderado.apellidos}".strip(),
                "telefono": vinculo.apoderado.telefono,
                "relacion": vinculo.parentesco or "Apoderado",
            }
        elif jugador.nombre_contacto_emergencia or jugador.telefono_contacto_emergencia:
            contacto = {
                "nombre": jugador.nombre_contacto_emergencia,
                "telefono": jugador.telefono_contacto_emergencia,
                "relacion": "Contacto de emergencia",
            }
        elif vinculo:
            contacto = {
                "nombre": f"{vinculo.apoderado.nombres} {vinculo.apoderado.apellidos}".strip(),
                "telefono": vinculo.apoderado.telefono,
                "relacion": vinculo.parentesco or "Apoderado",
            }
        else:
            contacto = None
        datos[jugador.pk] = {"alertas": alertas.get(jugador.pk, []), "contacto": contacto}
    return datos


LARGO_MAXIMO_JUSTIFICACION = 200


@transaction.atomic
def registrar_asistencia(*, entrenamiento, usuario, estados, motivo="", justificaciones=None):
    """
    Guarda la asistencia de los jugadores a un entrenamiento.
    
    estados: diccionario {jugador_id: estado}
    justificaciones: diccionario {jugador_id: texto}; obligatorio si el estado es JUSTIFICADO
    """
    justificaciones = justificaciones or {}
    if es_entrenamiento_futuro(entrenamiento):
        raise ValidationError(
            f"Todavía no se puede pasar lista: el entrenamiento es el {entrenamiento.fecha:%d/%m/%Y}."
        )
    if not puede_modificar(usuario, entrenamiento):
        raise ValidationError(f"Pasaron mas de {PLAZO_EDICION_HORAS} horas desde el entrenamiento, Solo los administradores pueden modificar.")

    antiguo = es_entrenamiento_antiguo(entrenamiento)

    if antiguo and not motivo.strip():
        raise ValidationError("Para modificar un entrenamiento antiguo, debe indicar un motivo.")

    validos = set(Asistencia.Estado.values)
    jugadores = {
        j.pk: j for j in jugadores_del_entrenamiento(entrenamiento)
    }
    restricciones_por_jugador = restricciones_vigentes(
        jugadores.values(), hoy=entrenamiento.fecha
    )
    asistencias_existentes = {
        asistencia.jugador_id: asistencia
        for asistencia in Asistencia.objects.filter(
            entrenamiento=entrenamiento, jugador_id__in=jugadores.keys()
        )
    }
    if not jugadores:
        raise ValidationError(
            f"No se puede pasar lista: {entrenamiento.categoria} no tiene jugadores activos."
        )

    # Primero se revisa todo; si algo está mal no se guarda nada.
    a_guardar = []
    for jugador_id, estado in estados.items():
        if estado not in validos:
            raise ValidationError("Estado de asistencia invalido.")

        jugador = jugadores.get(jugador_id)
        if jugador is None:
            continue

        reportes_restriccion = restricciones_por_jugador.get(jugador_id, [])
        asistencia_existente = asistencias_existentes.get(jugador_id)

        if reportes_restriccion and asistencia_existente is not None:
            # Si la restricción fue validada después de la última modificación de
            # esta asistencia, el registro es histórico y se conserva intacto.
            reportes_aplicables = [
                reporte for reporte in reportes_restriccion
                if reporte.revisado_en is not None
                and reporte.revisado_en <= asistencia_existente.modificado_en
            ]
            if not reportes_aplicables:
                continue
            reportes_restriccion = reportes_aplicables

        if reportes_restriccion:
            # La restricción ya era válida al registrar/modificar: no se acepta
            # PRESENTE ni AUSENTE; el estado se fija en JUSTIFICADO.
            estado = Asistencia.Estado.JUSTIFICADO
            justificacion = justificacion_por_restriccion(reportes_restriccion)
        else:
            justificacion = ""
            if estado == Asistencia.Estado.JUSTIFICADO:
                justificacion = " ".join(str(justificaciones.get(jugador_id, "")).split())

        if estado == Asistencia.Estado.JUSTIFICADO:
            if not justificacion:
                raise ValidationError(
                    f"Indica la justificación de {jugador.nombres} {jugador.apellidos}."
                )
            if len(justificacion) > LARGO_MAXIMO_JUSTIFICACION:
                raise ValidationError(
                    f"La justificación puede tener como máximo {LARGO_MAXIMO_JUSTIFICACION} caracteres."
                )
        a_guardar.append((jugador, estado, justificacion))

    guardadas = 0
    for jugador, estado, justificacion in a_guardar:
        Asistencia.objects.update_or_create(
            entrenamiento=entrenamiento,
            jugador=jugador,
            defaults={
                'estado': estado,
                'justificacion': justificacion,
                'registrado_por': usuario,
                'motivo_modificacion': motivo if antiguo else "",
            },
        )

        guardadas += 1

    if antiguo:
        registrar_auditoria(
            usuario=usuario,
            accion="ASISTENCIA_MODIFICADA_FUERA_DE_PLAZO",
            entidad="Entrenamiento",
            entidad_id=entrenamiento.pk,
            detalle={"motivo": motivo.strip(), "jugadores": guardadas},
        )

    return guardadas

def porcentaje_asistencia(presentes, ausentes):
    """
    % de asistencia sin contar las inasistencias justificadas.
    Un jugador con licencia médica no se castiga por esos días.
    None si no hay entrenamientos que contar.
    """
    contables = presentes + ausentes
    return round(presentes * 100 / contables) if contables else None


def resumen_asistencia_mes(jugador, hoy=None):
    """
    Asistencia del jugador en el mes actual (apoderado y jugador adulto).

    Cuenta solo los entrenamientos en que se pasó lista. Las justificadas
    se muestran con su motivo y no bajan el porcentaje (igual que en la nómina).
    """
    if hoy is None:
        hoy = timezone.localdate()

    registros = Asistencia.objects.filter(
        jugador=jugador,
        entrenamiento__fecha__year=hoy.year,
        entrenamiento__fecha__month=hoy.month,
    )

    total = registros.count()
    presentes = registros.filter(estado=Asistencia.Estado.PRESENTE).count()
    justificadas = registros.filter(estado=Asistencia.Estado.JUSTIFICADO).count()
    ausentes = registros.filter(estado=Asistencia.Estado.AUSENTE).count()
    porcentaje = porcentaje_asistencia(presentes, ausentes)

    detalle = [
        {
            "fecha": registro.entrenamiento.fecha,
            "entrenamiento": registro.entrenamiento.nombre,
            "estado": registro.estado,
            "estado_texto": registro.get_estado_display(),
            "justificacion": registro.justificacion,
        }
        for registro in registros.select_related("entrenamiento").order_by("-entrenamiento__fecha")
    ]

    return {
        "total": total,
        "presentes": presentes,
        "ausentes": ausentes,
        "justificadas": justificadas,
        "porcentaje": porcentaje,
        "detalle": detalle,
    }

#HU-06
def responsables_posibles(categoria):
    """Entreadores que tienen una categoria asignada"""
    from django.contrib.auth import get_user_model

    return (
        get_user_model().objects.filter(
            is_active=True,
            groups__name="Entrenador",
            perfil_entrenador__categorias=categoria,
        )
        .distinct()
        .order_by("first_name", "last_name", "rut")
    )

# Reglas de la planificación (HU-06). Se pueden ajustar en settings.py
# sin tocar el código, por ejemplo: AYLLU_DURACION_MAXIMA_ENTRENAMIENTO = 150
DURACION_MINIMA_ENTRENAMIENTO = getattr(settings, "AYLLU_DURACION_MINIMA_ENTRENAMIENTO", 30)
DURACION_MAXIMA_ENTRENAMIENTO = getattr(settings, "AYLLU_DURACION_MAXIMA_ENTRENAMIENTO", 180)
DIAS_MAXIMOS_PLANIFICACION = getattr(settings, "AYLLU_DIAS_MAXIMOS_PLANIFICACION", 365)
LARGO_MAXIMO_NOMBRE_ENTRENAMIENTO = 100
LARGO_MINIMO_OBJETIVO = getattr(settings, "AYLLU_LARGO_MINIMO_OBJETIVO", 5)
LARGO_MAXIMO_OBJETIVO = 500

# Tipos de entrenamiento estandarizados. El club puede ajustarlos en settings.py
# (AYLLU_TIPOS_ENTRENAMIENTO). "Otro" permite escribir uno distinto.
TIPOS_ENTRENAMIENTO = list(getattr(settings, "AYLLU_TIPOS_ENTRENAMIENTO", [
    "Técnico",
    "Táctico",
    "Físico",
    "Fundamentos",
    "Partido de práctica",
    "Preparación de partido",
    "Recuperación",
]))
TIPO_ENTRENAMIENTO_OTRO = "OTRO"


def nombre_desde_tipo(tipo, nombre_otro):
    """
    Devuelve el nombre del entrenamiento según el tipo elegido.
    Con un tipo de la lista, el nombre es ese tipo; con "Otro", el texto escrito.
    Un tipo inventado devuelve "" (y la validación pide elegir uno).
    """
    if tipo in TIPOS_ENTRENAMIENTO:
        return tipo
    if tipo == TIPO_ENTRENAMIENTO_OTRO:
        return (nombre_otro or "").strip()
    return ""


def validar_planificacion(*, categoria, nombre, fecha, hora_inicio, duracion, objetivo, responsable,
                          permitir_pasado=False, excluir_pk=None, por_campo=None):
    """
    Revisa los datos de HU-06 y devuelve la lista de errores.

    - fecha y hora_inicio llegan ya convertidas (date / time) o None si eran inválidas.
    - permitir_pasado: solo Administración puede dejar un entrenamiento en una fecha pasada.
    - excluir_pk: al editar, el propio entrenamiento no cuenta como choque de horario.
    - por_campo: diccionario opcional que se llena con los errores de cada campo,
      para mostrarlos debajo del campo en el formulario.
    """
    errores = []
    hoy = timezone.localdate()

    def agregar(campo, mensaje):
        errores.append(mensaje)
        if por_campo is not None:
            por_campo.setdefault(campo, []).append(mensaje)

    if categoria is None:
        agregar("categoria_id", "Elige una categoría válida.")
    elif excluir_pk is None and not categorias_con_jugadores([categoria], fecha):
        # Sin jugadores activos no habría a quién pasar lista (observación del profe)
        agregar("categoria_id",
            f"{categoria} todavía no tiene jugadores activos. "
            "Planifica cuando la categoría tenga jugadores inscritos."
        )

    if not nombre:
        agregar("tipo", "Elige el tipo de entrenamiento (o escribe uno en «Otro»).")
    elif len(nombre) > LARGO_MAXIMO_NOMBRE_ENTRENAMIENTO:
        agregar("tipo", f"El nombre puede tener como máximo {LARGO_MAXIMO_NOMBRE_ENTRENAMIENTO} caracteres.")

    if not fecha:
        agregar("fecha", "Indica una fecha válida para el entrenamiento.")
    elif fecha < hoy and not permitir_pasado:
        agregar("fecha", "No se puede planificar un entrenamiento en una fecha pasada.")
    elif fecha < hoy - timedelta(days=365):
        agregar("fecha", "No se puede dejar un entrenamiento con fecha de hace más de un año.")
    elif fecha > hoy + timedelta(days=DIAS_MAXIMOS_PLANIFICACION):
        agregar("fecha", "La fecha está demasiado lejos. Planifica como máximo con un año de anticipación.")

    if not hora_inicio:
        agregar("hora_inicio", "Indica una hora de inicio válida.")
    elif fecha == hoy and not permitir_pasado and hora_inicio <= timezone.localtime().time().replace(second=0, microsecond=0):
        agregar("hora_inicio", "Esa hora de hoy ya pasó. Elige una hora posterior o otro día.")

    if duracion is None:
        agregar("duracion", "Indica la duración en minutos (solo números).")
    elif not DURACION_MINIMA_ENTRENAMIENTO <= duracion <= DURACION_MAXIMA_ENTRENAMIENTO:
        agregar("duracion",
            f"La duración debe estar entre {DURACION_MINIMA_ENTRENAMIENTO} y "
            f"{DURACION_MAXIMA_ENTRENAMIENTO} minutos."
        )
    elif hora_inicio:
        inicio = datetime.combine(hoy, hora_inicio)
        if (inicio + timedelta(minutes=duracion)).date() != hoy:
            agregar("hora_inicio", "El entrenamiento debe terminar el mismo día (antes de medianoche).")

    if not objetivo:
        agregar("objetivo", "Escribe el objetivo del entrenamiento.")
    elif len(objetivo) < LARGO_MINIMO_OBJETIVO:
        agregar("objetivo", f"El objetivo debe tener al menos {LARGO_MINIMO_OBJETIVO} caracteres.")
    elif len(objetivo) > LARGO_MAXIMO_OBJETIVO:
        agregar("objetivo", f"El objetivo puede tener como máximo {LARGO_MAXIMO_OBJETIVO} caracteres.")

    if responsable is None:
        agregar("responsable_id", "Elige el entrenador responsable.")
    elif categoria is not None and not responsables_posibles(categoria).filter(pk=responsable.pk).exists():
        agregar("responsable_id", "El responsable debe ser un entrenador de esa categoría.")

    # Dos entrenamientos de la misma categoría no pueden cruzarse en el horario
    if not errores and _choca_con_otro_entrenamiento(categoria, fecha, hora_inicio, duracion, excluir_pk):
        agregar("hora_inicio", "Esa categoría ya tiene un entrenamiento que se cruza con ese horario.")

    return errores


def _choca_con_otro_entrenamiento(categoria, fecha, hora_inicio, duracion, excluir_pk=None):
    inicio = datetime.combine(fecha, hora_inicio)
    fin = inicio + timedelta(minutes=duracion)
    otros = Entrenamiento.objects.filter(categoria=categoria, fecha=fecha).exclude(hora_inicio=None)
    if excluir_pk:
        otros = otros.exclude(pk=excluir_pk)
    for otro in otros:
        otro_inicio = datetime.combine(fecha, otro.hora_inicio)
        otro_fin = otro_inicio + timedelta(minutes=otro.duracion)
        if inicio < otro_fin and otro_inicio < fin:
            return True
    return False

def puede_editar_planificacion(usuario, entrenamiento):
    """
    La planificacion se puede cambiar hasta el dia del entrenamiento.
    Despues de eso solo Administracion puede corregirla.
    """
    if es_administracion(usuario):
        return True
    return entrenamiento.fecha >= timezone.localdate()

CAMPOS_PLANIFICACION = ["nombre", "fecha", "hora_inicio", "duracion", "objetivo", "responsable"]

def _valor_legible(entrenamiento, campo):
    valor = getattr(entrenamiento, campo)
    if valor is None:
        return ""
    if campo == "responsable":
        return valor.get_full_name() or str(valor)
    if campo == "fecha":
        return valor.strftime("%d/%m/%Y")
    if campo == "hora_inicio":
        return valor.strftime("%H:%M")
    return str(valor)

@transaction.atomic
def actualizar_planificacion(*, entrenamiento, usuario, datos):
    """
    Guarda los cambios de la planificacion y deja el historial
    (antes y despues de cada campo) en la auditoria.
    """
    if not puede_editar_planificacion(usuario, entrenamiento):
        raise ValidationError(
            "El entrenamiento ya pasó. Solo Administración puede modificarlo."
        )
    antes = {c: _valor_legible(entrenamiento, c) for c in CAMPOS_PLANIFICACION}

    for campo, valor in datos.items():
        setattr(entrenamiento, campo, valor)
    entrenamiento.save()
    entrenamiento.refresh_from_db()

    despues = {c: _valor_legible(entrenamiento, c) for c in CAMPOS_PLANIFICACION}
    cambios = {
        c: {"antes": antes[c], "despues": despues[c]}
        for c in CAMPOS_PLANIFICACION
        if antes[c] != despues[c]
    }

    if cambios:
        registrar_auditoria(
            usuario=usuario,
            accion="PLANIFICACION_MODIFICADA",
            entidad="Entrenamiento",
            entidad_id=entrenamiento.pk,
            detalle=cambios,
        )

    return cambios

def historial_planificacion(entrenamiento):
    """Cambios registrados de un entrenamiento, del mas reciente al mas antiguo."""
    from usuarios.models import Auditoria

    return (
        Auditoria.objects
        .filter(
            entidad="Entrenamiento",
            entidad_id=entrenamiento.pk,
            accion__in=["PLANIFICACION_CREADA", "PLANIFICACION_MODIFICADA"],
        )
        .select_related("usuario")
        .order_by("-fecha")
    )

def puede_publicar_eventos(usuario):
    """Admnistración y entrenadores pueden publicar eventos"""
    return es_administracion(usuario) or es_entrenador(usuario)

def categorias_del_usuario(usuario):
    """
    Categorías cuyo calendario puede consultar el usuario.
    - Administración: todas las activas.
    - Entrenador: sus categorías asignadas.
    - Jugador: su categoría actual.
    - Apoderado: las categorías de sus jugadores vinculados.
    Un usuario puede tener varios perfiles, por eso se suman.
    """
    if es_administracion(usuario):
        return Categoria.objects.filter(activa=True)

    ids = set(categorias_visibles(usuario).values_list("pk", flat=True))

    jugador = getattr(usuario, "jugador", None)
    if jugador and jugador.categoria_actual_id:
        ids.add(jugador.categoria_actual_id)

    apoderado = getattr(usuario, "apoderado", None)
    if apoderado:
        ids.update(
            apoderado.vinculos_jugadores.filter(activo=True, jugador__categoria_actual__isnull=False).values_list("jugador__categoria_actual_id", flat=True)
        )

    return Categoria.objects.filter(pk__in=ids)

def eventos_visibles(usuario, categoria=None, desde=None):
    """
    Eventos que ve el usuario: los de sus categorías y los de todo el club.
    Si se indica una categoría, filtra solo esa (más los del club).
    """
    categorias = categorias_del_usuario(usuario)
    if categoria is not None:
        categorias = categorias.filter(pk=categoria.pk)

    eventos = Evento.objects.filter(Q(categoria__in=categorias) | Q(categoria__isnull=True)).select_related("categoria")
    if desde is not None:
        eventos = eventos.filter(fecha__gte=desde)

    return eventos.order_by("fecha", "hora")

def entradas_calendario(usuario, *, categoria, desde, puede_publicar):
    eventos = eventos_visibles(usuario, categoria=categoria, desde=desde)
    entradas = [
        {
            "actividad": evento, "titulo": evento.titulo, "hora": evento.hora,
            "tipo": evento.get_tipo_display(),
            "puede_eliminar": puede_publicar and puede_eliminar_evento(usuario, evento),
        }
        for evento in eventos
    ]

    # Una categoría visible como apoderado o jugador no otorga acceso a su planificación.
    sesiones = Entrenamiento.objects.filter(
        categoria__in=categorias_visibles(usuario), fecha__gte=desde,
    ).select_related("categoria")
    if categoria is not None:
        sesiones = sesiones.filter(categoria=categoria)
    entradas.extend(
        {
            "actividad": sesion, "titulo": sesion.nombre, "hora": sesion.hora_inicio,
            "tipo": "Entrenamiento", "es_entrenamiento": True,
        }
        for sesion in sesiones
    )
    # Las sesiones antiguas sin hora quedan al final de su día.
    return sorted(entradas, key=lambda fila: (
        fila["actividad"].fecha, fila["hora"] is None, fila["hora"],
        fila["tipo"], fila["actividad"].pk,
    ))

def validar_evento(*, usuario, tipo, titulo, categoria, categoria_pedida, fecha, hora, lugar, por_campo=None):
    """
    Devuelve la lista de errores del formulario de evento (vacía = OK).

    por_campo: diccionario opcional que se llena con los errores de cada campo,
    para mostrarlos debajo del campo en el formulario (igual que la planificación).
    """
    errores = []

    def agregar(campo, mensaje):
        errores.append(mensaje)
        if por_campo is not None:
            por_campo.setdefault(campo, []).append(mensaje)

    if tipo not in Evento.Tipo.values:
        agregar("tipo", "Selecciona un tipo de evento válido.")
    if not titulo:
        agregar("titulo", "El título es obligatorio.")
    elif len(titulo) > 150:
        agregar("titulo", "El título puede tener como máximo 150 caracteres.")
    if not fecha:
        agregar("fecha", "La fecha es obligatoria.")
    elif fecha < timezone.localdate():
        agregar("fecha", "No se pueden publicar eventos en fechas pasadas.")
    elif fecha > timezone.localdate() + timedelta(days=365):
        agregar("fecha", "El evento puede publicarse como máximo con un año de anticipación.")
    if not hora:
        agregar("hora", "La hora es obligatoria.")
    elif fecha == timezone.localdate() and hora <= timezone.localtime().time().replace(second=0, microsecond=0):
        agregar("hora", "Esa hora de hoy ya pasó. Elige una hora posterior.")
    if not lugar:
        agregar("lugar_tipo", "El lugar es obligatorio.")
    elif len(lugar) > 200:
        agregar("lugar_tipo", "El lugar puede tener como máximo 200 caracteres.")

    # Pidió una categoría pero no es una de las suyas
    if categoria_pedida and categoria is None:
        agregar("categoria_id", "No puedes publicar eventos para esa categoría.")
    # Solo Administración publica eventos para todo el club (sin categoría)
    if not categoria_pedida and not es_administracion(usuario):
        agregar("categoria_id", "Elige la categoría del evento.")

    return errores

def puede_eliminar_evento(usuario, evento):
    """Administración elimina cualquiera; el entrenador solo los que creó."""
    return es_administracion(usuario) or evento.creado_por_id == usuario.pk

DIAS_ASISTENCIA_NOMINA = 30
MAX_JUGADORES_NOMINA = 12


def minimo_jugadores_nomina():
    return getattr(settings, "AYLLU_MIN_JUGADORES_NOMINA", 5)


def asistencia_minima_nomina():
    """Asistencia mínima (%) de los últimos 30 días para entrar a una nómina."""
    return getattr(settings, "AYLLU_ASISTENCIA_MINIMA_NOMINA", 50)


# Lugares donde juega el club (se ajustan en settings.py con AYLLU_LUGARES_PARTIDO).
# "Otro" permite escribir un lugar distinto.
LUGARES_PARTIDO = list(getattr(settings, "AYLLU_LUGARES_PARTIDO", [
    "Gimnasio Epicentro",
]))
LUGAR_OTRO = "OTRO"


def lugar_desde_seleccion(seleccion, otro):
    """
    Devuelve (lugar, error) según lo elegido en el formulario.
    seleccion None = formulario antiguo con texto libre en "otro".
    """
    otro = " ".join(str(otro or "").split())
    if seleccion is None:
        return otro, None
    seleccion = seleccion.strip()
    if seleccion in LUGARES_PARTIDO:
        return seleccion, None
    if seleccion == LUGAR_OTRO:
        if not otro:
            return "", "Escribe el lugar del partido."
        return otro, None
    return "", "Elige el lugar del partido de la lista (o «Otro»)."

def asistencia_reciente(jugador, dias=DIAS_ASISTENCIA_NOMINA, hoy=None):
    """Porcentaje de asistencia del jugador en los últimos días (None si no hay registros)."""
    if hoy is None:
        hoy = timezone.localdate()

    registros = Asistencia.objects.filter(
        jugador=jugador,
        entrenamiento__fecha__gt=hoy - timedelta(days=dias),
        entrenamiento__fecha__lte=hoy,
    )
    presentes = registros.filter(estado=Asistencia.Estado.PRESENTE).count()
    ausentes = registros.filter(estado=Asistencia.Estado.AUSENTE).count()
    # Las justificadas (licencia, certificado) no bajan el porcentaje
    return porcentaje_asistencia(presentes, ausentes)


def candidatos_nomina(categoria, fecha=None):
    """
    Jugadores activos de la categoría con asistencia, alertas de salud,
    restricciones deportivas y disponibilidad administrativa.

    fecha: día del partido. Una lesión o licencia validada que siga vigente
    ese día deja al jugador "no disponible" (aunque hoy todavía no empiece).
    Tampoco está disponible quien tiene asistencia bajo el mínimo o morosidad.
    """
    fecha = fecha or timezone.localdate()
    jugadores = list(jugadores_activos_en(fecha).filter(
        categoria_actual=categoria,
    ).order_by("apellidos", "nombres"))

    restricciones = restricciones_vigentes(jugadores, hoy=fecha)
    cuidado = datos_de_cuidado(jugadores)
    minimo = asistencia_minima_nomina()

    # Consultar una sola vez los jugadores que alcanzan
    # el umbral de morosidad y no tienen beca vigente.
    morosos_ids = {
        registro["jugador"].pk
        for registro in obtener_resumen_morosidad()
    }

    candidatos = []
    for j in jugadores:
        asistencia = asistencia_reciente(j)
        restr = restricciones.get(j.pk, [])
        asistencia_baja = asistencia is not None and asistencia < minimo
        candidatos.append({
            "jugador": j,
            "asistencia": asistencia,
            "restricciones": restr,
            "alertas": cuidado[j.pk]["alertas"],
            "bloqueado_morosidad": j.pk in morosos_ids,
            "bloqueado_restriccion": bool(restr),
            "asistencia_baja": asistencia_baja,
            "disponible": not (j.pk in morosos_ids or restr or asistencia_baja),
        })
    return candidatos

def partidos_para_nomina(categorias):
    """Partidos y campeonatos próximos del calendario (HU-10) de esas categorías."""
    return (
        Evento.objects
        .filter(
            tipo__in=[Evento.Tipo.PARTIDO, Evento.Tipo.CAMPEONATO],
            categoria__in=categorias,
            fecha__gte=timezone.localdate(),
        )
        .select_related("categoria")
        .order_by("fecha", "hora")
    )


LARGO_MAXIMO_TITULO = 150
LARGO_MAXIMO_LUGAR = 200
LARGO_MAXIMO_OBSERVACIONES = 500


@transaction.atomic
def crear_nomina(*, usuario, categoria, titulo, fecha, lugar="", evento=None, jugador_ids=(), observaciones=""):
    """
    Valida y guarda la nómina con sus jugadores.
    Lanza ValidationError con los errores por campo (titulo, fecha, lugar_tipo,
    observaciones, jugadores); "categoria" y "evento" no tienen campo propio.
    """
    errores = {}

    def agregar(campo, mensaje):
        errores.setdefault(campo, []).append(mensaje)
    hoy = timezone.localdate()

    if categoria is None:
        agregar("categoria", "Selecciona una categoría válida.")
    if not titulo:
        agregar("titulo", "Escribe el partido o rival de la nómina.")
    elif len(titulo) > LARGO_MAXIMO_TITULO:
        agregar("titulo", f"El partido o rival puede tener como máximo {LARGO_MAXIMO_TITULO} caracteres.")
    if len(lugar) > LARGO_MAXIMO_LUGAR:
        agregar("lugar_tipo", f"El lugar puede tener como máximo {LARGO_MAXIMO_LUGAR} caracteres.")
    if len(observaciones) > LARGO_MAXIMO_OBSERVACIONES:
        agregar("observaciones", f"Las observaciones pueden tener como máximo {LARGO_MAXIMO_OBSERVACIONES} caracteres.")
    if not fecha:
        agregar("fecha", "Indica la fecha del partido.")
    elif fecha < hoy:
        agregar("fecha", "No se puede generar una nómina para un partido que ya pasó.")
    elif fecha > hoy + timedelta(days=365):
        agregar("fecha", "La fecha del partido puede ser como máximo dentro de un año.")
    if evento is not None and categoria is not None and evento.categoria_id != categoria.pk:
        agregar("evento", "El partido elegido no es de esa categoría.")

    ids = {int(i) for i in jugador_ids if str(i).isdigit()}
    candidatos = {c["jugador"].pk: c for c in candidatos_nomina(categoria, fecha)} if categoria else {}
    elegidos = [candidatos[i] for i in ids if i in candidatos]

    minimo = minimo_jugadores_nomina()
    if not elegidos:
        agregar("jugadores", "Selecciona al menos un jugador.")
    elif len(elegidos) < minimo:
        agregar("jugadores", f"La nómina necesita al menos {minimo} jugadores para presentarse al partido.")
    elif len(elegidos) > MAX_JUGADORES_NOMINA:
        agregar("jugadores", f"La nómina admite como máximo {MAX_JUGADORES_NOMINA} jugadores.")
    if len(elegidos) != len(ids):
        agregar("jugadores", "Hay jugadores que no pertenecen a la categoría o no están activos.")

    for candidato in elegidos:
        jugador = candidato["jugador"]

        if jugador_bloqueado_por_morosidad(jugador):
            agregar(
                "jugadores",
                f"{jugador.nombres} {jugador.apellidos} no puede incluirse "
                "en la nómina porque acumula dos o más mensualidades "
                "vencidas e impagas."
            )
        for restriccion in candidato["restricciones"]:
            hasta = f" hasta el {restriccion.fecha_fin:%d/%m/%Y}" if restriccion.fecha_fin else ""
            agregar(
                "jugadores",
                f"{jugador.nombres} {jugador.apellidos} tiene {restriccion.get_tipo_display().lower()}"
                f"{hasta}: no puede jugar el {fecha:%d/%m/%Y}."
            )
        if candidato["asistencia_baja"]:
            agregar(
                "jugadores",
                f"{jugador.nombres} {jugador.apellidos} tiene {candidato['asistencia']}% de asistencia "
                f"en los últimos {DIAS_ASISTENCIA_NOMINA} días (mínimo {asistencia_minima_nomina()}%)."
            )

    if errores:
        raise ValidationError(errores)

    nomina = Nomina.objects.create(
        categoria=categoria,
        evento=evento,
        titulo=titulo,
        fecha=fecha,
        lugar=lugar,
        observaciones=observaciones,
        creado_por=usuario,
    )
    NominaJugador.objects.bulk_create([
        NominaJugador(nomina=nomina, jugador=c["jugador"], asistencia_porcentaje=c["asistencia"])
        for c in elegidos
    ])

    registrar_auditoria(
        usuario=usuario,
        accion="NOMINA_GENERADA",
        entidad="Nomina",
        entidad_id=nomina.pk,
        detalle={"titulo": titulo, "fecha": str(fecha), "jugadores": len(elegidos)},
    )
    return nomina

def nominas_visibles(usuario):
    """Nóminas de las categorías que el usuario puede ver (Administración: todas)."""
    return (
        Nomina.objects
        .filter(categoria__in=categorias_visibles(usuario))
        .select_related("categoria", "creado_por")
    )

# HU-20
def filtrar_nominas(nominas, *, categoria=None, desde=None, hasta=None, texto=""):
    """Aplica los filtros del historial a un queryset de nóminas."""
    if categoria is not None:
        nominas = nominas.filter(categoria=categoria)
    if desde:
        nominas = nominas.filter(fecha__gte=desde)
    if hasta:
        nominas = nominas.filter(fecha__lte=hasta)
    if texto:
        nominas = nominas.filter(
            Q(titulo__icontains=texto)
            | Q(lugar__icontains=texto)
            | Q(integrantes__jugador__nombres__icontains=texto)
            | Q(integrantes__jugador__apellidos__icontains=texto)
        ).distinct()
    return nominas
# FIN NUEVO (HU-20)

# HU-08
def jugadores_que_puede_reportar(usuario):
    """El jugador sobre sí mismo y el apoderado sobre sus jugadores vinculados que puede gestionar."""
    ids = set()
 
    jugador = getattr(usuario, "jugador", None)
    if jugador:
        ids.add(jugador.pk)
 
    apoderado = getattr(usuario, "apoderado", None)
    if apoderado:
        ids.update(
            apoderado.vinculos_jugadores
            .filter(activo=True, puede_gestionar=True)
            .values_list("jugador_id", flat=True)
        )
 
    # Solo jugadores aprobados: uno pendiente o rechazado todavía no es del club.
    return Jugador.objects.filter(
        pk__in=ids, estado__in=[Jugador.Estado.ACTIVO, Jugador.Estado.INACTIVO],
    ).order_by("nombres", "apellidos")
 
 
def puede_revisar_lesiones(usuario):
    return es_administracion(usuario) or es_entrenador(usuario)

def puede_validar_lesiones(usuario):
    return es_entrenador(usuario) 
 
def reportes_para_revisar(usuario):
    """Reportes de los jugadores de las categorías del entrenador (Administración: todas)."""
    return (
        ReporteLesion.objects
        .filter(jugador__categoria_actual__in=categorias_visibles(usuario))
        .select_related("jugador", "jugador__categoria_actual", "reportado_por", "revisado_por")
    )
 
 
def reportes_para_validar(usuario):
    """
    Reportes que el usuario puede validar o rechazar: solo los de las categorías
    que dirige como entrenador. Ser además Administración permite ver todos,
    pero no decidir sobre categorías ajenas.
    """
    if not puede_validar_lesiones(usuario):
        return ReporteLesion.objects.none()
    return ReporteLesion.objects.filter(jugador__categoria_actual__in=categorias_propias(usuario))


def situacion_reporte(reporte, hoy=None):
    """
    Cómo leer un reporte hoy: (clave, texto).
    pendiente · vigente (validado y sin terminar) · terminada · rechazado.
    """
    hoy = hoy or timezone.localdate()
    if reporte.estado == ReporteLesion.Estado.PENDIENTE:
        return "pendiente", "Pendiente de revisión"
    if reporte.estado == ReporteLesion.Estado.RECHAZADO:
        return "rechazado", "Rechazado"
    if reporte.fecha_fin and reporte.fecha_fin < hoy:
        return "terminada", "Terminada"
    if reporte.fecha_inicio > hoy:
        return "vigente", "Validado · desde el " + reporte.fecha_inicio.strftime("%d/%m")
    return "vigente", "Vigente"


def crear_reporte_lesion(
    *,
    usuario,
    jugador,
    tipo,
    descripcion,
    fecha_inicio,
    fecha_fin=None,
    categoria_salud="",
    subcategoria_salud="",
    temporalidad_salud="",
):
    # Errores por campo: se muestran debajo de cada campo del formulario
    errores = {}

    def agregar(campo, mensaje):
        errores.setdefault(campo, []).append(mensaje)

    if jugador is None or not jugadores_que_puede_reportar(usuario).filter(pk=jugador.pk).exists():
        agregar("jugador_id", "Selecciona un jugador vinculado a tu cuenta.")
    if tipo not in ReporteLesion.Tipo.values:
        agregar("tipo", "Selecciona el tipo de reporte.")
    if not descripcion:
        agregar("descripcion", "Indica las precauciones necesarias para el cuidado deportivo.")
    elif len(descripcion) > 500:
        agregar("descripcion", "La descripción no puede superar los 500 caracteres.")
    hoy = timezone.localdate()
    if not fecha_inicio:
        agregar("fecha_inicio", "Indica desde qué fecha aplica.")
    elif fecha_inicio < hoy - timedelta(days=365):
        agregar("fecha_inicio", "La fecha de inicio no puede ser de hace más de un año.")
    elif fecha_inicio > hoy + timedelta(days=30):
        agregar("fecha_inicio", "La fecha de inicio no puede ser de más de 30 días en adelante.")
    elif not fecha_fin and temporalidad_salud != TemporalidadAlertaSalud.CRONICA:
        # Sin fecha de término quedaría vigente para siempre y bloquearía al jugador
        # en las nóminas. Solo una condición CRÓNICA puede no tener término.
        agregar("fecha_fin", "Indica hasta cuándo aplica (fecha estimada de término). Solo una condición crónica puede quedar sin término.")
    elif fecha_fin and fecha_fin < fecha_inicio:
        agregar("fecha_fin", "La fecha de término no puede ser anterior a la de inicio.")
    elif fecha_fin and fecha_fin > fecha_inicio + timedelta(days=365):
        agregar("fecha_fin", "La fecha de término no puede ser más de un año después del inicio.")

    if categoria_salud not in CategoriaAlertaSalud.values:
        agregar("categoria_salud", "Selecciona una categoría de salud válida.")
    subcategorias_validas = SUBCATEGORIAS_SALUD_POR_CATEGORIA.get(categoria_salud, ())
    if subcategoria_salud not in SubcategoriaAlertaSalud.values:
        agregar("subcategoria_salud", "Selecciona una subcategoría.")
    elif categoria_salud in CategoriaAlertaSalud.values and subcategoria_salud not in subcategorias_validas:
        agregar("subcategoria_salud", "La subcategoría no corresponde a la categoría seleccionada.")
    if categoria_salud == CategoriaAlertaSalud.LESIONES:
        if temporalidad_salud not in TemporalidadAlertaSalud.values:
            agregar("temporalidad_salud", "Indica si la lesión es aguda, crónica o recurrente.")
    elif temporalidad_salud:
        agregar("temporalidad_salud", "La temporalidad solo se utiliza para lesiones deportivas.")

    if errores:
        raise ValidationError(errores)

    reporte = ReporteLesion.objects.create(
        jugador=jugador,
        tipo=tipo,
        categoria_salud=categoria_salud,
        subcategoria_salud=subcategoria_salud,
        temporalidad_salud=temporalidad_salud,
        descripcion=descripcion,
        fecha_inicio=fecha_inicio,
        fecha_fin=fecha_fin,
        reportado_por=usuario,
    )
    # La auditoría no guarda la descripción: es un dato de salud.
    registrar_auditoria(
        usuario=usuario,
        accion="LESION_REPORTADA",
        entidad="ReporteLesion",
        entidad_id=reporte.pk,
        detalle={
            "jugador_id": jugador.pk,
            "tipo": tipo,
            "categoria_salud": categoria_salud,
            "subcategoria_salud": subcategoria_salud,
        },
    )
    return reporte




def _descripcion_alerta_lesion(reporte):
    fecha_fin = (
        reporte.fecha_fin.strftime("%d/%m/%Y")
        if reporte.fecha_fin
        else "Sin fecha de término"
    )
    return (
        f"{reporte.descripcion}\n"
        f"Tipo de reporte: {reporte.get_tipo_display()}\n"
        f"Vigencia: {reporte.fecha_inicio.strftime('%d/%m/%Y')} "
        f"hasta {fecha_fin}"
    )


def _sincronizar_alerta_salud_lesion(reporte):
    """
    Crea o reactiva la alerta de salud de un reporte validado.
    """
    if reporte.estado != ReporteLesion.Estado.VALIDADO:
        return None

    return AlertaSalud.objects.update_or_create(
        jugador=reporte.jugador,
        tipo=reporte.get_tipo_display(),
        descripcion=_descripcion_alerta_lesion(reporte),
        defaults={
            "activa": True,
            "categoria": reporte.categoria_salud,
            "subcategoria": reporte.subcategoria_salud,
            "temporalidad": reporte.temporalidad_salud,
        },
    )
 
 
@transaction.atomic
def revisar_reporte_lesion(*, usuario, reporte, decision, comentario=""):
    """
    Validación humana del cuerpo técnico.
    No modifica la asistencia ni justifica ausencias automáticamente.
    """
    if not reportes_para_validar(usuario).filter(pk=reporte.pk).exists():
        raise ValidationError("Solo el entrenador de la categoría puede validar o rechazar este reporte.")
    if reporte.estado != ReporteLesion.Estado.PENDIENTE:
        raise ValidationError("Este reporte ya fue revisado.")
    if decision not in (ReporteLesion.Estado.VALIDADO, ReporteLesion.Estado.RECHAZADO):
        raise ValidationError("Decisión no válida.")
    if decision == ReporteLesion.Estado.RECHAZADO and not comentario:
        raise ValidationError("Para rechazar un reporte debes indicar el motivo.")
 
    reporte.estado = decision
    reporte.revisado_por = usuario
    reporte.revisado_en = timezone.now()
    reporte.comentario_revision = comentario
    reporte.save(update_fields=["estado", "revisado_por", "revisado_en", "comentario_revision"])

    if decision == ReporteLesion.Estado.VALIDADO:
        _sincronizar_alerta_salud_lesion(reporte)
 
    registrar_auditoria(
        usuario=usuario,
        accion=f"LESION_{decision}",
        entidad="ReporteLesion",
        entidad_id=reporte.pk,
        detalle={"jugador_id": reporte.jugador_id},
    )
    return reporte
 
 
def restricciones_vigentes(jugadores, hoy=None):
    """{jugador_id: [reportes]} con las lesiones VALIDADAS que siguen vigentes hoy."""
    if hoy is None:
        hoy = timezone.localdate()
 
    vigentes = (
        ReporteLesion.objects
        .filter(
            jugador__in=jugadores,
            estado=ReporteLesion.Estado.VALIDADO,
            fecha_inicio__lte=hoy,
        )
        .filter(Q(fecha_fin__isnull=True) | Q(fecha_fin__gte=hoy))
        # Una condición crónica sin término es una alerta de cuidado (se muestra con ⚠),
        # no una restricción: no bloquea nóminas ni justifica inasistencias.
        .exclude(fecha_fin__isnull=True, temporalidad_salud=TemporalidadAlertaSalud.CRONICA)
        .order_by("fecha_inicio")
    )
    por_jugador = {}
    for reporte in vigentes:
        por_jugador.setdefault(reporte.jugador_id, []).append(reporte)
    return por_jugador


def justificacion_por_restriccion(reportes):
    """
    Texto de justificación sugerido a partir de las licencias o restricciones
    validadas que cubren el día del entrenamiento. Ej.:
    "Licencia médica: Esguince de tobillo (hasta 08/12)".
    """
    if not reportes:
        return ""
    # Solo el reporte más reciente, para que el motivo se lea claro
    reciente = max(reportes, key=lambda r: (r.fecha_inicio, r.pk))
    hasta = f" (hasta {reciente.fecha_fin:%d/%m})" if reciente.fecha_fin else ""
    texto = f"{reciente.get_tipo_display()}: {reciente.descripcion}{hasta}"
    otros = len(reportes) - 1
    if otros:
        texto += f" (+{otros} restricción{'es' if otros > 1 else ''} más)"
    return texto[:LARGO_MAXIMO_JUSTIFICACION]
# HU-08 FIN
