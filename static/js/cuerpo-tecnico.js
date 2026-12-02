(() => {
  const form = document.querySelector("[data-validar]");
  if (!form) return;
  const rows = Array.from(form.querySelectorAll(".ct-asignacion"));
  const summary = form.querySelector("#resumen-asignaciones");
  const button = form.querySelector("button");
  for (const aviso of form.querySelectorAll(".ct-error")) {
    const input = aviso.previousElementSibling;
    const descripcion = [input.getAttribute("aria-describedby"), aviso.id].filter(Boolean);
    input.setAttribute("aria-describedby", descripcion.join(" "));
    const esNombre = ["first_name", "apellido_paterno", "apellido_materno"].includes(input.name);
    function validar(mostrar) {
      const letras = input.value.match(/[A-Za-zÁÉÍÓÚÜÑáéíóúüñ]/g) || [];
      input.setCustomValidity(esNombre && input.value && letras.length < 2
        ? "Escribe al menos dos letras." : "");
      if (mostrar) {
        aviso.textContent = input.validity.valid ? "" : input.validationMessage;
      }
    }
    input.addEventListener("input", () => validar(Boolean(aviso.textContent)));
    input.addEventListener("blur", () => validar(true));
    validar(false);
  }
  function refresh() {
    const selected = [];
    for (const row of rows) {
      const box = row.querySelector("input");
      const select = row.querySelector("select");
      select.disabled = !box.checked;
      select.required = box.checked;
      if (!box.checked) select.value = "";
      else selected.push(row.querySelector("strong").textContent + " · " + select.selectedOptions[0].textContent);
    }
    if (summary) {
      summary.replaceChildren();
      for (const text of selected.length ? selected : ["Aún no hay categorías seleccionadas."]) {
        const item = document.createElement("li");
        item.textContent = text;
        summary.append(item);
      }
    }
    const rut = form.querySelector("[data-rut]");
    button.disabled = Boolean(summary && !selected.length) || !form.checkValidity() ||
      Boolean(rut && !window.AylluRut.esValido(rut.value));
  }
  form.addEventListener("input", refresh);
  form.addEventListener("change", refresh);
  form.addEventListener("submit", event => {refresh(); if (button.disabled) event.preventDefault(); else button.disabled = true;});
  window.addEventListener("pageshow", refresh);
  refresh();
})();
