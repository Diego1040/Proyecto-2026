(() => {
  const dialogo = document.querySelector("[data-dialogo-confirmar]");
  if (!dialogo) return;
  const area = document.querySelector("[data-area-confirmar], .rf-documental");
  const enviados = new Set();
  let pendiente;
  let autorizado;
  area.addEventListener("submit", event => {
    const form = event.target;
    if (form.method !== "post") return;
    if (enviados.has(form)) {
      event.preventDefault();
      return;
    }
    const operacion = form.elements.accion_pdf?.value;
    const mensajes = {
      quitar: "Se quitará el PDF del borrador. Las versiones publicadas conservarán su archivo.",
      reutilizar: form.hasAttribute("data-normativa") ? "Se utilizará el PDF vigente con la visibilidad seleccionada." : "Se utilizará el PDF publicado en la corrección del acta.",
      adjuntar: "Se guardará el PDF seleccionado en el borrador."
    };
    const mensaje = form.dataset.confirmar || mensajes[operacion];
    if (mensaje && autorizado !== form) {
      event.preventDefault();
      pendiente = {form, boton: event.submitter};
      dialogo.querySelector("h2").textContent = form.dataset.titulo || "Confirmar cambio de PDF";
      dialogo.querySelector("p").textContent = mensaje;
      dialogo.querySelector('[value="confirmar"]').classList.toggle("destructiva",
        form.hasAttribute("data-destructiva") || operacion === "quitar");
      dialogo.returnValue = "";
      dialogo.showModal();
    }
  }, true);
  dialogo.addEventListener("close", () => {
    if (pendiente && dialogo.returnValue === "confirmar") {
      autorizado = pendiente.form;
      pendiente.form.requestSubmit(pendiente.boton || undefined);
      autorizado = null;
    }
    pendiente = null;
  });
  area.addEventListener("submit", event => {
    if (!event.defaultPrevented && event.target.method === "post") enviados.add(event.target);
  });
  window.addEventListener("pageshow", () => enviados.clear());
})();
