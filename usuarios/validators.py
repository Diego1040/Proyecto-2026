import re

from django import forms
from django.conf import settings
from django.utils.safestring import mark_safe
from django.core.exceptions import ValidationError


EDAD_MINIMA_JUGADOR = getattr(settings, "AYLLU_EDAD_MINIMA_JUGADOR", 4)
EDAD_MAXIMA_JUGADOR = getattr(settings, "AYLLU_EDAD_MAXIMA_JUGADOR", 60)


# Atributos del campo RUT para el navegador: static/js/rut.js lo formatea
# como 12.345.678-5 mientras se escribe y revisa el dígito verificador.
ATRIBUTOS_RUT = {
    "data-rut": "",
    "placeholder": "12.345.678-5",
    "autocomplete": "off",
    "maxlength": "12",
}


ERROR_IDENTIDAD_INSCRIPCION = (
    "No es posible completar esta inscripción automáticamente. "
    "Solicita revisión administrativa."
)


def normalizar_rut(rut: str) -> str:
    """
    Normaliza un RUT chileno al formato XXXXXXXX-X.

    Ejemplos:
        12.345.678-5 -> 12345678-5
        123456785    -> 12345678-5
        12.345.678-k -> 12345678-K
        011111111-1 -> 11111111-1
    """
    if not rut:
        return rut

    rut_limpio = re.sub(r"[.\s-]", "", str(rut)).upper()

    if len(rut_limpio) < 2:
        return rut_limpio

    cuerpo = rut_limpio[:-1]
    digito_verificador = rut_limpio[-1]

    if cuerpo.isdecimal():
        cuerpo = cuerpo.lstrip("0") or "0"

    return f"{cuerpo}-{digito_verificador}"


ERROR_TELEFONO = (
    "Ingresa un celular chileno válido: +56 9 seguido de 8 dígitos, por ejemplo +56 9 1234 5678."
)

# Para el navegador (frontend): mismo criterio que validar_telefono
PATRON_TELEFONO_HTML = r"\s*(\+?56)?[\s\-.]*9([\s\-.]*\d){8}\s*"
ATRIBUTOS_TELEFONO = {
    "autocomplete": "tel",
    "inputmode": "tel",
    "placeholder": "+56 9 1234 5678",
    "pattern": PATRON_TELEFONO_HTML,
    "title": "Celular chileno: +56 9 y 8 dígitos",
    "maxlength": "15",
    "data-telefono": "cl",
}

# Observación del profe: el teléfono viene con +56 9 y solo se escriben los 8 dígitos.
# El navegador deja fijo "+56 9 ", acepta solo números y formatea +56 9 1234 5678.
# El servidor vuelve a validar con validar_telefono (por si el navegador no ejecuta JS).
_SCRIPT_TELEFONO = """<script>(function(){if(window.aylluTelefono)return;window.aylluTelefono=1;
function f(v){var d=(v||"").replace(/\\D/g,"");function q(x){if(x.indexOf("569")===0)return x.slice(3);if(x.indexOf("56")===0)return x.slice(2);return x;}
d=q(d);if(d.length>8)d=q(d);if(d.length>8&&d.charAt(0)==="9")d=d.slice(1);d=d.slice(0,8);
return "+56 9 "+(d.length>4?d.slice(0,4)+" "+d.slice(4):d);}
function completo(v){var d=v.trim().replace(/[\\s\\-().]/g,""),m=/^(?:\\+?56)?(9[0-9]{8})$/.exec(d);
return m?"+56 9 "+m[1].slice(1,5)+" "+m[1].slice(5):null;}
function estricto(i){
var prefijo="+56 9 ",anterior=i.value;
function cambiar(v){i.value=v;anterior=v;i.setCustomValidity("");}
function avisar(){i.setCustomValidity("Pega un celular chileno válido con ocho dígitos después de +56 9.");i.dispatchEvent(new Event("input",{bubbles:true}));}
if(completo(i.value))cambiar(completo(i.value));
i.addEventListener("focus",function(){if(!i.value)cambiar(prefijo);});
i.addEventListener("beforeinput",function(e){
if(e.inputType.indexOf("insert")===0&&e.inputType!=="insertFromPaste"&&e.data!==null){
if(/^[0-9]{1,8}$/.test(e.data)&&(!i.value||(i.selectionStart===0&&i.selectionEnd===i.value.length))){
e.preventDefault();cambiar(prefijo+e.data.slice(0,4)+(e.data.length>4?" "+e.data.slice(4):""));i.dispatchEvent(new Event("input",{bubbles:true}));return;}
if(!/^[0-9]+$/.test(e.data)||i.selectionStart<prefijo.length||i.value.slice(prefijo.length).replace(/\\D/g,"").length-i.value.slice(i.selectionStart,i.selectionEnd).replace(/\\D/g,"").length+e.data.length>8)e.preventDefault();
}
});
i.addEventListener("input",function(e){
if(!e.isTrusted)return;
if(!i.value){cambiar("");return;}
if(i.value.indexOf(prefijo)===0&&/^[0-9 ]{0,9}$/.test(i.value.slice(prefijo.length))){
var d=i.value.slice(prefijo.length).replace(/ /g,"");
if(d.length<=8){cambiar(prefijo+d.slice(0,4)+(d.length>4?" "+d.slice(4):""));return;}
}
i.value=anterior;
});
i.addEventListener("paste",function(e){e.preventDefault();var v=e.clipboardData.getData("text"),n=completo(v);
if(!n&&/^[0-9]{8}$/.test(v.trim()))n=completo("9"+v.trim());
if(!n){avisar();return;}cambiar(n);i.dispatchEvent(new Event("input",{bubbles:true}));});
i.addEventListener("blur",function(){if(i.value===prefijo)cambiar("");});
i.form?.addEventListener("reset",function(){setTimeout(function(){anterior=i.value;i.setCustomValidity("");},0);});
}
function iniciar(i){if(i.dataset.telefono==="cl-estricto"){estricto(i);return;}if(i.value)i.value=f(i.value);
i.addEventListener("focus",function(){if(!i.value)i.value="+56 9 ";});
i.addEventListener("input",function(){i.value=f(i.value);});
i.addEventListener("blur",function(){if(i.value.replace(/\\D/g,"")==="569")i.value="";});}
function todos(){document.querySelectorAll("input[data-telefono]").forEach(iniciar);}
if(document.readyState==="loading")document.addEventListener("DOMContentLoaded",todos);else todos();})();</script>"""


class TelefonoInput(forms.TextInput):
    """Campo de celular chileno con +56 9 fijo (se usa en todos los formularios con teléfono)."""

    def __init__(self, attrs=None):
        super().__init__(attrs={**ATRIBUTOS_TELEFONO, **(attrs or {})})

    def render(self, name, value, attrs=None, renderer=None):
        return mark_safe(super().render(name, value, attrs, renderer) + _SCRIPT_TELEFONO)


def validar_telefono(valor: str) -> str:
    """
    Valida un celular chileno y lo devuelve en formato estándar +56 9 XXXX XXXX.

    - Se puede escribir con o sin +56 (912345678, +56912345678, +56 9 1234-5678).
    - Debe ser un celular: 9 dígitos que comienzan con 9.
    - Un valor vacío se acepta; la obligatoriedad la decide cada formulario.
    """
    valor = (valor or "").strip()
    if not valor:
        return valor
    digitos = re.sub(r"[\s\-().]", "", valor)
    coincidencia = re.fullmatch(r"(?:\+?56)?(9\d{8})", digitos)
    if not coincidencia:
        raise ValidationError(ERROR_TELEFONO)
    numero = coincidencia.group(1)
    return f"+56 {numero[0]} {numero[1:5]} {numero[5:]}"
    
def validar_rut(rut: str) -> None:
    """
    Valida formato y dígito verificador de un RUT chileno.
    """
    rut_normalizado = normalizar_rut(rut)

    patron = r"^(\d+)-([\dK])$"
    coincidencia = re.match(patron, rut_normalizado)

    if not coincidencia:
        raise ValidationError("Ingrese un RUT válido.")

    cuerpo, digito_verificador = coincidencia.groups()

    suma = 0
    multiplicador = 2

    for digito in reversed(cuerpo):
        suma += int(digito) * multiplicador

        multiplicador += 1

        if multiplicador > 7:
            multiplicador = 2

    resto = 11 - (suma % 11)

    if resto == 11:
        digito_calculado = "0"
    elif resto == 10:
        digito_calculado = "K"
    else:
        digito_calculado = str(resto)

    if digito_verificador != digito_calculado:
        raise ValidationError("El dígito verificador del RUT no es válido.")


def validar_identidad_perfil(perfil):
    """El doble perfil adulto requiere una cuenta explícita del mismo RUT."""
    # Importación diferida: los modelos también utilizan estos validadores.
    from .models import Apoderado, Jugador

    if not perfil.rut:
        return

    rut = normalizar_rut(perfil.rut)
    if perfil.usuario_id and normalizar_rut(perfil.usuario.rut) != rut:
        raise ValidationError({
            "usuario": "El RUT de la cuenta debe coincidir con el del perfil.",
        })

    otro_modelo = Apoderado if isinstance(perfil, Jugador) else Jugador
    otro = otro_modelo.objects.using(perfil._state.db).filter(rut=rut).first()
    if otro is None:
        return

    jugador = perfil if isinstance(perfil, Jugador) else otro
    if not (
        perfil.usuario_id
        and perfil.usuario_id == otro.usuario_id
        and jugador.edad is not None
        and jugador.edad >= 18
    ):
        raise ValidationError(ERROR_IDENTIDAD_INSCRIPCION)


def validar_relacion_apoderado_jugador(*, jugador, apoderado):
    """Un menor no puede representarse a sí mismo, ni en vínculos inactivos."""
    if jugador.edad is not None and jugador.edad < 18 and (
        normalizar_rut(jugador.rut) == normalizar_rut(apoderado.rut)
        or (jugador.usuario_id and jugador.usuario_id == apoderado.usuario_id)
    ):
        raise ValidationError(ERROR_IDENTIDAD_INSCRIPCION)


def validar_reutilizacion_apoderado(apoderado, datos):
    """Un perfil público sin cuenta se reutiliza sin modificar su identidad."""
    def comparable(campo, valor):
        valor = (valor or "").strip().casefold()
        if campo == "telefono":
            # +56912345678 y +56 9 1234 5678 son el mismo número
            return re.sub(r"\D", "", valor)[-9:]
        return valor

    if apoderado.usuario_id or any(
        comparable(campo, getattr(apoderado, campo))
        != comparable(campo, datos.get(f"{campo}_apoderado"))
        for campo in ("nombres", "apellidos", "telefono", "email")
    ):
        raise ValidationError(ERROR_IDENTIDAD_INSCRIPCION)


# Parentesco (observación del docente RF-001): lista cerrada, no texto libre.
# Se guarda la etiqueta legible, así no hace falta migrar la base de datos.
PARENTESCOS = (
    "Madre",
    "Padre",
    "Abuelo/a",
    "Tío/a",
    "Hermano/a mayor de edad",
    "Tutor/a legal",
    "Otro familiar responsable",
)
_ALIAS_PARENTESCO = {
    "tutor": "Tutor/a legal",
    "tutora": "Tutor/a legal",
    "abuelo": "Abuelo/a",
    "abuela": "Abuelo/a",
    "tio": "Tío/a",
    "tía": "Tío/a",
    "tia": "Tío/a",
    "tío": "Tío/a",
}
OPCIONES_PARENTESCO = [("", "Selecciona el parentesco")] + [(p, p) for p in PARENTESCOS]
ERROR_PARENTESCO = "Selecciona un parentesco de la lista."


def normalizar_parentesco(valor):
    """Devuelve la opción oficial de la lista, o "" si el valor no corresponde."""
    texto = (valor or "").strip().casefold()
    if not texto:
        return ""
    for opcion in PARENTESCOS:
        if opcion.casefold() == texto:
            return opcion
    return _ALIAS_PARENTESCO.get(texto, "")


def validar_parentesco(valor):
    """Vacío se acepta (la obligatoriedad la decide el formulario); otro valor debe ser de la lista."""
    if not (valor or "").strip():
        return ""
    parentesco = normalizar_parentesco(valor)
    if not parentesco:
        raise ValidationError(ERROR_PARENTESCO)
    return parentesco


class ContrasenaRobustaValidator:
    """
    Contraseña robusta (observación del docente): además de los validadores
    de Django (largo mínimo, contraseñas comunes, solo números, parecida al RUT
    o nombre), exige mayúscula, minúscula, número y símbolo.
    """

    REGLAS = (
        (r"[A-ZÁÉÍÓÚÑ]", "una letra mayúscula"),
        (r"[a-záéíóúñ]", "una letra minúscula"),
        (r"\d", "un número"),
        (r"[^A-Za-zÁÉÍÓÚÑáéíóúñ0-9]", "un símbolo (por ejemplo . - _ ! @ #)"),
    )

    def validate(self, password, user=None):
        faltan = [texto for patron, texto in self.REGLAS if not re.search(patron, password or "")]
        if faltan:
            raise ValidationError(
                "La contraseña debe tener al menos " + ", ".join(faltan) + ".",
                code="contrasena_debil",
            )

    def get_help_text(self):
        return "Debe incluir mayúscula, minúscula, número y símbolo."

CARACTERES_NOMBRE = r"[A-Za-zÁÉÍÓÚÜÑáéíóúüñ' \-]"
PATRON_NOMBRE_HTML = CARACTERES_NOMBRE + "{2,50}"

def validar_nombre_persona(valor, *, longitud_maxima=50):
    valor = " ".join((valor or "").split())
    if not valor:
        return valor
    if not re.fullmatch(CARACTERES_NOMBRE + rf"{{2,{longitud_maxima}}}", valor):
        raise ValidationError(f"Usa solo letras, espacios, guion o apóstrofe (entre 2 y {longitud_maxima} caracteres).")
    if len(re.findall(r"[A-Za-zÁÉÍÓÚÜÑáéíóúüñ]", valor)) < 2:
        raise ValidationError("El nombre debe tener al menos dos letras.")
    for palabra in re.split(r"[ \-]+", valor):
        if palabra and not re.search(r"[AEIOUYÁÉÍÓÚÜaeiouyáéíóúü]", palabra):
            raise ValidationError("Escribe un nombre real: cada palabra debe tener al menos una vocal.")
    if re.search(r"[b-df-hj-np-tv-xzñ]{5,}", valor.lower()):
        raise ValidationError("Escribe un nombre real: tiene demasiadas consonantes seguidas.")
    if re.search(r"(.)\1\1", valor.lower()):
        raise ValidationError("Escribe un nombre real: no repitas la misma letra tres veces seguidas.")
    return valor
