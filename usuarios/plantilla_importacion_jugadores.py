"""Plantilla de descarga para la interfaz de importación de jugadores."""

from datetime import date
from io import BytesIO

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

from .importacion_jugadores import ABREVIATURAS, ENCABEZADOS_OFICIALES
from .validators import EDAD_MAXIMA_JUGADOR, EDAD_MINIMA_JUGADOR


def preparar_plantilla_jugadores(temporada):
    libro = Workbook()
    datos = libro.active
    datos.title = "Hoja1"
    ejemplos = libro.create_sheet("Ejemplos")
    instrucciones = libro.create_sheet("Instrucciones")
    ejemplos.append([*ENCABEZADOS_OFICIALES])
    ejemplos.append([1, "Amelia", "Muñoz Díaz", date(temporada - 8, 1, 15),
                     None, "+56912345678", "11.111.111-1", "SI", "F", "NO"])
    ejemplos.append([2, "Tomás", "Ríos Fuentes", date(temporada - 24, 1, 15),
                     "T/C", None, "22.222.222-2", "NO", "M", "SI"])

    instrucciones.append(["Campo", "Obligatorio", "Cómo completarlo"])
    for fila in (
        ("Hoja1", "Sí", "Completa solo esta hoja. Conserva los encabezados y usa valores sin fórmulas. Los ejemplos no se importan."),
        ("N°", "No", "Identificador de referencia de tu planilla. El reporte indica la fila física aunque dejes este número vacío."),
        ("NOMBRES", "Sí", "Escribe los nombres. Se admiten letras, espacios, tildes, apóstrofes y guiones. Máximo 50 caracteres."),
        ("APELLIDOS", "Sí", "Escribe los apellidos con el mismo formato que los nombres."),
        ("F.N", "Sí", f"Fecha Excel o texto DD/MM/AAAA, DD-MM-AAAA o AAAA-MM-DD. Edad admitida: {EDAD_MINIMA_JUGADOR} a {EDAD_MAXIMA_JUGADOR} años."),
        ("CAT.", "No", "Categoría de referencia. Si difiere de la calculada, se debe revisar la fila. En blanco se aplica la categoría calculada."),
        ("CONTACTO", "No", "Móvil chileno en texto, +569 y 8 dígitos. Si el jugador tiene menos de 18 años se conserva como contacto de su apoderado; desde los 18 años es su teléfono personal."),
        ("RUT", "Sí", "Escribe el RUT con su dígito verificador, idealmente como texto con guion. No repitas RUT."),
        ("ACTIVO", "No", "SI o NO. Si queda vacío, el jugador queda inactivo. En archivos históricos se admite AVTIVO en lugar de ACTIVO."),
        ("GENERO", "Sí", "F para Damas o M para Varones. Se usa para calcular la categoría deportiva."),
        ("FEDERADO", "No", "SI o NO. Se incluye en el reporte y no se guarda en el perfil."),
        ("Temporada", "—", "La interfaz usa el año vigente. Determina la categoría deportiva y no representa una fecha de ingreso."),
    ):
        instrucciones.append(fila)

    datos.append(list(ENCABEZADOS_OFICIALES))
    for hoja in (datos, ejemplos, instrucciones):
        hoja.freeze_panes = "A2"
        hoja.sheet_view.showGridLines = False
        for celda in hoja[1]:
            celda.font = Font(name="Calibri", bold=True, color="FFFFFF")
            celda.fill = PatternFill("solid", fgColor="234E70")
        anchos = (20, 16, 78) if hoja == instrucciones else (8, 24, 24, 16, 14, 21, 18, 13, 13, 14)
        for columna, ancho in enumerate(anchos, start=1):
            hoja.column_dimensions[get_column_letter(columna)].width = ancho
    for fila in instrucciones.iter_rows(min_row=2):
        instrucciones.row_dimensions[fila[0].row].height = 34
        for celda in fila:
            celda.alignment = Alignment(wrap_text=True, vertical="center")
    for hoja, ultima in ((datos, 301), (ejemplos, 3)):
        for numero in range(2, ultima + 1):
            hoja[f"D{numero}"].number_format = "dd/mm/yyyy"
            hoja[f"F{numero}"].number_format = "@"
            hoja[f"G{numero}"].number_format = "@"
    for columna, opciones in (("E", ABREVIATURAS), ("H", ("SI", "NO")),
                              ("I", ("F", "M")), ("J", ("SI", "NO"))):
        lista = DataValidation(type="list", formula1='"' + ",".join(opciones) + '"', allow_blank=True)
        lista.showErrorMessage = True
        lista.errorTitle = "Valor inválido"
        lista.error = "Selecciona una opción de la lista o consulta las instrucciones."
        datos.add_data_validation(lista)
        lista.add(f"{columna}2:{columna}1048576")

    salida = BytesIO()
    libro.save(salida)
    libro.close()
    salida.seek(0)
    return salida
