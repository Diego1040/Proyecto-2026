from django.urls import path

from . import views, views_becas


app_name = "finanzas"

urlpatterns = [
    path(
        "mis-cuotas/",
        views.mis_cuotas,
        name="mis_cuotas",
    ),
    path(
        "avisos-cobranza/<int:aviso_id>/leido/",
        views.marcar_aviso_cobranza_leido,
        name="marcar_aviso_cobranza_leido",
    ),
    path(
        "avisos-cobranza/",
        views.historial_avisos_cobranza,
        name="historial_avisos_cobranza",
    ),

        path(
        "pagos/<int:pago_id>/comprobante/",
        views.comprobante_pago,
        name="comprobante_pago",
    ),

    path(
        "cuotas/pagar-varias/",
        views.iniciar_pago_varias,
        name="iniciar_pago_varias",
    ),
    path(
        "cuotas/<int:cuota_id>/pagar/",
        views.iniciar_pago,
        name="iniciar_pago",
    ),
    path(
        "webpay/retorno/",
        views.retorno_webpay,
        name="retorno_webpay",
    ),
    path(
    "cuotas/<int:cuota_id>/reanudar/",
    views.reanudar_pago,
    name="reanudar_pago",
),

path(
    "tesoreria/",
    views.panel_tesoreria,
    name="tesoreria",
),
    path(
        "tesoreria/morosidad/",
        views.morosidad_tesoreria,
        name="morosidad_tesoreria",
    ),
    path("tesoreria/cobranza/", views.cobranza_jugador, name="cobranza_jugador"),
    path("tesoreria/cuotas/consulta/", views.consultar_cuota, name="consultar_cuota"),
path(
    "tesoreria/cuotas/nueva/",
    views.crear_cuota,
    name="crear_cuota",
),
path(
    "tesoreria/cuotas/<int:cuota_id>/registrar-pago/",
    views.registrar_pago_manual,
    name="registrar_pago_manual",
),


    path(
        "tesoreria/becas/",
        views_becas.listar_becas,
        name="listar_becas",
),
    path(
        "tesoreria/becas/nueva/",
        views_becas.crear_beca,
        name="crear_beca",
),
    path(
        "tesoreria/becas/<int:beca_id>/renovar/",
        views_becas.decidir_beca, {"accion": "renovar"},
        name="renovar_beca",
),
    path(
        "tesoreria/becas/<int:beca_id>/finalizar/",
        views_becas.decidir_beca, {"accion": "finalizar"},
        name="finalizar_beca",
),
    path("tesoreria/becas/jugadores/", views_becas.buscar_jugadores_beca, name="buscar_jugadores_beca"),
    path("tesoreria/becas/<int:beca_id>/cancelar/", views_becas.decidir_beca,
         {"accion": "cancelar"}, name="cancelar_beca"),
    path("tesoreria/becas/<int:beca_id>/cerrar/", views_becas.decidir_beca,
         {"accion": "cerrar"}, name="cerrar_beca"),


    path(
        "pagos/<int:pago_id>/comprobante/pdf/",
        views.descargar_comprobante_pdf,
        name="descargar_comprobante_pdf",
    ),
]
