document.querySelectorAll("[data-abrir-disciplina]").forEach(enlace => {
  const modal = document.getElementById("modal-" + enlace.dataset.abrirDisciplina);
  if (!modal || typeof modal.showModal !== "function") return;

  const formulario = modal.querySelector("form");
  const campo = formulario.querySelector("textarea");
  const confirmar = formulario.querySelector("[type=submit]");
  let enviando = false;
  let inicioFuera = false;

  function validar() {
    const longitudValida = campo.value.trim().length >= campo.minLength;
    confirmar.disabled = enviando || !longitudValida || !formulario.checkValidity();
  }

  enlace.addEventListener("click", evento => {
    if (evento.ctrlKey || evento.metaKey || evento.shiftKey || evento.altKey) return;
    evento.preventDefault();
    modal.showModal();
  });
  modal.querySelector("[data-cerrar-disciplina]").addEventListener("click", () => modal.close());
  modal.addEventListener("close", () => enlace.focus());

  const fuera = evento => {
    if (evento.target !== modal) return false;
    const {left, right, top, bottom} = modal.getBoundingClientRect();
    return evento.clientX < left || evento.clientX >= right ||
      evento.clientY < top || evento.clientY >= bottom;
  };
  modal.addEventListener("pointerdown", evento => { inicioFuera = fuera(evento); });
  modal.addEventListener("click", evento => {
    if (inicioFuera && fuera(evento)) modal.close();
    inicioFuera = false;
  });

  campo.addEventListener("input", validar);
  formulario.addEventListener("submit", evento => {
    validar();
    if (confirmar.disabled) {
      evento.preventDefault();
      return;
    }
    enviando = true;
    validar();
  });
  window.addEventListener("pageshow", () => {
    enviando = false;
    validar();
  });
  validar();
  if (modal.hasAttribute("data-reabrir")) modal.showModal();
});
