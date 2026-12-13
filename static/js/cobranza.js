const buscadorCobranza = document.querySelector("[data-buscador-seleccionable]");
buscadorCobranza?.addEventListener("seleccion-cambiada", () => {
  if (!buscadorCobranza.seleccion) return;
  const url = new URL(buscadorCobranza.dataset.url, location.href);
  url.searchParams.set("jugador", buscadorCobranza.seleccion.id);
  location.assign(url);
});

const formularioAviso = document.querySelector("[data-aviso]");
if (formularioAviso) {
  const form = formularioAviso;
  const telefonos = JSON.parse(document.getElementById("telefonos-aviso").textContent);
  const copiar = form.querySelector("[data-copiar]");
  const telefono = form.querySelector("[data-telefono]");
  let numero = "";
  function actualizar() {
    const usuario = form.elements.usuario_destinatario;
    const apoderado = form.elements.apoderado_sin_cuenta;
    const cuenta = usuario?.value;
    const contacto = cuenta ? usuario : apoderado;
    numero = telefonos[(cuenta ? "usuario-" : "apoderado-") + contacto?.value] || "";
    if (telefono) telefono.textContent = numero || "Sin teléfono seleccionado";
    if (copiar) copiar.hidden = !numero;
    const medio = form.elements.medio.value;
    const correo = medio === "Correo electrónico";
    const fecha = form.elements.fecha_aviso;
    fecha.readOnly = correo;
    if (correo) fecha.value = fecha.max;
    const ayuda = correo ? "Se enviará un correo al destinatario autorizado."
      : "Comunicación externa: solo se registra el aviso, sin enviar correo ni mensajes al teléfono.";
    const interno = cuenta ? "También estará disponible en Avisos de Tesorería." : "Sin cuenta destinataria no se publica un aviso interno.";
    form.querySelector("[data-ayuda-medio]").textContent = ayuda + " " + interno;
    const mensaje = form.elements.detalle.value.trim();
    form.dataset.confirmar = [form.dataset.jugador, contacto?.selectedOptions[0]?.textContent, fecha.value, medio, mensaje, ayuda, interno].join("\n");
    form.querySelector('[type="submit"]').disabled = !contacto?.value || !!(cuenta && apoderado?.value) || !mensaje || !form.checkValidity();
  }
  form.querySelector("[data-plantilla]").addEventListener("change", event => {
    if (event.target.value) form.elements.detalle.value = event.target.value;
    actualizar();
  });
  form.addEventListener("input", actualizar);
  copiar?.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(numero);
      telefono.textContent = numero + " · Copiado";
    } catch {
      const rango = document.createRange();
      rango.selectNodeContents(telefono);
      const seleccion = window.getSelection();
      seleccion.removeAllRanges();
      seleccion.addRange(rango);
      telefono.title = "Número seleccionado para copiar";
    }
  });
  actualizar();
}
document.querySelectorAll("[data-abrir]").forEach(boton => {
  const dialogo = document.getElementById(boton.dataset.abrir);
  boton.addEventListener("click", () => dialogo.showModal());
  dialogo.addEventListener("click", event => {
    const rect = dialogo.getBoundingClientRect();
    if (event.target === dialogo && (event.clientX < rect.left || event.clientX > rect.right ||
        event.clientY < rect.top || event.clientY > rect.bottom)) dialogo.close();
  });
  if (location.hash === "#" + dialogo.id) dialogo.showModal();
});
