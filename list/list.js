// Shared-list page. Builds everything as plain text (no HTML from the link is ever inserted).
(function () {
  // Link format: /list/#d=<JSON, URL-encoded>  JSON: { v: 1, n: "Movies for Mom", f?: "Mark" (recommended by), i: [[article, name, year, "m"|"t", note?, wikidataId?, headsUp?], …] }  headsUp: ["shaky","needles",…]
  var data, m;
  try {
    m = location.hash.match(/[#&]d=([^&]+)/);
    data = m && JSON.parse(decodeURIComponent(m[1]));
  } catch (e) { data = null; }
  if (!data || !Array.isArray(data.i) || !data.i.length) { document.getElementById('bad').hidden = false; return; }

  var el = function (tag, cls, text) { var x = document.createElement(tag); if (cls) x.className = cls; if (text != null) x.textContent = text; return x; };
  var q = encodeURIComponent;
  document.title = (data.n || 'A list') + ' · Film Guide Companion';
  document.getElementById('name').textContent = data.n || 'A list for you';
  document.getElementById('count').textContent = data.i.length + (data.i.length === 1 ? ' title' : ' titles');
  if (typeof data.f === 'string' && data.f) document.getElementById('eyebrow').textContent = 'Recommended by ' + data.f.slice(0, 40);
  // Hands the same list to the Film Guide app (thingswewatch://), which asks before adding anything.
  document.getElementById('addapp').href = 'thingswewatch://add?d=' + m[1];
  var ul = document.getElementById('films');
  var HEADS = { animals: '🐾 Animals harmed', needles: '💉 Needles', shaky: '🎥 Shaky cam', violence: '🩸 Graphic violence', flashing: '⚡ Flashing lights', jumps: '😱 Jump scares' };

  data.i.slice(0, 200).forEach(function (it) {
    var article = it[0] || '', name = String(it[1] || article.replace(/_/g, ' ')), year = it[2], tv = it[3] === 't', note = it[4];
    var li = el('li', 'film');
    var pic = el('div', 'noimg', tv ? '📺' : '🎬');
    li.appendChild(pic);
    var box = el('div');
    box.appendChild(el('h3', null, name));
    box.appendChild(el('div', 'meta', [tv ? 'TV series' : 'Movie', year].filter(Boolean).join(' · ')));
    if (note) box.appendChild(el('p', 'note', '“' + note + '”'));
    var heads = Array.isArray(it[6]) ? it[6].filter(function (k) { return HEADS[k]; }).map(function (k) { return HEADS[k]; }) : [];
    if (heads.length) box.appendChild(el('p', 'heads', '⚠️ Heads-up: ' + heads.join(', ')));
    var about = el('p', 'about');
    box.appendChild(about);
    var links = el('div', 'links');
    var add = function (label, href) { var a = el('a', null, label); a.href = href; a.target = '_blank'; a.rel = 'noopener noreferrer'; links.appendChild(a); };
    add('Where to watch', 'https://www.justwatch.com/us/search?q=' + q(name));
    add('Trailer', 'https://www.youtube.com/results?search_query=' + q(name + (year ? ' ' + year : '') + ' trailer'));
    add('IMDb', 'https://www.imdb.com/find/?q=' + q(name + (year ? ' ' + year : '')));
    add('Does The Dog Die', 'https://www.google.com/search?q=' + q('site:doesthedogdie.com ' + name + (year ? ' ' + year : '')));
    if (article) add('Wikipedia', 'https://en.wikipedia.org/wiki/' + q(article));
    box.appendChild(links);
    li.appendChild(box);
    ul.appendChild(li);

    if (!article) return;
    fetch('https://en.wikipedia.org/api/rest_v1/page/summary/' + q(article), { referrerPolicy: 'no-referrer' })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (j) {
        if (!j) return;
        if (j.extract) about.textContent = j.extract;
        var src = (j.thumbnail && j.thumbnail.source) || (j.originalimage && j.originalimage.source);
        if (src) return src;
        // Posters are often left out of the summary (non-free images); ask for the page image directly.
        return fetch('https://en.wikipedia.org/w/api.php?origin=*&action=query&format=json&formatversion=2&prop=pageimages&piprop=thumbnail&pithumbsize=300&pilicense=any&redirects=1&titles=' + q(article.replace(/_/g, ' ')))
          .then(function (r) { return r.ok ? r.json() : null; })
          .then(function (k) { var pg = k && k.query && k.query.pages && k.query.pages[0]; return pg && pg.thumbnail && pg.thumbnail.source; });
      })
      .then(function (src) {
        if (src) { var img = new Image(); img.alt = ''; img.loading = 'lazy'; img.referrerPolicy = 'no-referrer'; img.src = src; li.replaceChild(img, pic); }
      })
      .catch(function () {});
  });
  document.getElementById('list').hidden = false;
})();
