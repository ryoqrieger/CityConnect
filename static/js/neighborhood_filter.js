/* City -> neighborhood menu on the signup form.
   <select data-neighborhood-target="id_of_neighborhood_select"
           data-neighborhood-url="/neighborhoods/"> */
(function () {
  var city = document.querySelector('[data-neighborhood-target]');
  if (!city) { return; }
  var target = document.getElementById(city.dataset.neighborhoodTarget);
  if (!target) { return; }

  function setOptions(rows, placeholder) {
    target.innerHTML = '';
    var first = document.createElement('option');
    first.value = '';
    first.textContent = placeholder;
    target.appendChild(first);
    rows.forEach(function (row) {
      var option = document.createElement('option');
      option.value = String(row.postal_code);
      option.textContent = row.area_name;
      target.appendChild(option);
    });
  }

  city.addEventListener('change', function () {
    if (!city.value) {
      setOptions([], 'Choose a city first');
      return;
    }
    setOptions([], 'Loading...');
    fetch(city.dataset.neighborhoodUrl + '?city=' + encodeURIComponent(city.value), {
      headers: { 'Accept': 'application/json' }
    })
      .then(function (response) {
        if (!response.ok) { throw new Error('bad response'); }
        return response.json();
      })
      .then(function (data) { setOptions(data.neighborhoods, 'Select a neighborhood...'); })
      .catch(function () { setOptions([], 'Could not load - reload the page'); });
  });
})();