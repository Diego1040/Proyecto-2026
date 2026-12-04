const formulario = document.getElementById("form-categoria");
const motivo = formulario.elements.motivo;
const confirmar = document.getElementById("confirmar-categoria");
let enviando = false;

function actualizarConfirmacion() {
  const corto = motivo.value.trim().length < 10;
  motivo.setCustomValidity(corto ? "Escribe al menos 10 caracteres." : "");
  document.getElementById("ayuda-motivo").textContent = corto ? "Escribe al menos 10 caracteres." : "";
  confirmar.disabled = enviando || !formulario.checkValidity() || !formulario.elements.categoria_id.value;
}
formulario.addEventListener("input", actualizarConfirmacion);
formulario.addEventListener("submit", (evento) => {
  if (evento.defaultPrevented) return;
  if (enviando || !formulario.checkValidity()) {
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
window.addEventListener("beforeunload", evento => {
  if (!enviando && motivo.value.trim()) {
    evento.preventDefault();
    evento.returnValue = "";
  }
});
