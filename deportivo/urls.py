from django.urls import path
 
from . import views
from . import views_cuerpo_tecnico
 
app_name = "deportivo"
 
urlpatterns = [
    path("administracion/cuerpo-tecnico/", views_cuerpo_tecnico.lista_cuerpo_tecnico, name="cuerpo_tecnico"),
    path("administracion/cuerpo-tecnico/nuevo/", views_cuerpo_tecnico.crear_cuerpo_tecnico, name="crear_cuerpo_tecnico"),
    path("administracion/cuerpo-tecnico/<int:pk>/", views_cuerpo_tecnico.detalle_cuerpo_tecnico, name="detalle_cuerpo_tecnico"),
    path("administracion/cuerpo-tecnico/<int:pk>/editar/", views_cuerpo_tecnico.editar_cuerpo_tecnico, name="editar_cuerpo_tecnico"),
    path("administracion/cuerpo-tecnico/<int:pk>/retirar/", views_cuerpo_tecnico.retirar_cuerpo_tecnico, name="retirar_cuerpo_tecnico"),
    path("administracion/cuerpo-tecnico/<int:pk>/reenviar-invitacion/", views_cuerpo_tecnico.reenviar_invitacion_cuerpo_tecnico, name="reenviar_invitacion_cuerpo_tecnico"),
    path("activar-cuenta-cuerpo-tecnico/<uidb64>/<token>/", views_cuerpo_tecnico.activar_cuenta_cuerpo_tecnico, name="activar_cuenta_cuerpo_tecnico"),
    path("entrenamientos/", views.entrenamientos, name="entrenamientos"),
    path(
        "entrenamientos/<int:pk>/asistencia/",
        views.tomar_asistencia,
        name="tomar_asistencia",
    ),
    # HU-06
    path(
        "entrenamientos/<int:pk>/planificacion/",
        views.editar_planificacion,
        name="editar_planificacion",
    ),
    path("calendario/", views.calendario, name="calendario"),
    path("calendario/avisos/<int:pk>/leido/", views.marcar_aviso_partido_leido, name="marcar_aviso_partido_leido"),
    path(
        "calendario/<int:pk>/eliminar/",
        views.eliminar_evento,
        name="eliminar_evento",
    ),
    path("calendario/<int:pk>/editar/", views.editar_evento, name="editar_evento"),
    path("nominas/", views.nominas, name="nominas"),
    path("nominas/nueva/", views.nueva_nomina, name="nueva_nomina"),
    path("nominas/exportar/", views.exportar_nominas, name="exportar_nominas"), # HU-20
    path("nominas/<int:pk>/", views.ver_nomina, name="ver_nomina"),
    path("nominas/<int:pk>/pdf/", views.nomina_pdf, name="nomina_pdf"),
    path("lesiones/", views.mis_lesiones, name="mis_lesiones"), # HU-08
    path("lesiones/revision/", views.revisar_lesiones, name="revisar_lesiones"),  #JU-08
]
