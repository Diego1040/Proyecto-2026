// Pago manual: en una transferencia el número es obligatorio y se avisa junto
// al campo (el servidor también lo valida). Antes de registrar se muestra un
// resumen para confirmar, y el formulario se envía una sola vez.
const modalPago = document.getElementById("modal-confirmar-pago");
let formularioPendiente = null;
document.querySelectorAll("form[data-pago-manual]").forEach(form => {
  const medio = form.elements.medio_pago;
  const referencia = form.elements.referencia;
  const etiqueta = form.querySelector("[data-etiqueta-referencia]");
  const error = form.querySelector("[data-error-referencia]");
  form.dataset.enviando = "";
  function actualizar() {
    const transferencia = medio.value === "TRANSFERENCIA";
    const opciones = {
      EFECTIVO: ["Referencia del recibo", "N.º de recibo"],
      TRANSFERENCIA: ["Número de transferencia", "Ej.: 123456789"],
      POS: ["Referencia del voucher", "N.º de operación POS"],
      OTRO: ["Referencia del pago", "Identificador del pago"],
    };
    const [nombre, ejemplo] = opciones[medio.value];
    etiqueta.textContent = nombre + (transferencia ? " (obligatorio)" : " (opcional)");
    referencia.placeholder = ejemplo;
    referencia.required = transferencia;
    if (!transferencia || referencia.value.trim()) error.textContent = "";
  }
  medio.addEventListener("change", actualizar);
  referencia.addEventListener("input", actualizar);
  form.addEventListener("submit", event => {
    if (form.dataset.confirmado === "1") {
      if (form.dataset.enviando === "1") { event.preventDefault(); return; }
      form.dataset.enviando = "1";
      return;
    }
    event.preventDefault();
    if (medio.value === "TRANSFERENCIA" && !referencia.value.trim()) {
      error.textContent = "Indica el número de la transferencia.";
      referencia.focus();
      return;
    }
    if (!modalPago || typeof modalPago.showModal !== "function") {
      form.dataset.confirmado = "1"; form.requestSubmit(); return;
    }
    const esTransferencia = medio.value === "TRANSFERENCIA";
    modalPago.querySelector("[data-modal-jugador]").textContent = form.dataset.jugador;
    modalPago.querySelector("[data-modal-cuota]").textContent = form.dataset.cuota;
    modalPago.querySelector("[data-modal-monto]").textContent = form.dataset.monto;
    modalPago.querySelector("[data-modal-medio]").textContent = medio.options[medio.selectedIndex].text;
    modalPago.querySelector("[data-modal-ref-etiqueta]").textContent = esTransferencia ? "N° de transferencia" : "Referencia";
    modalPago.querySelector("[data-modal-referencia]").textContent = referencia.value.trim() || "Sin referencia";
    formularioPendiente = form;
    modalPago.showModal();
    modalPago.querySelector("[data-confirmar-modal-pago]").focus();
  });
  actualizar();
});
if (modalPago) {
  modalPago.querySelector("[data-cerrar-modal-pago]").addEventListener("click", () => modalPago.close());
  modalPago.addEventListener("cancel", evento => evento.preventDefault());
  modalPago.querySelector("[data-confirmar-modal-pago]").addEventListener("click", () => {
    if (!formularioPendiente) return;
    const boton = modalPago.querySelector("[data-confirmar-modal-pago]");
    boton.disabled = true; boton.textContent = "Registrando…";
    formularioPendiente.dataset.confirmado = "1";
    formularioPendiente.requestSubmit();
  });
}
window.addEventListener("pageshow", () => {
  document.querySelectorAll("form[data-pago-manual]").forEach(f => { f.dataset.enviando = ""; f.dataset.confirmado = ""; });
  if (modalPago) { const b = modalPago.querySelector("[data-confirmar-modal-pago]"); b.disabled = false; b.textContent = "Confirmar pago"; }
});

const modalDetalle = document.getElementById("modal-detalle-tesoreria");
const tituloDetalle = modalDetalle.querySelector("[data-titulo-detalle]");
const contenidoDetalle = modalDetalle.querySelector("[data-contenido-detalle]");
let inicioFueraDelDetalle = false;

document.querySelector(".gestion-tesoreria").addEventListener("click", evento => {
  const boton = evento.target.closest("[data-detalle]");
  if (!boton) return;
  const plantilla = document.getElementById(boton.dataset.detalle);
  tituloDetalle.textContent = plantilla.dataset.titulo;
  contenidoDetalle.replaceChildren(plantilla.content.cloneNode(true));
  modalDetalle.scrollTop = 0;
  modalDetalle.showModal();
});
modalDetalle.addEventListener("pointerdown", evento => {
  inicioFueraDelDetalle = evento.target === modalDetalle;
});
modalDetalle.addEventListener("click", evento => {
  if (evento.target.closest("[data-cerrar-detalle]") ||
      (inicioFueraDelDetalle && evento.target === modalDetalle)) modalDetalle.close();
  inicioFueraDelDetalle = false;
});
modalDetalle.addEventListener("close", () => contenidoDetalle.replaceChildren());

const listaPagos = document.getElementById("lista-pagos");
function cerrarFormulario(formulario) {
  formulario.classList.add("oculto");
  document.querySelector('[aria-controls="' + formulario.id + '"]').setAttribute("aria-expanded", "false");
}
listaPagos?.addEventListener("click", event => {
  const boton = event.target.closest("[data-reg]");
  if (!boton) return;
  const formulario = document.getElementById(boton.getAttribute("aria-controls"));
  const abrir = formulario.classList.contains("oculto");
  listaPagos.querySelectorAll("form[data-pago-manual]:not(.oculto)").forEach(cerrarFormulario);
  if (abrir) {
    formulario.classList.remove("oculto");
    boton.setAttribute("aria-expanded", "true");
    formulario.elements.medio_pago.focus();
  }
});
listaPagos?.querySelectorAll(".grupo-jugador").forEach(grupo => {
  grupo.addEventListener("toggle", () => {
    if (!grupo.open) grupo.querySelectorAll("form[data-pago-manual]:not(.oculto)").forEach(cerrarFormulario);
  });
});
