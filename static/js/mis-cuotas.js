(() => {
  const form = document.getElementById("form-pagar-varias");
  if (!form) return;
  const clave = "mis-cuotas:" + form.dataset.cuenta;
  const catalogo = new Map(JSON.parse(document.getElementById("cuotas-pagables").textContent).map(c => [c.id, c]));
  function recuperarSeleccion() {
    try {
      const ids = JSON.parse(sessionStorage.getItem(clave) || "[]");
      if (Array.isArray(ids)) return new Set(ids.filter(id => catalogo.has(id)));
    } catch { /* La selección sigue disponible en esta página si se bloquea el almacenamiento. */ }
    return new Set();
  }
  let seleccion = recuperarSeleccion();
  const casillas = Array.from(document.querySelectorAll("[data-cuota]"));
  const grupos = Array.from(document.querySelectorAll("[data-marcar-jugador]"));
  const todas = document.querySelector("[data-marcar-pagina]");
  const maximo = Number(form.dataset.maximo);
  const pesos = valor => "$" + valor.toLocaleString("es-CL");
  const campos = document.createElement("div");
  form.append(campos);

  function marcarGrupo(control, cuotas) {
    const activas = cuotas.filter(c => !c.disabled);
    const cantidad = activas.filter(c => seleccion.has(c.value)).length;
    control.disabled = !activas.length;
    control.checked = cantidad > 0 && cantidad === activas.length;
    control.indeterminate = cantidad > 0 && !control.checked;
  }

  function actualizar() {
    const resumen = new Map();
    let total = 0;
    campos.replaceChildren();
    for (const id of seleccion) {
      const cuota = catalogo.get(id);
      if (!resumen.has(cuota.jugador)) resumen.set(cuota.jugador, {nombre: cuota.nombre, cuotas: [], subtotal: 0});
      const grupo = resumen.get(cuota.jugador);
      grupo.cuotas.push(cuota.periodo + " · " + cuota.concepto + " · " + pesos(cuota.monto));
      grupo.subtotal += cuota.monto;
      total += cuota.monto;
      const input = document.createElement("input");
      input.type = "hidden";
      input.name = "cuotas";
      input.value = id;
      campos.append(input);
    }
    let visibles = 0;
    for (const caja of casillas) {
      caja.checked = seleccion.has(caja.value);
      caja.closest("tr").classList.toggle("marcada", caja.checked);
      if (caja.checked && caja.closest("details").open) visibles++;
    }
    for (const grupo of grupos) marcarGrupo(grupo, casillas.filter(c => c.dataset.jugador === grupo.dataset.marcarJugador));
    marcarGrupo(todas, casillas);
    const n = seleccion.size;
    const fuera = n - visibles;
    let texto = n === 1 ? "1 cuota seleccionada" : n + " cuotas seleccionadas";
    if (fuera) texto += " · " + fuera + " fuera de la vista";
    if (n > maximo) texto += " · El máximo por pago es " + maximo;
    document.querySelector("[data-cantidad-seleccion]").textContent = texto;
    document.querySelector("[data-total-seleccion]").textContent = "Total " + pesos(total);
    form.querySelector("button").disabled = !n || n > maximo;
    const detalle = Array.from(resumen.values(), g => [g.nombre, ...g.cuotas, "Subtotal " + pesos(g.subtotal)].join("\n"));
    form.dataset.confirmar = [...detalle, "Total a pagar con Webpay " + pesos(total)].join("\n\n");

  }

  function cambiar(cuotas, marcado) {
    for (const caja of cuotas) {
      if (caja.disabled) continue;
      if (marcado) seleccion.add(caja.value);
      else seleccion.delete(caja.value);
    }
    try { sessionStorage.setItem(clave, JSON.stringify([...seleccion])); } catch {}
    actualizar();
  }
  casillas.forEach(c => c.addEventListener("change", () => cambiar([c], c.checked)));
  grupos.forEach(g => g.addEventListener("change", () => cambiar(casillas.filter(c => c.dataset.jugador === g.dataset.marcarJugador), g.checked)));
  todas.addEventListener("change", () => cambiar(casillas, todas.checked));
  document.querySelectorAll("details[data-grupo]").forEach(d => d.addEventListener("toggle", actualizar));
  window.addEventListener("pageshow", evento => {
    if (evento.persisted) {
      seleccion = recuperarSeleccion();
      actualizar();
    }
  });
  actualizar();
})();
