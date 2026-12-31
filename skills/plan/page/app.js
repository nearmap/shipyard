/* The page of a plan. It draws PLAN, which plan.js holds, and changes nothing.
   What a task can do next is worked out here by the same rules as the command that wrote plan.js. */
(function () {
'use strict';

const page = {}, drawing = Drawing(page);
const { $, small, html, plural, day, rich, refLinks, prose, bullets, S, item, icon, chip, fold, nodeHtml, group, columns, goToTab, refresh, message, tell } = drawing;

const KINDS = { task: 'Task', bug: 'Bug', spike: 'Spike', report: 'Report', outside: 'Other epic' };
const RING = '<circle cx="9" cy="9" r="8"/>', PAPER = '<path d="M2 1h11l4 4v12H2z"/>', DIAMOND = '<path d="M9 .6 17.4 9 9 17.4.6 9z"/>', SQUARE = '<rect x="1" y="1" width="16" height="16" rx="3"/>';
const GLYPH = {
  task: [SQUARE, 'M5 9h8M9.6 5.6 13 9l-3.4 3.4'],
  bug: [RING, 'M9 4.8v5M9 12.8v.1'],
  spike: [DIAMOND, 'M7 7.4a2 2 0 1 1 2.8 1.9c-.6.3-.8.6-.8 1.1M9 12.6v.1'],
  report: [PAPER, 'M5.5 8h7M5.5 11h7M5.5 14h4'],
  outside: [RING, 'M6 12l6-6M7.4 6H12v4.6'],
};
const BEGUN = ['in-progress', 'ready or in progress', 'in-review'], ACTIVE = ['ready-to-spec', 'ready', ...BEGUN];
const UNCUT = 'Not cut yet: there is no ticket yet';
const READABLE = .8; // below this scale the small text of a node is under 12 px
const asList = () => small() || innerHeight < 500; // a phone held sideways is wide, but beside a panel its map would hold no whole task

/* ---- the plan ---- */

let plan = {}, tasks = [], items = new Map(), idPattern = /$^/;
const ways = new Map();

/* An id without its #, and safe in an address and a selector. */
const key = id => encodeURIComponent(id.replace(/^#/, ''));
const nameOf = id => item(id)?.name ?? (/^\d+$/.test(id) ? `#${id}` : id);

function take(given) {
  const entry = (t, kind) => ({
    ...t, id: key(t.id), name: t.id, kind, needs: [...new Set((t.needs || []).map(key))],
    text: [t.id, t.outcome, t.question, t.held, t.person, t.next].filter(Boolean).join('\n'), // what the search reads
  });
  plan = given;
  tasks = plan.tasks.map(t => entry(t, t.kind || 'task'));
  items = new Map([...tasks, ...(plan.outside || []).map(t => entry(t, 'outside'))].map(t => [t.id, t]));
  const names = [plan.epic.id, ...[...items.values()].map(t => t.name)].map(name => name.replace(/[^\w\s]/g, '\\$&')).sort((a, b) => b.length - a.length);
  idPattern = new RegExp(`(?<![\\w-])(?:${names.join('|')})(?![\\w-])`);
}

const lists = name => (plan[name] || []).map(ids => ids.map(key));
const critical = () => (plan.critical || []).map(key);
const done = t => t.state === 'done', active = t => ACTIVE.includes(t.state), pencilled = t => t.state === 'not cut yet';
const undone = (keep = () => true) => tasks.filter(t => !done(t) && keep(t));
const needed = t => t.needs.map(item).filter(Boolean);
const blockers = t => needed(t).filter(need => !done(need));
const blocks = t => tasks.filter(other => other.needs.includes(t.id));
const outside = () => [...items.values()].filter(t => t.kind === 'outside');
const drawnOutside = () => outside().filter(t => !done(t) && blocks(t).some(other => !done(other)));

/* The layer directly below, when that is all the task still needs. */
function layerBelow(t) {
  const [need, more] = blockers(t);
  return need && !more && lists('stacks').some(ids => ids.includes(t.id) && ids[ids.indexOf(t.id) - 1] === need.id) ? need : null;
}
/* The layer below may still be open: a stack is built on it. A third layer waits. */
function startable(t) {
  if (!['backlog', 'ready-to-spec', 'ready'].includes(t.state) || t.held) return false;
  const need = layerBelow(t);
  return !blockers(need || t).length && !need?.held;
}
const canStart = t => startable(t) && !!t.next;
const onPerson = t => !!t.person || t.state === 'in-review';
const held = t => !!t.held;
/* The open layer that this one was begun on, or can start on, and those that stand so on this one. */
const under = t => BEGUN.includes(t.state) || startable(t) ? [layerBelow(t)].filter(Boolean) : [];
const upon = t => blocks(t).filter(other => under(other).includes(t));

/* All that comes before a task, and by how many steps. It is remembered, for `depth` and `edgesOf` walk every path, and a
   plan in dense layers has too many. A plan has no circle: the command refuses one. */
function way(t) {
  if (!ways.has(t.id)) {
    const near = blockers(t);
    ways.set(t.id, { step: Math.max(0, ...near.map(need => way(need).step + 1)), all: new Set(near.flatMap(need => [need.id, ...way(need).all])) });
  }
  return ways.get(t.id);
}

/* ---- small parts ---- */

const inWords = state => state[0].toUpperCase() + state.slice(1).replaceAll('-', ' ');
const state = t => chip([done(t) ? 'ok' : active(t) && 'go', `${done(t) ? '✓ ' : ''}${inWords(t.state)}`]);
const color = t => `var(--${done(t) ? 'ok' : t.held ? 'held' : t.kind === 'outside' ? 'outside' : active(t) ? 'accent' : 'join'})`;
const whole = name => html`<span class="ref">${name}</span>`; // it goes to the next line as one piece
const names = found => found.map((t, i) => [i > 0 && (i === found.length - 1 ? ' and ' : ', '), whole(t.name)]);
const code = t => whole(t.name);
const heading = t => html`<span class="kind">${icon(t.kind, pencilled(t))}<span>${code(t)} <b>${t.title}</b></span></span>`;
const link = (url, label) => /^https:\/\//.test(url) && html`<a href="${url}" target="_blank" rel="noopener noreferrer">${label}</a>`;
const command = (text, look) => html`<code>${text.split(new RegExp(`(${idPattern.source})`)).map((piece, i) => i % 2 ? html`<span class="whole">${piece}</span>` : piece)}</code><button class="${look}" data-copy="${text}" aria-label="Copy ${text}">Copy</button>`;
/* The command of a task that can start stands out. Any other may be running already, so it is only the way to go on. */
const next = t => t.next && (canStart(t)
  ? html`<div class="run">${command(t.next, 'button main')}</div><p class="muted small">Run it while the ticket still says ${inWords(t.state)}.</p>`
  : html`<p class="go-on"><span>To go on, while the ticket says ${inWords(t.state)}:</span> ${command(t.next, 'link')}</p>`);
const chain = ids => ids.map((id, i) => [i > 0 && ' → ', refLinks([id])]);
const layers = t => lists('stacks').filter(ids => ids.includes(t.id)).map(ids => ({ ids, text: `Layer ${ids.indexOf(t.id) + 1} of ${ids.length}` }));
const inTracker = () => link(plan.epic.url, `${plan.epic.id} in the tracker`);
const result = t => link(t.pr, { task: 'The pull request', bug: 'The pull request', report: 'The report' }[t.kind] || 'The result');

/* What a card says below the title. A list has no lines, so there it also says what the task waits for. */
function marks(t, listing) {
  if (done(t)) return [];
  const waits = listing && blockers(t).length > 0 && html`${under(t).length ? 'Builds on' : 'Waits for'} ${names(blockers(t))}`;
  return [canStart(t) && chip(['start-now', 'Can start']), t.held && html`<span><b class="held">Held</b> until: ${t.held}</span>`, onPerson(t) && 'Waits for a person',
    critical().includes(t.id) && 'Critical path', ...layers(t).map(layer => layer.text), waits].filter(Boolean);
}
function nodeOf(t, width) {
  const looks = [done(t) && 'done', t.held && 'aside', pencilled(t) && 'unsure', t.kind === 'outside' && 'outside', S.open === t.id && 'open'].filter(Boolean);
  return { id: t.id, button: 'open', width, cls: looks.join(' '), color: color(t),
    body: html`<span class="kind">${icon(t.kind, pencilled(t))}${code(t)}${t.kind === 'outside' && html`<span class="muted">${KINDS.outside}</span>`}</span><b>${t.title}</b><span class="meta">${state(t)}${marks(t, !width).map(mark => html`<span class="mark">${mark}</span>`)}</span>` };
}
const nodes = found => found.map(t => nodeHtml(nodeOf(t)));

/* ---- the views ---- */

const section = (title, body, id) => html`<section><h3 ${id && html`id="${id}" tabindex="-1"`}>${title}</h3>${body}</section>`;
const waiting = t => blockers(t).length > 0 && html`<p>${under(t).length ? 'Builds on' : 'Waits for'} ${refLinks(blockers(t).map(need => need.id))}${under(t).length > 0 && ' before that is done'}.</p>`;
const job = t => html`<article class="job ${canStart(t) && 'first'}" style="--c:${color(t)}"><button data-go="${t.id}">${heading(t)}</button><p class="meta">${state(t)}</p>
  ${t.question && html`<p><b>The question:</b> ${rich(t.question)}</p>`}<p>${rich(t.outcome)}</p>${t.person && html`<p><b>Who:</b> ${rich(t.person)}</p>`}${t.pr && html`<p>${result(t)}</p>`}
  ${waiting(t)}${next(t)}</article>`;
const heldJob = t => html`<article class="job" style="--c:${color(t)}"><button data-go="${t.id}">${heading(t)}</button><p><b class="held">Held until:</b> ${rich(t.held)}</p>${waiting(t)}</article>`;
const jobs = (id, title, found, empty, one = job) => (found.length > 0 || empty) && section(title, found.length ? html`<div class="jobs">${found.map(one)}</div>` : html`<p>${empty}</p>`, id);

function nextLine() {
  const count = keep => undone(keep).length, [start, person, aside] = [canStart, onPerson, held].map(count);
  const parts = [
    start && html`<button class="link" data-section="can-start">${plural(start, 'task')} can start</button>`,
    person && html`<button class="link" data-section="person">${person} ${person === 1 ? 'waits' : 'wait'} for a person</button>`,
    aside && html`<button class="link" data-section="held">${aside} ${aside === 1 ? 'is' : 'are'} held</button>`,
  ].filter(Boolean);
  return html`<p class="next"><b>Next:</b> ${parts.length ? parts.map((part, i) => [i > 0 && ' · ', part]) : undone().length ? 'nothing can start now' : 'every task is done'}</p>`;
}

function order() {
  const open = id => !done(item(id)), path = critical().some(open) ? critical() : [];
  const stacks = lists('stacks').filter(ids => ids.some(open)), together = lists('together').map(ids => ids.filter(open)).filter(ids => ids.length > 1);
  if (!path.length && !stacks.length && !together.length) return '';
  return section('The order', html`${path.length > 0 && html`<h4>Critical path: a delay here delays the whole plan</h4><ol>${path.map(id => html`<li>${done(item(id)) && '✓ '}${refLinks([id])} ${item(id).title}</li>`)}</ol>`}
    ${stacks.length > 0 && html`<h4>${stacks.length > 1 ? 'Stacks' : 'A stack'}: each builds on the one before it</h4><ul>${stacks.map(ids => html`<li>${chain(ids)}</li>`)}</ul>`}
    ${together.length > 0 && html`<h4>Can run at the same time</h4><ul>${together.map(ids => html`<li>${refLinks(ids)}</li>`)}</ul>`}`);
}

function room() {
  if (!plan.room) return '';
  const { url, epic, answers = [] } = plan.room, at = ref => link(`${url}#${ref}`, ref);
  return section('The planning room', html`<p>This plan comes from ${epic ? html`epic ${at(epic)} of ` : ''}${link(url, 'a planning room')}.</p>${answers.length > 0 && html`<h4>The answers it rests on</h4><ul>${answers.map(({ ref, title }) => html`<li>${at(ref)} ${title}</li>`)}</ul>`}`);
}

const start = () => html`<div class="start">
  <section class="goal"><p class="muted">The goal</p><h2>${plan.epic.goal}</h2>${nextLine()}<p class="muted small">As of ${day(plan.date)}, checkpoint ${plan.checkpoint}. The tracker has the present state. ${inTracker()}</p></section>
  <div class="two"><div>${jobs('can-start', 'Can start now', undone(canStart), 'Nothing can start now.')}${jobs('person', 'Waits for a person', undone(onPerson))}
    ${jobs('active', 'Also active', undone(t => active(t) && !canStart(t) && !onPerson(t) && !held(t)))}${jobs('held', 'Held', undone(held), '', heldJob)}</div>
  <div>${plan.changed?.length > 0 && section('What changed since the last plan', bullets(plan.changed))}${order()}
    ${plan.phases?.length > 0 && section('The phases', html`<ol>${plan.phases.map(phase => html`<li>${phase.title} <span class="muted">(${phase.state})</span></li>`)}</ol>`)}${room()}
    ${section('For a newer plan', html`<p>${plan.by} made this plan. To plan again, run:</p><p class="go-on">${command(`/sy:plan ${plan.epic.id}`, 'link')}</p>`)}</div></div></div>`;

/* What is not done, by how many steps come before it. */
function steps() {
  const found = [];
  for (const t of [...drawnOutside(), ...undone()]) (found[way(t).step] ||= []).push(t);
  return found.map((list, i) => ({ title: `Step ${i + 1}`, list }));
}

function edges() {
  const pairs = ids => ids.slice(1).map((to, i) => ({ from: ids[i], to })).filter(e => [e.from, e.to].every(id => !done(item(id))));
  const main = pairs(critical()), bands = lists('stacks').flatMap(pairs), same = (a, b) => a.from === b.from && a.to === b.to;
  /* a blocker says nothing new when a longer line already leads there */
  const direct = undone().flatMap(t => blockers(t).filter(need => !blockers(t).some(other => way(other).all.has(need.id))).map(need => ({ from: need.id, to: t.id })));
  const lines = [...direct, ...main, ...bands].filter((e, i, all) => all.findIndex(other => same(e, other)) === i).map(e => {
    const waits = item(e.from).kind === 'spike', heavy = main.some(other => same(e, other));
    return { ...e, color: heavy ? 'var(--text)' : waits ? 'var(--spike)' : 'var(--join)', cls: [heavy && 'critical', waits && 'waits'].filter(Boolean).join(' ') };
  });
  const after = undone(t => !way(t).step && needed(t).some(need => done(need) && need.kind !== 'outside')).map(t => ({ from: 'list-done', to: t.id, color: 'var(--ok)', cls: 'after' }));
  return [...bands.map(e => ({ ...e, color: 'var(--stack)', cls: 'stack' })), ...after, ...lines];
}

const VIEWS = {
  start: () => ({ body: start() }),
  map() {
    const title = 'What comes before what', finished = tasks.filter(done).length;
    if (asList()) return { title, part: 'list', text: `A task in step 1 needs no other open task. A later one needs a task of the step before it.${undone(pencilled).length ? ` ${UNCUT}.` : ''}`, body: html`<div class="sheet">${finished > 0 && html`<p><button class="link" data-list="list-done">${finished} done</button></p>`}${steps().map(({ title: step, list }) => group(step, 'var(--edge)', nodes(list)))}</div>` };
    const cols = steps().map(({ title: step, list }) => ({ title: step, width: 180, nodes: list.map(t => nodeOf(t, 180)) })), lines = edges(), t = S.open && item(S.open);
    if (finished) cols.unshift({ title: 'Before', width: 100, nodes: [{ id: 'list-done', button: 'list', width: 100, body: html`<b>${finished} done</b>`, cls: 'done', color: 'var(--ok)' }] });
    const near = t ? [...[...blockers(t), ...blocks(t)].map(other => other.id), ...lines.filter(e => [e.from, e.to].includes(t.id)).map(e => e.from === t.id ? e.to : e.from)] : [];
    const most = Math.max(...cols.map(col => col.nodes.length)), rows = Math.min(56, Math.max(12, (innerHeight - 200 - most * 150) / most)); // few tasks stand apart, many close together
    return { title, text: 'A line goes from a task to what waits. It fades if one is not shown.', graph: { ...columns(cols, lines, 42, rows), smallest: READABLE, expanded: near, whole: true } };
  },
  tasks() {
    const list = found => html`<div class="list">${nodes(found)}</div>`, part = (id, title, found) => found.length > 0 && section(html`${title} <span class="muted">${found.length}</span>`, list(found), id);
    const free = keep => undone(t => !t.held && keep(t)), finished = tasks.filter(done);
    return { title: 'Every task', text: 'In the order of the plan.', body: html`<div class="start">${part('list-active', 'Active', free(active))}${part('list-queue', 'Queue', free(t => !active(t) && !pencilled(t)))}
      ${part('list-held', 'Held', undone(held))}${part('list-pencilled', UNCUT, free(pencilled))}${part('list-outside', 'Work of other epics', outside())}
      ${finished.length > 0 && html`<section id="list-done" tabindex="-1">${fold('done', `Done (${finished.length})`, list(finished), finished.length <= 5)}</section>`}</div>` };
  },
};

/* ---- what stands round a view ---- */

const cards = (title, found, note) => found.length > 0 && html`<h3>${title}</h3>${note && html`<p class="small">${note}</p>`}<div class="cards">${found.map(t => html`<button class="card" data-go="${t.id}">${icon(t.kind, pencilled(t))}<span>${code(t)} ${t.title}<small>${state(t)}</small></span></button>`)}</div>`;

function panel() {
  const t = S.open && item(S.open);
  if (!t) return '';
  const beside = done(t) ? [] : lists('together').filter(ids => ids.includes(t.id)).map(ids => ids.filter(id => id !== t.id && !done(item(id)))).filter(ids => ids.length);
  const place = [
    ...layers(t).map(({ ids, text }) => html`${text} of a stack: ${chain(ids)}`),
    critical().includes(t.id) && `On the critical path${done(t) ? '' : ': a delay here delays the whole plan'}.`,
    ...beside.map(ids => html`Can run at the same time as ${refLinks(ids)}.`),
  ].filter(Boolean);
  const links = [link(t.url, `${t.name} in the tracker`), result(t)].filter(Boolean);
  const idle = !done(t) && t.kind !== 'outside' && !t.next && !t.person && ['backlog', 'ready-to-spec', 'ready', 'not cut yet'].includes(t.state);
  const base = under(t), layer = upon(t), later = blocks(t).filter(other => done(t) || done(other)), waits = blocks(t).filter(other => ![...layer, ...later].includes(other));
  return html`<header><span class="tag">${icon(t.kind, pencilled(t))}${KINDS[t.kind]}</span>${code(t)}<button class="button" data-close>Close</button></header>
    <h2>${t.title}</h2><p class="meta">${state(t)}${pencilled(t) && html`<span>no ticket yet</span>`}<span>as of ${day(plan.date)}</span>${canStart(t) && chip(['start-now', 'Can start'])}</p>
    ${prose(t.outcome)}${t.question && html`<div class="callout"><p><b>The question:</b> ${rich(t.question)}</p></div>`}${t.held && html`<div class="callout on-hold"><p><b class="held">Held until:</b> ${rich(t.held)}</p></div>`}
    ${t.person && html`<h3>Waits for a person</h3>${prose(t.person)}`}${canStart(t) && html`<h3>Start it with</h3>`}${next(t)}
    ${idle && html`<h3>What to run</h3><p>Nothing yet.${blockers(t).length > 0 && html` It waits for ${refLinks(blockers(t).map(need => need.id))}.`}</p>`}
    ${base.length ? cards('Builds on', base, startable(t) && html`${code(t)} can start now, before ${names(base)} is done.`) : !done(t) && cards('Blocked by', blockers(t))}
    ${cards('Next layer', layer, html`${names(layer)} ${layer.length > 1 ? 'build' : 'builds'} on it${layer.every(startable) && ' and can start now'}.`)}${cards('Blocks', waits)}
    ${cards('Came before it', needed(t).filter(done))}${cards('Comes after it', later)}${place.length > 0 && html`<h3>The order</h3><ul>${place.map(line => html`<li>${line}</li>`)}</ul>`}
    ${links.length > 0 && html`<h3>Links</h3><ul>${links.map(one => html`<li>${one}</li>`)}</ul>`}`;
}

/* Names only what this drawing holds. A line is drawn here by the same styles as on the map. */
const LINES = [['stack', 'Stack'], ['critical', 'Critical path'], ['critical waits', 'Critical path, waits for an answer'], ['waits', 'Waits for an answer'], ['', 'Waits for it'], ['after', 'After done work']];
function legend({ nodes: drawn, edges: lines }) {
  const found = drawn.map(n => item(n.id)).filter(Boolean);
  const stripe = (tone, text) => drawn.some(n => n.color === `var(--${tone})`) && html`<span><i class="key bar" style="--c:var(--${tone})"></i>${text}</span>`;
  const line = (look, text) => {
    const [one] = lines.filter(e => e.cls === look), path = (cls, tone) => html`<path class="${cls}" style="--c:${tone}" d="M1,8H29"/>`;
    return one && html`<span><svg class="key" width="30" height="16" aria-hidden="true">${path(look, one.color)}${look === 'stack' && path('', 'var(--join)')}</svg>${text}</span>`;
  };
  return html`${stripe('ok', 'Done')}${stripe('accent', 'Active')}${stripe('join', 'Not active yet')}${stripe('held', 'Held')}
    ${Object.keys(GLYPH).map(kind => [kind, found.filter(t => t.kind === kind)]).filter(([, some]) => some.length).map(([kind, some]) => html`<span>${kind === 'outside' && html`<i class="key bar" style="--c:var(--outside)"></i>`}${icon(kind, some.every(pencilled))}${KINDS[kind]}</span>`)}${found.some(pencilled) && html`<span><i class="key box"></i>Not cut yet: no ticket</span>`}
    ${LINES.map(([look, text]) => line(look, text))}`;
}

/* ---- what a click does ---- */

let clearing;
/* Seen as well as heard, and gone after a while. */
function say(text) {
  clearTimeout(clearing);
  tell(text, true);
  clearing = setTimeout(() => { if ($('news').textContent === text) tell(''); }, 4000);
}

/* A drawing that is equal is not written again, so a fold that the reader closed is opened by hand. */
function unfold() {
  const box = document.querySelector('#view [data-fold="done"]');
  S.folds.done = true;
  if (box) box.open = true;
}

const ACTIONS = {
  async copy(text, button) {
    try { await navigator.clipboard.writeText(text); say('Copied'); } catch {
      getSelection().selectAllChildren(button.previousElementSibling);
      say('This browser does not let the page copy. The command is selected: copy it from there.');
    }
  },
  list(id) {
    if (id === 'list-done') unfold();
    goToTab('tasks');
    $(id).scrollIntoView();
    $(id).focus({ preventScroll: true });
  },
};

const title = ({ id, title: name }) => `${id} ${name}: plan`;
Object.assign(page, {
  VIEWS, ACTIONS, GLYPH, items: () => items, label: nameOf, missing: 'is not in this plan.',
  refs: { get link() { return idPattern; }, address: /./, key, plain: text => html`<span class="whole">${text}</span>` },
  keepsPlace: true,
  home: t => done(t) || t.kind === 'outside' && !drawnOutside().includes(t) ? 'tasks' : 'map',
  tabs: () => [['start', 'Start here'], ['map', 'Map'], ['tasks', 'Tasks', tasks.length]],
  hollow: pencilled, parent: id => id, legend, panel, rail: () => '', quiet: () => false,
  opening(id) { if (done(item(id))) unfold(); },
  top: () => ({ title: title(plan.epic), sub: `As of ${day(plan.date)}` }),
});

/* No plan.js, or one that is no script, leaves PLAN undeclared. */
function given() { try { return PLAN; } catch { return {}; } }

const from = given(), epic = from?.epic;
try {
  if (epic && !from.tasks) {
    document.title = title(epic);
    message(title(epic), html`The plan is in the tracker: ${link(epic.url, epic.id)}. A picture of it comes here with the next checkpoint.`);
  } else {
    take(from);
    refresh();
  }
} catch {
  message('This plan cannot be shown', html`The file with the plan is missing or broken. The plan itself is in the tracker${epic?.url && html`: ${link(epic.url, epic.id)}`}.`);
}
})();
