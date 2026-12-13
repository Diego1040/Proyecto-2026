(() => {
  const form = document.querySelector("[data-crear-cuota]");
  if (!form) return;

  const buscador = form.querySelector("[data-buscador-seleccionable]");
  const entrada = buscador.querySelector("[data-buscar]");
  const antecedentes = form.querySelector("[data-antecedentes-cuota]");
  const disponibilidad = form.querySelector("[data-disponibilidad-cuota]");
  const errorMonto = form.querySelector("#monto-error");
  const {periodo, fecha_vencimiento: vencimiento, concepto, monto} = form.elements;
  const formatoMes = new Intl.DateTimeFormat("es-CL", {month: "long", year: "numeric", timeZone: "UTC"});
  const formatoFecha = new Intl.DateTimeFormat("es-CL", {timeZone: "UTC"});
  const pesos = new Intl.NumberFormat("es-CL", {style: "currency", currency: "CLP"});
  let consulta;
  let sugerido = "";
  const mes = valor => formatoMes.format(new Date(valor.substring(0, 7) + "-01T00:00:00Z"));

  function actualizarConfirmacion() {
    if (!buscador.seleccion || !periodo.value || !vencimiento.value || !monto.value) return;
    form.dataset.confirmar = [
      buscador.seleccion.nombre,
      concepto.value,
      mes(periodo.value),
      pesos.format(Number(monto.value)),
      "Vence el " + formatoFecha.format(new Date(vencimiento.value + "T00:00:00Z")),
    ].join(" · ");
  }

  async function consultarPeriodo() {
    consulta?.abort();
    const jugador = buscador.seleccion;
    entrada.setCustomValidity(jugador ? "" : "Selecciona un jugador del listado.");
    periodo.setCustomValidity("");
    disponibilidad.hidden = true;
    disponibilidad.classList.replace("alerta-visual--success", "alerta-visual--warning");
    antecedentes.hidden = !jugador;
    vencimiento.removeAttribute("min");
    vencimiento.removeAttribute("max");
    if (!jugador) return;

    periodo.min = (jugador.ingreso || periodo.dataset.mesActual).substring(0, 7);
    antecedentes.textContent = "Ingreso: " + (jugador.ingreso ? mes(jugador.ingreso) : "sin fecha registrada");
    actualizarConfirmacion();
    const control = new AbortController();
    consulta = control;
    const url = new URL(buscador.dataset.url, location.href);
    url.searchParams.set("jugador", jugador.id);
    if (periodo.value) url.searchParams.set("periodo", periodo.value);
    try {
      const respuesta = await fetch(url, {signal: control.signal});
      if (!respuesta.ok) throw new Error();
      const datos = await respuesta.json();
      if (control.signal.aborted) return;
      antecedentes.textContent += " · Última cuota: " + (datos.ultima_cuota ? mes(datos.ultima_cuota) : "sin cuotas");
      if (datos.vencimiento) {
        vencimiento.min = datos.vencimiento_min;
        vencimiento.max = datos.vencimiento_max;
        if (!vencimiento.value || vencimiento.value === sugerido) vencimiento.value = datos.vencimiento;
        sugerido = datos.vencimiento;
      }
      if (datos.errores.length) {
        disponibilidad.textContent = datos.errores.join(" ");
        disponibilidad.hidden = false;
        periodo.setCustomValidity(datos.errores[0]);
      } else if (periodo.value) {
        disponibilidad.classList.replace("alerta-visual--warning", "alerta-visual--success");
        disponibilidad.textContent = "Período disponible.";
        disponibilidad.hidden = false;
      }
      actualizarConfirmacion();
    } catch {
      if (control.signal.aborted) return;
      disponibilidad.textContent = "No se pudo consultar el período. Al registrar, Tesorería validará la mensualidad.";
      disponibilidad.hidden = false;
    }
  }

  buscador.addEventListener("seleccion-cambiada", consultarPeriodo);
  periodo.addEventListener("change", consultarPeriodo);
  const mensajeMonto = "Ingresa el monto solo con números, sin puntos ni letras.";
  monto.addEventListener("keydown", evento => {
    if (evento.ctrlKey || evento.metaKey || evento.altKey || evento.key.length !== 1 || /^\d$/.test(evento.key)) return;
    evento.preventDefault();
    errorMonto.textContent = mensajeMonto;
  });
  monto.addEventListener("paste", evento => {
    if (/^\d+$/.test(evento.clipboardData.getData("text").trim())) return;
    evento.preventDefault();
    errorMonto.textContent = mensajeMonto;
  });
  monto.addEventListener("input", () => {
    const error = monto.value && !/^\d+$/.test(monto.value) ? mensajeMonto : "";
    monto.setCustomValidity(error);
    errorMonto.textContent = error;
  });
  form.addEventListener("input", actualizarConfirmacion);
  consultarPeriodo();
})();
