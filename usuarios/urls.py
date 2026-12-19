from django.urls import path
from django.views.generic import TemplateView

from . import views, views_importacion_jugadores
from . import views_categorias
from . import views_inactividad
from . import views_alta_institucional, views_gestion_usuarios
from . import views_gestion_jugadores
from . import views_gestion_apoderados, views_gestion_vinculos
from . import views_mi_cuenta

urlpatterns = [
    path("", views.inicio, name="inicio"),
    path("panel/", views.panel, name="panel"),
    path("cuenta/datos/", views_mi_cuenta.editar_mi_cuenta, name="editar_mi_cuenta"),
    path("administracion/jugadores/", views_gestion_jugadores.listado, name="gestion_jugadores"),
    path("administracion/jugadores/<int:pk>/", views_gestion_jugadores.detalle, name="detalle_gestion_jugador"),
    path("administracion/jugadores/<int:pk>/editar/", views_gestion_jugadores.editar, name="editar_gestion_jugador"),
    path("administracion/jugadores/<int:pk>/habilitar-acceso/", views_gestion_jugadores.habilitar_acceso, name="habilitar_acceso_jugador"),
    path("administracion/jugadores/<int:pk>/reenviar-activacion/", views_gestion_jugadores.reenviar_activacion, name="reenviar_activacion_jugador"),
    path("administracion/apoderados/", views_gestion_apoderados.listado, name="gestion_apoderados"),
    path("administracion/apoderados/registrar/", views_gestion_apoderados.registrar, name="registrar_gestion_apoderado"),
    path("administracion/apoderados/<int:pk>/", views_gestion_apoderados.detalle, name="detalle_gestion_apoderado"),
    path("administracion/apoderados/<int:pk>/editar/", views_gestion_apoderados.editar, name="editar_gestion_apoderado"),
    path("administracion/apoderados/<int:pk>/reenviar-activacion/", views_gestion_apoderados.reenviar_activacion, name="reenviar_activacion_apoderado"),
    path("administracion/vinculos/<str:origen>/<int:pk>/<str:accion>/", views_gestion_vinculos.operacion, name="gestion_vinculo_nuevo"),
    path("administracion/vinculos/<str:origen>/<int:pk>/<str:accion>/<int:vinculo_id>/", views_gestion_vinculos.operacion, name="gestion_vinculo_existente"),
    path("administracion/inactividad/", views_inactividad.listado, name="gestion_inactividad"),
    path("administracion/inactividad/<int:pk>/", views_inactividad.detalle, name="inactividad_jugador"),
    path("administracion/usuarios/", views_gestion_usuarios.listado_usuarios, name="gestion_usuarios"),
    path("administracion/usuarios/crear/", views_alta_institucional.crear, name="crear_usuario_institucional"),
    path("administracion/usuarios/<int:pk>/reenviar/", views_alta_institucional.reenviar, name="reenviar_usuario_institucional"),
    path("administracion/usuarios/<int:pk>/estado/", views_gestion_usuarios.cambiar_estado_usuario, name="cambiar_estado_usuario"),
    path("administracion/usuarios/<int:pk>/", views_gestion_usuarios.detalle_usuario, name="detalle_usuario"),
    path("administracion/importar-jugadores/", views_importacion_jugadores.importacion_jugadores,
         name="importacion_jugadores"),
    path("administracion/importar-jugadores/plantilla/", views_importacion_jugadores.importacion_jugadores_plantilla,
         name="importacion_jugadores_plantilla"),
    path("administracion/importar-jugadores/<uuid:proceso_id>/confirmar/",
         views_importacion_jugadores.importacion_jugadores_confirmar, name="importacion_jugadores_confirmar"),
    path("administracion/importar-jugadores/<uuid:proceso_id>/reporte/",
         views_importacion_jugadores.importacion_jugadores_reporte, name="importacion_jugadores_reporte"),
    path("administracion/importar-jugadores/<uuid:proceso_id>/resultado/",
         views_importacion_jugadores.importacion_jugadores_resultado, name="importacion_jugadores_resultado"),
    path("perfil/jugador/", views.perfil_jugador, name="perfil_jugador"),
    path("perfil/apoderado/", views.perfil_apoderado, name="perfil_apoderado"),
    path("registro/", views.registro_publico, name="registro_publico"),
    path("registro/apoderado/", views.registro_apoderado, name="registro_apoderado"),
    path("registro/jugador-adulto/", views.registro_jugador_adulto, name="registro_jugador_adulto"),
    path("registro/jugador-adulto/recibido/", TemplateView.as_view(
        template_name="registration/registro_jugador_adulto_enviado.html"), name="registro_jugador_adulto_enviado"),
    path("activar-cuenta/", views.activar_cuenta, name="activar_cuenta"),
    path("activar-cuenta/enviada/", TemplateView.as_view(
        template_name="registration/activacion_enviada.html"), name="activacion_enviada"),
    path("activar-cuenta/completa/", TemplateView.as_view(
        template_name="registration/activacion_completa.html"), name="activacion_completa"),
    path("activar-cuenta/<uidb64>/<token>/", views.ConfirmarActivacionView.as_view(),
         name="confirmar_activacion"),
    path(
        "administracion/fichas/",
        views.validar_fichas,
        name="validar_fichas",
    ),
    path(
        "administracion/categorias/",
        views_categorias.listado,
        name="categorias_jugadores",
    ),
    path("administracion/categorias/historial/", views_categorias.historial, name="historial_categorias"),
    path("administracion/categorias/historial/<int:pk>/", views_categorias.movimiento, name="detalle_cambio_categoria"),
    path("administracion/categorias/<int:pk>/", views_categorias.detalle, name="detalle_categoria_jugador"),
    path("administracion/categorias/<int:pk>/historial/", views_categorias.historial, name="historial_categoria_jugador"),
    path("administracion/categorias/<int:pk>/<slug:accion>/", views_categorias.cambio, name="cambio_categoria_jugador"),
    path("jugador/", views.panel_jugador, name="panel_jugador"),
    path(
        "perfil/apoderado/agregar-jugador/",
        views.agregar_jugador_apoderado,
        name="agregar_jugador_apoderado",
    ),
    path("inscripcion/", views.inscripcion_publica, name="inscripcion"),
    path("inscripcion/gracias/", views.inscripcion_exito, name="inscripcion_exito"),
    path("gestion/solicitudes/", views.solicitudes_administracion, name="solicitudes_administracion"),
    path("gestion/solicitudes/<int:pk>/", views.solicitud_detalle, name="solicitud_detalle"),
    path("gestion/solicitudes/<int:pk>/revision/", views.solicitud_iniciar_revision, name="solicitud_iniciar_revision"),
    path("gestion/solicitudes/<int:pk>/resolver/", views.solicitud_aprobar, name="solicitud_resolver"),
    path("gestion/solicitudes/<int:pk>/aprobar/", views.solicitud_aprobar, name="solicitud_aprobar"),
    path("gestion/solicitudes/<int:pk>/rechazar/", views.solicitud_rechazar, name="solicitud_rechazar"),
]
