document.querySelectorAll("[data-rf017-abrir]").forEach(boton => {
  const modal = document.getElementById(boton.dataset.rf017Abrir);
  boton.addEventListener("click", () => modal.showModal());
  modal.addEventListener("close", () => boton.focus());
  modal.querySelector("[data-rf017-cerrar]")?.addEventListener("click", () => modal.close());
  if (modal.hasAttribute("data-rf017-detalle")) {
    const fuera = evento => {
      const {left, right, top, bottom} = modal.getBoundingClientRect();
      return evento.target === modal && (evento.clientX < left || evento.clientX >= right ||
        evento.clientY < top || evento.clientY >= bottom);
    };
    let inicioFuera = false;
    modal.addEventListener("pointerdown", evento => { inicioFuera = fuera(evento); });
    modal.addEventListener("click", evento => {
      if (inicioFuera && fuera(evento)) modal.close();
    });
  }
});

const reincorporar = document.querySelector("[data-rf017-reincorporar]");
if (reincorporar) {
  const confirmar = reincorporar.querySelector("button[type=submit]");
  reincorporar.addEventListener("submit", evento => {
    if (confirmar.disabled) evento.preventDefault();
    else confirmar.disabled = true;
  });
  window.addEventListener("pageshow", () => { confirmar.disabled = false; });
}

(() => {
  const form = document.getElementById("inactividad");
  if (!form) return;
  const abrir = document.getElementById("abrir-inactividad");
  abrir.addEventListener("click", () => {
    form.hidden = false;
    abrir.hidden = true;
    abrir.setAttribute("aria-expanded", "true");
    form.querySelector("select, input[type=date]").focus();
  });
  const campos = Array.from(form.querySelectorAll("select, textarea, input[type=date]"));
  const boton = form.querySelector("button[type=submit]");
  const valores = () => campos.map(campo => campo.value);
  const iniciales = valores();
  let enviando = false;
  const tocados = new Set();

  function validar() {
    for (const campo of campos) {
      if (campo.name === "observaciones") {
        campo.setCustomValidity(campo.value.trim().length < 10 ? "Escribe al menos 10 caracteres de justificación." : "");
      }
      const error = form.querySelector('[data-error="' + campo.name + '"]');
      error.textContent = tocados.has(campo) && !campo.validity.valid ? campo.validationMessage : "";
      if (tocados.has(campo)) {
        const grupo = campo.closest(".cat-campo");
        const anterior = grupo.querySelector("ul.errorlist");
        if (anterior) anterior.hidden = true;
        const ayuda = grupo.querySelector("[id$='_helptext']");
        if (ayuda) ayuda.hidden = Boolean(error.textContent);
      }
      if (tocados.has(campo)) campo.setAttribute("aria-invalid", String(!campo.validity.valid));
    }
    boton.disabled = enviando || !form.checkValidity();
  }
  form.addEventListener("focusout", e => { tocados.add(e.target); validar(); });
  form.addEventListener("input", validar);
  form.addEventListener("submit", e => {
    if (e.defaultPrevented) return;
    if (enviando || !form.checkValidity()) e.preventDefault();
    else enviando = true;
    validar();
  });
  window.addEventListener("pageshow", () => { enviando = false; validar(); });
  window.addEventListener("beforeunload", e => {
    if (!enviando && (form.hasAttribute("data-pendiente") || valores().some((v, i) => v !== iniciales[i]))) {
      e.preventDefault();
      e.returnValue = "";
    }
  });
  validar();
})();
