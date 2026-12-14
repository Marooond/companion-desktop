// The research card window (SPEC Part C §7): ANSWER, CONFIDENCE, BREAKDOWN and PROOF. It asks the
// core for the card, then fills in each proof screenshot as it arrives. Only this window may ask for
// the card or open one of its sources; it can't do anything else.
(function () {
  'use strict';

  var T = window.__TAURI__;
  var invoke = T.core.invoke, listen = T.event.listen;
  var M = window.ResearchModel;
  var $ = function (id) { return document.getElementById(id); };

  var card = null, closing = false;

  // ------------------------------------------------------------------ talking to the core
  var nextId = 1, pending = {};

  function request(method, params) {
    var id = 's' + Date.now().toString(36) + (nextId++);
    return new Promise(function (resolve, reject) {
      pending[id] = { resolve: resolve, reject: reject };
      invoke('core_send', { msg: { cmd: 'research', id: id, method: method, params: params || {} } }).catch(function (err) {
        delete pending[id];
        reject({ message: String(err) });
      });
      setTimeout(function () {
        if (pending[id]) { delete pending[id]; reject({ message: "The assistant didn't answer. Is it still running?" }); }
      }, 15000);
    });
  }

  listen('core', function (e) {
    var ev = e.payload || {};
    if (ev.ev === 'reply' && pending[ev.id]) {
      var p = pending[ev.id]; delete pending[ev.id];
      if (ev.ok) p.resolve(ev.result); else p.reject(ev.error || { message: 'Something went wrong.' });
      return;
    }
    if (ev.ev === 'research_open') load();                       // a new card
    if (ev.ev === 'research_proof' && card) {
      var next = M.withProof(card, ev);
      if (next !== card) { card = next; drawSource(ev.index); }
    }
    if (ev.ev === 'core_down' || ev.ev === 'core_failed') close();
  });

  function close() {
    if (closing) return;
    closing = true;
    var done = function () { T.window.getCurrentWindow().close(); };
    if (card) request('close', { card: card.id }).then(done, done); else done();
  }

  function load() {
    request('get').then(function (c) {
      if (!c) return close();
      show(c);
    }, function () { close(); });
  }

  // ------------------------------------------------------------------ drawing
  function el(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  }

  function show(c) {
    card = c;
    $('card').setAttribute('aria-busy', 'false');
    $('question').textContent = c.question || '';
    $('answer').textContent = c.answer;
    document.title = 'Research: ' + (c.question || c.answer).slice(0, 60);

    var conf = M.confidence(c.confidence), box = $('confidence');
    box.textContent = '';
    box.className = 'confidence ' + conf.tone;
    box.appendChild(el('span', 'dot'));
    box.appendChild(el('b', '', conf.text + ' confidence'));
    if (c.why) box.appendChild(el('span', 'why', ' · ' + c.why));

    var notes = $('notes');
    notes.textContent = '';
    (c.notes || []).forEach(function (n) { notes.appendChild(el('li', '', n)); });
    notes.hidden = !(c.notes || []).length;

    var points = $('points');
    points.textContent = '';
    (c.breakdown || []).forEach(function (line) {
      var p = M.point(line), li = el('li', p.inference ? 'inference' : '');
      if (p.inference) li.appendChild(el('span', 'tag', 'inference'));
      li.appendChild(document.createTextNode(p.text));
      points.appendChild(li);
    });
    $('breakdown-h').hidden = !(c.breakdown || []).length;

    var conflicts = $('conflicts');
    conflicts.hidden = !c.conflicts;
    conflicts.textContent = c.conflicts ? 'Sources disagree: ' + c.conflicts : '';

    var list = $('sources');
    list.textContent = '';
    (c.sources || []).forEach(function (_, i) { list.appendChild(el('li', 'source')); drawSource(i); });
    $('proof-h').hidden = !(c.sources || []).length;
    $('no-sources').hidden = !!(c.sources || []).length;
    $('status').textContent = '';
    $('close').focus();
  }

  function drawSource(i) {
    var s = card.sources[i], li = $('sources').children[i];
    if (!s || !li) return;
    li.textContent = '';
    li.className = 'source' + (s.seen && s.allowed ? '' : ' unchecked');

    var top = el('div', 'src-head');
    var kind = M.kind(s.type);
    var name = el('div', 'src-name');
    name.appendChild(el('b', '', s.title || M.domain(s.url)));
    name.appendChild(el('span', 'src-domain', M.domain(s.url)));
    top.appendChild(name);
    top.appendChild(el('span', 'chip ' + kind.tone, kind.text));
    var open = el('button', 'btn small', 'Open');
    open.type = 'button';
    open.setAttribute('aria-label', 'Open ' + (s.title || M.domain(s.url)) + ' in your browser');
    open.onclick = function () {
      open.disabled = true;
      request('open_source', { card: card.id, index: i }).then(function () {
        $('status').textContent = 'Opened in your browser.';
      }, function (err) { $('status').textContent = err.message; }).then(function () { open.disabled = false; });
    };
    top.appendChild(open);
    li.appendChild(top);

    if (s.passage) li.appendChild(el('blockquote', 'passage', '“' + s.passage + '”'));

    var img = M.safeImage(s.image);
    if (img) {
      var fig = el('figure', 'shot');
      var pic = el('img');
      pic.src = img;
      pic.alt = s.found ? 'Screenshot of ' + M.domain(s.url) + ' with the passage highlighted'
                        : 'Screenshot of the top of ' + M.domain(s.url);
      fig.appendChild(pic);
      li.appendChild(fig);
    }
    var note = M.proofNote(s);
    if (note.text) {
      var n = el('div', 'proof-note ' + note.tone + (note.busy ? ' busy' : ''), note.text);
      li.appendChild(n);
    }
  }

  // ------------------------------------------------------------------ keys
  $('close').onclick = close;
  document.addEventListener('keydown', function (e) {
    if (e.key === 'Escape') { e.preventDefault(); close(); }
  });

  load();
})();
