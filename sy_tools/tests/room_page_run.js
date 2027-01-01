/* Runs a page's script with node alone, on a stand-in for the browser and for the room's database.
   Usage: node room_page_run.js <script>..., in the order in which the page loads them, with { store, cached, steps, clipboard }
   as JSON on stdin. As in a browser, a script that is broken does not stop the next one; the last one has to run.
   A step: ['go', address], ['store', store, cached], ['focus', region, name, value, nth], ['click', region, name, value, nth],
   ['wait', milliseconds], ['press', key], ['type', text], which fills in the search box, or ['fail']. On a map also
   ['node', id], which gives a node the focus as Tab does, ['sign', side], a sign pressed by keyboard, ['drag', x, y],
   ['fit'] and ['resize', width, height, milliseconds until the next step], and on a list ['scroll'], by hand, away from the card it was scrolled to.
   `clipboard` is 'takes', 'refuses', or left out for a browser that has none. With `faulty` the page may log an error, and
   `logged` holds the names of these; without it, one stops the run.
   It prints a list: what the page holds once it is open, then after each step. The window is as wide as a phone, where the
   page draws lists. With `size`, [width, height], it is a window of that size, with a map as large as itself when it is
   wide: a node is 100 high, or what `heights` says of its id, and a filled legend takes `legend` from the map, and the
   rest of the page `around`: a window too low for a map draws a list, and a map can still be lower than that. `camera` is
   where the map stands, and `scrolled` what was last scrolled into view, mostly a card of a list. It has no places on the screen (getBoundingClientRect): there a map can still be in motion.
   The styles are not run. */
'use strict';
const fs = require('fs'), vm = require('vm');

let { store, cached = false, steps, clipboard, size, heights = {}, legend = 0, around = 0, faulty = false } = JSON.parse(fs.readFileSync(0, 'utf8')), hash = '', now = 0;
const byId = {}, listeners = {}, timers = [], follows = [], copied = [], selected = [], logged = [];
let scrolled = null, focused; // what was last scrolled into view, and what was given the focus

class Element {
  constructor(id, more) { Object.assign(this, { id, hidden: false, isConnected: true, dataset: {}, children: [], className: '', textContent: '', markup: '', controls: {}, listeners: {} }, more); }
  get innerHTML() { return this.markup; }
  set innerHTML(text) { this.markup = text; Object.values(this.controls).flat().forEach(control => { control.isConnected = false; }); this.controls = {}; }
  /* The controls with one data attribute, as many as the markup holds. */
  all(data) {
    const [, name, value] = /^data-(\w+)="(.*)"$/.exec(data);
    return this.controls[data] ||= this.markup.split(data).slice(1).map((_, nth) => new Control('', { nth, dataset: { [name]: value }, parentElement: { closest: () => this }, previousElementSibling: `beside ${data}` }));
  }
  focus() { document.activeElement = this; }
  matches() { return false; }
  closest() { return null; }
  contains(other) { return other === this || this.id === 'search' && other === byId.find || Object.values(this.controls).flat().includes(other); }
  querySelector() { return null; }
  addEventListener(type, run) { this.listeners[type] = run; }
  scrollIntoView() { scrolled = this.id; }
}

/* A control in a part of the page. In a list a card is a node, as on the map. */
class Control extends Element {
  focus() { super.focus(); if (this.parentElement.closest() === byId.view) byId.view.listeners.focusin({ target: this }); }
  closest(selector) { return selector === '.node' && this.dataset.open ? this : null; }
  matches(selector) { return selector === ':focus-visible'; }
  scrollIntoView() { scrolled = this.dataset.open || this.dataset.go || this.dataset.tab; }
}

/* What the map draws on: the nodes in their order, the signs and the lines. */
class Box extends Element {
  constructor(tag = 'div') { super('', { localName: tag, nodes: [], parts: {}, classes: new Set(), style: { setProperty() {} }, parentElement: { closest: () => byId.view } }); }
  get clientWidth() { return size?.[0]; }
  get clientHeight() { return size?.[1] - around - (byId.view.parts['.legend']?.markup ? legend : 0); }
  get className() { return [...(this.classes || [])].join(' '); }
  set className(text) { this.classes = new Set(text.split(' ').filter(Boolean)); }
  get classList() { const { classes } = this; return { add: name => classes.add(name), remove: name => classes.delete(name), toggle: (name, on) => { if (on) classes.add(name); else classes.delete(name); } }; }
  get offsetWidth() { return 180; }
  get offsetHeight() { return this.classes.has('column') ? 20 : heights[this.dataset.id] || 100; }
  get innerHTML() { return super.innerHTML; }
  set innerHTML(text) {
    this.nodes.forEach(node => { node.isConnected = false; });
    Object.values(this.parts).forEach(part => { part.innerHTML = ''; });
    this.parts = {};
    super.innerHTML = text;
  }
  append(node) { this.nodes.push(node); }
  appendChild(node) { return this.parts[`.${node.className}`] = node; }
  focus() { super.focus(); byId.view.listeners.focusin({ target: this }); }
  closest(selector) { return selector === '.node' && this.classes.has('node') ? this : null; }
  matches(selector) { return selector === '.cut' ? this.classes.has('cut') : selector === ':focus-visible'; }
  setPointerCapture() {}
  /* The lines, as the markup of .edges holds them. */
  get lines() { return this.drawn === this.markup ? this.paths : (this.drawn = this.markup, this.paths = [...this.markup.matchAll(/<path data-from="([^"]*)" data-to="([^"]*)"(?: data-end="(\w+)")?.*? d="([^"]*)"/g)].map(([, from, to, end, d]) => Object.assign(new Box('path'), { d, dataset: { from, to, end } }))); }
  querySelectorAll(selector) { return selector === '.node' ? this.nodes : selector === '.edges path' ? this.querySelector('.edges').lines : []; }
  querySelector(selector) {
    if (selector === '.signs') return this.parts[selector] || null;
    if (this.id === 'view' && selector.startsWith('[data-id=')) return document.querySelector(selector.replaceAll('[', '#view ['));
    if (selector === '.viewport' && !this.markup.includes('class="viewport"')) return null;
    const side = /^(?:button|\[data-further="(\w+)"\])$/.exec(selector); // of the signs
    return !side ? this.parts[selector] ||= new Box() : this.all(`data-further="${side[1] || /data-further="(\w+)"/.exec(this.markup)?.[1]}"`)[0] || null;
  }
}

const listen = (type, run) => { (listeners[type] ||= []).push(run); };
const document = {
  body: new Element('body'), get activeElement() { return focused.isConnected ? focused : this.body; }, set activeElement(element) { focused = element; },
  addEventListener: listen,
  createElement: tag => new Box(tag),
  getElementById: id => byId[id] ||= id === 'view' && size ? Object.assign(new Box(), { id }) : new Element(id),
  querySelectorAll(selector) {
    if (/^#(panel|find)$/.test(selector)) return [this.getElementById(selector.slice(1))];
    if (selector === '#tabs [aria-current=true]') return this.querySelectorAll(`#tabs [data-tab="${/data-tab="(\w+)" aria-current="true"/.exec(byId.tabs.markup)[1]}"]`);
    const map = byId.view?.parts?.['.world'], node = map && /^#view .*\[data-(?:open|id)="([^"]*)"\]/.exec(selector);
    if (node) return map.nodes.filter(one => one.dataset.id === node[1]);
    return selector.split(',').flatMap(one => { const [, id, data] = /^#(\w+) \[(data-.*)\]$/.exec(one) || []; return id ? this.getElementById(id).all(data) : []; });
  },
  querySelector(selector) { return this.querySelectorAll(selector)[0] || null; },
};
document.activeElement = document.body;

const snapshot = (id, data) => ({ id, exists: data !== undefined, data: () => data, metadata: { fromCache: cached } });
const follow = (give, failed) => { follows.push({ give, failed }); setTimer(give, 1); };
const query = name => {
  const found = { orderBy: () => found, limit: () => found, onSnapshot: (next, failed) => follow(() => next({ docs: Object.entries(store[name]).map(([id, data]) => snapshot(id, data)), metadata: { fromCache: cached } }), failed) };
  return found;
};
const db = { collection: query, doc: path => ({ onSnapshot: (next, failed) => follow(() => next(snapshot(path, store.room[path.split('/')[1]])), failed) }) };

const setTimer = (run, wait = 0) => timers.push({ run, at: now + wait });
const clearTimer = id => { if (id) timers[id - 1].at = Infinity; };
function wait(milliseconds) {
  for (const end = now + milliseconds; ;) {
    const next = timers.reduce((a, b) => b.at < a.at ? b : a, { at: Infinity });
    if (next.at > end) { now = end; return; }
    now = next.at;
    next.at = Infinity;
    next.run();
  }
}

const STEPS = {
  go(address) { hash = `#${address}`; listeners.hashchange.forEach(run => run()); },
  store(newer, saved = false) { store = newer; cached = saved; follows.forEach(({ give }) => give()); wait(100); },
  focus(region, name, value, nth) { byId[region].all(`data-${name}="${value}"`)[nth].focus(); },
  click(region, name, value, nth = 0) {
    const target = { closest: () => byId[region].all(`data-${name}="${value}"`)[nth] };
    listeners.click.forEach(run => run({ target, preventDefault() {} }));
  },
  wait,
  node(id) { byId.view.parts['.world'].nodes.find(node => node.dataset.id === id).focus(); },
  sign(side) { const sign = signs().querySelector(`[data-further="${side}"]`); sign.focus(); listeners.click.forEach(run => run({ target: { closest: () => sign }, preventDefault() {} })); },
  drag(x, y) {
    const { pointerdown, pointermove } = byId.view.listeners, target = { closest: () => null };
    pointerdown({ clientX: 0, clientY: 0, target }); pointermove({ clientX: x, clientY: y }); listeners.pointerup.forEach(run => run()); wait(1);
  },
  resize(width, height, time = 200) { size = [width, height]; [page.innerWidth, page.innerHeight] = size; listeners.resize.forEach(run => run()); wait(time); },
  scroll() { scrolled = null; },
  press(key) { listeners.keydown.forEach(run => run({ key, target: byId.view, preventDefault() {} })); },
  type(text) { byId.find.focus(); byId.find.value = text; byId.find.listeners.input(); },
  fit() { listeners.click.forEach(run => run({ target: { closest: () => ({ dataset: { fit: '' } }) }, preventDefault() {} })); },
  fail() { follows.forEach(({ failed }) => failed({ code: 'revoked' })); },
};

/* Whether a node stands on the map, in part at least. */
function inView(node) {
  const [[x, y, k], [left, top]] = [byId.view.parts['.world'], node].map(one => one.style.transform.match(/-?[\d.]+/g).map(Number));
  return !node.matches('.cut') && left * k + x < size[0] && (left + node.offsetWidth) * k + x > 0 && top * k + y < size[1] - around && (top + node.offsetHeight) * k + y > 0;
}
const signs = () => byId.view.parts['.viewport']?.parts['.signs'];
const seen = () => ({
  ...Object.fromEntries(['message', 'title', 'sub', 'head', 'view', 'panel', 'hits'].map(id => [id, byId[id]?.innerHTML || ''])),
  news: byId.news?.textContent || '', notice: byId.news?.className === 'notice', focus: document.activeElement.nth ?? null,
  copied: [...copied], selected: [...selected], logged: [...logged],
  ...size && { shown: (byId.view.parts['.world']?.nodes || []).filter(inView).map(node => node.dataset.id), signs: signs()?.innerHTML,
    on: document.activeElement.isConnected ? document.activeElement.dataset.id || document.activeElement.dataset.open || document.activeElement.dataset.further || document.activeElement.dataset.tab || document.activeElement.dataset.go || document.activeElement.id : null,
    camera: byId.view.parts['.world']?.style.transform, scrolled,
    lines: drawnLines().filter(line => !line.dataset.end).map(ends), pieces: drawnLines().filter(line => line.dataset.end).map(line => [...ends(line), line.dataset.end, line.d]) },
});
const ends = ({ dataset }) => [dataset.from, dataset.to];
const drawnLines = () => byId.view.parts['.world']?.querySelectorAll('.edges path').filter(line => !line.matches('.cut')) || [];

const page = {
  document, innerWidth: size?.[0] ?? 400, innerHeight: size?.[1], CSS: { escape: String }, setTimeout: setTimer, clearTimeout: clearTimer, setInterval() {}, addEventListener: listen, scrollTo() {},
  location: { get hash() { return hash; }, set hash(value) { hash = `#${value}`; } },
  console: { error(error) { logged.push(error.name); if (!faulty) { console.error(error); process.exitCode = 1; } } },
  claude: { use: async () => db },
  navigator: clipboard ? { clipboard: { async writeText(text) { if (clipboard === 'refuses') throw new Error('refused'); copied.push(text); } } } : {},
  getSelection: () => ({ selectAllChildren(element) { selected.push(element); } }),
};
page.window = page;
vm.createContext(page);
const scripts = process.argv.slice(2);
scripts.forEach((script, i) => {
  try { vm.runInContext(fs.readFileSync(script, 'utf8'), page, { filename: script }); } catch (error) { if (i === scripts.length - 1) throw error; }
});
const settled = () => new Promise(setImmediate);
(async () => {
  await settled(); // the page waits for `use` first
  wait(100);
  const out = [seen()];
  for (const [name, ...values] of steps) { STEPS[name](...values); await settled(); out.push(seen()); }
  console.log(JSON.stringify(out));
})();
