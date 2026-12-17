document.querySelectorAll("[data-abrir-beca]").forEach(boton => {
  const modal = document.getElementById(boton.dataset.abrirBeca);
  boton.addEventListener("click", () => modal.showModal());
  modal.addEventListener("close", () => boton.focus());
  modal.querySelector("[data-cerrar-beca]").addEventListener("click", () => modal.close());
});

function motivoValido(campo) {
  const largo = campo.value.trim().length;
  return largo >= 10 && largo <= 500;
}

document.querySelectorAll("[data-decision-beca]").forEach(form => {
  const motivo = form.elements.motivo_finalizacion;
  const boton = form.querySelector('[type="submit"]');
  motivo.addEventListener("input", () => { boton.disabled = !motivoValido(motivo); });
  form.addEventListener("submit", evento => {
    if (!motivoValido(motivo)) evento.preventDefault();
    else boton.disabled = true;
  });
});

const registro = document.querySelector("[data-registro-beca]");
if (registro) {
  const inicio = registro.elements.fecha_inicio;
  const motivo = registro.elements.observaciones;
  const buscador = registro.querySelector("[data-buscador-seleccionable]");
  const antecedentes = registro.querySelector("[data-antecedentes-beca]");
  const periodos = registro.querySelector("[data-periodos-beca]");
  const historial = registro.querySelector("[data-historial-beca]");
  const alerta = registro.querySelector("[data-conflicto-beca]");
  const termino = registro.querySelector("[data-termino-beca]");
  const confirmar = registro.querySelector('[type="submit"]');
  let turno = 0;
  let verificado = false;
  const fechaVisible = iso => iso?.split("-").reverse().join("/");

  function validar() {
    confirmar.disabled = !buscador.seleccion || !verificado || !motivoValido(motivo);
  }

  async function actualizar() {
    const solicitud = ++turno;
    verificado = false;
    validar();
    alerta.hidden = true;
    termino.textContent = "—";
    antecedentes.hidden = true;
    periodos.replaceChildren();
    const url = new URL(registro.dataset.contexto, location.href);
    if (inicio.validity.valid && inicio.value) url.searchParams.set("inicio", inicio.value);
    if (buscador.seleccion) url.searchParams.set("jugador", buscador.seleccion.id);
    const seleccion = buscador.seleccion;
    try {
      const respuesta = await fetch(url);
      if (!respuesta.ok) throw new Error();
      const datos = await respuesta.json();
      if (turno !== solicitud) return;
      termino.textContent = fechaVisible(datos.termino) || "—";
      if (seleccion) {
        antecedentes.hidden = false;
        if (!datos.periodos.length) datos.periodos.push({estado: "No hay períodos por gestionar."});
        for (const periodo of datos.periodos) {
          const item = document.createElement("li");
          item.textContent = periodo.inicio
            ? `${fechaVisible(periodo.inicio)} – ${fechaVisible(periodo.termino)} · ${periodo.estado}`
            : periodo.estado;
          periodos.append(item);
        }
        historial.hidden = !datos.historicos;
        if (datos.historicos) {
          const urlHistorial = new URL(historial.href);
          urlHistorial.searchParams.set("q", seleccion.nombre);
          historial.href = urlHistorial;
          historial.textContent = datos.historicos === 1
            ? "Consultar 1 período histórico"
            : `Consultar ${datos.historicos} períodos históricos`;
        }
      }
      if (datos.conflicto) {
        alerta.hidden = false;
        alerta.textContent = `El período se superpone con una beca registrada (${fechaVisible(datos.conflicto.inicio)} – ${fechaVisible(datos.conflicto.termino)}).`;
      }
      verificado = Boolean(datos.termino && !datos.conflicto);
      validar();
    } catch {
      if (turno !== solicitud) return;
      alerta.hidden = false;
      alerta.textContent = "No fue posible comprobar el período. Cambia la fecha o la selección para reintentar.";
    }
  }

  // La confirmación compartida lee el mensaje al capturar el envío.
  registro.addEventListener("seleccion-cambiada", actualizar);
  inicio.addEventListener("input", () => {
    verificado = false;
    validar();
    termino.textContent = "—";
    alerta.hidden = true;
    ++turno;
  });
  inicio.addEventListener("change", actualizar);
  motivo.addEventListener("input", validar);
  document.addEventListener("submit", evento => {
    if (evento.target !== registro) return;
    if (confirmar.disabled) {
      delete registro.dataset.confirmar;
      evento.preventDefault();
      return;
    }
    registro.dataset.confirmar = `${buscador.seleccion.nombre}\nPeríodo: ${fechaVisible(inicio.value)} – ${termino.textContent}\nMotivo: ${motivo.value.trim()}\nLas cuotas y pagos existentes se conservan.`;
  }, true);
  actualizar();
}
