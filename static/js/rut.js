/*
 * Formato y validación del RUT en el navegador (frontend).
 * Se aplica a todo <input data-rut>. El servidor vuelve a validar (backend).
 *  - Mientras se escribe: deja solo números y K, y formatea 12.345.678-5.
 *  - Al salir del campo: revisa el dígito verificador y avisa si no corresponde.
 */
(function () {
  "use strict";

  function limpiar(valor) {
    return (valor || "").toUpperCase().replace(/[^0-9K]/g, "").replace(/K(?=.)/g, "");
  }

  function formatear(valor) {
    var limpio = limpiar(valor).slice(0, 9);
    if (limpio.length < 2) return limpio;
    var cuerpo = limpio.slice(0, -1).replace(/^0+/, "");
    var dv = limpio.slice(-1);
    return cuerpo.replace(/\B(?=(\d{3})+(?!\d))/g, ".") + "-" + dv;
  }

  function digitoVerificador(cuerpo) {
    var suma = 0, multiplicador = 2;
    for (var i = cuerpo.length - 1; i >= 0; i--) {
      suma += parseInt(cuerpo.charAt(i), 10) * multiplicador;
      multiplicador = multiplicador === 7 ? 2 : multiplicador + 1;
    }
    var resto = 11 - (suma % 11);
    return resto === 11 ? "0" : resto === 10 ? "K" : String(resto);
  }

  function esValido(valor) {
    var limpio = limpiar(valor);
    if (limpio.length < 2) return false;
    var cuerpo = limpio.slice(0, -1);
    if (!/^\d+$/.test(cuerpo) || parseInt(cuerpo, 10) < 1000000) return false;
    return digitoVerificador(cuerpo) === limpio.slice(-1);
  }

  function entradaValida(valor) {
    return /^[0-9.\s-]*[0-9kK]?$/.test(valor) &&
      valor.replace(/[.\s-]/g, "").length <= 9;
  }

  function revisar(input) {
    if (!input.value) {
      input.setCustomValidity("");
      return;
    }
    input.setCustomValidity(
      esValido(input.value) && (!input.hasAttribute("data-rut-estricto") || entradaValida(input.value)) ? "" : "RUT inválido: revisa los números y el dígito verificador."
    );
  }

    document.querySelectorAll("input[data-rut]").forEach(function (input) {
    input.setAttribute("maxlength", "12");
    var aviso = document.getElementById(input.dataset.rutAviso);
    if (!aviso) {
      aviso = document.createElement("span");
      aviso.className = "yerro";
      aviso.setAttribute("aria-live", "polite");
      input.insertAdjacentElement("afterend", aviso);
    }

    var estricto = input.hasAttribute("data-rut-estricto");
    if (estricto) {
      function reemplazo(texto) {
        return input.value.slice(0, input.selectionStart) + texto + input.value.slice(input.selectionEnd);
      }

      // Comprueba la entrada completa antes de que maxlength pueda recortar un pegado.
      input.addEventListener("beforeinput", function (evento) {
        if (!evento.inputType.startsWith("insert") || evento.data === null) return;
        var siguiente = reemplazo(evento.data);
        if (!/^[0-9kK]+$/.test(evento.data) || !entradaValida(siguiente) ||
            (/k/i.test(siguiente) && limpiar(siguiente).length < 8)) {
          evento.preventDefault();
        }
      });
      input.addEventListener("paste", function (evento) {
        evento.preventDefault();
        var texto = evento.clipboardData.getData("text").trim();
        var siguiente = reemplazo(texto);
        if (!entradaValida(siguiente) || !esValido(siguiente)) {
          var mensaje = "Pega un RUT completo válido, sin caracteres adicionales.";
          input.setCustomValidity(mensaje);
          input.dispatchEvent(new Event("change", { bubbles: true }));
          aviso.textContent = mensaje;
          return;
        }
        input.value = formatear(siguiente);
        input.dispatchEvent(new Event("input", { bubbles: true }));
      });
    }

    if (input.value && (!estricto || entradaValida(input.value))) input.value = formatear(input.value);
    var anterior = input.value;
    input.addEventListener("input", function () {
      if (estricto && !entradaValida(input.value)) {
        // Resguarda ante entradas que el navegador no permita cancelar.
        input.value = anterior;
        input.setCustomValidity("Ingresa solo números y K como dígito verificador.");
        return;
      }
      var posicion = input.selectionStart;
      var digitos = limpiar(input.value.slice(0, posicion)).length;
      var alFinal = posicion === input.value.length;
      input.value = formatear(input.value);
      if (estricto) {
        if (!alFinal) {
          var cursor = 0;
          while (cursor < input.value.length && limpiar(input.value.slice(0, cursor)).length < digitos) cursor++;
          input.setSelectionRange(cursor, cursor);
        }
        revisar(input);
      } else {
        input.setCustomValidity("");
      }
      anterior = input.value;
      aviso.textContent = "";
    });
    input.addEventListener("blur", function () {
      revisar(input);
      if (!estricto) aviso.textContent = input.validationMessage;
    });
  });

  function formatearTextos(raiz) {
    raiz.querySelectorAll("[data-rut-visible]").forEach(function (elemento) {
      var rut = elemento.textContent.trim();
      if (esValido(rut)) elemento.textContent = formatear(rut);
    });
  }

  formatearTextos(document);
  window.AylluRut = { formatear: formatear, esValido: esValido, formatearTextos: formatearTextos };
})();
