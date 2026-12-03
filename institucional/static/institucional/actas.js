(() => {
  "use strict";
  const area = document.querySelector(".rf-actas");
  if (!area) return;

  area.querySelectorAll("form[data-confirmar]").forEach(form => {
    form.addEventListener("submit", event => {
      if (!window.confirm(form.dataset.confirmar)) event.preventDefault();
    });
  });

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
  if (filtros) {
    const actualizar = () => { filtros.elements.hasta.min = filtros.elements.desde.value; };
    filtros.addEventListener("input", actualizar);
    actualizar();
  }

  const form = area.querySelector(".form-acta");
  if (!form) return;
  const inicial = JSON.parse(document.getElementById("acta-inicial").textContent);
  const campos = form.elements;
  const modo = form.dataset.modo;
  const confirmar = form.querySelector("[type=submit]");
  let pendiente = false;
  let enviando = false;

  function actualizar() {
    const nombres = ["titulo", "fecha_reunion", "acuerdos"];
    const cambio = nombre => campos[nombre].value.trim() !== (inicial[nombre] || "").replace(/\r\n/g, "\n").trim();
    const contenido = nombres.some(cambio);
    const archivo = Boolean(campos.archivo.files.length);
    const conservar = Boolean(campos.conservar_pdf?.checked);
    const quitar = Boolean(campos.quitar_pdf?.checked);
    for (const nombre of ["titulo", "acuerdos", "motivo_cambio"]) {
      const campo = campos[nombre];
      campo.setCustomValidity(campo.required && !campo.value.trim() ? "Completa este campo." : "");
    }
    pendiente = contenido || cambio("motivo_cambio") || archivo || conservar || quitar;
    const opciones = Number(archivo) + Number(conservar) + Number(quitar);
    const valido = form.checkValidity() && opciones <= 1;
    const real = modo !== "corregir" || contenido || archivo;
    confirmar.disabled = enviando || !valido || !pendiente || !real;
    form.querySelector(".estado-form").textContent = opciones > 1 ? "Elige una sola acción para el PDF."
      : !valido ? "Completa los campos obligatorios y revisa sus valores."
      : !real ? "Modifica el contenido o adjunta otro PDF para crear la corrección."
      : pendiente ? "Hay cambios sin guardar." : "No hay cambios para guardar.";
  }

  form.addEventListener("input", actualizar);
  form.addEventListener("change", actualizar);
  vigilarPDF(campos.archivo, actualizar);
  form.addEventListener("submit", event => {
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
