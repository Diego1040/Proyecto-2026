(() => {
  const formulario = document.querySelector("[data-registro-apoderado], [data-habilitar-acceso-jugador]");
  if (formulario) {
    const guardar = formulario.querySelector('button[type="submit"]');
    const campos = [...formulario.querySelectorAll("input:not([type=hidden])")];
    const revisados = new Set();
    let enviando = false;

    function actualizar() {
      let valido = true;
      for (const campo of campos) {
        const aviso = document.getElementById(campo.id + "_aviso");
        let error = "";
        if (campo.required && (campo.type === "checkbox" ? !campo.checked : !campo.value.trim())) {
          error = campo.type === "checkbox" ? "Confirma la identidad y el correo de destino." : "Completa este campo.";
        } else if (campo.matches("[data-rut]") && !window.AylluRut.esValido(campo.value)) {
          error = "RUT inválido: revisa los números y el dígito verificador.";
        } else if (!campo.validity.valid) {
          error = campo.validity.patternMismatch && campo.title ? campo.title : campo.validationMessage;
        }
        aviso.textContent = revisados.has(campo) ? error : "";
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
        if (campos.includes(target)) revisados.add(target);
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
