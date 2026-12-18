from functools import wraps

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied

from deportivo.permisos import es_administracion


def administracion_requerida(vista):
    @login_required
    @wraps(vista)
    def protegida(request, *args, **kwargs):
        if not request.user.is_active or not es_administracion(request.user):
            raise PermissionDenied
        return vista(request, *args, **kwargs)
    return protegida
