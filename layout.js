// Page layout engine. build_pdf.py loads this into headless Chromium after the HTML is in place.
//
// Every edition has different amounts of content, so each page is adjusted after it is laid out:
//   0. trim - before dropping anything, text marked .trim (excerpts) is shortened a little at a time
//   1. fit  - a page that is too tall drops optional items (class "fit"), taking them from the group that has the most,
//             so columns shrink evenly.
//   2. fill - story pages (.art) are filled to the last line: whole paragraphs while they fit, then the next one is cut,
//             at the end of a sentence when one is close.
//   3. grow - spare height goes to photos first (elements with data-max), then into the spacing of sections and rows,
//             so every page ends flush with the footer instead of leaving a gap.
// The cover (.cv) is excluded from grow: its photo already stretches by CSS to fill the space.
window.TribuneLayout = (() => {
  const pages = () => [...document.querySelectorAll('.page')];
  const over = pb => pb.scrollHeight - pb.clientHeight > 1;
  const spareOf = pb => {
    const last = pb.lastElementChild;
    return last ? Math.floor(pb.getBoundingClientRect().bottom - last.getBoundingClientRect().bottom) : 0;
  };

  function trim(pb) {
    let n = 0;
    while (over(pb)) {
      const els = [...pb.querySelectorAll('.trim')].filter(e => e.textContent.split(/\s+/).length > 14);
      if (!els.length) break;
      els.sort((a, b) => b.textContent.length - a.textContent.length);
      const e = els[0], w = e.textContent.replace(/\u2026$/, '').trim().split(/\s+/);
      e.textContent = w.slice(0, Math.max(12, Math.floor(w.length * 0.85))).join(' ') + '\u2026';
      n++;
    }
    return n;
  }

  function fit(pb) {
    let dropped = 0;
    while (over(pb)) {
      const items = [...pb.querySelectorAll('.fit')];
      if (!items.length) break;
      const by = new Map();
      items.forEach(e => by.set(e.parentElement, (by.get(e.parentElement) || []).concat([e])));
      let best = null;
      by.forEach(list => { if (!best || list.length >= best.length) best = list; });
      best[best.length - 1].remove(); dropped++;
    }
    pb.querySelectorAll('.fitgroup').forEach(g => { if (!g.querySelector('.fit')) g.remove(); });   // no heading without items
    return dropped;
  }

  const SENTENCE_END = /[.!?]["\u201d\u2019)]*$/;

  function fill(pb, art) {
    const texts = [...art.querySelectorAll('p')].map(p => p.textContent);
    art.innerHTML = '';
    let shown = 0, cut = false;
    for (const t of texts) {
      const p = document.createElement('p'); p.textContent = t; art.appendChild(p);
      if (!over(pb)) { shown++; continue; }
      // It does not fit whole: keep the longest opening that does.
      const tok = t.split(/(\s+)/);                       // words at even positions, spaces and line breaks between them
      const W = []; for (let j = 0; j < tok.length; j += 2) W.push(j);
      const build = n => tok.slice(0, W[n - 1] + 1).join('');
      let lo = 0, hi = W.length - 1;
      while (lo < hi) {
        const mid = (lo + hi + 1) >> 1;
        p.textContent = build(mid);
        if (over(pb)) hi = mid - 1; else lo = mid;
      }
      let n = lo;
      if (n >= 8) {
        let s = -1;                                        // end of a sentence within the last ~45 words?
        for (let j = n; j > Math.max(7, n - 45); j--) if (SENTENCE_END.test(tok[W[j - 1]])) { s = j; break; }
        p.textContent = s > 0 ? build(s) : build(n) + '\u2026';
        if (over(pb)) p.textContent = s > 0 ? build(s) : build(n - 1) + '\u2026';
        if (over(pb)) p.remove(); else { shown++; cut = true; }
      } else p.remove();
      break;
    }
    return { shown, total: texts.length, cut };
  }

  // [selector, most extra px, where]: 'top' adds to padding-top, 'both' splits it over top and bottom
  const SPREAD = [['.sec', 60, 'top'], ['.tiles', 60, 'top'], ['.quote', 60, 'top'], ['.strip', 40, 'top'],
                  ['.ix', 26, 'both'], ['.otd', 24, 'both'], ['.post', 44, 'both'], ['.mv', 26, 'both'], ['.hn', 22, 'both']];

  function grow(pb) {
    let px = 0;
    for (let pass = 0; pass < 3; pass++) {                 // photos first
      const spare = spareOf(pb);
      if (spare < 6) break;
      const imgs = [...pb.querySelectorAll('[data-max]')];
      const room = imgs.map(e => Math.max(0, +e.dataset.max - e.getBoundingClientRect().height));
      const total = room.reduce((a, b) => a + b, 0);
      if (!total) break;
      const k = Math.min(1, spare / total);
      imgs.forEach((e, i) => { e.style.height = (e.getBoundingClientRect().height + room[i] * k) + 'px'; });
      px += Math.min(spare, total);
      if (spare < total) break;
    }
    const spare = spareOf(pb);                              // then spacing
    if (spare >= 12) {
      const els = [];
      SPREAD.forEach(([sel, cap, mode]) => pb.querySelectorAll(sel).forEach(e => els.push([e, cap, mode])));
      const capSum = els.reduce((a, [, c]) => a + c, 0);
      if (capSum) {
        const k = Math.min(1, spare / capSum);
        const saved = els.map(([e]) => [e, e.style.paddingTop, e.style.paddingBottom]);
        els.forEach(([e, cap, mode]) => {
          const add = cap * k, cs = getComputedStyle(e);
          if (mode === 'top') e.style.paddingTop = (parseFloat(cs.paddingTop) + add) + 'px';
          else {
            e.style.paddingTop = (parseFloat(cs.paddingTop) + add / 2) + 'px';
            e.style.paddingBottom = (parseFloat(cs.paddingBottom) + add / 2) + 'px';
          }
        });
        if (over(pb)) saved.forEach(([e, t, b]) => { e.style.paddingTop = t; e.style.paddingBottom = b; });
        else px += Math.min(spare, capSum);
      }
    }
    return Math.round(px);
  }

  function run() {
    return pages().map((page, i) => {
      const pb = page.querySelector('.pb');
      const r = { page: i + 1, trimmed: trim(pb), dropped: 0, story: null, grew: 0 };
      r.dropped = fit(pb);
      const art = pb.querySelector('.art');
      if (art) r.story = fill(pb, art);
      else if (!pb.classList.contains('cv')) r.grew = grow(pb);
      return r;
    });
  }

  function overflow() {
    return pages().map((page, i) => [i + 1, page.querySelector('.pb').scrollHeight - page.querySelector('.pb').clientHeight]).filter(x => x[1] > 1);
  }

  // Numbers for the layout tests: margins, smallest text, blank space above the footer.
  function measure() {
    return pages().map((page, i) => {
      const pb = page.querySelector('.pb'), pr = page.getBoundingClientRect(), cs = getComputedStyle(page);
      let minFont = 999, minX = 1e9, maxX = -1e9;
      pb.querySelectorAll('*').forEach(e => {
        if ([...e.childNodes].some(n => n.nodeType === 3 && n.textContent.trim())) minFont = Math.min(minFont, parseFloat(getComputedStyle(e).fontSize));
        const r = e.getBoundingClientRect();
        if (r.width && r.height) { minX = Math.min(minX, r.left - pr.left); maxX = Math.max(maxX, r.right - pr.left); }
      });
      const kind = pb.classList.contains('cv') ? 'cover' : pb.classList.contains('loose') ? 'loose' : pb.querySelector('.art') ? 'story' : 'section';
      return { page: i + 1, kind, over: pb.scrollHeight - pb.clientHeight, spare: spareOf(pb), minFont, minX: Math.round(minX), maxX: Math.round(maxX),
               pad: [cs.paddingTop, cs.paddingRight, cs.paddingBottom, cs.paddingLeft].map(parseFloat) };
    });
  }

  // The fixed parts of the cover, to check that its design never moves.
  function coverGeometry() {
    const page = document.querySelector('.page'), pr = page.getBoundingClientRect(), out = {};
    for (const sel of ['.mast', '.dl', '.wx', '.ft']) {
      const e = page.querySelector(sel);
      if (e) { const r = e.getBoundingClientRect(); out[sel] = [r.left - pr.left, r.top - pr.top, r.width, r.height].map(Math.round); }
    }
    const lead = page.querySelector('.lead');
    if (lead) { const r = lead.getBoundingClientRect(); out['.lead'] = [r.left - pr.left, r.top - pr.top, r.width, Math.round(r.bottom - pr.top)].map(Math.round); }
    return out;
  }

  // Every internal link: which page it is on, where it points, and its text (for "Full story, page N" checks).
  function links() {
    const all = pages();
    return [...document.querySelectorAll('a[href^="#"]')].map(a => {
      const id = a.getAttribute('href').slice(1), t = document.getElementById(id);
      return { href: id, text: a.textContent.trim(), from: all.indexOf(a.closest('.page')) + 1, page: t ? all.indexOf(t.closest('.page')) + 1 : null };
    });
  }

  return { run, overflow, measure, coverGeometry, links };
})();
