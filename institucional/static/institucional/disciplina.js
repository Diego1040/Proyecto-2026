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

  if (picker) {
    const search = document.getElementById("buscar-jugador");
    const options = [...picker.options].slice(1);
    const normalize = text => text.normalize("NFD").replace(/[\u0300-\u036f]/g, "").replace(/[.,-]/g, "").toLowerCase();
    const box = document.getElementById("buscador-jugador");
    const list = document.getElementById("resultados-jugador");
    const clear = document.getElementById("limpiar-jugador");
    const status = document.getElementById("resultado-busqueda");
    let active = -1;
    let matches = [];
    picker.hidden = true;
    picker.labels[0].hidden = true;
    picker.required = false;
    search.required = true;
    box.hidden = false;
    search.value = picker.value ? picker.selectedOptions[0].text : "";
    clear.hidden = !search.value;

    function close() {
      list.hidden = true;
      active = -1;
      search.setAttribute("aria-expanded", "false");
      search.removeAttribute("aria-activedescendant");
    }
    function show() {
      const terms = normalize(picker.value ? "" : search.value).trim().split(/\s+/);
      matches = options.filter(option => terms.every(term => normalize(option.text).includes(term)));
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
      status.textContent = matches.length + " jugadores disponibles";
    }
    function choose(option) {
      picker.value = option?.value || "";
      search.value = option?.text || "";
      search.setCustomValidity(option ? "" : "Selecciona un jugador.");
      clear.hidden = !option;
      search.focus();
      close();
      status.textContent = option ? "Jugador seleccionado" : "Selección vacía";
      refresh();
    }
    clear.addEventListener("click", () => choose(null));
    search.addEventListener("focus", show);
    search.addEventListener("click", show);
    search.addEventListener("blur", close);
    search.addEventListener("input", () => {
      picker.value = "";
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
      if (!["ArrowDown", "ArrowUp"].includes(event.key)) return;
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
    return fields.some(field => {
      if (field.type === "checkbox") return field.checked;
      const initial = originals[field.name] ?? (field.name === "fecha" ? form.dataset.hoy : "");
      return value(field) !== normalized(initial);
    });
  }
  const date = form.elements.fecha;
  const clubStart = date?.min;
  function refresh() {
    if (date) {
      const ingreso = picker?.selectedOptions[0]?.dataset.ingreso || form.dataset.ingreso;
      const historicalDate = action === "corregir" && originals.fecha < ingreso;
      date.min = ingreso && ingreso > clubStart && !historicalDate ? ingreso : clubStart;
      const beforeEntry = ingreso && date.value && date.value < ingreso && date.value !== originals.fecha;
      date.setCustomValidity(beforeEntry ? "El incidente es anterior a la fecha de ingreso registrada." : "");
      const hint = document.getElementById("fecha-disciplina-ayuda");
      hint.textContent = date.validity.valid || !date.value ? "" : date.validationMessage;
    }
    for (const field of fields) {
      if (field.minLength > 0) {
        const short = value(field).length < field.minLength;
        field.setCustomValidity(short ? "Escribe al menos " + field.minLength + " caracteres." : "");
        let hint = document.getElementById(field.id + "-longitud");
        if (!hint) {
          hint = document.createElement("small");
          hint.id = field.id + "-longitud";
          field.after(hint);
          field.setAttribute("aria-describedby", [field.getAttribute("aria-describedby"), hint.id].filter(Boolean).join(" "));
        }
        hint.textContent = short ? "Mínimo " + field.minLength + " caracteres." : "";
      }
    }
    const sameIncident = confirmation && picker.value === warnedPlayer && form.elements.fecha.value === warnedDate;
    if (confirmation) {
      confirmation.closest(".campo-institucional").hidden = !sameIncident;
      if (!sameIncident) confirmation.checked = false;
    }
    submit.disabled = submitting || !form.checkValidity() || (action === "corregir" && !edited()) ||
      (sameIncident && !confirmation.checked);
  }
  form.addEventListener("input", refresh);
  form.addEventListener("change", refresh);
  form.addEventListener("submit", event => {
    refresh();
    const prompts = {
      resolver: "¿Resolver este expediente? La resolución y su responsable quedarán registrados en la bitácora.",
      anular: "¿Anular este expediente? Quedará de solo consulta. Se conservarán su historial y cualquier resolución anterior."
    };
    if (submit.disabled || (prompts[action] && !window.confirm(prompts[action]))) {
      event.preventDefault();
      return;
    }
    submitting = true;
    submit.disabled = true;
  });
  window.addEventListener("beforeunload", event => {
    if (!submitting && dirty()) {
      event.preventDefault();
      event.returnValue = "";
    }
  });
  window.addEventListener("pageshow", () => { submitting = false; refresh(); });
  refresh();
})();
