/* Varios valores en un campo: cada uno es una etiqueta, con su (+) y su ×.

   Uso: <input name="comp_modelo" data-chips list="opciones">
   El campo sigue siendo uno solo y viaja como "PALIO / FIORINO / GRAND SIENA":
   así el buscador, los filtros y el listado no se enteran. Se parte por " / "
   y no por guiones ni barras pegadas, que son parte de nombres como E-TORQ. */
(function () {
  var SEPARADOR = ' / ';

  function partir(texto) {
    return (texto || '').split(/\s+\/\s+|,/).map(function (x) { return x.trim(); }).filter(Boolean);
  }

  function armar(campo) {
    var valores = partir(campo.value);
    var caja = document.createElement('div');
    caja.className = 'input-group';
    var chips = document.createElement('div');
    chips.className = 'chips';
    var entrada = document.createElement('input');
    entrada.className = 'chips-input';
    entrada.placeholder = campo.placeholder || 'Agregar…';
    entrada.setAttribute('aria-label', 'Agregar a ' + (campo.closest('div').querySelector('label') || {}).textContent);
    entrada.autocomplete = 'off';
    if (campo.getAttribute('list')) entrada.setAttribute('list', campo.getAttribute('list'));
    var mas = document.createElement('button');
    mas.type = 'button';
    mas.className = 'btn btn-sm';
    mas.title = 'Agregar';
    mas.innerHTML = '<i class="fa-solid fa-plus"></i>';
    chips.appendChild(entrada);
    caja.appendChild(chips);
    caja.appendChild(mas);
    campo.hidden = true;
    campo.removeAttribute('list');
    campo.parentNode.insertBefore(caja, campo.nextSibling);

    function dibujar() {
      chips.querySelectorAll('.burbuja').forEach(function (c) { c.remove(); });
      valores.forEach(function (valor, i) {
        var chip = document.createElement('span');
        chip.className = 'burbuja';
        chip.textContent = valor;
        var sacar = document.createElement('button');
        sacar.type = 'button';
        sacar.innerHTML = '&times;';
        sacar.setAttribute('aria-label', 'Sacar ' + valor);
        sacar.addEventListener('click', function () {
          valores.splice(i, 1);
          dibujar();
          entrada.focus();
        });
        chip.appendChild(sacar);
        chips.insertBefore(chip, entrada);
      });
      campo.value = valores.join(SEPARADOR);
    }

    function agregar() {
      partir(entrada.value.toUpperCase()).forEach(function (nuevo) {
        if (!valores.some(function (v) { return v.toUpperCase() === nuevo; })) valores.push(nuevo);
      });
      entrada.value = '';
      dibujar();
    }

    entrada.addEventListener('keydown', function (e) {
      if (e.key === 'Enter' || e.key === ',') { e.preventDefault(); agregar(); }
      else if (e.key === 'Backspace' && !entrada.value && valores.length) { valores.pop(); dibujar(); }
    });
    // Elegido de la lista de sugerencias: entra directo, sin esperar el Enter
    entrada.addEventListener('input', function (e) {
      if (!e.inputType || e.inputType === 'insertReplacementText') agregar();
    });
    entrada.addEventListener('blur', agregar);   // lo que quedó escrito no se pierde al guardar
    mas.addEventListener('click', function () { agregar(); entrada.focus(); });
    chips.addEventListener('click', function (e) { if (e.target === chips) entrada.focus(); });
    if (campo.form) campo.form.addEventListener('submit', agregar, true);
    dibujar();
  }

  document.querySelectorAll('input[data-chips]').forEach(armar);
})();
