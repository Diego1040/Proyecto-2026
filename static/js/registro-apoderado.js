(() => {
  const formulario = document.querySelector("[data-registro-apoderado], [data-habilitar-acceso-jugador], [data-alta-institucional]");
  if (formulario) {
    const guardar = formulario.querySelector('button[type="submit"]');
    const campos = [...formulario.querySelectorAll("input:not([type=hidden]), select")];
    const revisados = new Set();
    const institucional = formulario.hasAttribute("data-alta-institucional");
    let enviando = false;

    function actualizar() {
      let valido = true;
      for (const campo of campos) {
        const aviso = document.getElementById(campo.id + "_aviso");
        let error = "";
        if (campo.required && (campo.type === "checkbox" ? !campo.checked : !campo.value.trim())) {
          error = "Completa este campo.";
          if (campo.type === "checkbox") {
            error = formulario.hasAttribute("data-alta-institucional")
              ? "Confirma los datos y el rol." : "Confirma la identidad y el correo de destino.";
          }
        } else if (campo.matches("[data-rut]") && !window.AylluRut.esValido(campo.value)) {
          error = "RUT inválido: revisa los números y el dígito verificador.";
        } else if (!campo.validity.valid) {
          error = campo.validity.patternMismatch && campo.title ? campo.title : campo.validationMessage;
        }
        const errorServidor = institucional && campo.closest(".cat-campo").querySelector(".errorlist:not([hidden])");
        aviso.textContent = revisados.has(campo) && !errorServidor ? error : "";
        valido = valido && !error;
      }
      guardar.disabled = enviando || !valido;
      return valido;
    }

    for (const campo of campos) {
      const descripcion = [campo.getAttribute("aria-describedby"), campo.id + "_aviso"].filter(Boolean);
      campo.setAttribute("aria-describedby", descripcion.join(" "));
    }
    for (const evento of ["input", "change", "focusout"]) {
      formulario.addEventListener(evento, ({target}) => {
        if (campos.includes(target)) {
          if (institucional && evento !== "focusout") {
            const errorServidor = target.closest(".cat-campo").querySelector(".errorlist");
            if (errorServidor) errorServidor.hidden = true;
          }
          if (!institucional || evento === "focusout" || target.type === "checkbox") {
            revisados.add(target);
          }
          if (institucional && target.type !== "checkbox" && evento !== "focusout") {
            formulario.elements.verificado.checked = false;
          }
        }
        actualizar();
      });
    }
    formulario.addEventListener("submit", evento => {
      campos.forEach(campo => revisados.add(campo));
      if (!actualizar() || enviando) {
        evento.preventDefault();
        return;
      }
      enviando = true;
      actualizar();
    });
    window.addEventListener("pageshow", () => {
      enviando = false;
      actualizar();
    });
    actualizar();
  }

  const dialogo = document.querySelector("[data-modal-reenvio]");
  if (dialogo) {
    const abrir = document.querySelector("[data-abrir-reenvio]");
    abrir.addEventListener("click", () => dialogo.showModal());
    dialogo.querySelector("[data-cancelar-reenvio]").addEventListener("click", () => dialogo.close());
    dialogo.addEventListener("close", () => abrir.focus());
  }
})();
