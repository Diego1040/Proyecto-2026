(() => {
  document.querySelectorAll("[data-gj-rut]").forEach((elemento) => {
    const rut = elemento.textContent.trim();
    if (window.AylluRut?.esValido(rut)) elemento.textContent = window.AylluRut.formatear(rut);
  });

  const opciones = document.getElementById("gj-opciones-acceso");
  if (opciones) {
    const grupos = JSON.parse(opciones.textContent);
    const edad = document.getElementById("id_edad");
    const acceso = document.getElementById("id_acceso");
    edad.addEventListener("change", () => {
      const anterior = acceso.value;
      acceso.replaceChildren(...grupos[edad.value].map(([valor, etiqueta]) => new Option(etiqueta, valor)));
      acceso.value = grupos[edad.value].some(([valor]) => valor === anterior) ? anterior : "";
    });
  }

  const form = document.querySelector("[data-gestionar-antecedentes]");
  if (!form) return;
  const confirmar = form.querySelector('button[type="submit"]');
  const campos = Array.from(form.querySelectorAll("input:not([type=hidden])"));
  const iniciales = JSON.parse(document.getElementById("gj-valor-inicial").textContent);
  const modal = document.querySelector("[data-gj-modal]");
  const descartar = modal?.querySelector("[data-gj-descartar]");
  const editados = new Set();
  let enviando = false;

  function valorComparable(campo) {
    return campo.hasAttribute("data-gj-telefono")
      ? (campo.value.trim() === "+56 9" ? "" : campo.value.trim())
      : campo.value.trim();
  }

  function hayCambios() {
    return campos.some(campo => valorComparable(campo) !== iniciales[campo.name]);
  }

  function actualizar() {
    let valido = true;
    for (const campo of campos) {
      const error = campo.closest(".cat-campo").querySelector("[data-error-campo]");
      let mensaje = "";
      if (campo.required && !campo.value.trim()) mensaje = "Completa este campo.";
      else if (!campo.validity.valid) {
        mensaje = campo.validity.customError ? campo.validationMessage : (campo.title || "Revisa el valor de este campo.");
      }
      error.textContent = editados.has(campo) || campo.validity.customError ? mensaje : "";
      valido = valido && !mensaje;
    }
    confirmar.disabled = enviando || !valido || !hayCambios() || Boolean(descartar && !descartar.hidden);
    return !confirmar.disabled;
  }
  form.addEventListener("input", evento => {
    editados.add(evento.target);
    actualizar();
  });
  form.addEventListener("focusout", actualizar);
  document.addEventListener("submit", (evento) => {
    if (evento.target !== form) return;
    if (enviando || !actualizar()) {
      evento.preventDefault();
      evento.stopPropagation();
    }
  }, true);
  form.addEventListener("submit", (evento) => {
    if (evento.defaultPrevented) return;
    enviando = true;
    actualizar();
  });
  window.addEventListener("pageshow", () => { enviando = false; actualizar(); });
  if (modal && typeof modal.showModal === "function") {
    const abrir = document.querySelector("[data-gj-abrir-edicion]");
    function cerrar() {
      if (modal.hasAttribute("data-gj-autoabrir")) {
        window.location.replace(modal.dataset.gjDetalle);
        return;
      }
      form.reset();
      editados.clear();
      campos.forEach(campo => campo.setCustomValidity(""));
      descartar.hidden = true;
      modal.close();
      abrir.focus();
      actualizar();
    }
    function solicitarCierre() {
      if (enviando) return;
      if (hayCambios()) {
        descartar.hidden = false;
        actualizar();
        modal.querySelector("[data-gj-continuar]").focus();
      } else cerrar();
    }
    abrir.addEventListener("click", evento => {
      evento.preventDefault();
      modal.showModal();
      actualizar();
    });
    modal.querySelectorAll("[data-gj-cerrar]").forEach(boton => boton.addEventListener("click", solicitarCierre));
    modal.addEventListener("cancel", evento => {
      evento.preventDefault();
      solicitarCierre();
    });
    modal.querySelector("[data-gj-continuar]").addEventListener("click", () => {
      descartar.hidden = true;
      campos[0].focus();
      actualizar();
    });
    modal.querySelector("[data-gj-confirmar-descartar]").addEventListener("click", cerrar);
    if (modal.hasAttribute("data-gj-autoabrir")) modal.showModal();
  }
  actualizar();
})();
