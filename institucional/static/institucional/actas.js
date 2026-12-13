(() => {
  "use strict";
  const area = document.querySelector(".rf-actas");
  if (!area) return;

  function vigilarPDF(campo, actualizar) {
    campo.addEventListener("change", async () => {
      const archivo = campo.files[0];
      campo.setCustomValidity("");
      if (archivo) {
        let error = "";
        if (!/\.pdf$/i.test(archivo.name)) error = "Selecciona un archivo PDF.";
        else if (!archivo.size || archivo.size > 5 * 1024 * 1024) error = "El PDF debe tener contenido y pesar hasta 5 MiB.";
        else {
          campo.setCustomValidity("Comprobando el documento…");
          actualizar();
          try {
            if (await archivo.slice(0, 5).text() !== "%PDF-") error = "El contenido del archivo no corresponde a un PDF.";
          } catch { error = "No se pudo leer el documento."; }
        }
        if (campo.files[0] !== archivo) return;
        campo.setCustomValidity(error);
        if (error) campo.reportValidity();
      }
      actualizar();
    });
  }

  area.querySelectorAll("[data-adjunto]").forEach(form => {
    vigilarPDF(form.elements.archivo, () => {
      form.querySelector("button").disabled = !form.checkValidity();
    });
  });
  const filtros = area.querySelector(".filtros-acta");
  if (filtros?.elements.desde) {
    const actualizar = () => { filtros.elements.hasta.min = filtros.elements.desde.value; };
    filtros.addEventListener("input", actualizar);
    actualizar();
  }

  const form = area.querySelector(".form-acta");
  if (!form) return;
  const inicial = JSON.parse(document.getElementById("acta-inicial").textContent);
  const campos = form.elements;
  const modo = form.dataset.modo;
  const zona = form.querySelector("[data-zona-pdf]");
  if (zona) {
    const campo = campos.archivo;
    const estado = zona.querySelector("[data-estado-pdf]");
    const quitar = zona.querySelector("[data-quitar-seleccion]");
    zona.addEventListener("dragover", event => {
      event.preventDefault();
      zona.classList.add("arrastrando");
    });
    zona.addEventListener("dragleave", () => zona.classList.remove("arrastrando"));
    zona.addEventListener("drop", event => {
      event.preventDefault();
      zona.classList.remove("arrastrando");
      if (event.dataTransfer.files.length !== 1) {
        estado.textContent = "Arrastra un solo PDF. Se conserva la selección anterior.";
        return;
      }
      campo.files = event.dataTransfer.files;
      campo.dispatchEvent(new Event("change", {bubbles: true}));
    });
    quitar.addEventListener("click", () => {
      campo.value = "";
      campo.dispatchEvent(new Event("change", {bubbles: true}));
      campo.focus();
    });
  }
  const confirmar = form.querySelector("[type=submit]");
  if (location.hash === "#gestion-pdf" && !form.querySelector(".errorlist")) {
    campos.accion_pdf.value = "adjuntar";
  }
  let pendiente = false;
  let enviando = false;

  const normativa = form.hasAttribute("data-normativa");
  const nombres = normativa ? ["titulo", "fecha_documento", "vigente_desde", "visibilidad"] : ["titulo", "fecha_reunion", "acuerdos"];
  if (campos.tipo) nombres.push("tipo");
  function actualizar() {
    if (normativa) {
      const emision = campos.fecha_documento;
      const vigencia = campos.vigente_desde;
      vigencia.setCustomValidity(emision.value && vigencia.value && vigencia.value < emision.value
        ? "La vigencia no puede comenzar antes de la fecha del documento." : "");
    }
    for (const grupo of form.querySelectorAll("[data-control-pdf]")) {
      const campo = grupo.querySelector("input");
      grupo.hidden = grupo.dataset.controlPdf !== campos.accion_pdf.value;
      campo.disabled = grupo.hidden;
      campo.required = !grupo.hidden;
    }
    form.querySelectorAll("[data-error-fecha]").forEach(aviso => {
      const campo = campos[aviso.dataset.errorFecha];
      aviso.textContent = (campo.value || campo.validity.badInput) && !campo.validity.valid ? campo.validationMessage : "";
    });
    const cambio = nombre => campos[nombre].value.trim() !== (inicial[nombre] || "").replace(/\r\n/g, "\n").trim();
    const contenido = nombres.some(cambio);
    const archivo = Boolean(!campos.archivo.disabled && campos.archivo.files.length);
    if (zona) {
      const fichero = campos.archivo.files[0];
      zona.querySelector("[data-quitar-seleccion]").hidden = !fichero;
      zona.querySelector("[data-estado-pdf]").textContent = fichero
        ? fichero.name + " · " + fichero.size.toLocaleString("es-CL") + " bytes · " +
          (campos.archivo.validationMessage || "Seleccionado para guardar")
        : "";
    }
    const conservar = Boolean(campos.conservar_pdf?.checked && !campos.conservar_pdf.disabled);
    const quitar = campos.accion_pdf.value === "quitar";
    for (const nombre of ["titulo", "acuerdos", "motivo_cambio"]) {
      const campo = campos[nombre];
      if (!campo) continue;
      const texto = campo.value.trim();
      campo.setCustomValidity(campo.required && !texto ? "Completa este campo."
        : texto && campo.minLength > texto.length ? "Escribe al menos " + campo.minLength + " caracteres." : "");
    }
    const compartido = form.hasAttribute("data-pdf-compartido");
    const reconfirmar = compartido && cambio("visibilidad") && !archivo && !quitar && !conservar;
    pendiente = (["adjuntar", "reutilizar"].includes(campos.accion_pdf.value)) || contenido || cambio("motivo_cambio") || archivo || (conservar && !compartido) || quitar;
    const opciones = Number(archivo) + Number(conservar) + Number(quitar);
    const valido = form.checkValidity() && opciones <= 1 && !reconfirmar;
    const real = !["corregir", "actualizar"].includes(modo) || contenido || archivo;
    confirmar.disabled = enviando || !valido || !pendiente || !real || (modo === "editar" && !(contenido || cambio("motivo_cambio") || archivo || quitar || (conservar && !compartido)));
    const estado = form.querySelector(".estado-form");
    estado.classList.toggle("advertencia-acta", !normativa && pendiente && valido && real);
    estado.classList.toggle("error-acta", !normativa && pendiente && !valido);
    estado.textContent = opciones > 1 ? "Elige una sola acción para el PDF."
      : reconfirmar ? "Confirma el uso del PDF vigente para la nueva visibilidad o selecciona otro archivo."
      : !valido ? "Completa los campos obligatorios y revisa sus valores."
      : !real ? "Modifica el contenido o adjunta otro PDF para guardar la nueva versión."
      : pendiente ? "Hay cambios sin guardar." : "No hay cambios para guardar.";
  }

  if (normativa && campos.conservar_pdf) {
    campos.visibilidad.addEventListener("change", () => { campos.conservar_pdf.checked = false; });
  }
  form.addEventListener("input", actualizar);
  form.addEventListener("change", actualizar);
  vigilarPDF(campos.archivo, actualizar);
  form.addEventListener("submit", event => {
    if (event.defaultPrevented) return;
    actualizar();
    if (confirmar.disabled) { event.preventDefault(); return; }
    enviando = true;
    confirmar.disabled = true;
  });
  window.addEventListener("beforeunload", event => {
    if (pendiente && !enviando) { event.preventDefault(); event.returnValue = ""; }
  });
  window.addEventListener("pageshow", () => { enviando = false; actualizar(); });
  actualizar();
})();
