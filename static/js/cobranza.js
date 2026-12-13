const buscadorCobranza = document.querySelector("[data-buscador-seleccionable]");
if (buscadorCobranza) {
  buscadorCobranza.addEventListener("seleccion-cambiada", () => {
    if (!buscadorCobranza.seleccion) return;
    const url = new URL(buscadorCobranza.dataset.url, location.href);
    url.searchParams.set("jugador", buscadorCobranza.seleccion.id);
    location.assign(url);
  });
  buscadorCobranza.querySelector("[data-quitar-seleccion]").addEventListener("click", () => {
    location.assign(buscadorCobranza.dataset.url);
  });
}

async function copiarTelefono(numero, texto, boton) {
  try {
    await navigator.clipboard.writeText(numero);
    boton.textContent = "Copiado";
  } catch {
    const rango = document.createRange();
    rango.selectNodeContents(texto);
    const seleccion = window.getSelection();
    seleccion.removeAllRanges();
    seleccion.addRange(rango);
    boton.textContent = "Número seleccionado";
  }
}

document.querySelectorAll("[data-copiar-tabla]").forEach(boton => {
  boton.addEventListener("click", () => {
    const texto = boton.parentElement.querySelector("[data-texto-telefono]");
    copiarTelefono(texto.textContent.trim(), texto, boton);
  });
});

const formularioAviso = document.querySelector("[data-aviso]");
if (formularioAviso) {
  const form = formularioAviso;
  const telefonos = JSON.parse(document.getElementById("telefonos-aviso").textContent);
  const copiar = form.querySelector("[data-copiar]");
  const telefono = form.querySelector("[data-telefono]");
  const fecha = form.elements.fecha_aviso;
  const campoFecha = document.getElementById("campo-fecha-aviso");
  const resumenFecha = form.querySelector("[data-resumen-fecha]");
  const fechaVisible = form.querySelector("[data-fecha-visible]");
  const cambiarFecha = form.querySelector("[data-cambiar-fecha]");
  const mensaje = form.elements.detalle;
  const ayudaMedio = form.querySelector("[data-ayuda-medio]");
  const caracteres = form.querySelector("[data-caracteres]");
  const enviar = form.querySelector('[type="submit"]');

  let editandoFecha = Boolean(campoFecha.querySelector(".errorlist")) || fecha.value !== fecha.max;
  let numero = "";

  function actualizar() {
    const usuario = form.elements.usuario_destinatario;
    const apoderado = form.elements.apoderado_sin_cuenta;
    const cuenta = usuario?.value;
    const contacto = cuenta ? usuario : apoderado;
    const telefonoElegido = telefonos[(cuenta ? "usuario-" : "apoderado-") + contacto?.value] || "";
    if (telefono) {
      telefono.textContent = telefonoElegido || (contacto?.value ? "Sin teléfono registrado" : "Selecciona un destinatario para consultar su teléfono.");
    }
    if (copiar) {
      copiar.hidden = !telefonoElegido;
      if (numero !== telefonoElegido) copiar.textContent = "Copiar teléfono";
    }
    numero = telefonoElegido;

    const medio = form.elements.medio.value;
    const correo = medio === "Correo electrónico";
    fecha.readOnly = correo;
    if (correo) {
      fecha.value = fecha.max;
      editandoFecha = false;
    }
    resumenFecha.hidden = false;
    cambiarFecha.hidden = !medio || correo;
    cambiarFecha.setAttribute("aria-expanded", String(editandoFecha));
    cambiarFecha.textContent = editandoFecha ? "Ocultar calendario" : "Cambiar fecha";
    // Mantiene visibles los errores de una validación previa del servidor.
    campoFecha.hidden = !editandoFecha && !campoFecha.querySelector(".errorlist");
    fechaVisible.textContent = fecha.value ? fecha.value.split("-").reverse().join("/") : "Selecciona la fecha";
    cambiarFecha.disabled = editandoFecha && !fecha.validity.valid;

    const ayuda = correo ? "Se solicitará el envío de correo al destinatario autorizado."
      : "Registra una comunicación externa. Realiza la llamada o el envío por el medio seleccionado.";
    const interno = cuenta ? "El mensaje quedará disponible en Avisos de Tesorería." : "El historial conservará el registro de la comunicación.";
    ayudaMedio.textContent = [ayuda, interno].join(" ");
    caracteres.textContent = `${mensaje.value.length} / ${mensaje.maxLength} caracteres`;
    const destinatario = contacto?.selectedOptions[0]?.textContent.trim();
    form.dataset.confirmar = [
      form.dataset.jugador,
      [destinatario, medio, fechaVisible.textContent].filter(Boolean).join(" · "),
      mensaje.value.trim(), ayuda, interno,
    ].join("\n\n");
    enviar.disabled = !contacto?.value || Boolean(cuenta && apoderado?.value) ||
      Boolean(correo && !cuenta) || !mensaje.value.trim() || !form.checkValidity();
  }

  cambiarFecha.addEventListener("click", () => {
    editandoFecha = !editandoFecha;
    actualizar();
    if (editandoFecha) fecha.focus();
  });
  form.querySelector("[data-plantilla]").addEventListener("change", event => {
    if (event.target.value) mensaje.value = event.target.value;
    actualizar();
  });
  form.addEventListener("input", actualizar);
  copiar?.addEventListener("click", () => copiarTelefono(numero, telefono, copiar));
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
