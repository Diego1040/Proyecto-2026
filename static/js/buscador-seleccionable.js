document.querySelectorAll("[data-buscador-seleccionable]").forEach(componente => {
  const entrada = componente.querySelector("[data-buscar]");
  const valor = componente.querySelector("input[type=hidden]");
  const resultados = componente.querySelector("[data-resultados]");
  const estado = componente.querySelector("[data-estado-buscador]");
  const limpiar = componente.querySelector("[data-quitar-seleccion]");
  const inicial = componente.querySelector('script[type="application/json"]');
  componente.seleccion = inicial ? JSON.parse(inicial.textContent) : null;

  let turno = 0;
  let demora;
  function seleccionar(persona) {
    componente.seleccion = persona;
    valor.value = persona?.id || "";
    limpiar.hidden = !persona;
    estado.textContent = persona
      ? `Seleccionado: ${persona.nombre} · ${persona.detalle}`
      : "Elige un jugador del listado.";
    componente.dispatchEvent(new CustomEvent("seleccion-cambiada", {bubbles: true}));
  }

  function buscar() {
    const q = entrada.value.trim();
    const solicitud = ++turno;
    clearTimeout(demora);
    resultados.replaceChildren();
    resultados.hidden = true;
    if (!q) return;
    estado.textContent = "Buscando…";
    demora = setTimeout(async () => {
      try {
        const url = new URL(componente.dataset.url, location.href);
        url.searchParams.set("q", q);
        const respuesta = await fetch(url);
        if (!respuesta.ok) throw new Error();
        const datos = await respuesta.json();
        if (solicitud !== turno) return;
        estado.textContent = datos.resultados.length
          ? "Elige un resultado. Usa la flecha hacia abajo para entrar al listado."
          : "No se encontraron jugadores.";
        for (const persona of datos.resultados) {
          const boton = document.createElement("button");
          const detalle = document.createElement("small");
          boton.type = "button";
          boton.textContent = persona.nombre;
          detalle.textContent = persona.detalle;
          boton.append(detalle);
          boton.addEventListener("click", () => {
            seleccionar(persona);
            entrada.value = persona.nombre;
            resultados.hidden = true;
            entrada.focus();
          });
          resultados.append(boton);
        }
        resultados.hidden = !datos.resultados.length;
      } catch {
        if (solicitud === turno) estado.textContent = "No fue posible buscar. Vuelve a intentarlo.";
      }
    }, 180);
  }

  entrada.addEventListener("input", () => {
    seleccionar(null);
    buscar();
  });
  componente.addEventListener("keydown", evento => {
    if (evento.key === "Escape" && !resultados.hidden) {
      resultados.hidden = true;
      entrada.focus();
    } else if (evento.key === "ArrowDown" && evento.target === entrada && !resultados.hidden) {
      evento.preventDefault();
      resultados.querySelector("button")?.focus();
    } else if (evento.key === "Enter" && evento.target === entrada) {
      evento.preventDefault();
      if (!resultados.hidden) resultados.querySelector("button")?.focus();
    }
  });
  limpiar.addEventListener("click", () => {
    seleccionar(null);
    entrada.value = "";
    buscar();
    entrada.focus();
  });
});
