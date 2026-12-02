const formulario = document.getElementById("form-categoria");
const motivo = formulario.elements.motivo;
const confirmar = document.getElementById("confirmar-categoria");
let enviando = false;

function actualizarConfirmacion() {
  confirmar.disabled = enviando || !motivo.value.trim() || !formulario.elements.categoria_id.value;
}
formulario.addEventListener("input", actualizarConfirmacion);
formulario.addEventListener("submit", (evento) => {
  if (enviando || !motivo.value.trim()) {
    evento.preventDefault();
    actualizarConfirmacion();
    return;
  }
  enviando = true;
  actualizarConfirmacion();
});
window.addEventListener("pageshow", () => {
  enviando = false;
  actualizarConfirmacion();
});
actualizarConfirmacion();
