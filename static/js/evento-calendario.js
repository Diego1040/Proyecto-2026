(() => {
  const form = document.querySelector(".form-evento");
  const { tipo, titulo, categoria_id: categoria, fecha, hora, lugar_tipo: lugar, lugar_otro: otro, descripcion } = form.elements;
  const boton = form.querySelector('[type="submit"]');
  const estado = document.getElementById("estado-evento");
  const aviso = document.getElementById("cambios-evento");
  const textoFecha = form.querySelector('[data-fecha-de="fecha"]');
  const originales = JSON.parse(document.getElementById("originales-evento").textContent);
  const editando = Object.hasOwn(originales, "titulo");
  const formatoFecha = new Intl.DateTimeFormat("es-CL", {
    weekday: "long", day: "numeric", month: "long", year: "numeric", timeZone: "UTC"
  });
  const horaClub = new Intl.DateTimeFormat("en-GB", {
    timeZone: form.dataset.zona, hour: "2-digit", minute: "2-digit", hourCycle: "h23"
  });
  const controles = [tipo, categoria, titulo, lugar, otro, fecha, hora, descripcion];
  const tocados = new Set();
  const normalizar = texto => texto.replace(/\r\n?/g, "\n").trim();
  const normalizarLugar = texto => texto.trim().replace(/\s+/g, " ");
  const etiqueta = select => select.selectedOptions[0]?.textContent.trim() || "";
  const horaEnMs = valor => {
    if (!valor) return null;
    const [h, m, s = 0] = valor.split(":").map(Number);
    return (h * 3600 + m * 60 + s) * 1000;
  };
  let enviando = false;

  function datos() {
    return {
      tipo: tipo.value,
      categoria_id: categoria.value,
      titulo: titulo.value.trim(),
      fecha: fecha.value,
      hora: hora.value ? hora.valueAsNumber : null,
      lugar: lugar.value === form.dataset.lugarOtro ? normalizarLugar(otro.value) : lugar.value,
      descripcion: normalizar(descripcion.value),
    };
  }

  const inicial = editando ? {
    ...originales,
    titulo: originales.titulo.trim(),
    hora: horaEnMs(originales.hora),
    lugar: normalizarLugar(originales.lugar),
    descripcion: normalizar(originales.descripcion)
  } : {
    tipo: tipo.options[0].value, categoria_id: "", titulo: "", fecha: "", hora: null, lugar: "", descripcion: ""
  };
  function hayCambios(valores) {
    return Object.keys(inicial).some(campo => valores[campo] !== inicial[campo]) ||
      fecha.validity.badInput || hora.validity.badInput;
  }

  function mostrarError(campo) {
    let error = campo.parentElement.querySelector('[data-error-evento="' + campo.name + '"]');
    if (!error) {
      error = document.createElement("span");
      error.id = "error-evento-" + campo.name;
      error.dataset.errorEvento = campo.name;
      error.className = "yerro";
      campo.parentElement.append(error);
      campo.setAttribute("aria-describedby", error.id);
    }
    error.textContent = campo.disabled || campo.validity.valid ? "" : campo.validationMessage;
    error.hidden = !error.textContent;
    campo.setAttribute("aria-invalid", String(!campo.disabled && !campo.validity.valid));
  }

  function actualizar() {
    const esOtro = lugar.value === form.dataset.lugarOtro;
    otro.hidden = !esOtro;
    otro.disabled = !esOtro;
    otro.required = esOtro;

    const valores = datos();
    titulo.setCustomValidity(valores.titulo ? "" : "El título es obligatorio.");
    otro.setCustomValidity(esOtro && !valores.lugar ? "Escribe el lugar del evento." : "");
    const horaPasada = fecha.value === fecha.min && hora.value &&
      hora.valueAsNumber <= horaEnMs(horaClub.format());
    hora.setCustomValidity(horaPasada ? "Esa hora de hoy ya pasó. Elige una hora posterior." : "");
    textoFecha.textContent = fecha.value ? formatoFecha.format(new Date(fecha.value + "T00:00:00Z")) : "";

    for (const campo of tocados) mostrarError(campo);
    const faltan = controles.some(campo => !campo.disabled && campo.required &&
      !campo.value && !campo.validity.badInput) || !valores.titulo || (esOtro && !valores.lugar);
    const invalido = !form.checkValidity();
    const cambios = hayCambios(valores);
    const erroresServidor = form.hasAttribute("data-enviado") &&
      [...form.querySelectorAll(".yerro:not([data-error-evento])")].some(error => !error.hidden && error !== estado);

    aviso.hidden = !cambios || enviando;
    boton.disabled = enviando || invalido || (editando && !cambios);
    estado.textContent = enviando ? "Enviando…"
      : erroresServidor ? "Revisa los datos marcados antes de continuar."
      : faltan ? "Completa los campos obligatorios para continuar."
      : invalido ? "Corrige los datos inválidos antes de continuar."
      : editando && !cambios ? "Todavía no hay cambios para guardar."
      : "";
    estado.hidden = !estado.textContent;
    estado.classList.toggle("yerro", erroresServidor || (invalido && !faltan));
    estado.classList.toggle("texto-secundario", !estado.classList.contains("yerro"));

    form.dataset.confirmar = [
      editando ? "Se guardarán los cambios del evento y quedarán registrados en auditoría."
              : "El evento aparecerá en el calendario de las personas que pueden consultarlo.",
      "Título: " + valores.titulo,
      "Tipo: " + etiqueta(tipo),
      "Categoría: " + etiqueta(categoria),
      "Fecha: " + textoFecha.textContent,
      "Hora: " + hora.value.slice(0, 5) + " hrs",
      "Lugar: " + valores.lugar,
      valores.descripcion && "Descripción: " + valores.descripcion
    ].filter(Boolean).join("\n");
  }

  function campoEditado(event) {
    const campo = event.target;
    if (!controles.includes(campo)) return;
    tocados.add(campo);
    for (const error of campo.parentElement.querySelectorAll(".yerro:not([data-error-evento])")) {
      error.hidden = true;
    }
    actualizar();
  }

  form.addEventListener("input", campoEditado);
  form.addEventListener("change", campoEditado);
  form.addEventListener("focusout", event => {
    if (controles.includes(event.target)) tocados.add(event.target);
    actualizar();
  });
  document.addEventListener("submit", event => {
    if (event.target !== form) return;
    actualizar();
    if (boton.disabled) {
      event.preventDefault();
      event.stopPropagation();
    }
  }, true);
  form.addEventListener("submit", event => {
    if (!event.defaultPrevented) {
      enviando = true;
      actualizar();
    }
  });
  window.addEventListener("pageshow", () => { enviando = false; actualizar(); });
  window.addEventListener("beforeunload", event => {
    if (!enviando && hayCambios(datos())) {
      event.preventDefault();
      event.returnValue = "";
    }
  });
  actualizar();
})();
