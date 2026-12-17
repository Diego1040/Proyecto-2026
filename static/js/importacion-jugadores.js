(() => {
  const form = document.querySelector("[data-hu19-carga]");
  if (form) {
    const input = form.elements.archivo;
    const drop = form.querySelector("[data-hu19-drop]");
    const seleccion = form.querySelector("[data-hu19-seleccion]");
    const nombre = form.querySelector("[data-hu19-archivo]");
    const error = form.querySelector("#hu19-archivo-error");
    const errorServidor = drop.parentElement.querySelector(".errorlist");
    const boton = form.querySelector('button[type="submit"]');
    const sinTemporada = boton.hasAttribute("data-sin-temporada");
    const limite = 5 * 1024 * 1024;
    const formato = new Intl.NumberFormat("es-CL", { maximumFractionDigits: 1 });
    let procesando = false;

    function actualizar(aviso = "") {
      const archivo = input.files[0];
      let mensaje = "";
      if (archivo) {
        if (!/\.xlsx$/i.test(archivo.name)) mensaje = "Selecciona un archivo .xlsx.";
        else if (archivo.size > limite) mensaje = "El archivo no puede superar los 5 MB.";
        else if (!archivo.size) mensaje = "El archivo está vacío.";
      }
      const estado = mensaje ? "Revisa el archivo" : "Listo para validar";
      nombre.textContent = archivo ? `${archivo.name} · ${formato.format(archivo.size)} bytes · ${estado}` : "";
      seleccion.hidden = !archivo;
      error.textContent = mensaje || aviso;
      error.hidden = !error.textContent;
      if (mensaje || (errorServidor && !errorServidor.hidden)) input.setAttribute("aria-invalid", "true");
      else input.removeAttribute("aria-invalid");
      boton.disabled = sinTemporada || procesando || !archivo || Boolean(mensaje);
      boton.textContent = procesando ? "Validando archivo…" : "Validar archivo";
    }

    function cambiarArchivo(mensaje) {
      if (errorServidor) errorServidor.hidden = true;
      actualizar(mensaje);
    }
    input.addEventListener("change", () => cambiarArchivo());
    form.querySelector("[data-hu19-quitar]").addEventListener("click", () => {
      input.value = "";
      cambiarArchivo();
      input.focus();
    });
    drop.addEventListener("dragover", evento => {
      if (!Array.from(evento.dataTransfer.types).includes("Files")) return;
      evento.preventDefault();
      evento.dataTransfer.dropEffect = procesando ? "none" : "copy";
      drop.classList.add("hu19-arrastrando");
    });
    drop.addEventListener("dragleave", evento => {
      if (!drop.contains(evento.relatedTarget)) drop.classList.remove("hu19-arrastrando");
    });
    drop.addEventListener("drop", evento => {
      evento.preventDefault();
      drop.classList.remove("hu19-arrastrando");
      if (procesando) return;
      const archivos = evento.dataTransfer.files;
      if (archivos.length !== 1) {
        actualizar(input.files.length
          ? "Arrastra un solo Excel. Se conserva el archivo seleccionado."
          : "Arrastra un solo Excel.");
        return;
      }
      input.files = archivos;
      cambiarArchivo();
    });
    form.addEventListener("submit", evento => {
      if (boton.disabled) evento.preventDefault();
      else {
        procesando = true;
        actualizar();
      }
    });
    window.addEventListener("pageshow", () => { procesando = false; actualizar(); });
    actualizar();
  }

  const confirmar = document.querySelector("[data-hu19-confirmar]");
  if (confirmar) {
    const casilla = confirmar.elements.confirmar;
    const boton = document.querySelector('[form="hu19-confirmar"]');
    const ayuda = document.querySelector("#hu19-confirmar-ayuda");
    const etiqueta = boton.textContent;
    let procesando = false;

    function actualizarConfirmacion() {
      boton.disabled = !casilla.checked || procesando;
      boton.textContent = procesando ? "Importando jugadores…" : etiqueta;
      ayuda.textContent = casilla.checked ? "" : "Marca la casilla para continuar.";
    }

    document.addEventListener("submit", evento => {
      if (evento.target === confirmar && boton.disabled) {
        evento.preventDefault();
        evento.stopPropagation();
      }
    }, true);
    casilla.addEventListener("change", actualizarConfirmacion);
    confirmar.addEventListener("submit", evento => {
      if (!evento.defaultPrevented) {
        procesando = true;
        actualizarConfirmacion();
      }
    });
    window.addEventListener("pageshow", () => { procesando = false; actualizarConfirmacion(); });
    actualizarConfirmacion();
  }
})();
