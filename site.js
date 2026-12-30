(function () {
  // Copy-to-clipboard buttons for code blocks
  document.querySelectorAll('.copy-btn').forEach(function (btn) {
    btn.addEventListener('click', function () {
      var code = btn.closest('.code-block').querySelector('pre code');
      if (!code || !navigator.clipboard) return;
      navigator.clipboard.writeText(code.innerText).then(function () {
        var orig = btn.textContent;
        btn.textContent = 'Copied!';
        setTimeout(function () { btn.textContent = orig; }, 1400);
      });
    });
  });

  // Mobile sidebar toggle
  var menuBtn = document.getElementById('menu-btn');
  var sidebar = document.getElementById('docs-sidebar');
  if (menuBtn && sidebar) {
    menuBtn.addEventListener('click', function () {
      var open = sidebar.classList.toggle('open');
      menuBtn.setAttribute('aria-expanded', open ? 'true' : 'false');
    });
  }

  // Client-side documentation search
  var input = document.getElementById('doc-search');
  var results = document.getElementById('search-results');
  if (!input || !results) return;
  var rootPrefix = input.getAttribute('data-root') || './';
  var indexData = null;

  function loadIndex() {
    if (indexData) return Promise.resolve(indexData);
    return fetch(rootPrefix + 'search-index.json')
      .then(function (r) { return r.json(); })
      .then(function (d) { indexData = d; return d; })
      .catch(function () { return []; });
  }

  function renderHits(query) {
    var q = query.trim().toLowerCase();
    if (!q) {
      results.classList.remove('open');
      results.innerHTML = '';
      return;
    }
    loadIndex().then(function (items) {
      var hits = items.filter(function (item) {
        return (item.title + ' ' + item.summary + ' ' + item.text).toLowerCase().indexOf(q) !== -1;
      }).slice(0, 6);
      if (!hits.length) {
        results.innerHTML = '<div class="search-hit"><span>No matching documentation found.</span></div>';
      } else {
        results.innerHTML = hits.map(function (h) {
          return '<a class="search-hit" href="' + rootPrefix + h.url + '">' +
            '<strong>' + h.title + '</strong>' +
            '<span>' + h.summary + '</span></a>';
        }).join('');
      }
      results.classList.add('open');
    });
  }

  input.addEventListener('input', function () { renderHits(input.value); });
  document.addEventListener('click', function (ev) {
    if (!results.contains(ev.target) && ev.target !== input) {
      results.classList.remove('open');
    }
  });
})();
