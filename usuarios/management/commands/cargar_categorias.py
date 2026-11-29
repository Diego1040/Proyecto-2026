"""
Carga las categorias del club y sus reglas de edad para una temporada.

Uso:
    python manage.py cargar_categorias
    python manage.py cargar_categorias --temporada 2027

El comando es idempotente: se puede volver a ejecutar sin duplicar filas.

IMPORTANTE: los tramos de edad de abajo se dedujeron del informe
(categorias mixtas hasta U11; U13, U15 y U17 divididas en damas y
varones; mas la categoria todo competidor para adultos). Antes de
usarlos como definitivos hay que confirmarlos con la contraparte,
sobre todo si "todo competidor" se divide por rama o es una sola.
"""
from django.core.management.base import BaseCommand
from django.db import transaction

from usuarios.models import Categoria, ReglaCategoria

# AGREGO A U7 Y U9
# (nombre, rama, orden, edad_min, edad_max, activa)
# Todo Competidor Damas se conserva por historial, pero queda inactiva.
CATEGORIAS = [
    ("U7 Mixto",                Categoria.Rama.MIXTO,    1,  6,    7, True),
    ("U9 Mixto",                Categoria.Rama.MIXTO,    2,  8,    9, True),
    ("U11 Mixto",               Categoria.Rama.MIXTO,    3, 10,   11, True),
    ("U13 Damas",               Categoria.Rama.DAMAS,    4, 12,   13, True),
    ("U13 Varones",             Categoria.Rama.VARONES,  5, 12,   13, True),
    ("U15 Damas",               Categoria.Rama.DAMAS,    6, 14,   15, True),
    ("U15 Varones",             Categoria.Rama.VARONES,  7, 14,   15, True),
    ("U17 Damas",               Categoria.Rama.DAMAS,    8, 16,   17, True),
    ("U17 Varones",             Categoria.Rama.VARONES,  9, 16,   17, True),
    ("Todo Competidor Varones", Categoria.Rama.VARONES, 10, 18, None, True),
    ("Todo Competidor Damas",   Categoria.Rama.DAMAS,   11, 18, None, False),
]


class Command(BaseCommand):
    help = "Crea las categorias del club y sus reglas de edad."

    def add_arguments(self, parser):
        parser.add_argument(
            "--temporada",
            type=int,
            default=None,
            help="Anio de la temporada. Por defecto, el anio actual.",
        )

    @transaction.atomic
    def handle(self, *args, **opciones):
        from django.utils import timezone

        temporada = opciones["temporada"] or timezone.localdate().year

        creadas = 0
        actualizadas = 0

        for nombre, rama, orden, edad_min, edad_max, categoria_activa in CATEGORIAS:
            categoria, nueva = Categoria.objects.update_or_create(
                nombre=nombre,
                defaults={
                    "rama": rama,
                    "orden": orden,
                    "activa": categoria_activa,
                },
            )

            _, regla_nueva = ReglaCategoria.objects.update_or_create(
                categoria=categoria,
                temporada=temporada,
                defaults={
                    "edad_min": edad_min,
                    "edad_max": edad_max,
                    "activa": categoria_activa,
                },
            )

            if nueva or regla_nueva:
                creadas += 1
            else:
                actualizadas += 1

        nombres_vigentes = [c[0] for c in CATEGORIAS]

        obsoletas = Categoria.objects.exclude(nombre__in=nombres_vigentes).filter(activa=True)

        desactivadas = obsoletas.count()

        ReglaCategoria.objects.filter(categoria__in=obsoletas, temporada=temporada).update(activa=False)

        obsoletas.update(activa=False)

        if opciones.get("verbosity", 1):
            self.stdout.write(
                self.style.SUCCESS(
                    f"Temporada {temporada}: {creadas} categorias creadas, "
                    f"{actualizadas} ya existian y quedaron actualizadas, "
                    f"{desactivadas} categorias obsoletas desactivadas."
                )
            )
