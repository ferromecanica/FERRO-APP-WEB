/* «¿Qué marca?»: cuando se elige un repuesto que tiene varias marcas, aparece un
   desplegable para decir cuál, y el formulario no sale sin elegirla.

   FerroMarcas(familias) — familias es { "1216": [{id, texto, costo}, …], … }, solo los
   códigos con más de una marca. Se engancha a los campos con data-marcas: el
   desplegable se agrega al lado (name="marca") y al cambiar avisa con el evento
   'ferro-marca' en el campo, con el costo de esa marca, por si la pantalla lo usa. */
(function () {
  window.FerroMarcas = function (familias) {
    document.querySelectorAll('input[data-marcas]').forEach(function (campo) {
      var caja = campo.closest('div') || campo.parentNode;
      var select = null;

      function quitar() {
        if (select) { select.parentNode.removeChild(select); select = null; }
      }
      function revisar() {
        var codigo = (campo.value.split('·')[0] || '').trim();
        var marcas = /^\d+$/.test(codigo) ? familias[codigo] : null;
        if (!marcas) { quitar(); return; }
        if (select && select.dataset.codigo === codigo) return;
        quitar();
        select = document.createElement('select');
        select.name = 'marca';
        select.required = true;
        select.className = 'que-marca';
        select.dataset.codigo = codigo;
        select.innerHTML = '<option value="">¿Qué marca?</option>';
        marcas.forEach(function (m) {
          var op = document.createElement('option');
          op.value = m.id; op.textContent = m.texto; if (m.costo !== undefined) op.dataset.costo = m.costo;
          select.appendChild(op);
        });
        select.addEventListener('change', function () {
          var op = select.options[select.selectedIndex];
          campo.dispatchEvent(new CustomEvent('ferro-marca', { detail: { costo: op && op.value && op.dataset.costo !== undefined ? parseFloat(op.dataset.costo) : null } }));
        });
        caja.appendChild(select);
        campo.dispatchEvent(new CustomEvent('ferro-marca', { detail: { costo: null } }));
      }
      campo.addEventListener('input', revisar);
      campo.addEventListener('change', revisar);
      revisar();
    });
  };
})();
