(() => {
  const form = document.getElementById("form-disciplina");
  const submit = form.querySelector("[type=submit]");
  const action = form.dataset.accion;
  const fields = [...form.elements].filter(field => field.name && field.type !== "hidden");
  const normalized = text => text.replace(/\r\n?/g, "\n").trim();
  const value = field => field.type === "checkbox" ? field.checked : normalized(field.value);
  const originals = action === "corregir" ? JSON.parse(document.getElementById("originales-disciplina").textContent) : {};
  const picker = form.elements.jugador;
  const confirmation = form.elements.confirmar;
  const warnedPlayer = picker?.value;
  const warnedDate = form.elements.fecha?.value;
  let submitting = false;
  let leaving = false;
  const touched = new Set();
  const search = document.getElementById("buscar-jugador");
  const date = form.elements.fecha;
  const clubStart = date?.min;
  const state = document.getElementById("estado-disciplina");

  function updateDateLimit() {
    if (!date) return;
    const ingreso = picker?.selectedOptions[0]?.dataset.ingreso || form.dataset.ingreso;
    const historical = action === "corregir" && ingreso && originals.fecha < ingreso;
    date.min = ingreso && ingreso > clubStart && !historical ? ingreso : clubStart;
  }

  if (picker) {
    const options = [...picker.options].slice(1);
    const normalize = text => text.normalize("NFD").replace(/[\u0300-\u036f]/g, "").replace(/[.,-]/g, "").toLowerCase();
    const box = document.getElementById("buscador-jugador");
    const list = document.getElementById("resultados-jugador");
    const clear = document.getElementById("limpiar-jugador");
    const status = document.getElementById("resultado-busqueda");
    const selected = document.getElementById("jugador-seleccionado");
    let active = -1;
    let matches = [];
    picker.hidden = true;
    picker.labels[0].hidden = true;
    picker.required = false;
    search.required = true;
    box.hidden = false;
    search.value = picker.value ? picker.selectedOptions[0].text : "";
    clear.hidden = !search.value;
    function showSelected() {
      selected.hidden = !picker.value;
      selected.textContent = picker.value ? "Selección actual: " + picker.selectedOptions[0].text : "";
    }
    showSelected();

    function close() {
      list.hidden = true;
      active = -1;
      search.setAttribute("aria-expanded", "false");
      search.removeAttribute("aria-activedescendant");
    }
    function show() {
      if (picker.value) return;
      const terms = normalize(search.value).trim().split(/\s+/);
      matches = options.filter(option => terms.every(term => normalize(option.dataset.busqueda).includes(term)));
      active = -1;
      search.removeAttribute("aria-activedescendant");
      list.replaceChildren(...matches.map((option, index) => {
        const item = document.createElement("li");
        item.id = "jugador-opcion-" + index;
        item.setAttribute("role", "option");
        item.setAttribute("aria-selected", "false");
        item.textContent = option.text;
        item.addEventListener("mousedown", event => event.preventDefault());
        item.addEventListener("click", () => choose(option));
        return item;
      }));
      list.hidden = false;
      search.setAttribute("aria-expanded", "true");
      status.textContent = matches.length === 0 ? "No se encontraron jugadores." :
        matches.length === 1 ? "1 jugador disponible." : matches.length + " jugadores disponibles.";
    }
    function choose(option) {
      picker.value = option?.value || "";
      search.value = option?.text || "";
      search.setCustomValidity(option ? "" : "Selecciona un jugador.");
      clear.hidden = !option;
      showSelected();
      updateDateLimit();
      touched.add(search);
      search.focus();
      close();
      if (!option) show();
      status.textContent = option ? "Jugador seleccionado" : "Selección vacía";
      refresh();
    }
    clear.addEventListener("click", () => choose(null));
    search.addEventListener("focus", show);
    search.addEventListener("click", show);
    search.addEventListener("blur", close);
    search.addEventListener("input", () => {
      picker.value = "";
      showSelected();
      updateDateLimit();
      touched.add(search);
      clear.hidden = !search.value;
      search.setCustomValidity("Selecciona un resultado de la lista.");
      show();
      refresh();
    });
    search.addEventListener("keydown", event => {
      if (event.key === "Escape") { event.preventDefault(); close(); return; }
      if (event.key === "Enter" && !list.hidden) {
        event.preventDefault();
        if (active >= 0) choose(matches[active]);
      }
      if (picker.value || !["ArrowDown", "ArrowUp"].includes(event.key)) return;
      event.preventDefault();
      if (list.hidden) show();
      if (!matches.length) return;
      if (active >= 0) list.children[active].setAttribute("aria-selected", "false");
      active = (active + (event.key === "ArrowDown" ? 1 : active < 0 ? 0 : -1) + matches.length) % matches.length;
      const item = list.children[active];
      item.setAttribute("aria-selected", "true");
      search.setAttribute("aria-activedescendant", item.id);
      item.scrollIntoView({block: "nearest"});
    });
  }

  const edited = () => Object.entries(originals).some(([key, original]) =>
    form.elements[key] && value(form.elements[key]) !== normalized(original));
  function dirty() {
    return Boolean(search?.value && !picker.value) || fields.some(field => {
      if (field.type === "checkbox") return field.checked;
      const initial = originals[field.name] ?? (field.name === "fecha" ? form.dataset.hoy : "");
      return field.validity.badInput || value(field) !== normalized(initial);
    });
  }
  function refresh() {
    if (date) {
      const ingreso = picker?.selectedOptions[0]?.dataset.ingreso || form.dataset.ingreso;
      const beforeEntry = ingreso && date.value && date.value < ingreso && date.value !== originals.fecha;
      const mensaje = beforeEntry ? "El incidente es anterior a la fecha de ingreso registrada." : "";
      if (mensaje !== date.dataset.errorIngreso) {
        date.setCustomValidity(mensaje);
        date.dataset.errorIngreso = mensaje;
      }
    }
    const controls = fields.filter(field => field !== picker);
    if (search) controls.push(search);
    for (const field of controls) {
      if (field.minLength > 0) {
        const short = value(field).length < field.minLength;
        field.setCustomValidity(short ? "Escribe al menos " + field.minLength + " caracteres." : "");
      }
      if (!touched.has(field) || field === confirmation) continue;
      let hint = document.getElementById(field.id + "-error-disciplina");
      if (!hint) {
        hint = document.createElement("small");
        hint.id = field.id + "-error-disciplina";
        hint.className = "error-disciplina";
        field.closest(".campo-institucional").append(hint);
        field.setAttribute("aria-describedby", [field.getAttribute("aria-describedby"), hint.id].filter(Boolean).join(" "));
      }
      hint.textContent = field.validity.valid ? "" : field.validationMessage;
      field.setAttribute("aria-invalid", String(!field.validity.valid));
    }
    const sameIncident = confirmation && picker.value === warnedPlayer && form.elements.fecha.value === warnedDate;
    if (confirmation) {
      confirmation.closest(".campo-institucional").hidden = !sameIncident;
      if (!sameIncident) confirmation.checked = false;
    }
    if (sameIncident) delete form.dataset.confirmar;
    else form.dataset.confirmar = form.dataset.mensaje;

    const missing = controls.some(field => field.required && !field.value && !field.validity.badInput);
    const invalid = !form.checkValidity();
    const unchanged = action === "corregir" && !edited();
    const pending = dirty();
    const warning = !missing && !invalid && !unchanged && !sameIncident && pending;
    state.textContent = missing ? "Completa los campos obligatorios."
      : invalid ? "Revisa los datos inválidos antes de continuar."
      : unchanged ? "Modifica al menos un dato del expediente. La justificación por sí sola no permite guardar."
      : sameIncident && !confirmation.checked ? "Confirma que se trata de otro incidente para continuar."
      : warning ? "Hay cambios sin guardar." : "";
    state.hidden = !state.textContent;
    state.classList.toggle("advertencia-acta", warning);
    state.classList.toggle("error-disciplina", missing || invalid);
    submit.disabled = submitting || missing || invalid || unchanged || (sameIncident && !confirmation.checked);
  }

  form.addEventListener("input", event => {
    if (event.target !== date) touched.add(event.target);
    refresh();
  });
  form.addEventListener("change", refresh);
  form.addEventListener("focusout", event => {
    touched.add(event.target);
    refresh();
  });
  form.addEventListener("submit", event => {
    if (event.defaultPrevented) return;
    refresh();
    if (submit.disabled) {
      event.preventDefault();
      return;
    }
    submitting = true;
    submit.disabled = true;
  });

  const dialog = document.querySelector("[data-dialogo-confirmar]");
  const volver = document.querySelector("[data-volver-disciplina]");
  let destino;
  volver.addEventListener("click", event => {
    if (!dirty() || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    destino = volver.href;
    dialog.querySelector("h2").textContent = "Descartar cambios sin guardar";
    dialog.querySelector("p").textContent = "Los datos que cambiaste se perderán al salir del formulario.";
    dialog.querySelector('[value="confirmar"]').classList.add("destructiva");
    dialog.returnValue = "";
    dialog.showModal();
  });
  dialog.addEventListener("close", () => {
    if (destino && dialog.returnValue === "confirmar") {
      leaving = true;
      location.assign(destino);
    }
    destino = null;
  });
  window.addEventListener("beforeunload", event => {
    if (!submitting && !leaving && dirty()) {
      event.preventDefault();
      event.returnValue = "";
    }
  });
  window.addEventListener("pageshow", () => { submitting = false; leaving = false; refresh(); });
  updateDateLimit();
  refresh();
})();
