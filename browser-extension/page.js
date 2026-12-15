/* Companion browser helper: what the core may ask of a page. Injected only when the core asks
 * (never into every page), into the extension's own isolated world, so the page can't see or call
 * it. Everything here only reads the page, except scrolling, `find` and declining a cookie banner.
 * Page text is returned as data; the core never treats it as instructions.
 *
 * Also loaded by node for tests (module.exports), where jsdom stands in for a page. */
(function (root) {
  'use strict';

  var MAX_ITEMS = 1500;
  var MAX_TEXT = 160;
  var S = { els: [], gen: 0 };

  // ------------------------------------------------------------------ helpers
  function norm(s) { return String(s || '').replace(/[\s ​]+/g, ' ').trim(); }

  function tagOf(el) { return (el.tagName || '').toLowerCase(); }

  /* Every element under `node`, in document order, including inside open shadow roots. */
  function eachElement(node, fn) {
    var stack = [node];
    while (stack.length) {
      var n = stack.pop();
      if (n.nodeType === 1 && fn(n) === false) continue;     // false: skip its insides
      if (n.shadowRoot) stack.push(n.shadowRoot);
      var kids = n.children || [];
      for (var i = kids.length - 1; i >= 0; i--) stack.push(kids[i]);
    }
  }

  function view() {
    var w = root.innerWidth || 0;
    var h = root.innerHeight || 0;
    return { w: w, h: h };
  }

  var SKIP_TAGS = { script: 1, style: 1, noscript: 1, template: 1, head: 1, meta: 1, link: 1 };

  function hidden(el) {
    if (el.hidden || el.getAttribute('aria-hidden') === 'true') return true;
    if (typeof el.checkVisibility === 'function') {
      try { return !el.checkVisibility({ opacityProperty: true, visibilityProperty: true }); } catch (e) { /* older */ }
    }
    var cs = root.getComputedStyle ? root.getComputedStyle(el) : null;
    return !!cs && (cs.display === 'none' || cs.visibility === 'hidden');
  }

  // ------------------------------------------------------------------ prices and ratings
  var CURRENCY = '(?:£|\\$|€|¥|₹|GBP|USD|EUR|US\\$|A\\$|C\\$)';
  var NUMBER = '\\d{1,3}(?:[,.\\s\\u00a0]\\d{3})*(?:[.,]\\d{1,2})?|\\d+(?:[.,]\\d{1,2})?';
  var PRICE = new RegExp('(?<![\\w.,])' + CURRENCY + '\\s?(' + NUMBER + ')|(?<![\\w.,])(' + NUMBER + ')\\s?' +
                         CURRENCY + '(?!\\w)', 'i');
  var RATING = /(\d(?:[.,]\d)?)\s*(?:out of\s*5|\/\s*5\b|stars?\b)|★\s*(\d(?:[.,]\d)?)/i;
  var REVIEWS = /(\d{1,3}(?:,\d{3})+|\d+)\s*(?:ratings?|reviews?|global ratings)\b/i;

  function parsePrice(text) {
    var m = PRICE.exec(text || '');
    if (!m) return null;
    var raw = (m[1] || m[2] || '').replace(/[\s ]/g, '');
    var tail = /[.,](\d{1,2})$/.exec(raw);
    var whole = (tail ? raw.slice(0, tail.index) : raw).replace(/[.,]/g, '');
    var value = parseFloat(tail ? whole + '.' + tail[1] : whole);
    if (!isFinite(value)) return null;
    var cur = /£|GBP/i.test(m[0]) ? 'GBP' : /€|EUR/i.test(m[0]) ? 'EUR' : /\$|USD/i.test(m[0]) ? 'USD' :
      /¥/.test(m[0]) ? 'JPY' : /₹/.test(m[0]) ? 'INR' : '';
    return { value: value, text: norm(m[0]), currency: cur };
  }

  function parseRating(text) {
    var m = RATING.exec(text || '');
    if (!m) return null;
    var v = parseFloat((m[1] || m[2]).replace(',', '.'));
    return v >= 0 && v <= 5 ? v : null;
  }

  function parseReviews(text) {
    var m = REVIEWS.exec(text || '');
    return m ? parseInt(m[1].replace(/,/g, ''), 10) : null;
  }

  // ------------------------------------------------------------------ elements
  function roleOf(el) {
    var r = (el.getAttribute('role') || '').toLowerCase();
    var tag = tagOf(el);
    if (r === 'button' || r === 'switch') return 'button';
    if (r === 'link') return 'link';
    if (r === 'tab') return 'tab';
    if (r === 'menuitem' || r === 'menuitemcheckbox' || r === 'menuitemradio') return 'menuitem';
    if (r === 'option' || r === 'treeitem' || r === 'gridcell' || r === 'listitem') return 'item';
    if (r === 'checkbox') return 'checkbox';
    if (r === 'radio') return 'radio';
    if (r === 'combobox' || r === 'listbox') return 'combobox';
    if (r === 'slider') return 'slider';
    if (r === 'textbox' || r === 'searchbox') return 'input';
    if (r === 'img') return 'image';
    if (tag === 'a' && el.hasAttribute('href')) return 'link';
    if (tag === 'button' || tag === 'summary') return 'button';
    if (tag === 'input') {
      var t = (el.getAttribute('type') || 'text').toLowerCase();
      if (t === 'hidden') return null;
      if (t === 'button' || t === 'submit' || t === 'reset' || t === 'image') return 'button';
      if (t === 'checkbox') return 'checkbox';
      if (t === 'radio') return 'radio';
      if (t === 'range') return 'slider';
      return 'input';
    }
    if (tag === 'textarea') return 'input';
    if (tag === 'select') return 'combobox';
    if (tag === 'img') return 'image';
    if (tag === 'li') return 'item';
    return null;
  }

  function labelled(el) {
    var by = el.getAttribute('aria-labelledby');
    if (!by) return '';
    var doc = el.ownerDocument;
    return norm(by.split(/\s+/).map(function (id) {
      var e = doc.getElementById(id);
      return e ? e.textContent : '';
    }).join(' '));
  }

  function textOf(el) {
    var t = el.innerText;
    return norm(typeof t === 'string' ? t : el.textContent);
  }

  function nameOf(el, role) {
    var aria = norm(el.getAttribute('aria-label')) || labelled(el);
    if (aria) return aria;
    var tag = tagOf(el);
    if (tag === 'img') return norm(el.getAttribute('alt') || el.getAttribute('title'));
    if (tag === 'input' || tag === 'textarea' || tag === 'select') {
      var type = (el.getAttribute('type') || '').toLowerCase();
      if (type === 'submit' || type === 'button' || type === 'reset') return norm(el.value || type);
      var lab = el.labels && el.labels.length ? textOf(el.labels[0]) : '';
      return lab || norm(el.getAttribute('placeholder') || el.getAttribute('title') || el.getAttribute('name'));
    }
    if (role === 'item') return '';          // a list item is named by what's in it
    var t = textOf(el);
    if (!t && el.querySelector) {          // a picture link: named by its picture
      var img = el.querySelector('img[alt]:not([alt=""]), [role=img][aria-label], svg[aria-label], [aria-label]');
      t = img ? norm(img.getAttribute('alt') || img.getAttribute('aria-label')) : '';
    }
    return (t || norm(el.getAttribute('title'))).slice(0, 300);
  }

  function ownText(el) {
    var out = '';
    for (var c = el.firstChild; c; c = c.nextSibling) {
      if (c.nodeType === 3) out += c.nodeValue;
    }
    return norm(out);
  }

  function rectOf(el) {
    var r = el.getBoundingClientRect();
    return [Math.round(r.left), Math.round(r.top), Math.round(r.right), Math.round(r.bottom)];
  }

  /* A link or button's box. One that wraps a picture reports only a thin line box of its own
   * (an inline <a> around a block <img> or <svg>), so its pictures' boxes are added to it. */
  var MEDIA = 'img, svg, picture, video, canvas, [role=img]';
  function boxOf(el, role) {
    var b = rectOf(el);
    if ((role === 'link' || role === 'button') && el.querySelectorAll) {
      var media = el.querySelectorAll(MEDIA);
      for (var k = 0; k < media.length && k < 4; k++) {
        var m = rectOf(media[k]);
        if (m[2] - m[0] < 4 || m[3] - m[1] < 4) continue;
        b = [Math.min(b[0], m[0]), Math.min(b[1], m[1]), Math.max(b[2], m[2]), Math.max(b[3], m[3])];
      }
    }
    return b;
  }

  /* A picture link: one with no text, only a picture, which it stands for (and is named by). */
  function pictureOnly(el, role) {
    return (role === 'link' || role === 'button') && !textOf(el) && !!(el.querySelector && el.querySelector(MEDIA));
  }

  function onScreen(b, v) {
    return b[2] - b[0] >= 4 && b[3] - b[1] >= 4 && b[2] > 0 && b[3] > 0 && b[0] < v.w && b[1] < v.h;
  }

  /* What's visible and usable in the viewport, in document order: the same kinds the core's UI
   * Automation reader gives, so the same grouping and counting apply. Inputs never carry their
   * values (they may be personal); a link's value is its address. */
  function elements(args) {
    var max = Math.min((args && args.max) || MAX_ITEMS, MAX_ITEMS);
    var v = view();
    var items = [];
    var els = [];
    var truncated = false;
    var doc = root.document;
    eachElement(doc.body || doc.documentElement, function (el) {
      if (SKIP_TAGS[tagOf(el)]) return false;
      if (items.length >= max) { truncated = true; return false; }
      var role = roleOf(el);
      var b = role ? boxOf(el, role) : rectOf(el);
      if (role) {
        if (onScreen(b, v) && !hidden(el)) {
          var item = { role: role, name: nameOf(el, role), box: b, i: els.length };
          if (role === 'link') item.value = String(el.href || el.getAttribute('href') || '').slice(0, 500);
          if (role === 'checkbox' || role === 'radio') item.checked = !!el.checked || el.getAttribute('aria-checked') === 'true';
          if (role === 'button' && tagOf(el) !== 'a') {
            var type = (el.getAttribute('type') || (tagOf(el) === 'button' ? 'submit' : '')).toLowerCase();
            if (type === 'submit' && el.form) item.submits = true;
          }
          if (el.hasAttribute && el.hasAttribute('download')) item.download = true;
          els.push(el);
          items.push(item);
        }
        if (role === 'input' || role === 'combobox' || role === 'image') return false;
        if (pictureOnly(el, role)) return false;   // its picture isn't listed again on its own
        return;
      }
      // star ratings are often only in a label ("4.5 out of 5 stars" over five star icons)
      var label = norm(el.getAttribute('aria-label'));
      var own = label && label.length <= MAX_TEXT && (RATING.test(label) || PRICE.test(label)) ? label : ownText(el);
      if (own && own.length <= MAX_TEXT && onScreen(b, v) && !hidden(el)) {
        els.push(el);
        items.push({ role: 'text', name: own, box: b, i: els.length - 1 });
      }
    });
    S.els = els;
    S.gen += 1;
    return { gen: S.gen, url: String(root.location && root.location.href || ''), title: doc.title || '',
             vw: v.w, vh: v.h, dpr: root.devicePixelRatio || 1, items: items, truncated: truncated };
  }

  function composedParent(n) {
    if (n.parentNode && n.parentNode.nodeType === 11 && n.parentNode.host) return n.parentNode.host;
    return n.parentElement || (n.parentNode && n.parentNode.host) || null;
  }

  function within(inner, outer) {
    for (var n = inner; n; n = composedParent(n)) if (n === outer) return true;
    return false;
  }

  function describe(el) {
    for (var n = el, i = 0; n && i < 6; n = composedParent(n), i++) {
      var r = (n.getAttribute && n.getAttribute('role')) || '';
      var label = n.getAttribute ? norm(n.getAttribute('aria-label')) : '';
      if (r === 'dialog' || r === 'alertdialog' || tagOf(n) === 'dialog') return 'a pop-up' + (label ? ' (“' + label.slice(0, 40) + '”)' : '');
    }
    var t = textOf(el).slice(0, 40);
    return t ? '“' + t + '”' : 'something else on the page';
  }

  /* Where element `i` from the last reading is now, scrolled into view if asked, and whether the
   * page would deliver a click at its centre to it (or to something inside or around it). */
  function box(args) {
    if (!args || args.gen !== S.gen) return { stale: true };
    var el = S.els[args.i];
    if (!el || !el.isConnected) return { gone: true };
    var v = view();
    var role = roleOf(el);
    var b = boxOf(el, role);
    var inView = b[1] >= 0 && b[0] >= 0 && b[3] <= v.h && b[2] <= v.w;
    if (args.scroll && !inView && typeof el.scrollIntoView === 'function') {
      el.scrollIntoView({ block: 'center', inline: 'nearest', behavior: 'instant' });
      b = boxOf(el, role);
    }
    var out = { box: b, vw: v.w, vh: v.h, covered: '' };
    var cx = Math.min(Math.max((b[0] + b[2]) / 2, 0), v.w - 1);
    var cy = Math.min(Math.max((b[1] + b[3]) / 2, 0), v.h - 1);
    var doc = root.document;
    var hit = typeof doc.elementFromPoint === 'function' ? doc.elementFromPoint(cx, cy) : null;
    while (hit && hit.shadowRoot && hit.shadowRoot.elementFromPoint) {
      var deeper = hit.shadowRoot.elementFromPoint(cx, cy);
      if (!deeper || deeper === hit) break;
      hit = deeper;
    }
    if (hit && !within(hit, el) && !within(el, hit)) out.covered = describe(hit);
    return out;
  }

  // ------------------------------------------------------------------ reading
  var BLOCKS = { p: 1, li: 1, blockquote: 1, pre: 1, h1: 1, h2: 1, h3: 1, h4: 1, h5: 1, h6: 1, td: 1, th: 1,
                 dt: 1, dd: 1, figcaption: 1 };
  var NOISE = /\b(nav|menu|footer|header|sidebar|share|social|comment|cookie|consent|banner|promo|advert|ad-|newsletter|related|breadcrumb)\b/i;

  function noisy(el) {
    var tag = tagOf(el);
    if (tag === 'nav' || tag === 'footer' || tag === 'aside' || tag === 'form' || SKIP_TAGS[tag]) return true;
    var r = el.getAttribute('role') || '';
    if (r === 'navigation' || r === 'banner' || r === 'contentinfo' || r === 'complementary' || r === 'dialog') return true;
    var idc = (el.id || '') + ' ' + (typeof el.className === 'string' ? el.className : '');
    return NOISE.test(idc) && tagOf(el) !== 'article' && tagOf(el) !== 'main';
  }

  /* The element holding the page's main text: <article>/<main> if there's one with real text,
   * else the container whose paragraphs hold the most text (a simple readability score). */
  function mainRoot(doc) {
    var best = null;
    var bestLen = 0;
    var cands = doc.querySelectorAll('article, main, [role=main], [itemprop=articleBody]');
    for (var i = 0; i < cands.length; i++) {
      var len = 0;
      var ps = cands[i].querySelectorAll('p');
      for (var j = 0; j < ps.length; j++) len += textOf(ps[j]).length;
      if (len > bestLen) { best = cands[i]; bestLen = len; }
    }
    if (best && bestLen >= 200) return best;
    var scores = new Map();
    var ps2 = doc.querySelectorAll('p');
    for (var k = 0; k < ps2.length; k++) {
      var t = textOf(ps2[k]).length;
      if (t < 40) continue;
      var parent = ps2[k].parentElement;
      if (!parent) continue;
      scores.set(parent, (scores.get(parent) || 0) + t);
      if (parent.parentElement) scores.set(parent.parentElement, (scores.get(parent.parentElement) || 0) + t / 2);
    }
    var top = null;
    var topScore = 0;
    scores.forEach(function (s, el) { if (s > topScore) { top = el; topScore = s; } });
    return top || doc.body;
  }

  function read(args) {
    var max = Math.max(500, Math.min((args && args.max) || 6000, 20000));
    var doc = root.document;
    var main = mainRoot(doc);
    var lines = [];
    var total = 0;
    var truncated = false;
    eachElement(main, function (el) {
      if (truncated) return false;
      if (el !== main && (noisy(el) || hidden(el))) return false;
      var tag = tagOf(el);
      if (!BLOCKS[tag]) return;
      var text = textOf(el);
      if (!text) return false;
      var line = /^h[1-6]$/.test(tag) ? '# ' + text : tag === 'li' ? '- ' + text : text;
      if (lines.length && lines[lines.length - 1] === line) return false;
      if (total + line.length > max) {
        var room = max - total;
        if (room > 80) lines.push(line.slice(0, room).replace(/\s+\S*$/, '') + '…');
        truncated = true;
        return false;
      }
      lines.push(line);
      total += line.length + 1;
      return false;                              // its text is taken: don't read its insides again
    });
    if (!lines.length) {
      var all = textOf(main).slice(0, max);
      if (all) lines.push(all);
      truncated = textOf(main).length > max;
    }
    var h1 = doc.querySelector('h1');
    return { title: norm(doc.title) || (h1 ? textOf(h1) : ''), url: String(root.location && root.location.href || ''),
             site: String(root.location && root.location.hostname || ''), text: lines.join('\n'),
             truncated: truncated, lang: (doc.documentElement.getAttribute('lang') || '').slice(0, 10) };
  }

  // ------------------------------------------------------------------ facts
  function ldItems(doc) {
    var out = [];
    var scripts = doc.querySelectorAll('script[type="application/ld+json"]');
    function add(x) {
      if (!x || typeof x !== 'object') return;
      if (Array.isArray(x)) { x.forEach(add); return; }
      if (x['@graph']) add(x['@graph']);
      out.push(x);
    }
    for (var i = 0; i < scripts.length; i++) {
      try { add(JSON.parse(scripts[i].textContent)); } catch (e) { /* a broken block: skip it */ }
    }
    return out;
  }

  function isType(x, names) {
    var t = x['@type'];
    var list = Array.isArray(t) ? t : [t];
    return list.some(function (v) { return names.indexOf(String(v)) >= 0; });
  }

  function first(v) { return Array.isArray(v) ? v[0] : v; }

  function imageUrl(v) {
    v = first(v);
    if (!v) return '';
    if (typeof v === 'string') return v;
    return String(v.url || v.contentUrl || '');
  }

  function meta(doc, names) {
    for (var i = 0; i < names.length; i++) {
      var m = doc.querySelector('meta[property="' + names[i] + '"], meta[name="' + names[i] + '"]');
      if (m && m.getAttribute('content')) return norm(m.getAttribute('content'));
    }
    return '';
  }

  function absolute(url) {
    try { return new URL(url, root.location.href).href; } catch (e) { return ''; }
  }

  function specs(doc, scope) {
    var out = [];
    var rows = scope.querySelectorAll('table tr');
    for (var i = 0; i < rows.length && out.length < 10; i++) {
      var cells = rows[i].querySelectorAll('th, td');
      if (cells.length !== 2) continue;
      var k = textOf(cells[0]);
      var v = textOf(cells[1]);
      if (k && v && k.length <= 40 && v.length <= 120) out.push([k, v]);
    }
    var dts = scope.querySelectorAll('dl > dt');
    for (var j = 0; j < dts.length && out.length < 10; j++) {
      var dd = dts[j].nextElementSibling;
      if (dd && tagOf(dd) === 'dd') {
        var kk = textOf(dts[j]);
        var vv = textOf(dd);
        if (kk && vv && kk.length <= 40 && vv.length <= 120) out.push([kk, vv]);
      }
    }
    return out;
  }

  /* Structured facts about a product or article page: from the page's own structured data first
   * (JSON-LD, meta tags, microdata), then from what's visible near its main heading. */
  function facts() {
    var doc = root.document;
    var f = { kind: 'page', title: '', price: null, currency: '', price_text: '', rating: null, reviews: null,
              brand: '', availability: '', image: '', description: '', author: '', date: '', specs: [],
              url: String(root.location && root.location.href || ''),
              site: String(root.location && root.location.hostname || ''), from: [] };
    var ld = ldItems(doc);
    var product = ld.filter(function (x) { return isType(x, ['Product', 'ProductGroup', 'Book', 'Vehicle']); })[0];
    var article = ld.filter(function (x) { return isType(x, ['Article', 'NewsArticle', 'BlogPosting', 'Report']); })[0];
    if (product) {
      f.kind = 'product';
      f.from.push('structured data');
      f.title = norm(product.name);
      f.image = absolute(imageUrl(product.image));
      f.description = norm(product.description).slice(0, 400);
      var brand = first(product.brand);
      f.brand = norm(brand && typeof brand === 'object' ? brand.name : brand);
      var offer = first(product.offers);
      if (offer) {
        var p = offer.price != null ? offer.price : (offer.lowPrice != null ? offer.lowPrice : null);
        if (p != null && isFinite(parseFloat(p))) {
          f.price = parseFloat(p);
          f.currency = norm(offer.priceCurrency);
        }
        f.availability = norm(String(offer.availability || '').replace(/^https?:\/\/schema\.org\//, ''));
      }
      var ar = product.aggregateRating;
      if (ar) {
        var best = parseFloat(ar.bestRating) || 5;
        var rv = parseFloat(ar.ratingValue);
        if (isFinite(rv)) f.rating = Math.round(rv / best * 5 * 10) / 10;
        var rc = parseInt(ar.reviewCount || ar.ratingCount, 10);
        if (isFinite(rc)) f.reviews = rc;
      }
    } else if (article) {
      f.kind = 'article';
      f.from.push('structured data');
      f.title = norm(article.headline || article.name);
      f.image = absolute(imageUrl(article.image));
      f.description = norm(article.description).slice(0, 400);
      var au = first(article.author);
      f.author = norm(au && typeof au === 'object' ? au.name : au);
      f.date = norm(article.datePublished).slice(0, 25);
    }
    // meta tags fill gaps
    var ogType = meta(doc, ['og:type']).toLowerCase();
    if (f.kind === 'page' && ogType === 'product') f.kind = 'product';
    if (f.kind === 'page' && ogType === 'article') f.kind = 'article';
    f.title = f.title || meta(doc, ['og:title', 'twitter:title']);
    f.image = f.image || absolute(meta(doc, ['og:image', 'twitter:image']));
    f.description = f.description || meta(doc, ['og:description', 'description']).slice(0, 400);
    if (f.price == null) {
      var mp = meta(doc, ['product:price:amount', 'og:price:amount']);
      if (mp && isFinite(parseFloat(mp))) {
        f.price = parseFloat(mp);
        f.currency = f.currency || meta(doc, ['product:price:currency', 'og:price:currency']);
        f.from.push('meta tags');
      }
    }
    // microdata
    if (f.price == null) {
      var ip = doc.querySelector('[itemprop=price]');
      if (ip) {
        var raw = ip.getAttribute('content') || textOf(ip);
        var pp = parsePrice(raw) || (isFinite(parseFloat(raw)) ? { value: parseFloat(raw), text: raw, currency: '' } : null);
        if (pp) {
          f.price = pp.value;
          var ic = doc.querySelector('[itemprop=priceCurrency]');
          f.currency = f.currency || (ic ? ic.getAttribute('content') || textOf(ic) : '') || pp.currency;
          f.from.push('microdata');
        }
      }
    }
    if (f.rating == null) {
      var irv = doc.querySelector('[itemprop=ratingValue]');
      if (irv) f.rating = parseFloat(irv.getAttribute('content') || textOf(irv)) || null;
      var irc = doc.querySelector('[itemprop=reviewCount], [itemprop=ratingCount]');
      if (irc && f.reviews == null) f.reviews = parseInt((irc.getAttribute('content') || textOf(irc)).replace(/\D/g, ''), 10) || null;
    }
    // what's visible near the main heading
    var h1 = doc.querySelector('h1');
    if (!f.title && h1) f.title = textOf(h1);
    if (f.price == null || f.rating == null || f.reviews == null) {
      var scope = (h1 && (h1.closest('main, article, [id*=product i], [class*=product i]') || h1.parentElement &&
                   h1.parentElement.parentElement)) || doc.body;
      var priced = scope.querySelectorAll('[id*=price i], [class*=price i], [data-price]');
      for (var i = 0; i < priced.length && f.price == null; i++) {
        if (hidden(priced[i])) continue;
        var got = parsePrice(textOf(priced[i]));
        if (got) { f.price = got.value; f.currency = f.currency || got.currency; f.price_text = got.text; f.from.push('page text'); }
      }
      var labels = scope.querySelectorAll('[aria-label], [title], [class*=rating i], [class*=star i]');
      for (var r = 0; r < labels.length && (f.rating == null || f.reviews == null); r++) {
        var s = (labels[r].getAttribute('aria-label') || '') + ' ' + (labels[r].getAttribute('title') || '') + ' ' + textOf(labels[r]);
        if (f.rating == null) f.rating = parseRating(s);
        if (f.reviews == null) f.reviews = parseReviews(s);
      }
    }
    if (f.price != null && !f.price_text) f.price_text = (f.currency ? f.currency + ' ' : '') + f.price;
    if (f.kind === 'page' && f.price != null && h1) f.kind = 'product';
    f.specs = specs(doc, (h1 && h1.closest('main, article')) || doc.body);
    if (!f.image) {
      var bestImg = null;
      var bestArea = 0;
      var imgs = doc.querySelectorAll('img');
      for (var q = 0; q < imgs.length && q < 200; q++) {
        var w = imgs[q].naturalWidth || parseInt(imgs[q].getAttribute('width'), 10) || 0;
        var h = imgs[q].naturalHeight || parseInt(imgs[q].getAttribute('height'), 10) || 0;
        if (w * h > bestArea && w >= 120 && h >= 120) { bestImg = imgs[q]; bestArea = w * h; }
      }
      if (bestImg) f.image = absolute(bestImg.currentSrc || bestImg.getAttribute('src') || '');
    }
    if (!/^https?:/i.test(f.image)) f.image = '';
    f.title = f.title.slice(0, 200);
    return f;
  }

  // ------------------------------------------------------------------ cookie banners
  var REJECT = [
    /^(reject|decline|deny|refuse|disallow)( all)?( (optional|non-essential|non essential|additional|unnecessary|other))?( cookies| tracking)?( and close)?$/i,
    /^(only|use only|accept only|allow only|accept|allow) (strictly )?(necessary|essential|required|functional)( cookies)?( only)?$/i,
    /^(strictly )?(necessary|essential|required) (cookies )?only$/i,
    /^continue without (accepting|agreeing|consent)/i,
    /^no,? thanks$/i,
    /^(i )?(do not|don't) (accept|agree|consent)$/i,
    /^disagree( and close)?$/i,
    /^(tout refuser|refuser|alle ablehnen|ablehnen|rechazar todo|rechazar|rifiuta tutto|rifiuta|weigeren|alles weigeren)$/i
  ];
  var KNOWN = ['#onetrust-reject-all-handler', '#CybotCookiebotDialogBodyButtonDecline',
               '#CybotCookiebotDialogBodyLevelButtonLevelOptinDeclineAll', '#didomi-notice-disagree-button',
               '#sp-cc-rejectall-link', '.cky-btn-reject', '[data-testid=uc-deny-all-button]',
               '.fc-cta-do-not-consent', '#W0wltc', '.qc-cmp2-summary-buttons button[mode=secondary]'];
  var SETTINGS = /^(manage|customi[sz]e|settings|preferences|options|more options|cookie settings|manage (cookies|options|preferences|settings))/i;
  var CONSENT_WORDS = /cookie|consent|privacy|tracking|partners|gdpr|personal data|personalised|personalized/i;

  function clickable(doc) {
    var out = [];
    eachElement(doc.body || doc.documentElement, function (el) {
      if (SKIP_TAGS[tagOf(el)]) return false;
      var role = roleOf(el);
      if ((role === 'button' || role === 'link') && !hidden(el)) out.push(el);
    });
    return out;
  }

  function aboutConsent(el) {
    for (var n = composedParent(el), i = 0; n && i < 8; n = composedParent(n), i++) {
      var tag = tagOf(n);
      if (tag === 'body' || tag === 'html') return false;     // the whole page says nothing about this button
      var idc = (n.id || '') + ' ' + (typeof n.className === 'string' ? n.className : '') + ' ' +
                (n.getAttribute && (n.getAttribute('aria-label') || '') || '');
      if (CONSENT_WORDS.test(idc)) return true;
      if (CONSENT_WORDS.test(textOf(n).slice(0, 2000))) return true;
    }
    return false;
  }

  function sleep(ms) { return new Promise(function (r) { setTimeout(r, ms); }); }

  /* Decline a cookie banner: always the least-permissive choice, never "accept". If the banner
   * only offers accept or settings, nothing is clicked and the caller says so. */
  function findReject(doc) {
    for (var k = 0; k < KNOWN.length; k++) {
      var known = doc.querySelector(KNOWN[k]);
      if (known && !hidden(known)) return known;
    }
    var buttons = clickable(doc);
    for (var p = 0; p < REJECT.length; p++) {
      for (var i = 0; i < buttons.length; i++) {
        var t = nameOf(buttons[i], 'button');
        if (t.length <= 60 && REJECT[p].test(t) && aboutConsent(buttons[i])) return buttons[i];
      }
    }
    return null;
  }

  function cookies(args) {
    var doc = root.document;
    var btn = findReject(doc);
    if (btn) {
      var label = nameOf(btn, 'button');
      if (!(args && args.dry)) btn.click();
      return Promise.resolve(args && args.dry ? 0 : 500).then(sleep).then(function () {
        return { found: true, clicked: label, gone: !btn.isConnected || hidden(btn) };
      });
    }
    var buttons = clickable(doc);
    var accept = null;
    var settings = null;
    for (var i = 0; i < buttons.length; i++) {
      var t = nameOf(buttons[i], 'button');
      if (t.length > 60 || !aboutConsent(buttons[i])) continue;
      if (!accept && /\b(accept|agree|allow|got it|consent)\b/i.test(t)) accept = t;
      if (!settings && SETTINGS.test(t)) settings = t;
    }
    return Promise.resolve({ found: !!(accept || settings), clicked: '', accept_only: !!accept, settings: settings || '' });
  }

  // ------------------------------------------------------------------ scrolling and finding
  function scroller(doc) {
    var se = doc.scrollingElement || doc.documentElement;
    if (se.scrollHeight > se.clientHeight + 10) return se;
    var best = null;
    var bestArea = 0;
    eachElement(doc.body || doc.documentElement, function (el) {
      if (SKIP_TAGS[tagOf(el)]) return false;
      if (el.scrollHeight > el.clientHeight + 10) {
        var cs = root.getComputedStyle(el);
        if (/(auto|scroll)/.test(cs.overflowY)) {
          var a = el.clientWidth * el.clientHeight;
          if (a > bestArea) { best = el; bestArea = a; }
        }
      }
    });
    return best || se;
  }

  function scroll(args) {
    var doc = root.document;
    var el = scroller(doc);
    var dir = (args && args.dir) || 'down';
    var amount = (args && args.amount) || 'page';
    var horizontal = dir === 'left' || dir === 'right';
    var size = horizontal ? el.clientWidth : el.clientHeight;
    if (el === doc.scrollingElement || el === doc.documentElement) size = horizontal ? root.innerWidth : root.innerHeight;
    var px = amount === 'bit' ? size * 0.35 : amount === 'page' ? size * 0.85 : Number(amount) * size * 0.85;
    var before = horizontal ? el.scrollLeft : el.scrollTop;
    if (amount === 'top' || amount === 'bottom') {
      el.scrollTop = amount === 'top' ? 0 : el.scrollHeight;
    } else if (horizontal) {
      el.scrollLeft = before + (dir === 'left' ? -px : px);
    } else {
      el.scrollTop = before + (dir === 'up' ? -px : px);
    }
    var after = horizontal ? el.scrollLeft : el.scrollTop;
    return { moved: Math.round(after - before), at_top: el.scrollTop <= 0,
             at_end: el.scrollTop + el.clientHeight >= el.scrollHeight - 2 };
  }

  function find(args) {
    var text = norm(args && args.text).toLowerCase();
    if (!text) return { count: 0, shown: false };
    var doc = root.document;
    var count = 0;
    var walker = doc.createTreeWalker(doc.body || doc.documentElement, 4);
    for (var n = walker.nextNode(); n; n = walker.nextNode()) {
      var p = n.parentElement;
      if (p && SKIP_TAGS[tagOf(p)]) continue;
      var hay = norm(n.nodeValue).toLowerCase();
      var at = hay.indexOf(text);
      while (at >= 0) { count++; at = hay.indexOf(text, at + text.length); }
    }
    var shown = false;
    if (count && typeof root.find === 'function') {
      if (!(args && args.next) && root.getSelection) root.getSelection().removeAllRanges();
      shown = root.find(args.text, false, false, true, false, false, false);
    }
    return { count: count, shown: shown };
  }

  var api = {
    version: 1,
    run: function (fn, args) {
      switch (fn) {
        case 'elements': return elements(args);
        case 'box': return box(args);
        case 'read': return read(args);
        case 'facts': return facts();
        case 'cookies': return cookies(args);
        case 'scroll': return scroll(args);
        case 'find': return find(args);
        default: return { error: 'unknown page request ' + fn };
      }
    },
    // for tests
    _: { parsePrice: parsePrice, parseRating: parseRating, parseReviews: parseReviews, roleOf: roleOf, nameOf: nameOf,
         mainRoot: mainRoot, findReject: findReject }
  };

  if (typeof module !== 'undefined' && module.exports) {
    module.exports = function (win) { root = win; S = { els: [], gen: 0 }; return api; };
  } else {
    root.__companionPage = api;
  }
})(typeof window !== 'undefined' ? window : globalThis);
