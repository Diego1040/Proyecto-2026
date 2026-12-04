"""
RF-021: si Windows no deja borrar un temporal porque el reporte anterior
sigue abierto (por ejemplo, descargándose), la carga no termina en error 500:
el temporal se deja para la limpieza de vencidos.
"""
from unittest import mock

from django.test import SimpleTestCase

from . import temporales_importacion_jugadores as temporales


class TemporalEnUsoTest(SimpleTestCase):
    def test_eliminar_no_falla_si_el_archivo_esta_en_uso(self):
        ruta = mock.Mock()
        ruta.exists.return_value = True
        with mock.patch.object(temporales, "directorio", return_value=ruta), \
                mock.patch.object(temporales.shutil, "rmtree", side_effect=PermissionError("en uso")) as borrar:
            temporales.eliminar("00000000-0000-0000-0000-000000000000")  # no debe lanzar error
        borrar.assert_called_once_with(ruta)
