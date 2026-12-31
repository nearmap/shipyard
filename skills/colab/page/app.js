/* What the pages share: markup and cards, two layouts for a graph, the camera, moving about, the search and the notices.
   A page calls `Drawing(page)` once, at its top, and fills in `page` at its bottom: nothing here reads it any earlier.
     items()        a Map from id to { id, kind, title, text, removed }
     refs           { link, address }: the pattern of an id in running text, and of an address that can only mean an item
     HOME, GLYPH    for each kind, its tab, and its icon as [shape, line]; its colour is --<kind> in the page's own styles
     hollow(x)      whether the icon of an item is drawn hollow
     tabs()         a list of [id, label] or [id, label, count]; the first is `start`, and what is chosen there opens in
                    the tab of its kind
     VIEWS          for each tab, what it shows: { title, tag, text }, then a `graph`, or a `body` for a list. A tab that
                    can show more than one thing says which in `part`
     rail(), panel(), top()   the list on the left, the open item (S.open), and { title, sub } of the header
     legend(graph)  what the colours and lines of a graph mean
     opening(id)    sets S.expanded, and what the page itself keeps in S, before an item is drawn open
     parent(id)     the item that gets the focus when a closed one is not in the view
     ACTIONS        what a click on data-<name> does, besides the names in ACTIONS below
     missing        what is said after an address that names no item
     quiet()        whether a notice stands that no smaller message may replace
   index.html has the ids news, message, app, title, sub, search, find, hits, tabs, rail, head, view and panel, and the
   classes top and main. In a graph the ids column-0, column-1 and so on belong to `columns`. */
function Drawing(page) {
'use strict';

const $ = id => document.getElementById(id);
const small = () => innerWidth <= 820;

/* ---- markup: a value is escaped unless html`` made it ---- */

class Html { constructor(text) { this.text = text; } }
const escape = value => String(value).replace(/[&<>"']/g, c => `&#${c.charCodeAt(0)};`);
const show = value => value instanceof Html ? value.text : Array.isArray(value) ? value.map(show).join('') : value == null || value === false ? '' : escape(value);
const html = (parts, ...values) => new Html(parts.reduce((out, part, i) => out + show(values[i - 1]) + part));

const plural = (n, word) => `${n} ${n === 1 ? word : word.replace(/y$/, 'ie') + 's'}`;
const listed = words => words.length < 2 ? words.join('') : `${words.slice(0, -1).join(', ')} and ${words.at(-1)}`;

function day(date) {
  const at = new Date(`${date}T00:00:00Z`);
  return isNaN(at) ? date : at.toLocaleDateString('en-GB', { day: 'numeric', month: 'long', year: 'numeric', timeZone: 'UTC' });
}

/* Running text: a reference opens its item, an https address becomes a link, `code` is set as code. */
const CODE_OR_LINK = /`[^`]+`|https:\/\/\w[^\s"'<>`]*/;
function rich(value) {
  const text = String(value ?? ''), out = [];
  let end = 0;
  for (const match of text.matchAll(new RegExp(`${CODE_OR_LINK.source}|${page.refs.link.source}`, 'g'))) {
    const token = match[0].replace(/[.,;:!?)\]]+$/, '');
    out.push(text.slice(end, match.index), token[0] === '`' ? html`<code>${token.slice(1, -1)}</code>`
      : token.startsWith('https://') ? html`<a href="${token}" target="_blank" rel="noopener noreferrer">${token}</a>` : refLink(token));
    end = match.index + token.length;
  }
  return html`${out}${text.slice(end)}`;
}
const refLink = id => item(id) && id !== S.open ? html`<a href="#${id}" data-go="${id}">${id}</a>` : id;
const refLinks = ids => ids.map((id, i) => [i > 0 && ', ', refLink(id)]);
const prose = value => String(value ?? '').split(/\n{2,}/).filter(Boolean).map(part => html`<p class="prose">${rich(part)}</p>`);
const bullets = lines => html`<ul>${lines.map(line => html`<li>${rich(line)}</li>`)}</ul>`;

/* ---- small parts ---- */

const S = { tab: 'start', open: null, missing: null, opener: null, expanded: null, folds: {} };

const item = id => page.items().get(id);
const byRef = (a, b) => a.id.localeCompare(b.id, 'en', { numeric: true });

const icon = (kind, hollow) => page.GLYPH[kind] && html`<svg class="icon ${hollow && 'hollow'}" style="--k:var(--${kind})" viewBox="0 0 18 18" aria-hidden="true"><g>${new Html(page.GLYPH[kind][0])}</g><path d="${page.GLYPH[kind][1]}"/></svg>`;
const chip = ([tone, text]) => text && html`<span class="tag ${tone}">${text}</span>`;
const ref = id => /\d/.test(id) && html`<span class="ref">${id}</span>`;
const heading = x => html`<span class="kind">${icon(x.kind, page.hollow(x))}<span>${ref(x.id)} <b>${x.title}</b></span></span>`;
const card = (x, note, cls) => html`<button class="card ${cls}" data-go="${x.id}">${icon(x.kind, page.hollow(x))}<span>${ref(x.id)} ${x.title}<small>${note}</small></span></button>`;
const fold = (key, title, body, open = false) => html`<details class="fold" data-fold="${key}" ${(S.folds[key] ?? open) && new Html('open')}><summary>${title}</summary><div>${body}</div></details>`;
const nodeHtml = n => n.button ? html`<button class="node ${n.cls}" data-${n.button}="${n.id}" style="--c:${n.color}">${n.body}</button>` : html`<div class="node ${n.cls}" style="--c:${n.color}">${n.body}</div>`;
const group = (title, color, body) => html`<section style="--c:${color}"><h3>${title}</h3>${body}</section>`;
const none = text => html`<p class="none">${text}</p>`;

/* ---- layouts: `place` turns measured sizes into positions, `path` draws one edge ---- */

/* How many others come before an id, by the longest way. `before` gives the ids that come right before one. */
function depth(id, before, seen = [id]) {
  return Math.max(0, ...before(id).filter(other => !seen.includes(other)).map(other => 1 + depth(other, before, [...seen, other])));
}

/* The edges between some ids, without those that say nothing new. */
function edgesOf(ids, before) {
  const leadsTo = (from, to, seen = [to]) => before(to).some(id => id === from || !seen.includes(id) && leadsTo(from, id, [...seen, id]));
  return ids.flatMap(to => before(to)
    .filter((id, _, found) => !found.some(other => other !== id && leadsTo(id, other) && !leadsTo(other, id))) // a longer line already leads there
    .map(from => ({ from, to })))
    .filter((e, i, found) => !found.slice(0, i).some(other => other.from === e.to && other.to === e.from)); // two that need each other share one line
}

function curve(a, b) {
  const right = a.x < b.x, x1 = right ? a.x + a.w : a.x, x2 = right ? b.x : b.x + b.w, y1 = a.y + a.h / 2, y2 = b.y + b.h / 2;
  const bend = Math.max(26, Math.abs(x2 - x1) / 2) * (right ? 1 : -1);
  return `M${x1},${y1}C${x1 + bend},${y1} ${x2 - bend},${y2} ${x2},${y2}`;
}

/* A root with trees on both sides. sides: [right, left], each a list of {node, kids}. */
function tree(root, sides) {
  const nodes = [root], edges = [], GAP_X = 54, GAP_Y = 12, gap = t => t.kids ? 26 : GAP_Y;
  const walk = (from, t) => { nodes.push(t.node); edges.push({ from: from.id, to: t.node.id, color: t.node.color, cls: t.node.cls.includes('aside') && 'faint' }); (t.kids || []).forEach(kid => walk(t.node, kid)); };
  sides.flat().forEach(t => walk(root, t));
  const place = size => {
    const middle = size[root.id], at = { [root.id]: { x: -middle.w / 2, y: -middle.h / 2, ...middle } };
    const kidsHeight = t => (t.kids || []).reduce((sum, kid) => sum + height(kid) + GAP_Y, -GAP_Y);
    const height = t => Math.max(size[t.node.id].h, kidsHeight(t));
    const put = (t, x, y, right) => {
      const own = size[t.node.id];
      at[t.node.id] = { x: right ? x : x - own.w, y: y + (height(t) - own.h) / 2, ...own };
      let top = y + (height(t) - kidsHeight(t)) / 2;
      for (const kid of t.kids || []) { put(kid, right ? x + own.w + GAP_X : x - own.w - GAP_X, top, right); top += height(kid) + GAP_Y; }
    };
    sides.forEach((side, i) => {
      let y = -side.reduce((sum, t) => sum + height(t) + gap(t), 0) / 2;
      for (const t of side) { put(t, (i ? -1 : 1) * (middle.w / 2 + GAP_X + 16), y, !i); y += height(t) + gap(t); }
    });
    return at;
  };
  const ids = found => found.map(t => t.node.id), parts = sides.flat().filter(t => t.kids).map(t => [t, ...t.kids]);
  /* `fit` shows these first when the whole is too large to read */
  const first = { root: root.id, parts: parts.map(ids), expanded: ids(parts.flat().filter(t => t.node.expanded).flatMap(t => t.kids || [])) };
  return { nodes, edges, place, path: (edge, at) => curve(at[edge.from], at[edge.to]), ...first };
}

/* Columns from left to right, each ordered to cut crossings. */
function columns(cols, edges, gap = 96) {
  const items = cols.flatMap(col => col.nodes), nodes = [...cols.map((col, i) => ({ id: `column-${i}`, body: col.title, cls: 'column', width: col.width })), ...items];
  const place = size => {
    const orders = cols.map(col => col.nodes.map(n => n.id)), rank = {}, near = {}, at = {};
    for (const { from, to } of edges) { (near[from] ||= []).push(to); (near[to] ||= []).push(from); }
    const number = ids => ids.forEach((id, i) => { rank[id] = (i + .5) / ids.length; });
    const middle = id => near[id] ? near[id].reduce((sum, other) => sum + rank[other], 0) / near[id].length : rank[id];
    orders.forEach(number);
    for (let pass = 0; pass < 8; pass++) for (const ids of pass % 2 ? [...orders].reverse() : orders) {
      const wish = Object.fromEntries(ids.map(id => [id, middle(id)]));
      number(ids.sort((a, b) => wish[a] - wish[b]));
    }
    const stack = (ids, space) => ids.reduce((sum, id) => sum + size[id].h + space, -space), tallest = Math.max(...orders.map(ids => stack(ids, 14)));
    let x = 0;
    orders.forEach((ids, i) => {
      const space = Math.min(44, 14 + (tallest - stack(ids, 14)) / ids.length);
      let y = (tallest - stack(ids, space)) / 2;
      at[`column-${i}`] = { x, y: -34, ...size[`column-${i}`] };
      for (const id of ids) { at[id] = { x, y, ...size[id] }; y += size[id].h + space; }
      x += cols[i].width + gap;
    });
    return at;
  };
  const path = (edge, at) => {
    const [a, b] = [at[edge.from], at[edge.to]].sort((p, q) => p.x - q.x || p.y - q.y), others = items.map(n => at[n.id]);
    if (a.x === b.x) return others.some(n => n.x === a.x && n.y > a.y && n.y < b.y) ? `M${a.x},${a.y + a.h / 2}h-18V${b.y + b.h / 2}h18` : `M${a.x + a.w / 2},${a.y + a.h}V${b.y}`;
    const between = others.filter(n => n.x > a.x + a.w && n.x + n.w < b.x);
    if (!between.length) return curve(a, b);
    /* a line that skips a column goes over the top of it, not behind it */
    const y = Math.min(...between.map(n => n.y)) - 14, left = Math.min(...between.map(n => n.x)), right = Math.max(...between.map(n => n.x + n.w)), bend = gap * .55;
    const x1 = a.x + a.w, y1 = a.y + a.h / 2, y2 = b.y + b.h / 2;
    return `M${x1},${y1}C${x1 + bend},${y1} ${left - bend},${y} ${left},${y}L${right},${y}C${right + bend},${y} ${b.x - bend},${y2} ${b.x},${y2}`;
  };
  return { nodes, edges, place, path };
}

/* ---- drawing ---- */

const drawn = new WeakMap();
/* Leaves the element alone when nothing in it changed, so a live update does not disturb a reader. */
function put(element, content) {
  const text = show(content);
  if (drawn.get(element) === text) return;
  drawn.set(element, text);
  element.innerHTML = text;
}

let camera = { x: 0, y: 0, k: 1 }, positions = null, graph = null, cut = false, shown = null;
const viewport = () => $('view').querySelector('.viewport');
const world = () => $('view').querySelector('.world');

const CANVAS = html`<div class="canvas"><div class="viewport"><div class="world"><svg class="edges" width="1" height="1"></svg></div></div>
  <div class="foot"><div class="legend"></div><div class="zoom"><button class="button" data-zoom="1.2" aria-label="Zoom in">+</button><button class="button" data-zoom="0.83" aria-label="Zoom out">−</button><button class="button" data-fit>Fit</button></div></div>`;

const legend = () => html`<b>Drag to ${cut ? 'see more' : 'move'}</b>${page.legend(graph)}`;

function moveCamera(glide) {
  world().classList.toggle('glide', !!glide);
  world().style.transform = `translate(${camera.x}px,${camera.y}px) scale(${camera.k})`;
}

const SMALLEST = .66, PAD = 16; // below this scale a node cannot be read

/* The box round some nodes, and the scale at which it fits the viewport. */
function frame(ids) {
  const { clientWidth: width, clientHeight: height } = viewport(), at = ids.map(id => positions[id]).filter(Boolean);
  const left = Math.min(...at.map(p => p.x)), top = Math.min(...at.map(p => p.y)), right = Math.max(...at.map(p => p.x + p.w)), bottom = Math.max(...at.map(p => p.y + p.h));
  const across = (width - 2 * PAD) / (right - left);
  return { width, height, left, top, right, bottom, across, scale: Math.min(across, (height - 2 * PAD) / (bottom - top)) };
}

/* Shows some nodes, or else everything. Of a drawing too large to read, a tree shows its root with the first,
   or the nearest, node of each part, and columns show as many first ones as can be read. */
function fit(ids = Object.keys(positions), glide = false, most = 1.1) {
  if (graph.root && frame(ids).scale < SMALLEST) {
    const { root, parts } = graph, off = id => Math.abs(positions[id].y + positions[id].h / 2);
    const nearest = parts.map(part => part.reduce((a, b) => off(b) < off(a) ? b : a));
    ids = [parts.map(part => part[0]), nearest].map(some => [root, ...some]).find(some => frame(some).scale >= SMALLEST);
    if (!ids) [ids, most] = [[root], SMALLEST];
  }
  const heads = Object.keys(positions).filter(id => id.startsWith('column-')), tooSmall = heads.length > 0 && frame(ids).scale < SMALLEST;
  if (tooSmall) ids = heads.map(head => ids.filter(id => positions[id].x <= positions[head].x)).findLast((some, i) => !i || frame(some).across >= SMALLEST);
  const { width, height, left, top, right, bottom, across, scale } = frame(ids), k = Math.min(most, Math.max(SMALLEST, tooSmall ? Math.min(.9, across) : scale));
  camera = { k, x: Math.max(PAD - left * k, (width - (left + right) * k) / 2), y: Math.max(PAD - top * k, (height - (top + bottom) * k) / 2) };
  cut = k > frame(Object.keys(positions)).scale * 1.01;
  put($('view').querySelector('.legend'), legend());
  moveCamera(glide);
}

/* One node of a tree, with as much round it as can still be read: what is expanded and the root. */
function fitAround(id) {
  const near = [id, ...graph.expanded], { root } = graph;
  fit([[...near, root], [id, root], near, [id]].find(ids => frame(ids).scale >= SMALLEST), true, .9);
}

function zoom(factor, x, y) {
  const k = Math.min(2.5, Math.max(.3, camera.k * factor)), grow = k / camera.k;
  camera = { k, x: x - (x - camera.x) * grow, y: y - (y - camera.y) * grow };
  moveCamera();
}

/* Keeps the node elements that are still there, so they glide and keep the keyboard focus. */
function drawGraph(view, same) {
  const box = world(), old = new Map([...box.querySelectorAll('.node')].map(e => [e.dataset.id, e])), size = {};
  for (const n of view.graph.nodes) {
    let element = old.get(n.id);
    if (!element) {
      element = document.createElement(n.button ? 'button' : 'div');
      element.dataset.id = n.id;
      if (n.button) element.dataset[n.button] = n.id;
      box.append(element);
    }
    old.delete(n.id);
    element.className = `node ${n.cls}`;
    if ('expanded' in n) element.ariaExpanded = n.expanded;
    element.style.setProperty('--c', n.color);
    element.style.width = `${n.width}px`;
    put(element, n.body);
    size[n.id] = { w: element.offsetWidth, h: element.offsetHeight };
  }
  old.forEach(element => element.remove());
  const at = view.graph.place(size);
  for (const element of box.querySelectorAll('.node')) element.style.transform = `translate(${at[element.dataset.id].x}px,${at[element.dataset.id].y}px)`;
  put(box.querySelector('.edges'), view.graph.edges.map(e => html`<path data-from="${e.from}" data-to="${e.to}" class="${e.cls}" style="--c:${e.color}" d="${view.graph.path(e, at)}"/>`));
  positions = at;
  graph = view.graph;
  if (same) put($('view').querySelector('.legend'), legend()); else fit();
}

/* Light one node and its neighbours. */
function light(id) {
  const joins = (line, node) => line.dataset.from === node || line.dataset.to === node, lines = [...world().querySelectorAll('.edges path')], lit = lines.filter(line => joins(line, id));
  world().classList.toggle('lighting', lit.length > 0);
  for (const line of lines) line.classList.toggle('lit', lit.includes(line));
  for (const node of world().querySelectorAll('.node')) node.classList.toggle('lit', lit.some(line => joins(line, node.dataset.id)));
}

/* How to find the same control again after its part of the page was drawn anew. One item can have several. */
function placeOf(element) {
  const target = element.matches('summary') ? element.parentElement : element, data = Object.entries(target.dataset);
  const region = target.parentElement?.closest('[id]');
  if (!region || !data.length) return null;
  const selector = `#${region.id} ${data.map(([key, value]) => `[data-${key}="${CSS.escape(value)}"]`).join('')}${target === element ? '' : '>summary'}`;
  return { selector, nth: [...document.querySelectorAll(selector)].indexOf(element) };
}
const controlAt = ({ selector, nth }) => { const found = document.querySelectorAll(selector); return found[nth] || found[0]; };

function draw(focus) {
  const view = page.VIEWS[S.tab](), key = [S.tab, view.part, small()].join();
  const same = key === shown, active = document.activeElement, again = [focus || placeOf(active)].flat().filter(Boolean);
  const scrolled = same ? [...$('view').children].map(e => [e.scrollLeft, e.scrollTop]) : [];
  const { title, sub } = page.top();
  document.title = title;
  put($('title'), document.title);
  put($('sub'), sub);
  put($('tabs'), page.tabs().map(([id, label, count]) => html`<button data-tab="${id}" aria-current="${S.tab === id}">${label}${count != null && html` <span class="muted">${count}</span>`}</button>`));
  put($('head'), S.missing ? html`<p class="notice">${S.missing} ${page.missing}</p>` : view.title && html`<h2>${view.title}</h2>${view.tag}${view.text && html`<p>${rich(view.text)}</p>`}`);
  put($('rail'), page.rail());
  put($('panel'), page.panel());
  const drawable = view.graph?.nodes.length > 0;
  put($('view'), drawable ? CANVAS : view.body || none('Nothing here yet.'));
  if (drawable) drawGraph(view, same); else positions = null;
  shown = key;
  scrolled.forEach(([left, top], i) => $('view').children[i]?.scrollTo(left, top));
  for (const part of document.querySelectorAll('.top,#rail,.main')) part.inert = small() && !!S.open; // there the panel covers them
  if (focus || !active.isConnected) again.map(place => place.selector ? controlAt(place) : document.querySelector(place)).some(element => { element?.focus({ preventScroll: true }); return element && element === document.activeElement; });
  if (location.hash !== `#${address()}`) location.hash = address();
}

/* ---- moving about ---- */

const address = () => S.missing || S.open || S.tab;

const mainElement = id => $('view').querySelector(`[data-id="${id}"],[data-open="${id}"]`);

function reveal(id) {
  const element = mainElement(id), box = viewport()?.getBoundingClientRect();
  if (!element) return;
  if (!box) return element.scrollIntoView({ block: 'nearest', inline: 'nearest' });
  const e = element.getBoundingClientRect();
  if (e.left >= box.left && e.right <= box.right && e.top >= box.top && e.bottom <= box.bottom) return;
  camera.x += box.left + box.width / 2 - (e.left + e.width / 2);
  camera.y += box.top + box.height / 2 - (e.top + e.height / 2);
  moveCamera(true);
}

function open(id) {
  const active = document.activeElement;
  if (!$('panel').contains(active)) S.opener = $('search').contains(active) ? '#find' : placeOf(active);
  S.open = id;
  S.missing = null;
  page.opening(id);
  draw('#panel');
  $('panel').scrollTop = 0;
  if (positions?.[id] && graph.root) fitAround(id); else reveal(id);
}

/* The one way to any item: a link, the go-to box, or a page address that ends in its id. */
function goTo(id) {
  const x = item(id);
  if (!x) return;
  $('find').value = '';
  $('hits').hidden = true;
  if (S.tab !== 'start' && mainElement(id)) return open(id);
  S.tab = page.HOME[x.kind];
  S.expanded = null;
  open(id);
}

function goToTab(tab, more) {
  Object.assign(S, { tab, open: null, missing: null, expanded: null }, more);
  draw();
  if (positions) fit();
  scrollTo(0, 0);
}

function close() {
  const id = S.open;
  S.open = S.expanded = null;
  draw([S.opener, `#view [data-open="${id}"],#view [data-go="${id}"]`, `#view [data-open="${page.parent(id)}"]`, '#tabs [aria-current=true]']);
  if (positions) fit(undefined, true);
}

const named = text => [...page.items().keys()].find(key => key.toLowerCase() === text?.toLowerCase());

function followAddress() {
  const wanted = location.hash.slice(1);
  if (wanted === address()) return;
  if (named(wanted)) goTo(named(wanted));
  else if (Object.hasOwn(page.VIEWS, wanted)) goToTab(wanted);
  else if (page.refs.address.test(wanted)) goToTab('start', { missing: wanted });
}

function search(text) {
  const wanted = text.trim().toLowerCase().split('#').pop();
  const has = value => String(value ?? '').toLowerCase().includes(wanted);
  const rank = x => x.id.toLowerCase() === wanted ? 0 : x.id.toLowerCase().startsWith(wanted) ? 1 : has(x.title) ? 2 : has(x.text) ? 3 : 9;
  return wanted ? [...page.items().values()].filter(x => !x.removed && rank(x) < 9).sort((a, b) => rank(a) - rank(b) || byRef(a, b)).slice(0, 9) : [];
}

const ACTIONS = {
  go: goTo,
  open,
  close,
  tab: tab => goToTab(tab),
  section(id) { $(id).scrollIntoView(); $(id).focus({ preventScroll: true }); },
  zoom: factor => zoom(+factor, viewport().clientWidth / 2, viewport().clientHeight / 2),
  fit: () => fit(undefined, true),
};

let drag = null, dragged = false;
document.addEventListener('click', event => {
  const target = event.target.closest('button,a[data-go]'), actions = { ...ACTIONS, ...page.ACTIONS }, action = target && Object.keys(actions).find(name => name in target.dataset);
  if (!action) return;
  event.preventDefault();
  if (!dragged) actions[action](target.dataset[action]);
});
document.addEventListener('toggle', event => { if (event.target.dataset.fold) S.folds[event.target.dataset.fold] = event.target.open; }, true);

$('view').addEventListener('wheel', event => {
  if (!positions) return;
  event.preventDefault();
  if (event.ctrlKey || event.metaKey) { const box = viewport().getBoundingClientRect(); return zoom(Math.exp(-event.deltaY * .01), event.clientX - box.left, event.clientY - box.top); }
  camera.x -= event.deltaX;
  camera.y -= event.deltaY;
  moveCamera();
}, { passive: false });
$('view').addEventListener('pointerdown', event => { if (positions && !event.button && !event.target.closest('.foot')) drag = { x: event.clientX, y: event.clientY, from: camera }; });
$('view').addEventListener('pointermove', event => {
  if (!drag || !positions) return;
  const x = event.clientX - drag.x, y = event.clientY - drag.y;
  if (!dragged && Math.hypot(x, y) < 5) return;
  if (!dragged) viewport().setPointerCapture(event.pointerId);
  dragged = true;
  camera = { ...drag.from, x: drag.from.x + x, y: drag.from.y + y };
  moveCamera();
});
/* the click that ends a drag comes after pointerup, and must not open an item */
for (const end of ['pointerup', 'pointercancel']) addEventListener(end, () => { drag = null; setTimeout(() => { dragged = false; }); });
$('view').addEventListener('pointerover', event => { if (positions && !drag) light(event.target.closest('.node')?.dataset.id); });
$('view').addEventListener('pointerleave', () => { if (positions) light(); });
$('view').addEventListener('focusin', event => {
  const node = event.target.closest('.node');
  if (positions && node && event.target.matches(':focus-visible')) { light(node.dataset.id); reveal(node.dataset.id); }
});

$('find').addEventListener('input', () => {
  const found = search($('find').value);
  tell($('find').value.trim() && `${plural(found.length, 'item')} found`);
  $('hits').hidden = !$('find').value.trim();
  put($('hits'), found.length ? found.map(x => html`<button data-go="${x.id}">${icon(x.kind, page.hollow(x))}<span>${ref(x.id)} ${x.title}</span></button>`) : html`<p>Nothing here has that reference or word.</p>`);
});
$('search').addEventListener('focusout', event => { if (!$('search').contains(event.relatedTarget)) $('hits').hidden = true; });
$('search').addEventListener('focusin', () => { $('hits').hidden = !$('find').value.trim(); });
$('search').addEventListener('keydown', event => {
  if (event.key === 'Enter' && event.target === $('find')) $('hits').querySelector('button')?.click();
  if (event.key === 'Escape') { event.stopPropagation(); $('find').value = ''; $('find').focus(); $('hits').hidden = true; }
});
document.addEventListener('keydown', event => {
  if (!shown || event.target.matches('input') || event.metaKey || event.ctrlKey || event.altKey) return;
  if (event.key === 'Escape' && S.open) close();
  if (event.key === '/') { event.preventDefault(); $('find').focus(); }
});

addEventListener('hashchange', () => { if (shown) followAddress(); });
let resizing, width = innerWidth;
addEventListener('resize', () => {
  clearTimeout(resizing);
  if (!shown || width === innerWidth) return; // a phone's address bar changes only the height
  resizing = setTimeout(() => { width = innerWidth; shown = 'resized'; draw(); if (S.open) reveal(S.open); }, 120);
});

/* ---- notices ---- */

/* The one live region. Only a notice is also seen. */
function tell(text, notice = false) {
  if (page.quiet() && !notice || $('news').textContent === text) return;
  $('news').className = notice ? 'notice' : 'unseen';
  $('news').textContent = text;
}

/* In place of everything else on the page. */
function message(title, text) {
  $('app').hidden = true;
  $('message').hidden = false;
  put($('message'), html`<h1>${title}</h1><p>${text}</p>`);
  tell(title);
}

/* Draws the page's items anew, where the reader is. */
function refresh() {
  if (!item(S.open)) S.open = null;
  if (!item(S.expanded)) S.expanded = null;
  $('message').hidden = true;
  $('app').hidden = false;
  if (!shown) followAddress(); else if (named(S.missing)) goTo(named(S.missing));
  draw();
}

return { $, small, html, plural, listed, day, rich, refLinks, prose, bullets, S, item, byRef, icon, chip, ref, heading, card, fold, nodeHtml, group, none,
  depth, edgesOf, tree, columns, draw, goToTab, refresh, message, tell, isDrawn: () => !!shown };
}

/* The planning room. It draws one database and never writes to it.
   What room/derived says about an item is shown as it is, and never worked out again here. */
(function () {
'use strict';

const page = {}, drawing = Drawing(page);
const { $, small, html, plural, listed, day, rich, refLinks, prose, bullets, S, item, byRef, icon, chip, ref, heading, fold, nodeHtml, group, none } = drawing;
const { depth, edgesOf, tree, columns, draw, goToTab, refresh, message, tell, isDrawn } = drawing;

const FORM = 1;
const QUERY_LIMIT = 1000; // the most documents that one database query returns
const KINDS = { goal: 'Goal', aim: 'Aim', question: 'Question', answer: 'Answer', fact: 'Fact', axiom: 'Axiom', epic: 'Epic', step: 'Step', word: 'Word', later: 'Later' };
const TABS = [['start', 'Start here'], ['road', 'Road', 'epic'], ['map', 'Map', 'question'], ['answers', 'Answers', 'answer'], ['facts', 'Facts', 'fact'], ['words', 'Words', 'word']];
const HOME = { goal: 'start', aim: 'start', question: 'map', answer: 'answers', fact: 'facts', axiom: 'facts', epic: 'road', step: 'road', later: 'road', word: 'words' };

/* ---- the store ---- */

const arrived = { main: undefined, derived: undefined, items: undefined, yes: [], log: [] }, store = {}; // `store` is what is drawn
let items = new Map();

function indexItems() {
  items = new Map([['goal', { id: 'goal', kind: 'goal', title: store.main.goal || 'The goal is not written yet' }]]);
  for (const { id, data } of store.items) if (/^[A-Z]\d+[a-z]?$/.test(id) && data.kind !== 'goal' && Object.hasOwn(KINDS, data.kind)) items.set(id, { ...data, id });
}

const list = value => Array.isArray(value) ? value.filter(v => typeof v === 'string') : typeof value === 'string' ? [value] : [];
const linked = value => list(value).map(item).filter(Boolean);
const all = (kind, keep = () => true) => [...items.values()].filter(x => x.kind === kind && !x.removed && keep(x)).sort(byRef);
const naming = (kind, field, id) => all(kind, x => list(x[field]).includes(id));

const parent = id => id.replace(/[a-z]$/, '');
const answersOf = question => all('answer', a => parent(a.id) === question);
const stepsOf = epic => all('step', s => parent(s.id) === epic).sort((a, b) => (a.order || 0) - (b.order || 0));
const answersUsing = id => all('answer', a => list(a.for).includes(id) || list(a.against).includes(id));
const restsOn = (epic, id) => [epic, ...stepsOf(epic.id)].some(x => list(x.rests_on).includes(id));
const epicsUsing = question => all('epic', e => answersOf(question).some(a => restsOn(e, a.id)));
const epicsBefore = epic => [...new Set(stepsOf(epic.id).flatMap(s => list(s.needs)).map(parent))].filter(id => id !== epic.id && item(id)?.kind === 'epic' && !item(id).removed);
const comesBefore = id => epicsBefore(item(id));

const person = key => store.main.people?.[key];
const nameOf = key => person(key)?.name || (key === 'driver' ? 'the driver' : key);
const names = keys => listed(keys.map(nameOf));
/* Text that code wrote names people by their keys. What it quotes is from the store and stays as it is. */
const withNames = text => text.replace(/"(?:[^"\\]|\\.)*"|\bP\d+\b/g, nameOf);

const today = () => new Date().toISOString().slice(0, 10);
function driving() {
  const open = (store.main.drove || []).filter(turn => turn.to == null);
  return { driver: open.findLast(turn => !turn.until)?.who, acting: open.findLast(turn => turn.until >= today()) };
}
const drove = key => (store.main.drove || []).some(turn => turn.who === key);
const absent = key => person(key)?.left != null ? ' (left the room)' : person(key) && !person(key).uid ? ' (invited, not here yet)' : '';
const present = keys => listed(keys.map(key => nameOf(key) + absent(key)));
const drivesNow = () => driving().acting?.who || driving().driver || 'driver';

const derived = x => store.derived?.items?.[x.id] || {};
const waitsOn = x => [...new Set(list(derived(x).waits_on).map(key => key === 'driver' ? drivesNow() : key))];
const without = x => list(derived(settled(x)).without);
const why = x => withNames(list(derived(x).why).join(' '));
const from = (say, x) => list(derived(x)[say]).length > 0 && `${say === 'no' ? 'No' : 'Yes'} from ${names(list(derived(x)[say]))}`;
function state(x) {
  if (x.removed) return 'removed';
  if (x.kind !== 'goal') return derived(x).state || x.status || '';
  const aims = all('aim'), proposed = aims.filter(aim => state(aim) === 'proposed'), needed = [...new Set(proposed.flatMap(waitsOn))];
  if (aims.length && aims.every(aim => state(aim) === 'left out')) return 'every aim is left out';
  if (store.main.goal_agreed == null || !aims.length) return `not agreed yet${needed.length ? `: waits on ${present(needed)}` : ''}`;
  return proposed.length ? `the goal is agreed. ${plural(proposed.length, 'aim')} ${proposed.length === 1 ? 'waits' : 'wait'} for a yes.` : 'agreed';
}
const agreedAnswer = question => answersOf(question).find(a => state(a) === 'agreed');
/* A question has the marks of its agreed answer, and the people who had not said yes to it. */
const settled = x => x.kind === 'question' && agreedAnswer(x.id) || x;
const look = x => list(derived(settled(x)).look);

function because(x) {
  if (look(x).length) return `${listed(look(x))} changed`;
  if (state(x) === 'agreed') return why(x);
  return list(derived(x).waits_on).includes('driver') ? why(x) || 'the driver decides' : 'not heard yet';
}
const waits = x => waitsOn(x).length > 0 && `Waits on ${[present(waitsOn(x)), because(x)].filter(Boolean).join(': ')}.`;

/* Words that came before the change that they belong to are not shown yet. */
const known = entry => entry?.rev > store.main.rev ? undefined : entry;
/* Whoever may write a document of `yes` can store any value in it. Words with an object where text belongs are left out. */
const typed = entry => ['rev', 'on', 'words', 'to', 'by'].some(key => typeof (entry?.[key] ?? '') === 'object') ? undefined : known(entry);

/* Everything people typed about one item. A document that is not its person's own is left out, and so are decisions by
   somebody who never drove. Only a word that room/derived names still counts; a removed item has no entry there. */
function voices(x) {
  const out = [], root = x.kind === 'answer' ? item(parent(x.id)) || x : x, asked = [x, root].flatMap(one => list(derived(one).waits_on));
  for (const { id, data } of store.yes) {
    const { who } = data;
    if (typeof who !== 'string' || person(who)?.uid !== id) continue;
    const name = nameOf(who), said = typed(data.said?.[x.id]), decided = typed(data.decided?.[x.id]);
    if (said) {
      const say = said.say === 'no' ? 'no' : 'yes', counted = derived(x)[say], stands = !counted || list(counted).includes(who);
      out.push({ ...said, line: `${name} said ${say}${stands ? '' : ` to earlier words${asked.includes(who) ? ', asked again' : ''}`}.` });
    }
    if (decided && drove(who)) {
      const now = derived(root), stands = decided.rev === now.decided && who === now.decided_by, unsaid = without(x);
      const what = decided.to === 'agreed' ? 'this' : `“${decided.to}”`, over = x.removed ? 'before it was removed' : now.decided != null ? 'before, and a later decision replaced it' : 'before, and it no longer counts';
      out.push({ ...decided, decision: true, line: stands ? `${unsaid.length ? `${names(unsaid)} had not said yes. ` : ''}${name} decided${decided.to === 'agreed' ? '' : `: ${decided.to}`}.` : `${name} decided ${what} ${over}.` });
    }
    if (Array.isArray(data.kept) && drove(who)) out.push(...data.kept.filter(kept => typed(kept)?.ref === x.id).map(kept => ({ ...kept, line: `${name} kept it as it is.` })));
  }
  return out.sort((a, b) => (a.rev || 0) - (b.rev || 0));
}
const decisions = x => voices(x).filter(v => v.decision);

const branchOf = question => question.branch || 'Other questions';
const branches = () => [...new Set(all('question').map(branchOf))].map((label, i) => ({ label, color: `var(--b${i % 6})`, questions: all('question', q => branchOf(q) === label) }));
const branchColor = question => branches().find(b => b.label === branchOf(question))?.color;

/* ---- small parts ---- */

S.question = null; // the one that the answers view shows

const RING = '<circle cx="9" cy="9" r="8"/>', DIAMOND = '<path d="M9 .6 17.4 9 9 17.4.6 9z"/>';
const GLYPH = {
  aim: [RING, 'M9 5.4a3.6 3.6 0 1 0 .01 0M9 9v.1'],
  question: [RING, 'M6.8 7a2.2 2.2 0 1 1 3 2.1c-.6.3-.8.7-.8 1.2M9 13v.1'],
  answer: [RING, 'M9 5v8M5 9h8'],
  fact: ['<rect x="1" y="1" width="16" height="16" rx="3"/>', 'M5 9.2 8 12 13 6.2'],
  axiom: ['<path d="M9 .8 16.4 5v8L9 17.2 1.6 13V5z"/>', 'M9 5v8M5.5 9.5A3.6 3.6 0 0 0 9 13a3.6 3.6 0 0 0 3.5-3.5'],
  epic: [DIAMOND, 'M10 4 6.4 9.6H11L8 14'],
  step: [DIAMOND, 'M6 9h6M9.6 6.4 12 9l-2.4 2.6'],
  word: ['<path d="M2 1h11l4 4v12H2z"/>', 'M5.5 13 9 5l3.5 8M7 10.4h4'],
};
const unsure = x => ['to find', 'contested', 'pencilled', 'left out'].includes(state(x));

/* Any other state is shown in its own words. */
const TAGS = {
  agreed: ['ok', '✓ Agreed'], open: ['bad', 'Open'],
  checked: ['ok', '✓ Checked'], 'to find': ['bad', 'To find'], held: ['ok', '✓ We take this as given'], contested: ['bad', 'Contested'],
  pencilled: ['', '✎ Pencilled'], ready: ['ok', '✓ Ready'], building: ['go', 'Under way'], done: ['ok', '✓ Done'], none: ['', ''],
};
function tag(x) {
  const now = state(x), agreed = now === 'agreed', marked = look(x).length > 0;
  if (marked && agreed) return chip(['bad', 'Agreed, look again']);
  const own = chip(without(x).length && agreed ? ['ok', '✓ Driver decided'] : TAGS[now] || ['', now.charAt(0).toUpperCase() + now.slice(1)]);
  return marked ? [own, ' ', chip(['bad', 'Look again'])] : own;
}

/* Why an epic stands where it does. A ready one has a reason too: its next step can need work that is not done. */
const reason = x => ['not ready', 'ready', 'building'].includes(state(x)) && why(x);
const status = x => [tag(x), reason(x) && html` <span>${reason(x)}</span>`];

const card = (x, note, cls) => drawing.card(x, html`${status(x)} ${note}`, cls);
const cards = (title, found, cls) => found.length > 0 && html`<h3>${title}</h3><div class="cards">${found.map(x => card(x, '', cls))}</div>`;
const quote = v => html`<blockquote><b>${v.line || nameOf(v.who)}</b>${v.by && `, written down by ${nameOf(v.by)}`} <span class="muted">${day(v.on)}</span>${v.words && html`<p class="prose">${rich(v.words)}</p>`}</blockquote>`;
/* An owner who left owns nothing: the item still has their name. */
const ownerOf = x => derived(x).owner ? nameOf(derived(x).owner) : !x.owner ? 'No owner yet' : `${nameOf(x.owner)} left the room${['done', 'agreed'].includes(state(x)) ? '' : ': it needs a new owner'}`;
const affects = x => list(x.affects).filter(key => person(key)?.left == null);
const nextStep = epic => state(epic) === 'done' ? [] : linked(derived(epic).next);
const ownerAndNext = epic => [ownerOf(epic), nextStep(epic).map(s => `. Next: ${s.id} ${s.title}`)];

/* ---- the panel: a part for people, then the part for their agent ---- */

const usedBy = x => [cards('Answers that use it', answersUsing(x.id)), cards('Work that rests on it', ['epic', 'step', 'later'].flatMap(kind => naming(kind, 'rests_on', x.id)))];

const serves = x => cards('Aims it serves', linked(x.serves)), rests = x => cards('Rests on', linked(x.rests_on));

const PANELS = {
  goal: () => [html`<p class="muted">People say yes to each aim, not to this sentence.</p>`, cards('Its aims', all('aim'))],
  aim: x => [x.by && html`<p class="muted">${nameOf(x.by)} brought it.</p>`,
    cards('Epics that reach it', naming('epic', 'serves', x.id)), cards('Questions that serve it', naming('question', 'serves', x.id)), cards('Later', naming('later', 'serves', x.id))],
  question: x => [cards('Its answers', answersOf(x.id)),
    answersOf(x.id).length > 0 && html`<p class="act"><button class="button main" data-reasons="${x.id}">See the reasons on one page</button></p>`,
    html`<p class="muted">${ownerOf(x)}${derived(x).owner && ' looks after it'}.${affects(x).length > 0 && ` It affects ${names(affects(x))}.`}</p>`,
    serves(x), cards('Work that uses it', epicsUsing(x.id))],
  answer: x => [x.cost && html`<div class="callout cost"><b>What it costs</b>${prose(x.cost)}</div>`,
    cards('It answers', linked(parent(x.id))), cards('What speaks for it', linked(x.for)), cards('What speaks against it', linked(x.against), 'against'), usedBy(x)],
  fact: x => [x.source && html`<h3>Source</h3>${prose(x.source)}`, usedBy(x), cards('Steps that need it', naming('step', 'needs', x.id))],
  axiom: usedBy,
  epic: x => [x.result && html`<h3>Done when</h3>${prose(x.result)}`, html`<h3>Owner</h3><p>${ownerOf(x)}</p>`,
    cards('Next', nextStep(x)), cards('Steps', stepsOf(x.id)), cards('Uses work from', epicsBefore(x).map(item)), serves(x), rests(x),
    x.tracker && html`<h3>In the tracker</h3><p>${rich(x.tracker)}</p>`],
  step: x => [prose(x.goal), x.done_when && html`<h3>Done when</h3>${prose(x.done_when)}`,
    cards('First finish', before(x).filter(need => need.kind === 'step')), cards('Facts it needs', linked(x.needs).filter(need => need.kind === 'fact')), cards('Then this can start', naming('step', 'needs', x.id)), cards('Part of', linked(parent(x.id))), rests(x)],
  word: () => '',
  later: x => [serves(x), rests(x)],
};

function standing(x) {
  const wait = waits(x), lines = [wait, !(wait && wait.includes(why(x))) && why(x)].filter(Boolean);
  return lines.length > 0 && html`<div class="callout">${lines.map(line => html`<p>${rich(line)}</p>`)}</div>`;
}

/* The first lines for an agent: may it build on this? */
const ADVICE = {
  question: { open: 'The question is open. Do not choose an answer yourself.' },
  answer: { agreed: 'You can build on it. Build to this text.', proposed: 'Do not build on it yet.', 'set aside': 'Do not build on it. Read it for the reasons only.' },
  fact: { 'to find': 'Do not rely on it: nobody has checked it yet.' },
  axiom: { contested: 'Do not rely on it: somebody disagrees with it.' },
  epic: { pencilled: 'Do not start: nobody owns it yet.', 'not ready': 'Do not start yet.', ready: 'It can start. Ask its owner first.', building: 'It is under way. Talk to its owner first.' },
};
function advice(x) {
  if (x.removed) return ['It was removed. Do not use it.'];
  if (x.kind === 'step') return [`${parent(x.id)} says whether work can start.`];
  if (look(x).length) return ['Do not build on it yet.', `Read ${listed(look(x))} first: they changed after people said yes.`];
  if (state(x) === 'ready' && why(x)) return [`Ask its owner before you start: ${why(x)}.`];
  return list(ADVICE[x.kind]?.[state(x)]);
}

function panel() {
  const x = S.open && item(S.open);
  if (!x) return '';
  const onAnswers = answersOf(x.id).flatMap(a => decisions(a).map(v => ({ ...v, line: `${a.id}: ${v.line}` })));
  const said = [...voices(x), ...onAnswers], notes = [x.notes].flat().filter(note => note?.who), advised = advice(x), written = list(x.agent);
  return html`<header><span class="tag">${icon(x.kind, unsure(x))}${KINDS[x.kind]}</span>${ref(x.id)}${tag(x)}<button class="button" data-close>Close</button></header>
    <h2>${x.title}</h2>${standing(x)}${prose(x.text)}${!x.removed && PANELS[x.kind](x)}
    ${said.length > 0 && html`<h3>What people said</h3>${said.map(quote)}`}
    ${notes.length > 0 && fold('notes', `Notes (${notes.length})`, notes.map(quote))}
    ${advised.length + written.length > 0 && html`<div class="agent">${fold('agent', html`For your agent <small>give it this page’s link and say “${x.id}”</small>`, [advised.map(line => html`<p>${rich(line)}</p>`), written.length > 0 && html`<h4>Written in the item</h4>${bullets(written)}`], true)}</div>`}`;
}

/* ---- start here ---- */

function aimCard(x) {
  const yes = from('yes', x), no = from('no', x), decision = decisions(x).at(-1), epics = naming('epic', 'serves', x.id);
  return html`<article class="aim ${state(x) === 'agreed' && 'done'}"><button data-go="${x.id}">${heading(x)}</button><p>${tag(x)}</p>
    <p>${yes && `${yes}. `}${no && `${no}. `}${decision ? `${decision.line} ` : !yes && 'Nobody has said yes yet. '}${waits(x) && html`<span class="bad">${waits(x)}</span>`}</p>
    <p class="muted">${epics.length ? html`Reached by ${refLinks(epics.map(e => e.id))}.` : 'No epic reaches it yet.'}</p></article>`;
}

const leftOut = x => html`<div class="left">${card(x)}${why(x) && html`<p>${rich(why(x))}</p>`}${voices(x).filter(v => v.decision || v.say === 'no').map(quote)}</div>`;
const change = entry => html`<blockquote><b>${nameOf(entry.who)}</b> <span class="muted">${day(entry.on)}</span><p>${rich(entry.did)}</p>${list(entry.changed).length > 0 && html`<p class="muted">Changed: ${refLinks(list(entry.changed))}</p>`}</blockquote>`;

const onSomebody = () => [...items.values()].filter(x => !x.removed && waitsOn(x).length).sort(byRef);

function waiting() {
  const on = onSomebody();
  return [...new Set(on.flatMap(waitsOn))].sort().map(key => {
    const found = on.filter(x => waitsOn(x).includes(key));
    return fold(`waits-${key}`, `${present([key])}: ${found.length}`, html`<div class="cards">${found.map(x => card(x, because(x) !== reason(x) && because(x)))}</div>`, found.length < 5);
  });
}

const aimed = epic => linked(epic.serves).some(aim => !aim.removed && state(aim) !== 'left out');
const readyEpics = () => all('epic', e => state(e) === 'ready' && aimed(e));
const freeEpics = () => all('epic', e => state(e) === 'pencilled' && aimed(e));

function pickUp() {
  const groups = [
    ['Ready to start: ask the owner', readyEpics(), ownerAndNext],
    ['Epics that need an owner', freeEpics()],
    ['Questions that need an owner', all('question', q => !derived(q).owner && state(q) !== 'agreed'), q => q.owner ? ownerOf(q) : 'nobody looks after it yet'],
    ['Facts to find', all('fact', f => state(f) === 'to find')],
  ].filter(([, found]) => found.length);
  return groups.length ? [html`<p>To take something, give your Claude the link to this page and say which one.</p>`,
    groups.map(([title, found, note = () => '']) => html`<h4>${title}</h4><div class="cards">${found.map(x => card(x, note(x)))}</div>`)] : html`<p>Nothing is free. Ask the driver who needs help.</p>`;
}

/* One line for somebody new: what there is to do, each part a link to its section below. */
function nextLine() {
  const ready = readyEpics().length, free = freeEpics().length, on = onSomebody(), people = [...new Set(on.flatMap(waitsOn))].sort(), changes = new Set(on.flatMap(look)).size;
  const kind = on.every(x => x.kind === on[0].kind) ? on[0]?.kind : 'item';
  const found = [
    ready && ['pickup', `${plural(ready, 'epic')} ${ready === 1 ? 'is' : 'are'} ready`],
    !ready && free && ['pickup', `${plural(free, 'epic')} ${free === 1 ? 'needs' : 'need'} an owner`],
    on.length && ['waits', `${plural(on.length, kind)} ${on.length === 1 ? 'waits' : 'wait'} on ${people.length > 3 ? `${people.length} people` : names(people)}`],
    changes && ['waits', `${plural(changes, 'change')} to look at`],
  ].filter(Boolean);
  return found.length > 0 && html`<p class="next"><b>Next:</b> ${found.map(([section, text], i) => html`${i > 0 && ' · '}<button class="link" data-section="${section}">${text}</button>`)}</p>`;
}

function whoIsHere() {
  const { driver, acting } = driving();
  return Object.entries(store.main.people || {}).map(([key, p]) => html`<li><b>${p.name}</b>${key === driver && ' drives'}${key === acting?.who && ` drives until ${day(acting.until)}`}<span class="muted">${absent(key) || `, last here ${day(p.on)}`}</span></li>`);
}

const RULES = [
  'We agree the goal first: each person says yes to each aim. An aim can change later.',
  'An answer is agreed when its question’s owner, and everyone it affects, has said yes in their own typed words.',
  'When people cannot agree, or somebody is away, the driver decides. The answer then names who had not said yes.',
  'When a fact changes, the answers that rest on it are marked look again.',
  'This page only shows the room. To say something, give your Claude the link to this page, or leave a comment.',
];

function start() {
  const aims = all('aim'), out = aims.filter(x => state(x) === 'left out'), kept = aims.filter(x => !out.includes(x));
  const epics = all('epic').sort((a, b) => depth(a.id, comesBefore) - depth(b.id, comesBefore)), now = epics.filter(e => state(e) === 'building');
  const gaps = list(store.derived?.gaps), [last, ...before] = store.log, held = waiting(), missing = store.main.counts?.items - store.items.length;
  return html`<div class="start">
    ${missing > 0 && html`<p class="notice">${plural(missing, 'item')} of this room could not be shown here.</p>`}
    <section class="goal"><p>${!state(item('goal')).startsWith('the goal') && 'The goal '}${tag(item('goal'))}</p><h2 style="--size:${Math.max(20, Math.min(38, Math.round(6400 / item('goal').title.length)))}px">${item('goal').title}</h2>
      ${nextLine()}
      <p class="muted">The codes: G is an aim, Q a question, E an epic, F a fact. Choose one to read it.</p>
      ${kept.length ? html`<div class="aims">${kept.map(aimCard)}</div>` : html`<p>${out.length ? 'Every aim is left out. The next' : 'No aims yet. The first'} thing to do is to agree what we want to reach.</p>`}
      ${out.length > 0 && fold('out', `Left out of the goal (${out.length})`, out.map(leftOut))}</section>
    ${last && html`<section class="last"><h3>What changed last</h3>${change(last)}${before.length > 0 && fold('before', `Before that (${before.length})`, before.map(change))}</section>`}
    <section><h3>The road, roughly in order</h3>${epics.length ? html`<ol class="road">${epics.map(e => html`<li><button data-go="${e.id}" class="${state(e)}">${heading(e)}<span class="meta">${status(e)}<span>${ownerOf(e)}</span><span>${plural(stepsOf(e.id).length, 'step')}</span></span></button></li>`)}</ol>
      <p><button class="link" data-tab="road">See how the epics connect</button></p>` : html`<p>No epics yet.</p>`}</section>
    <div class="two">
      <section><h3>Happening now</h3>${now.length ? html`<div class="cards">${now.map(e => card(e, ownerAndNext(e)))}</div>` : html`<p>No epic is under way.</p>`}
        <h3 id="waits" tabindex="-1">What waits on whom</h3>${held.length ? held : html`<p>Nothing waits on anybody.</p>`}
        <h3 id="pickup" tabindex="-1">What can I pick up?</h3>${pickUp()}</section>
      <section>${gaps.length > 0 && html`<h3>Gaps in the plan</h3>${bullets(gaps.map(withNames))}`}
        <h3>How this room works</h3>${bullets(RULES)}
        <h3>Who is here</h3><ul>${whoIsHere()}</ul></section>
    </div></div>`;
}

/* ---- the other views: each returns a title, a text, and a graph or, on a phone, a body ---- */

function face(x) {
  const chosen = x.kind === 'question' && agreedAnswer(x.id), uses = x.kind === 'fact' ? answersUsing(x.id).length : 0;
  const plain = ['held', 'checked'].includes(state(x)), yes = x.kind === 'answer' && from('yes', x), no = from('no', x);
  return html`${heading(x)}<span class="meta">${!plain && tag(x)}${yes && html`<span>${yes}</span>`}${no && html`<span class="bad">${no}</span>`}${x.kind === 'question' && html`<span>${chosen ? `${chosen.id} ${chosen.title}` : plural(answersOf(x.id).length, 'answer')}</span>`}${uses > 1 && html`<span>Used by ${uses} answers</span>`}</span>`;
}

/* What a step still comes after: not a checked fact, and not a step of an epic that is done. */
const delivered = need => need.kind === 'step' ? state(item(parent(need.id)) || need) === 'done' : need.status === 'checked';
const before = step => linked(step.needs).filter(need => !need.removed && !delivered(need));

/* The next step comes after steps of other epics only: its own epic is past the steps before it. */
function turn(epic, s) {
  const next = nextStep(epic).includes(s), after = before(s).filter(need => !next || parent(need.id) !== epic.id).map(need => need.id);
  return chip([next && 'go', [next && 'Next', after.length > 0 && `after ${listed(after)}`].filter(Boolean).join(', ')]);
}

function epicFace(x) {
  return html`<button class="ehead" data-open="${x.id}">${heading(x)}<span class="meta">${status(x)}<span>${ownerOf(x)}</span></span></button>
    <div class="steps">${stepsOf(x.id).map(s => html`<button data-open="${s.id}" class="${S.open === s.id && 'open'}">${ref(s.id)}<span>${s.title}</span>${turn(x, s)}</button>`)}</div>`;
}

function nodeOf(x, width) {
  const now = state(x), looks = [];
  if (now === 'done' || now === 'agreed' && !look(x).length) looks.push('done');
  if (now === 'set aside' || now === 'left out') looks.push('aside');
  if (unsure(x)) looks.push('unsure');
  if (S.open === x.id || x.kind === 'epic' && S.open && parent(S.open) === x.id) looks.push('open');
  return { id: x.id, button: 'open', width, body: face(x), cls: looks.join(' '), color: x.kind === 'question' ? branchColor(x) : `var(--${x.kind === 'goal' ? 'text' : x.kind})` };
}
const epicNode = (x, width) => { const node = nodeOf(x, width); return { ...node, button: false, body: epicFace(x), cls: `${node.cls} big` }; };
const nodesHtml = found => found.map(x => nodeHtml(nodeOf(x)));
const column = (title, width, found, node = nodeOf) => ({ title, width, nodes: found.map(x => node(x, width)) });

const VIEWS = {
  start: () => ({ body: start() }),

  road() {
    const epics = all('epic'), later = all('later'), levels = [];
    const view = { title: `The road to the goal: ${plural(epics.length, 'epic')}`, text: `A pencilled epic has no owner yet: it is a first sketch.${later.length ? ` Outside this goal: ${listed(later.map(x => x.id))}.` : ''}` };
    if (small()) return { ...view, body: html`<div class="sheet">${epics.map(e => nodeHtml(epicNode(e)))}${later.length > 0 && group('Outside this goal', 'var(--edge)', later.map(x => card(x)))}</div>` };
    for (const e of epics) (levels[depth(e.id, comesBefore)] ||= []).push(e);
    const edges = edgesOf(epics.map(e => e.id), comesBefore).map(e => ({ ...e, color: 'var(--epic)' }));
    return { ...view, graph: columns(levels.filter(Boolean).map((found, i) => column(['First', 'Then', 'After that'][i] || 'Later', 316, found, epicNode)), edges, 64) };
  },

  map() {
    const open = all('question', q => state(q) !== 'agreed').length, out = all('aim', x => state(x) === 'left out').length;
    const aims = all('aim', x => state(x) !== 'left out').map(x => nodeOf(x, 226));
    if (out) aims.push({ id: 'left-out', button: 'leftout', width: 226, body: `${plural(out, 'aim')} left out`, cls: 'aside', color: 'var(--aim)' });
    const view = { title: 'The goal and every question on one map', text: `Choose a question to see its answers. ${plural(open, 'question')} ${open === 1 ? 'is' : 'are'} still open.` };
    if (small()) return { ...view, body: html`<div class="sheet">${group('The goal', 'var(--aim)', [nodesHtml([item('goal')]), aims.map(nodeHtml)])}${branches().map(b => group(b.label, b.color, nodesHtml(b.questions)))}</div>` };
    const sides = [[], aims.map(node => ({ node }))], weight = [0, aims.length];
    branches().forEach((b, i) => {
      const side = weight[0] <= weight[1] ? 0 : 1;
      weight[side] += b.questions.length + 1;
      sides[side].push({ node: { id: `branch-${i}`, body: b.label, cls: 'branch', color: b.color, width: 180 }, kids: b.questions.map(q => ({ node: { ...nodeOf(q, 226), expanded: S.expanded === q.id }, kids: S.expanded === q.id ? answersOf(q.id).map(a => ({ node: nodeOf(a, 236) })) : [] })) });
    });
    const root = { ...nodeOf(item('goal'), 240), body: item('goal').title, cls: `root ${S.open === 'goal' ? 'open' : ''}` };
    return { ...view, graph: tree(root, sides) };
  },

  answers() {
    if (small()) return { part: S.question, title: 'Questions and their answers', body: html`<div class="sheet">${branches().map(b => group(b.label, b.color, b.questions.map(q => html`<h4>${ref(q.id)} ${q.title}</h4>${nodesHtml(answersOf(q.id))}`)))}</div>` };
    const question = all('question', q => q.id === S.question)[0] || all('question')[0];
    if (!question) return { part: S.question, title: 'No questions yet' };
    S.question = question.id;
    const answers = answersOf(question.id), epics = epicsUsing(question.id), edges = [];
    const chosen = answers.find(a => a.id === S.open) || agreedAnswer(question.id);
    const known = [...new Set(answers.flatMap(a => [...linked(a.for), ...linked(a.against)]))].filter(x => !x.removed).sort(byRef);
    for (const a of answers) {
      const faint = chosen && chosen !== a ? 'faint' : '';
      for (const x of known) {
        if (list(a.for).includes(x.id)) edges.push({ from: x.id, to: a.id, color: `var(--${x.kind})`, cls: faint });
        if (list(a.against).includes(x.id)) edges.push({ from: x.id, to: a.id, color: 'var(--bad)', cls: `against ${faint}` });
      }
      for (const e of epics) if (restsOn(e, a.id)) edges.push({ from: a.id, to: e.id, color: 'var(--epic)', cls: faint });
    }
    return { part: S.question, title: `${question.id} ${question.title}`, text: question.text, tag: tag(question),
      graph: columns([column('What we know', 290, known), column('Answers', 262, answers), column('Epics that use it', 220, epics)].filter(c => c.nodes.length), edges) };
  },

  facts() {
    const dashed = [plural(all('fact', unsure).length, 'fact') + ' to find', plural(all('axiom', unsure).length, 'axiom') + ' contested'].filter(text => !text.startsWith('0 '));
    const body = factGroups().map(({ label, color, found }) => group(html`${label} <span class="muted">${found.length}</span>`, color, nodesHtml(found)));
    return { title: 'What we know', text: `The facts that hold up most answers come first.${dashed.length ? ` Dashed: ${listed(dashed)}.` : ''}`, body: body.length ? html`<div class="columns">${body}</div>` : none('No facts yet.') };
  },

  words() {
    const words = all('word').map(x => nodeHtml({ ...nodeOf(x), body: html`${heading(x)}<span class="meaning">${x.text}</span>` }));
    return { title: 'The words we share', text: 'One meaning each.', body: words.length ? html`<div class="words">${words}</div>` : none('No words yet.') };
  },
};

/* A fact has no branch of its own: it stands with the first question that uses it. */
function factGroups() {
  const facts = all('fact').map(fact => ({ fact, uses: answersUsing(fact.id) })).sort((a, b) => b.uses.length - a.uses.length);
  const home = uses => uses.map(a => item(parent(a.id))).find(q => q && !q.removed), under = label => facts.filter(({ uses }) => (home(uses) ? branchOf(home(uses)) : null) === label).map(f => f.fact);
  return [...branches().map(b => ({ ...b, found: under(b.label) })), { label: 'Not used by an answer yet', color: 'var(--edge)', found: under(null) }, { label: 'We take as given', color: 'var(--axiom)', found: all('axiom') }].filter(g => g.found.length);
}

/* ---- what stands round a view ---- */

/* Names only what this drawing holds. */
function legend({ nodes, edges }) {
  const found = nodes.map(n => item(n.id)).filter(Boolean), kinds = Object.keys(GLYPH).filter(kind => found.some(x => x.kind === kind));
  const dashed = [...new Map(found.filter(unsure).map(x => [x.kind + state(x), x])).values()];
  return html`${kinds.map(kind => html`<span>${icon(kind)}${KINDS[kind]}</span>`)}${dashed.map(x => html`<span>${icon(x.kind, true)}${KINDS[x.kind]}, ${state(x)}</span>`)}${edges.some(e => e.cls && e.cls.startsWith('against')) && html`<span><i class="dash"></i>Against</span>`}`;
}

function rail() {
  if (S.tab !== 'answers' || small() || S.open && innerWidth < 1560) return '';
  return branches().map(b => html`<h3>${b.label}</h3>${b.questions.map(q => html`<button data-question="${q.id}" aria-current="${q.id === S.question}"><span>${ref(q.id)} ${q.title}</span>${tag(q)}</button>`)}`);
}

let drawnOn;
function top() {
  const { driver, acting } = driving();
  drawnOn = today();
  return { title: store.main.title || 'Planning room',
    sub: [driver ? `${nameOf(driver)} drives.` : 'Nobody drives yet.', acting && ` ${nameOf(acting.who)} drives until ${day(acting.until)}.`, store.log[0] && ` Last change ${day(store.log[0].on)}.`, stopped && html` <b class="bad">${STOPPED}</b>`] };
}

/* An item of a question also changes the question that the other views are on. */
function opening(id) {
  const { kind } = item(id), question = kind === 'question' ? id : kind === 'answer' ? parent(id) : null;
  if (question) S.question = question;
  if (S.tab === 'map') S.expanded = question;
}

const ACTIONS = {
  leftout() { S.folds.out = true; goToTab('start'); $('view').querySelector('[data-fold=out] > summary').focus(); },
  question: id => goToTab('answers', { question: id }),
  reasons: id => goToTab('answers', { question: id, open: small() ? null : S.open }),
};

/* ---- following the database ---- */

const LATE = 4000, TOO_LATE = 40000; // a listener of the database can fall back to a refresh each 30 seconds
const UNSURE = 10000; // the time that the database's own guide gives a copy from an earlier visit
const unconfirmed = new Set(['main', 'derived', 'items', 'yes', 'log']);
let stopped = false, outdated = false, aging, pending, apartSince = 0;

const STOPPED = 'This page no longer follows the room. Open it again.';
/* Why the room that is drawn cannot be trusted to be the newest. */
const doubt = () => $('app').hidden ? '' : stopped ? STOPPED : outdated ? 'This page may be out of date: it could not check for newer changes.' : '';

function say(title, text) {
  clearTimeout(slow);
  apartSince = 0;
  message(title, text);
}
const slow = setTimeout(() => say('This is taking a while', 'The room opens only when you are signed in to Claude. Sign in, then open this page again.'), 10000);

/* Whether room/main, the states and the items are of one rev: each arrives by itself. This cannot see whether typed
   words and the log are as new, so for a moment some can be missing, nor whether the items are, in a room of more
   than QUERY_LIMIT. */
function whole({ main, derived, items }) {
  if (!main || !items || derived?.rev !== main.rev) return false;
  return main.counts?.items > QUERY_LIMIT || items.length === main.counts?.items && items.reduce((sum, { data }) => sum + (data.at || 0), 0) === main.last?.sum;
}

const notLoaded = () => say('The room did not load', 'Open this page again in a minute, or ask the person who shared it whether you may see it.');

function update() {
  const { main, derived, items: found } = arrived, before = store.main?.rev;
  clearTimeout(slow);
  if (main === null) return say('This room is empty', 'Give your Claude the link to this page to start it.');
  if (main?.form > FORM) return say('This room needs a newer page', `It is kept in form ${main.form}, and this page reads form ${FORM} only. Update Shipyard, then ask your Claude to publish the page again.`);
  if (whole(arrived)) apartSince = 0;
  else {
    const waited = Date.now() - (apartSince ||= Date.now());
    if (waited >= LATE) tell(doubt() || 'This page is catching up: a change is still arriving.', true);
    if (waited < TOO_LATE) return changed((waited < LATE ? LATE : TOO_LATE) - waited);
    if (!main || !derived || !found) return notLoaded();
  }
  try {
    Object.assign(store, arrived);
    store.log = store.log.filter(known);
    indexItems();
    refresh();
    if (doubt()) tell(doubt(), true);
    else if (before !== main.rev || $('news').className === 'notice') tell(before ? `Updated to change ${main.rev}.` : '');
  } catch (error) {
    console.error(error);
    say('This room could not be drawn', 'Something in its database has a wrong form. Ask your Claude to run a check of the room.');
  }
}

/* The parts of one batch mostly come together. */
const changed = (wait = 30) => { clearTimeout(pending); pending = setTimeout(update, wait); };

/* Acting for the driver ends with a date, not with a change. */
const newDay = () => { if (isDrawn() && drawnOn !== today()) draw(); };
setInterval(newDay, 60000);
document.addEventListener('visibilitychange', newDay);

/* The database can go on with a saved copy, and gives no error when it cannot be reached. */
const age = () => { aging = setTimeout(() => { outdated = true; if (doubt()) tell(doubt(), true); }, UNSURE); };
function heard(name, snap) {
  if (snap.metadata?.fromCache) {
    if (!unconfirmed.size) age();
    unconfirmed.add(name);
  } else unconfirmed.delete(name);
  if (unconfirmed.size) return;
  clearTimeout(aging);
  outdated = false;
}

async function follow() {
  const db = await window.claude?.use('db');
  if (!db) return say('This page has no database', 'This view cannot open the room. Sign in to Claude and open the room from its link.');
  const failed = () => {
    stopped = true;
    if (!isDrawn()) return notLoaded();
    draw();
    if (doubt()) tell(doubt(), true);
  };
  age();
  for (const name of ['main', 'derived']) db.doc(`room/${name}`).onSnapshot(snap => {
    heard(name, snap);
    if (!snap.exists && snap.metadata?.fromCache) return;
    arrived[name] = snap.exists ? snap.data() : null;
    changed();
  }, failed);
  const queries = { items: db.collection('items'), yes: db.collection('yes'), log: db.collection('log').orderBy('rev', 'desc') };
  for (const [name, query] of Object.entries(queries)) query.limit(QUERY_LIMIT).onSnapshot(snap => {
    heard(name, snap);
    if (!snap.docs.length && snap.metadata?.fromCache) return;
    arrived[name] = snap.docs.map(doc => name === 'log' ? doc.data() : { id: doc.id, data: doc.data() });
    changed();
  }, failed);
}

Object.assign(page, {
  refs: { link: /\b[GQFAEWL]\d+[a-z]?\b/, address: /^[a-z]\d+[a-z]?$/i }, missing: 'is not in this room.',
  items: () => items, HOME, GLYPH, VIEWS, ACTIONS, hollow: unsure, parent, opening, legend, panel, rail, top,
  tabs: () => TABS.map(([id, label, kind]) => [id, label, kind && all(kind).length]),
  quiet: () => apartSince || doubt(),
});
follow();
})();
