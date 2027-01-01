/* What the pages share: markup and cards, two layouts for a graph, the camera, moving about, the search and the notices.
   A page calls `Drawing(page)` once, at its top, and fills in `page` at its bottom: nothing here reads it any earlier.
     items()        a Map from id to { id, kind, title, text, removed }
     refs           { link, address }: the pattern of an id in running text, and of an address that can only mean an item
     HOME, GLYPH    for each kind, its tab, and its icon as [shape, line]; its colour is --<kind> in the page's own styles
     hollow(x)      whether the icon of an item is drawn hollow
     tabs()         a list of [id, label] or [id, label, count]; the first is `start`, and what is chosen there opens in
                    the tab of its kind
     VIEWS          for each tab, a function that gives what it shows: { title, tag, text }, then a `graph`, or a `body`
                    for a list. A tab that can show more than one thing says which in `part`
     rail(), panel(), top()   the list on the left, the open item (S.open), and { title, sub } of the header
     legend(graph)  what the colours and lines of a graph mean
     opening(id)    sets S.expanded, and what the page itself keeps in S, before an item is drawn open
     parent(id)     the item that gets the focus when a closed one is not in the view
     ACTIONS        what a click on data-<name> does, besides the names in ACTIONS below: it gets the value and the button
     missing        what is said after an address that names no item
     quiet()        whether a notice stands that no smaller message may replace
   A page can leave these out:
     label(id)      what people read for an id, when the id itself is not that. An id has no #: an address and the search drop it.
                    With it each id is shown, without it only one that holds a number
     refs.key(text) the id that a match of refs.link means, when the text itself is not the id
     refs.plain(text) how an id is set in running text where it is no link
     home(item)     the tab of one item, in place of HOME, where the kind does not say it
     keepsPlace     whether the page goes back to where the reader was: `place` in here says how
   A node of a graph is { id, body, width, cls, color, button, expanded }: `cls` is always a text, and `button` the name of
   the action of a click, left out for a node that is no button.
   An edge is { from, to, color, cls }, and has no visible line without `color`.
   A graph can also have `smallest`, the scale below which its nodes cannot be read, and `expanded`, the ids to show with the
   open one: `tree` gives them, and a page can add them to `columns`, which else only brings the open one into view.
   A graph of `columns` with `expanded` can have `whole`: it is then drawn with whole columns and whole nodes only, as many as
   can be read, and a sign at each side names what is further on.
   index.html has the ids news, message, app, title, sub, search, find, hits, tabs, rail, head, view and panel, and the
   classes top and main, the latter on its one <main>. #panel stands outside <main>, which is inert under an
   open panel on a narrow window. In a graph the ids column-0, column-1 and so on belong to `columns`. */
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
      : token.startsWith('https://') ? html`<a href="${token}" target="_blank" rel="noopener noreferrer">${token}</a>` : refLink(page.refs.key?.(token) ?? token, token));
    end = match.index + token.length;
  }
  return html`${out}${text.slice(end)}`;
}
const label = id => page.label?.(id) ?? id;
const refLink = (id, shown = label(id)) => item(id) && id !== S.open ? html`<a href="#${id}" data-go="${id}">${shown}</a>` : page.refs.plain?.(shown) ?? shown;
const refLinks = ids => ids.map((id, i) => [i > 0 && ', ', refLink(id)]);
const prose = value => String(value ?? '').split(/\n{2,}/).filter(Boolean).map(part => html`<p class="prose">${rich(part)}</p>`);
const bullets = lines => html`<ul>${lines.map(line => html`<li>${rich(line)}</li>`)}</ul>`;

/* ---- small parts ---- */

const S = { tab: 'start', open: null, missing: null, opener: null, expanded: null, folds: {} };

const item = id => page.items().get(id);
const byRef = (a, b) => a.id.localeCompare(b.id, 'en', { numeric: true });

const icon = (kind, hollow) => page.GLYPH[kind] && html`<svg class="icon ${hollow && 'hollow'}" style="--k:var(--${kind})" viewBox="0 0 18 18" aria-hidden="true"><g>${new Html(page.GLYPH[kind][0])}</g><path d="${page.GLYPH[kind][1]}"/></svg>`;
const chip = ([tone, text]) => text && html`<span class="tag ${tone}">${text}</span>`;
const ref = id => (page.label || /\d/.test(id)) && html`<span class="ref">${label(id)}</span>`;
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

/* Columns from left to right, each ordered to cut crossings. `rows` is the least space between two nodes of a column. */
function columns(cols, edges, gap = 96, rows = 14) {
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
    const stack = (ids, space) => ids.reduce((sum, id) => sum + size[id].h + space, -space), tallest = Math.max(...orders.map(ids => stack(ids, rows)));
    let x = 0;
    orders.forEach((ids, i) => {
      const space = Math.min(Math.max(44, rows), rows + (tallest - stack(ids, rows)) / ids.length);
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

function moveCamera(glide, room) {
  world().classList.toggle('glide', !!glide);
  world().style.transform = `translate(${camera.x}px,${camera.y}px) scale(${camera.k})`;
  if (!graph.whole) return;
  showSides(room);
  if (!room) keep(); // moved by hand
}

const SMALLEST = .66, PAD = 16; // below this scale a node cannot be read
const smallest = () => graph.smallest ?? SMALLEST;

/* The box round some nodes, and the scale at which it fits the viewport. */
function frame(ids) {
  const { clientWidth: width, clientHeight: height } = viewport(), at = ids.map(id => positions[id]).filter(Boolean);
  const left = Math.min(...at.map(p => p.x)), top = Math.min(...at.map(p => p.y)), right = Math.max(...at.map(p => p.x + p.w)), bottom = Math.max(...at.map(p => p.y + p.h));
  const across = (width - 2 * PAD) / (right - left);
  return { width, height, left, top, right, bottom, across, scale: Math.min(across, (height - 2 * PAD) / (bottom - top)) };
}

/* Shows some nodes, or else everything. Of a drawing too large to read, a tree shows its root with the first,
   or the nearest, node of each part, and columns show as many first ones as can be read. */
function fit(ids, glide = false, most = 1.1) {
  if (graph.whole) return fitWhole(ids, glide);
  ids ||= Object.keys(positions);
  if (graph.root && frame(ids).scale < smallest()) {
    const { root, parts } = graph, off = id => Math.abs(positions[id].y + positions[id].h / 2);
    const nearest = parts.map(part => part.reduce((a, b) => off(b) < off(a) ? b : a));
    ids = [parts.map(part => part[0]), nearest].map(some => [root, ...some]).find(some => frame(some).scale >= smallest());
    if (!ids) [ids, most] = [[root], smallest()];
  }
  const heads = Object.keys(positions).filter(id => id.startsWith('column-')), tooSmall = heads.length > 0 && frame(ids).scale < smallest();
  if (tooSmall) ids = heads.map(head => ids.filter(id => positions[id].x <= positions[head].x)).findLast((some, i) => !i || frame(some).across >= smallest());
  const { width, height, left, top, right, bottom, across, scale } = frame(ids), k = Math.min(most, Math.max(smallest(), tooSmall ? Math.min(.9, across) : scale));
  camera = { k, x: Math.max(PAD - left * k, (width - (left + right) * k) / 2), y: Math.max(PAD - top * k, (height - (top + bottom) * k) / 2) };
  cut = k > frame(Object.keys(positions)).scale * 1.01;
  put($('view').querySelector('.legend'), legend());
  moveCamera(glide);
}

/* One node, with as much round it as can still be read: what is expanded and the root of a tree, or else all columns. */
function fitAround(id) {
  const near = [id, ...graph.expanded], { root } = graph;
  if (graph.whole) return fitWhole(near, true);
  const choices = root ? [[...near, root], [id, root], near, [id]] : [Object.keys(positions), near, [id]];
  fit(choices.find(ids => frame(ids).scale >= smallest()), true, .9);
}

const SIGN = 46; // the room of a sign, above or below the nodes
const isHead = id => id.startsWith('column-'), heads = () => Object.keys(positions).filter(isHead);
const higher = (a, b) => positions[a].y - positions[b].y; // the keys of an object are in no order: those like numbers come first
const inColumn = head => Object.keys(positions).filter(id => positions[id].x === positions[head].x).sort(higher);

/* As `fit` for a graph with `whole`: as many columns as can be read, with as many of the nodes as they can hold and always
   the first one, or for a heading the highest below it. Without nodes it shows what stands round the open one, or else the first columns. */
function fitWhole(ids = positions[S.open] ? [S.open, ...graph.expanded] : inColumn(heads()[0]), glide = false) {
  put($('view').querySelector('.legend'), legend()); // before the map is measured, for it takes height from it
  const { clientWidth: width, clientHeight: height } = viewport(), cols = heads(), runs = cols.flatMap((_, i) => cols.slice(i).map((_, j) => cols.slice(i, i + j + 1)));
  const across = run => (width - 2 * PAD) / (positions[run.at(-1)].x + positions[run.at(-1)].w - positions[run[0]].x), has = (run, id) => run.some(head => positions[id]?.x === positions[head].x);
  const holding = runs.filter(run => has(run, ids[0]) && (run.length === 1 || across(run) >= smallest())), worth = run => ids.filter(id => has(run, id)).length * 100 + run.length;
  const run = holding.reduce((a, b) => worth(b) > worth(a) ? b : a);
  const all = run.length === cols.length, { top, bottom, left, right } = frame(run.flatMap(inColumn)), near = frame(ids), tall = (room, box = { top, bottom }) => (height - room.top - room.bottom) / (box.bottom - box.top);
  const rooms = [...all ? [{ top: PAD, bottom: PAD }] : [], { top: SIGN, bottom: PAD }, { top: SIGN, bottom: SIGN }], room = rooms.find(one => tall(one) >= smallest()) || rooms.at(-1);
  const k = Math.min(all ? 1.1 : 1.25, across(run), Math.max(smallest(), tall(room)));
  const first = positions[[ids[0], ...run.flatMap(inColumn).sort(higher)].find(id => !isHead(id))];
  const middle = tall(room, near) >= k ? (near.top + near.bottom) / 2 : first.y + Math.min(first.h, (height - room.top - room.bottom) / k) / 2; // of one that is too high, the top is seen
  const y = (height + room.top - room.bottom) / 2 - (tall(room) >= k ? (top + bottom) / 2 : middle) * k;
  camera = { k, x: (width - (left + right) * k) / 2, y: tall(room) >= k ? y : Math.min(room.top - top * k, Math.max(height - room.bottom - bottom * k, y)) };
  moveCamera(glide, room);
}

let seen = [], read = []; // on a graph with `whole`, by ids: what stands there at least in part, the largest part first, and what is whole
let place = []; // of the reader, on a page with `keepsPlace`: ids, the anchor first

/* The one way to write the place. Only what the reader does may call it, so that all else can show the same place again. */
function keep(id = [document.activeElement.dataset.id, S.open].find(one => seen.includes(one))) {
  const stands = !positions ? [] : item(read[0]) ? read : seen; // without a whole task, what is seen
  if (page.keepsPlace) place = [id, ...stands].filter(Boolean);
}

/* The one way to show the place again: a map is fitted round it, a list scrolled just so far that the anchor is seen. */
function settle(ids = place, glide = false) {
  if (!positions) return page.keepsPlace && reveal(ids.find(mainElement));
  const there = graph.whole ? ids.filter(id => positions[id]) : [];
  fit(there.length ? there : undefined, glide);
}

let fitted; // the room that the last fit left for the signs, until the reader moves the drawing
/* What is further on at each side, by the names of its columns. After a fit a node that would be cut is not shown, but for one that is too high
   to be seen whole, and for all of them when no task is seen whole. After a drag each one is shown. */
function showSides(room) {
  fitted = room;
  const { clientWidth: width, clientHeight: height } = viewport(), { x, y, k } = camera, { top, bottom } = room || { top: 0, bottom: 0 }, sides = { left: [], right: [], above: [], below: [] };
  const found = [...world().querySelectorAll('.node')].map(element => {
    const { id, open } = element.dataset, p = positions[id], left = p.x * k + x, right = left + p.w * k, up = p.y * k + y, down = up + p.h * k;
    const side = left < -1 ? 'left' : right > width + 1 ? 'right' : up < top - 1 ? 'above' : down > height - bottom + 1 ? 'below' : null;
    if (side && !isHead(id)) sides[side].push(id);
    const part = Math.max(0, Math.min(right, width) - Math.max(left, 0)) * Math.max(0, Math.min(down, height) - Math.max(up, 0));
    return { id, element, side, part, task: !!open, high: (side === 'above' || side === 'below') && p.h * k > height - top - bottom };
  }), whole = found.find(one => one.task && !one.side);
  const hidden = found.filter(({ side, high }) => room && whole && side && !high).map(one => one.id);
  for (const { element, id } of found) element.classList.toggle('cut', hidden.includes(id));
  for (const { dataset, classList } of world().querySelectorAll('.edges path')) {
    const gone = ['from', 'to'].filter(end => hidden.includes(dataset[end]));
    classList.toggle('cut', dataset.end ? gone.length !== 1 || gone[0] === dataset.end : gone.length > 0);
  }
  const ids = some => some.sort((a, b) => b.task - a.task).map(one => one.id); // tasks first: a heading can stand over hidden ones
  seen = ids(found.filter(one => one.part && !hidden.includes(one.id)).sort((a, b) => b.part - a.part));
  read = ids(found.filter(one => !one.side));
  const names = side => heads().filter(head => sides[side].some(id => positions[id].x === positions[head].x)).map(head => graph.nodes.find(n => n.id === head).body);
  const named = found => found.length > 2 ? `${found[0]} to ${found.at(-1)}` : listed(found);
  const sign = (side, text) => sides[side].length > 0 && html`<button class="button ${side}" data-further="${side}">${text}</button>`;
  const box = viewport().querySelector('.signs') || viewport().appendChild(Object.assign(document.createElement('div'), { className: 'signs' }));
  const pressed = box.contains(document.activeElement) && document.activeElement.dataset.further;
  put(box, html`${sign('left', `← More: ${named(names('left'))}`)}${sign('above', '↑ More above')}${sign('right', `More: ${named(names('right'))} →`)}${sign('below', '↓ More below')}`);
  if (pressed) (box.querySelector(`[data-further="${pressed}"]`) || whole?.element || box.querySelector('button'))?.focus({ preventScroll: true }); // that sign can be gone, but without a whole task there is another
  cut = Object.values(sides).some(found => found.length);
  put($('view').querySelector('.legend'), legend());
}

/* Goes on to what a sign names. */
function further(side) {
  const { clientWidth: width, clientHeight: height } = viewport(), { x, y, k } = camera, off = heads().filter(head => side === 'left' ? positions[head].x * k + x < -1 : (positions[head].x + positions[head].w) * k + x > width + 1);
  if (side === 'left' || side === 'right') return fitWhole((side === 'left' ? off.reverse() : off).flatMap(inColumn), true);
  const { top, bottom } = frame(Object.keys(positions)), step = Math.max(80, height - 2 * SIGN - Math.max(...Object.values(positions).map(p => p.h)) * k); // no node is passed over
  camera = { ...camera, y: side === 'above' ? Math.min(SIGN - top * k, y + step) : Math.max(height - SIGN - bottom * k, y - step) };
  moveCamera(true, { top: SIGN, bottom: SIGN });
}

function zoom(factor, x, y) {
  const k = Math.min(2.5, Math.max(.3, camera.k * factor)), grow = k / camera.k;
  camera = { k, x: x - (x - camera.x) * grow, y: y - (y - camera.y) * grow };
  moveCamera();
}

const lineOf = (e, d, more) => html`<path data-from="${e.from}" data-to="${e.to}" ${more}class="${e.cls}" style="--c:${e.color}" d="${d}"/>`;
/* A short piece of the line at each end, in three steps so that it fades. A task whose blocker is off the map would else seem to wait for nothing. */
const piecesOf = (e, { [e.from]: a, [e.to]: b }) => [['from', a.x + a.w, a, 1], ['to', b.x, b, -1]].flatMap(([end, x, p, way]) =>
  [[20, .25], [15, .5], [10, 1]].map(([long, strength]) => lineOf(e, `M${x},${p.y + p.h / 2}h${way * long}`, html`data-end="${end}" stroke-opacity="${strength}" `)));

/* Keeps the node elements that are still there, so they glide and keep the keyboard focus. */
function drawGraph(view, same) {
  const box = world(), old = new Map([...box.querySelectorAll('.node')].map(e => [e.dataset.id, e])), size = {};
  for (const n of view.graph.nodes) {
    const tag = n.button ? 'button' : 'div'; // one id can need another tag on the next tab
    let element = old.get(n.id);
    if (element?.localName === tag) old.delete(n.id);
    else {
      element = document.createElement(tag);
      element.dataset.id = n.id;
      box.append(element);
    }
    for (const name in element.dataset) if (name !== 'id' && name !== n.button) delete element.dataset[name];
    if (n.button) element.dataset[n.button] = n.id;
    element.className = `node ${n.cls}`;
    element.ariaExpanded = n.expanded ?? null;
    element.style.setProperty('--c', n.color);
    element.style.width = `${n.width}px`;
    put(element, n.body);
    size[n.id] = { w: element.offsetWidth, h: element.offsetHeight };
  }
  old.forEach(element => element.remove());
  const at = view.graph.place(size);
  for (const element of box.querySelectorAll('.node')) element.style.transform = `translate(${at[element.dataset.id].x}px,${at[element.dataset.id].y}px)`;
  put(box.querySelector('.edges'), [view.graph.edges.map(e => lineOf(e, view.graph.path(e, at))), view.graph.whole && view.graph.edges.map(e => piecesOf(e, at))]);
  positions = at;
  graph = view.graph;
  if (shown === 'resized') settle(); else if (!same) fit(); else if (graph.whole) showSides(fitted); else put($('view').querySelector('.legend'), legend());
}

let alight; // the id that `light` was last given

/* Light one node and its neighbours. */
function light(id) {
  alight = id;
  const joins = (line, node) => line.dataset.from === node || line.dataset.to === node, lines = [...world().querySelectorAll('.edges path')], lit = lines.filter(line => joins(line, id));
  world().classList.toggle('lighting', lit.length > 0);
  for (const line of lines) line.classList.toggle('lit', lit.includes(line));
  for (const node of world().querySelectorAll('.node')) node.classList.toggle('lit', lit.some(line => joins(line, node.dataset.id)));
}

/* A draw clears the lighting. Only what was lit is lit again: after a tap the browser keeps :hover, with no pointer there. */
function lightAgain() {
  const held = [...world().querySelectorAll(':hover,:focus-visible')].map(element => element.closest('.node').dataset.id);
  light(held.includes(alight) ? alight : undefined);
}

/* How to find the same control again after its part of the page was drawn anew. One item can have several. */
function placeOf(element, without) {
  const target = element.matches('summary') ? element.parentElement : element;
  const data = Object.entries(target.dataset).filter(([key]) => key !== without);
  const region = target.parentElement?.closest('[id]');
  if (!region || !data.length) return null;
  const selector = `#${region.id} ${data.map(([key, value]) => `[data-${key}="${CSS.escape(value)}"]`).join('')}${target === element ? '' : '>summary'}`;
  return { selector, nth: [...document.querySelectorAll(selector)].indexOf(element) };
}
const controlAt = ({ selector, nth }) => { const found = document.querySelectorAll(selector); return found[nth] || found[0]; };

const keyOf = view => [S.tab, view.part, small()].join();

function draw(focus) {
  const view = page.VIEWS[S.tab](), key = keyOf(view);
  const same = key === shown, active = document.activeElement;
  const again = [focus || placeOf(active, 'id')].flat().filter(Boolean); // on the next tab the control can be inside the node
  const scrolled = same ? [...$('view').children].map(e => [e.scrollLeft, e.scrollTop]) : [];
  const { title, sub } = page.top();
  document.title = title;
  put($('title'), document.title);
  put($('sub'), sub);
  put($('tabs'), page.tabs().map(([id, label, count]) => html`<button data-tab="${id}" aria-current="${S.tab === id}">${label}${count != null && html` <span class="muted">${count}</span>`}</button>`));
  put($('head'), S.missing ? html`<p class="notice">${label(S.missing)} ${page.missing}</p>` : view.title && html`<h2>${view.title}</h2>${view.tag}${view.text && html`<p>${rich(view.text)}</p>`}`);
  put($('rail'), page.rail());
  put($('panel'), page.panel());
  const drawable = view.graph?.nodes.length > 0;
  put($('view'), drawable ? CANVAS : view.body || none('Nothing here yet.'));
  if (drawable) drawGraph(view, same && positions); else positions = null; // no positions: the canvas is new, and has to be fitted
  shown = key;
  scrolled.forEach(([left, top], i) => $('view').children[i]?.scrollTo(left, top));
  for (const part of document.querySelectorAll('.top,#rail,main')) part.inert = small() && !!S.open; // there the panel covers them
  if (focus || !active.isConnected) again.map(place => place.selector ? controlAt(place) : document.querySelector(place)).some(element => { element?.focus({ preventScroll: true }); return element && element === document.activeElement; });
  if (drawable) lightAgain(); // after the focus has moved
  if (location.hash !== `#${address()}`) location.hash = address();
}

/* ---- moving about ---- */

const address = () => S.missing || S.open || S.tab;

const mainElement = id => $('view').querySelector(`[data-id="${id}"],[data-open="${id}"]`);

function reveal(id) {
  if (positions?.[id] && graph.whole) { if (!read.includes(id)) settle([id, ...place], true); return; } // not by the screen, where the map can still glide
  const element = mainElement(id), box = viewport()?.getBoundingClientRect();
  if (!element) return;
  if (!box) return element.scrollIntoView({ block: 'nearest', inline: 'nearest' });
  const e = element.getBoundingClientRect();
  if (e.left >= box.left && e.right <= box.right && e.top >= box.top && e.bottom <= box.bottom && !element.matches('.cut')) return;
  camera.x += box.left + box.width / 2 - (e.left + e.width / 2);
  camera.y += box.top + box.height / 2 - (e.top + e.height / 2);
  moveCamera(true);
}

function open(id) {
  const active = document.activeElement;
  if ($('search').contains(active)) S.opener = '#find';
  else if (page.keepsPlace) S.opener = null; // it goes along to each one, so closing gives the focus to the last
  else if (!$('panel').contains(active)) S.opener = placeOf(active);
  S.open = id;
  S.missing = null;
  page.opening(id);
  draw('#panel');
  $('panel').scrollTop = 0;
  if (positions?.[id] && graph.expanded) fitAround(id); else reveal(id);
  keep(id);
}

/* The one way to any item: a link, the go-to box, or a page address that ends in its id. */
function goTo(id) {
  const x = item(id);
  if (!x) return;
  $('find').value = '';
  $('hits').hidden = true;
  if (S.tab !== 'start' && mainElement(id)) return open(id);
  S.tab = page.home?.(x) ?? page.HOME[x.kind];
  S.expanded = null;
  open(id);
}

function goToTab(tab, more) {
  Object.assign(S, { tab, open: null, missing: null, expanded: null }, more);
  draw();
  const { open: at, id = at } = document.activeElement.dataset; // it can have come along from the last tab
  if (positions) fit(graph.whole && positions[id] ? [id] : undefined);
  scrollTo(0, 0);
  keep(id);
  if (!positions) settle();
}

function close() {
  const id = S.open;
  S.open = S.expanded = null;
  draw([S.opener, `#view [data-open="${id}"],#view [data-go="${id}"]`, `#view [data-open="${page.parent(id)}"]`, '#tabs [aria-current=true]']);
  settle([id, ...place], true);
  keep(id);
}

const named = text => [...page.items().keys()].find(key => key.toLowerCase() === text?.toLowerCase());

function followAddress() {
  const wanted = location.hash.slice(1);
  if (wanted === address()) return;
  if (named(wanted)) goTo(named(wanted));
  else if (S.open && Object.hasOwn(page.VIEWS, wanted) && page.keepsPlace) { // the way back from an open one, which can stand in another tab
    S.tab = wanted;
    close();
    if (!positions && !mainElement(place[0])) document.activeElement.scrollIntoView({ block: 'nearest' }); // the start holds no node for `settle` to show
  } else if (Object.hasOwn(page.VIEWS, wanted)) goToTab(wanted);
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
  fit() {
    Object.assign(viewport(), { scrollLeft: 0, scrollTop: 0 }); // the browser scrolls it to a control that Tab reaches, and the camera knows nothing of that
    fit(undefined, true);
    keep();
  },
  further(side) { further(side); keep(); },
};

let drag = null, dragged = false;
document.addEventListener('click', event => {
  const target = event.target.closest('button,a[data-go]'), actions = { ...ACTIONS, ...page.ACTIONS }, action = target && Object.keys(actions).find(name => name in target.dataset);
  if (!action) return;
  event.preventDefault();
  if (!dragged) actions[action](target.dataset[action], target);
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
  if (!node) return;
  if (positions && event.target.matches(':focus-visible')) { light(node.dataset.id); reveal(node.dataset.id); }
  keep(node.dataset.id ?? node.dataset.open);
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
/* A change of the window can take the control with the focus away, or lay the panel over it: beside a list the open panel has it then, or else a card of the place, or the tab. */
function holdFocus() {
  const at = document.activeElement;
  if (at === document.body || at.closest('[inert]')) (S.open && !positions ? $('panel') : mainElement(place.find(mainElement)) || document.querySelector('#tabs [aria-current=true]'))?.focus({ preventScroll: true });
}

let resizing, width = innerWidth;
addEventListener('resize', () => {
  clearTimeout(resizing);
  const refits = () => positions && graph.whole; // it shows the open one by itself
  const turns = () => page.keepsPlace && keyOf(page.VIEWS[S.tab]()) !== shown; // the height alone can make a list of a map
  if (!shown || width === innerWidth && !refits() && !turns()) return; // a phone's address bar changes only the height
  resizing = setTimeout(() => {
    const before = shown, kept = place, held = document.activeElement;
    width = innerWidth;
    shown = 'resized';
    draw();
    if (page.keepsPlace && held !== document.body) holdFocus();
    place = kept; // the focus that comes along is not the reader's doing
    if (S.open && !refits()) reveal(S.open); else if (shown !== before && !positions) settle(); // from a map, or across the width of a phone
  }, 120);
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
