/* Formularios de vehículo: lo que cambia entre Auto, Moto y Lancha.
   Dentro de `caja`:
   - [data-solo="Auto Moto"]: se ve solo con esos tipos. Sus campos se deshabilitan
     cuando no se ven, así no viajan con el formulario.
   - [data-ph-lancha] (y -auto, -moto): el ejemplo gris del campo según el tipo.
   - [data-lista="marcas"]: usa la lista de sugerencias "marcas-<Tipo>". */
window.FerroTipoVehiculo = function (caja, radios) {
  function aplicar(tipo) {
    caja.querySelectorAll('[data-solo]').forEach(function (el) {
      var ve = el.dataset.solo.split(' ').indexOf(tipo) >= 0;
      el.hidden = !ve;
      if (el.matches('input, select, textarea')) el.disabled = !ve;
      el.querySelectorAll('input, select, textarea').forEach(function (c) { c.disabled = !ve; });
    });
    caja.querySelectorAll('input').forEach(function (c) {
      var ph = c.dataset['ph' + tipo.charAt(0) + tipo.slice(1).toLowerCase()];
      if (ph !== undefined) c.placeholder = ph;
      else if (c.dataset.phAuto || c.dataset.phMoto || c.dataset.phLancha) c.placeholder = '';
      if (c.dataset.lista) c.setAttribute('list', c.dataset.lista + '-' + tipo);
    });
    caja.dataset.tipo = tipo;
  }
  function elegido() {
    for (var i = 0; i < radios.length; i++) if (radios[i].checked) return radios[i].value;
    return 'Auto';
  }
  radios.forEach(function (r) { r.addEventListener('change', function () { aplicar(elegido()); }); });
  aplicar(elegido());
  return { aplicar: aplicar, tipo: elegido };
};
