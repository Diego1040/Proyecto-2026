(() => {
  "use strict";

  const modal = document.querySelector("[data-modal-retiro]");
  const abrir = document.querySelector("[data-abrir-retiro]");
  const cerrar = modal?.querySelector("[data-cerrar-retiro]");

  if (!modal || !abrir) return;

  // Sin soporte de <dialog>, no se permite enviar el retiro sin confirmacion.
  if (typeof modal.showModal !== "function") {
    abrir.disabled = true;
    abrir.title = "Este navegador no admite la ventana de confirmacion.";
    return;
  }

  abrir.addEventListener("click", () => modal.showModal());
  cerrar?.addEventListener("click", () => modal.close());

  // Un clic en el fondo oscuro cierra el modal; no ejecuta el retiro.
  modal.addEventListener("click", (event) => {
    if (event.target === modal) modal.close();
  });
})();
