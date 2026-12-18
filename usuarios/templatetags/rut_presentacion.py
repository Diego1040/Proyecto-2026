import re

from django import template

from usuarios.validators import normalizar_rut


register = template.Library()


@register.filter
def rut_visible(valor):
    """Agrega separadores únicamente al texto que se presenta en el HTML."""
    rut = normalizar_rut(valor)
    partes = re.fullmatch(r"([0-9]{1,8})-([0-9K])", rut or "")
    if not partes:
        return valor
    cuerpo, dv = partes.groups()
    return f"{int(cuerpo):,}-{dv}".replace(",", ".")
