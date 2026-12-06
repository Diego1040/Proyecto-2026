(() => {
  const form = document.getElementById("inactividad");
  const acciones = document.getElementById("acciones-inactividad");
  const boton = form.querySelector("button[type=submit]");
  const campos = [...form.querySelectorAll(".cat-campo input, .cat-campo select, .cat-campo textarea")];
  const iniciales = campos.map(campo => campo.value);
  const originales = JSON.parse(document.getElementById("inactividad-original").textContent);
  const { modalidad, duracion, fecha_inicio: inicio, fecha_prevista: fin, motivo } = form.elements;
  const resumen = document.getElementById("resumen-duracion");
  const avisoCambio = document.getElementById("aviso-cambio");
  const tocados = new Set();
  const fechasEditadas = new Set();
  const dia = 86400000;
  const minimoPrevisto = fin?.min;
  const iso = ms => new Date(ms).toISOString().slice(0, 10);
  const diasValidos = texto => /^[1-9][0-9]{0,2}$/.test(texto) && Number(texto) <= 365;
  let enviando = false;
  let editandoConTeclado;
  let duracionAnterior = duracion?.value;

  function enfocar() {
    form.querySelector("h2").focus();
  }
  acciones.addEventListener("click", e => {
    if (e.target.matches("[data-abrir]")) {
      form.hidden = false;
      acciones.hidden = true;
      enfocar();
    }
  });
  if (!form.hidden) enfocar();

  function sincronizar(campo) {
    if (campo === fin) {
      const dias = (fin.valueAsNumber - inicio.valueAsNumber) / dia;
      duracion.value = diasValidos(String(dias)) ? String(dias) : "";
    } else {
      fin.value = Number.isFinite(inicio.valueAsNumber) && diasValidos(duracion.value)
        ? iso(inicio.valueAsNumber + Number(duracion.value) * dia) : "";
    }
    duracionAnterior = duracion.value;
  }

  function establecerDuracion(e, texto) {
    if (texto == null) return;
    const candidato = duracion.value.slice(0, duracion.selectionStart) +
      texto + duracion.value.slice(duracion.selectionEnd);
    if (!diasValidos(candidato)) {
      e.preventDefault();
      mostrarErrorDuracion();
    }
  }

  function mostrarErrorDuracion() {
    form.querySelector('[data-error="duracion"]').textContent = "Ingresa un número entero de 1 a 365.";
  }

  if (duracion) {
    duracion.addEventListener("beforeinput", e => {
      if (e.inputType.startsWith("insert")) establecerDuracion(e, e.data);
    });
    duracion.addEventListener("paste", e => establecerDuracion(e, e.clipboardData.getData("text")));
    duracion.addEventListener("input", e => {
      if (duracion.value && !diasValidos(duracion.value)) {
        e.stopPropagation();
        duracion.value = duracionAnterior;
        validar();
        mostrarErrorDuracion();
        return;
      }
      sincronizar(duracion);
      validar();
    });
    for (const fecha of [inicio, fin]) {
      fecha.addEventListener("keydown", e => {
        if (e.key === "Enter" && fechasEditadas.has(fecha)) {
          e.preventDefault();
          confirmarFecha();
        } else if (!e.altKey && (/^[0-9]$/.test(e.key) || ["Backspace", "Delete", "ArrowUp", "ArrowDown"].includes(e.key))) {
          editandoConTeclado = fecha;
        }
      });
      fecha.addEventListener("input", () => {
        if (modalidad.value !== "automatica") return;
        fechasEditadas.add(fecha);
        if (fecha === fin) {
          duracion.value = "";
          duracionAnterior = "";
        } else {
          fin.value = "";
        }
        validar();
      });
      function confirmarFecha() {
        if (fechasEditadas.delete(fecha)) sincronizar(fecha);
        if (editandoConTeclado === fecha) editandoConTeclado = undefined;
        validar();
      }
      fecha.addEventListener("change", () => {
        if (editandoConTeclado !== fecha) confirmarFecha();
      });
      fecha.addEventListener("blur", confirmarFecha);
    }
  }

  function validar() {
    if (modalidad) {
      const automatica = modalidad.value === "automatica";
      for (const control of [duracion, fin]) {
        control.disabled = !automatica;
        control.required = automatica;
        control.closest(".cat-campo").hidden = !automatica;
      }
      const inicioMs = inicio.valueAsNumber;
      const finMs = fin.valueAsNumber;
      const dias = (finMs - inicioMs) / dia;
      // Mientras se escribe, conservar el calendario y sus segmentos sin cambios.
      let errorFecha = "";
      if (automatica && !fechasEditadas.size && fin.value) {
        if (fin.value < minimoPrevisto) {
          errorFecha = "El período indicado ya terminó. Elige una reincorporación posterior a hoy.";
        } else if (dias <= 0) {
          errorFecha = "La reincorporación debe ser posterior al inicio.";
        } else if (dias > 365) {
          errorFecha = "La duración máxima del período es de 365 días.";
        } else if (Number.isFinite(dias) && dias !== Number(duracion.value)) {
          errorFecha = "Comprueba que la fecha coincida con el inicio y la duración.";
        }
      }
      fin.setCustomValidity(errorFecha);
      const mostrar = automatica && !fechasEditadas.size && inicio.validity.valid && !errorFecha &&
                      diasValidos(duracion.value) && dias === Number(duracion.value);
      resumen.textContent = mostrar
        ? "Último día inactivo: " + iso(finMs - dia).split("-").reverse().join("/") +
          " · " + dias + (dias === 1 ? " día" : " días")
        : "";
      form.querySelector('label[for="id_observaciones"]').firstChild.textContent =
        motivo.value === "OTRO" ? "Especifica el motivo y su justificación " : "Justificación de la inactividad ";
    }
    for (const campo of campos) {
      if (["observaciones", "razon"].includes(campo.name)) {
        campo.setCustomValidity(campo.value.trim().length < 10 ? "Escribe al menos 10 caracteres." : "");
      }
      if (!tocados.has(campo)) continue;
      const error = form.querySelector('[data-error="' + campo.name + '"]');
      error.textContent = !campo.validity.valid ? campo.validationMessage : "";
      const anterior = campo.closest(".cat-campo").querySelector("ul.errorlist");
      if (anterior) anterior.hidden = true;
      campo.setAttribute("aria-invalid", String(!campo.validity.valid));
    }
    const sinCambios = avisoCambio && Object.entries(originales).every(([nombre, valor]) =>
      (nombre === "fecha_prevista" && modalidad.value === "indefinida" ? "" : form.elements[nombre].value.trim())
        === valor.trim());
    if (avisoCambio) {
      avisoCambio.hidden = !sinCambios;
      avisoCambio.classList.toggle("cat-aviso", Boolean(form.elements.razon.value.trim()));
      avisoCambio.textContent = form.elements.razon.value.trim() && sinCambios
        ? "Todavía no hay cambios en el período. Modifica al menos un dato del período para guardar los cambios."
        : "Modifica al menos un dato del período para guardar los cambios.";
    }
    boton.disabled = enviando || Boolean(sinCambios) || Boolean(fechasEditadas.size) || !form.checkValidity();
  }

  form.addEventListener("focusout", e => {
    if (campos.includes(e.target)) tocados.add(e.target);
    validar();
  });
  form.addEventListener("input", e => {
    if (campos.includes(e.target)) tocados.add(e.target);
    validar();
  });
  form.addEventListener("change", validar);
  form.addEventListener("submit", e => {
    if (e.defaultPrevented) return;
    validar();
    if (boton.disabled) e.preventDefault();
    else enviando = true;
    validar();
  });
  window.addEventListener("pageshow", () => { enviando = false; validar(); });
  window.addEventListener("beforeunload", e => {
    if (!enviando && !form.hidden && (form.hasAttribute("data-pendiente") || fechasEditadas.size ||
        campos.some((campo, i) => campo.value !== iniciales[i] || campo.validity.badInput))) {
      e.preventDefault();
      e.returnValue = "";
    }
  });
  validar();
})();
