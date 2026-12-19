from urllib.parse import parse_qsl, urlencode, urlsplit

from django.urls import resolve, reverse

from .views_categorias import regreso


FILTROS_LISTADO = {
    "gestion_usuarios": {"q", "estado", "grupo", "page"},
    "gestion_jugadores": {"q", "categoria", "estado", "acceso", "edad", "page"},
    "gestion_apoderados": {"q", "cuenta", "vinculacion", "page"},
}


def url_listado(url, nombre):
    ruta = reverse(nombre)
    try:
        partes = urlsplit(url)
    except ValueError:
        return ruta
    if partes.path != ruta or partes.netloc or partes.scheme:
        return ruta
    filtros = [(clave, valor) for clave, valor in parse_qsl(partes.query) if clave in FILTROS_LISTADO[nombre]]
    return f"{ruta}?{urlencode(filtros)}" if filtros else ruta


def navegacion_ficha(request, *, pk, listado, ficha, listado_relacionado, ficha_relacionada):
    lista = reverse(listado)
    volver = regreso(request, lista, {listado, ficha_relacionada})
    partes = urlsplit(volver)
    desde_listado = partes.path == lista
    if desde_listado:
        volver = url_listado(volver, listado)
    else:
        filtros = dict(parse_qsl(partes.query))
        lista_relacionada = url_listado(filtros.get("volver", ""), listado_relacionado)
        volver = reverse(
            ficha_relacionada, kwargs=resolve(partes.path).kwargs, query={"volver": lista_relacionada},
        )
    detalle = reverse(ficha, args=[pk], query={"volver": volver})
    return {
        "volver": volver,
        "desde_listado": desde_listado,
        "url_detalle": detalle,
        "url_cruce": detalle if desde_listado else reverse(ficha, args=[pk]),
    }


def enlace_ficha_relacionada(nombre, pk, navegacion):
    ruta = reverse(nombre, args=[pk])
    if urlsplit(navegacion["volver"]).path == ruta:
        return navegacion["volver"]
    return reverse(nombre, args=[pk], query={"volver": navegacion["url_cruce"]})
