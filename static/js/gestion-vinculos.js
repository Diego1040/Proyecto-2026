(() => {
  const dialogo = document.querySelector("[data-gj-modal-vinculo]");
  if (!dialogo || typeof dialogo.showModal !== "function") return;
  const contenido = dialogo.querySelector("[data-gj-vinculo-contenido]");
  let ocupado = false;
  let apertura;
  let espera;
  let busqueda;

  function cancelarBusqueda() {
    clearTimeout(espera);
    busqueda?.abort();
  }

  function cerrar() {
    if (ocupado) return;
    cancelarBusqueda();
    dialogo.close();
    apertura?.focus();
  }

  function actualizarConfirmacion(form, mostrar = false) {
    const campos = form.elements;
    const sustituir = campos.es_principal?.checked && Number(campos.principal_actual?.value) > 0;
    const aviso = form.querySelector("[data-gj-sustitucion]");
    if (aviso) {
      aviso.hidden = !sustituir;
      if (!sustituir) campos.confirmar_sustitucion.checked = false;
    }
    let valido = true;
    for (const campo of form.querySelectorAll("select, input[type=checkbox]")) {
      const error = campo.closest(".cat-campo").querySelector("[data-gj-error]");
      let mensaje = "";
      if (!campo.validity.valid) mensaje = campo.validationMessage;
      else if (campo.name === "confirmar_sustitucion" && sustituir && !campo.checked) mensaje = "Confirma la sustitución del principal.";
      else if (campo.name === "verificado" && campos.puede_gestionar?.checked && !campo.checked) mensaje = "Confirma la representación para autorizar gestión.";
      error.textContent = mostrar && !campo.closest("[hidden]") ? mensaje : "";
      valido = valido && !mensaje;
    }
    const anterior = contenido.querySelector("#gj-vinculo-inicial");
    const cambiado = !anterior || Object.entries(JSON.parse(anterior.textContent)).some(([nombre, valor]) => {
      const campo = campos[nombre];
      return (campo.type === "checkbox" ? campo.checked : campo.value) !== valor;
    });
    form.querySelector('button[type="submit"]').disabled = ocupado || !valido || !cambiado;
    return valido && cambiado;
  }

  function programarBusqueda(form, demora = 250) {
    cancelarBusqueda();
    const input = form.elements.q;
    const resultados = form.querySelector("[data-gj-coincidencias]");
    const consulta = input.value.trim();
    resultados.replaceChildren();
    resultados.removeAttribute("aria-busy");
    if (consulta.length < 2) return;
    espera = setTimeout(async () => {
      const actual = new AbortController();
      busqueda = actual;
      const url = new URL(form.action);
      url.searchParams.set("q", consulta);
      url.searchParams.set("resultados", "1");
      resultados.setAttribute("aria-busy", "true");
      try {
        const respuesta = await fetch(url, {signal: actual.signal, credentials: "same-origin"});
        if (actual.signal.aborted) return;
        if (respuesta.redirected) {
          window.location.assign(respuesta.url);
          return;
        }
        if (!respuesta.ok) throw new Error();
        const html = await respuesta.text();
        if (actual.signal.aborted) return;
        resultados.innerHTML = html;
        window.AylluRut?.formatearTextos?.(resultados);
      } catch {
        if (!actual.signal.aborted) resultados.textContent = "No fue posible buscar. Intenta nuevamente.";
      } finally {
        if (!actual.signal.aborted) resultados.removeAttribute("aria-busy");
      }
    }, demora);
  }

  async function cargar(url, opciones = {}) {
    if (ocupado) return;
    cancelarBusqueda();
    ocupado = true;
    contenido.setAttribute("aria-busy", "true");
    const boton = contenido.querySelector('button[type="submit"]');
    if (boton) boton.disabled = true;
    const destino = new URL(url, window.location.href);
    destino.searchParams.set("fragmento", "1");
    try {
      const respuesta = await fetch(destino, { ...opciones, credentials: "same-origin" });
      if (respuesta.redirected) {
        window.location.assign(respuesta.url);
        return;
      }
      if (!respuesta.ok) throw new Error("No fue posible completar la operación.");
      contenido.innerHTML = await respuesta.text();
      contenido.querySelectorAll("[data-gj-rut]").forEach(elemento => {
        const rut = elemento.textContent.trim();
        if (window.AylluRut?.esValido(rut)) elemento.textContent = window.AylluRut.formatear(rut);
      });
      window.AylluRut?.formatearTextos?.(contenido);
      const buscador = contenido.querySelector("[data-gj-vinculo-buscar]");
      if (buscador) buscador.querySelector("[data-gj-busqueda-manual]").hidden = true;
      (buscador?.elements.q ?? contenido.querySelector("select, input[type=checkbox]") ??
        contenido.querySelector("[data-gj-vinculo-cerrar]"))?.focus();
    } catch (error) {
      const aviso = document.createElement("p");
      aviso.className = "cat-aviso";
      aviso.setAttribute("role", "alert");
      aviso.textContent = "No fue posible completar la operación. Revisa la ficha antes de reintentar.";
      contenido.prepend(aviso);
      if (boton) boton.disabled = false;
      if (!contenido.querySelector("[data-gj-vinculo-cerrar]")) {
        const salir = document.createElement("button");
        salir.type = "button";
        salir.className = "btn gris";
        salir.setAttribute("data-gj-vinculo-cerrar", "");
        salir.textContent = "Cerrar";
        contenido.append(salir);
      }
    } finally {
      ocupado = false;
      contenido.removeAttribute("aria-busy");
      const form = contenido.querySelector("[data-gj-vinculo-form]");
      if (form) actualizarConfirmacion(form);
    }
  }

  document.querySelectorAll("[data-gj-vinculo]").forEach(enlace => {
    enlace.addEventListener("click", evento => {
      evento.preventDefault();
      apertura = enlace;
      contenido.textContent = "Cargando…";
      dialogo.showModal();
      cargar(enlace.href);
    });
  });
  dialogo.addEventListener("click", evento => {
    const enlace = evento.target.closest("[data-gj-vinculo-paso], [data-gj-vinculo-cerrar], [data-gj-vinculo-cancelar]");
    if (!enlace) return;
    evento.preventDefault();
    if (enlace.hasAttribute("data-gj-vinculo-paso")) cargar(enlace.href);
    else cerrar();
  });
  dialogo.addEventListener("cancel", evento => {
    evento.preventDefault();
    cerrar();
  });
  dialogo.addEventListener("submit", evento => {
    const form = evento.target;
    if (!form.matches("[data-gj-vinculo-buscar], [data-gj-vinculo-form]")) return;
    evento.preventDefault();
    if (ocupado) return;
    if (form.method === "get") {
      programarBusqueda(form, 0);
    } else {
      if (!actualizarConfirmacion(form, true)) return;
      cargar(form.action, { method: "POST", body: new FormData(form) });
    }
  });
  dialogo.addEventListener("input", evento => {
    const buscador = evento.target.closest("[data-gj-vinculo-buscar]");
    if (buscador && !ocupado) programarBusqueda(buscador);
    const form = evento.target.closest("[data-gj-vinculo-form]");
    if (form && !ocupado) actualizarConfirmacion(form);
  });
  dialogo.addEventListener("keydown", evento => {
    if (!["ArrowDown", "ArrowUp"].includes(evento.key)) return;
    const buscador = evento.target.closest("[data-gj-vinculo-buscar]");
    if (!buscador) return;
    const opciones = [buscador.elements.q, ...buscador.querySelectorAll("[data-gj-vinculo-paso]")];
    const posicion = opciones.indexOf(evento.target);
    if (posicion === -1) return;
    const siguiente = posicion + (evento.key === "ArrowDown" ? 1 : -1);
    if (!opciones[siguiente]) return;
    evento.preventDefault();
    opciones[siguiente].focus();
  });
})();
