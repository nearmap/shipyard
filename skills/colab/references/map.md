# The map

One drawing inside the doc, above the first question. It shows what depends on what, so a person can see the room before reading it. The text is the record: where the two differ, change the map.

## What it shows

- It opens on every question, its answers, and the epics that rest on them.
- Selecting a question or an answer swaps the epics for the facts and axioms behind it. A dashed red line counts against.
- Each box shows its reference, title and state. An answer to look at again says so.
- Words, steps, later items and removed items are not drawn.

## Rows

Two inline lists feed it. Keep every value a plain string: with a list as a value, the doc server rewrites the code.

- `items`: one for each question, answer, fact, axiom and epic. `id`, `kind`, `state`, `q` (an answer's question, else empty), `again` (`yes` or empty), `label` (the title, shortened to about 28 characters).
- `links`: one for each reference in a For, Against or Rests on field. `from` is the item relied on, `to` the item relying on it, `how` is `for`, `against` or `rests on`.

Change the rows in the same batch as the text. Edit only the rows that differ; send the whole drawing again only when its code changes. After drawing it, or changing its code, take a screenshot with the doc server's read tool and give the saved file to `sy:img-inspector`: an accepted write does not prove that it draws.

## Code

Read the doc server's own guide on diagrams first: it wins over this code where they differ. Links inside the drawing must be written out in full, so it has none; people open an item from the text.

```jsx
export default () => {
  const [on, setOn] = useState('');
  return <claude.Visualize data-claude-component='room-map' sources={{
    items: {kind: 'data', data: [
      {"id": "Q1", "kind": "question", "state": "agreed", "q": "", "again": "", "label": "Where the hours live"},
      {"id": "Q1a", "kind": "answer", "state": "agreed", "q": "Q1", "again": "", "label": "One shared calendar"},
      {"id": "Q1b", "kind": "answer", "state": "set aside", "q": "Q1", "again": "", "label": "A form each branch fills in"},
      {"id": "Q2", "kind": "question", "state": "open", "q": "", "again": "", "label": "Who fixes a wrong hour"},
      {"id": "F1", "kind": "fact", "state": "checked", "q": "", "again": "", "label": "All six use the calendar"},
      {"id": "F2", "kind": "fact", "state": "to find", "q": "", "again": "", "label": "Two change hours weekly"},
      {"id": "A1", "kind": "axiom", "state": "held", "q": "", "again": "", "label": "Hours are typed once"},
      {"id": "E1", "kind": "epic", "state": "ready", "q": "", "again": "", "label": "The site shows live hours"}
    ]},
    links: {kind: 'data', data: [
      {"from": "F1", "to": "Q1a", "how": "for"},
      {"from": "A1", "to": "Q1a", "how": "for"},
      {"from": "F2", "to": "Q1a", "how": "against"},
      {"from": "F2", "to": "Q1b", "how": "for"},
      {"from": "A1", "to": "Q1b", "how": "against"},
      {"from": "Q1a", "to": "E1", "how": "rests on"}
    ]}
  }}>{({items, links, datum}) => {
    const of = kind => items.filter(r => r.kind === kind);
    const questions = of('question');
    const answers = questions.flatMap(q => of('answer').filter(a => a.q === q.id));
    const sel = items.find(r => r.id === on);
    const mine = !sel ? [] : sel.kind === 'question' ? answers.filter(a => a.q === sel.id).map(a => a.id) : sel.kind === 'answer' ? [sel.id] : [];
    const behind = links.filter(l => mine.includes(l.to) && l.how !== 'rests on');
    const right = mine.length ? items.filter(r => behind.some(l => l.from === r.id)) : of('epic');
    const lines = mine.length ? behind : links.filter(l => l.how === 'rests on');
    const rowOf = {};
    let rows = 0;
    questions.forEach(q => { const own = answers.filter(a => a.q === q.id); rowOf[q.id] = rows; own.forEach((a, i) => { rowOf[a.id] = rows + i; }); rows += Math.max(1, own.length); });
    right.forEach((r, i) => { rowOf[r.id] = i; });
    const X = r => r.kind === 'question' ? 12 : r.kind === 'answer' ? 246 : 556;
    const Y = r => 70 + rowOf[r.id] * 54;
    const W = 192;
    const picks = r => r.kind !== 'fact' && r.kind !== 'axiom';
    const near = new Set(sel ? [sel.id, sel.q, ...mine, ...right.filter(() => mine.length).map(r => r.id), ...(sel.kind === 'epic' ? links.filter(l => l.to === sel.id).flatMap(l => [l.from, (items.find(r => r.id === l.from) || {}).q]) : [])] : []);
    const lit = r => !sel || near.has(r.id);
    const at = id => [...answers, ...right].find(r => r.id === id);
    const ends = lines.map(l => mine.length ? [l.to, l.from, l] : [l.from, l.to, l]).filter(([a, b]) => at(a) && at(b));
    const spread = (id, side, other) => { const all = ends.filter(e => e[side] === id).map(e => e[1 - side]).sort((m, n) => rowOf[m] - rowOf[n]); return 22 + (all.indexOf(other) - (all.length - 1) / 2) * 9; };
    const height = 84 + 54 * Math.max(rows, right.length);
    return <svg viewBox={`0 0 760 ${height}`} role='img' aria-label='Questions, answers and what rests on them' fontSize='12'>
      <text data-claude-text-id='title' x='12' y='22' fontSize='16' fontWeight='600' fill='var(--cds-text-primary)'>What rests on what</text>
      <text data-claude-text-id='hint' x='12' y='42' fill='var(--cds-text-secondary)'>Select a question, answer or epic to see what it rests on, and again to go back. Dashed red counts against. A blue border means agreed.</text>
      <text data-claude-text-id='c1' x='12' y='62' fill='var(--cds-text-secondary)'>Questions</text>
      <text data-claude-text-id='c2' x='246' y='62' fill='var(--cds-text-secondary)'>Answers</text>
      <text data-claude-text-id='c3' x='556' y='62' fill='var(--cds-text-secondary)'>{mine.length ? 'Facts and axioms behind it' : 'Epics'}</text>
      <g data-claude-anchor='lines' fill='none'>
        {answers.map(a => { const q = questions.find(r => r.id === a.q); return <path key={a.id} d={`M${X(q) + W} ${Y(q) + 22} L${X(a)} ${Y(a) + 22}`} stroke='var(--cds-chart-axis)' strokeWidth='1.5' strokeOpacity={lit(a) && lit(q) ? 0.9 : 0.15} />; })}
        {ends.map(([from, to, l]) => <path key={`${from}-${to}-${l.how}`} d={`M${X(at(from)) + W} ${Y(at(from)) + spread(from, 0, to)} L${X(at(to))} ${Y(at(to)) + spread(to, 1, from)}`} stroke={l.how === 'against' ? 'var(--cds-chart-status-critical)' : 'var(--cds-chart-axis)'} strokeDasharray={l.how === 'against' ? '4 3' : '0'} strokeWidth='1.5' strokeOpacity={lit(at(from)) && lit(at(to)) ? 0.9 : 0.15}><title>{`${l.from} ${l.how} ${l.to}`}</title></path>)}
      </g>
      {[...questions, ...answers, ...right].map(r => <g key={r.id} data-claude-anchor={`item-${r.id.toLowerCase()}`} opacity={lit(r) ? 1 : 0.3} style={{cursor: picks(r) ? 'pointer' : 'default'}} onClick={() => { if (picks(r)) setOn(on === r.id ? '' : r.id); }}>
        <rect x={X(r)} y={Y(r)} width={W} height='44' rx='7' fill='var(--cds-surface-1)' stroke={r.again === 'yes' ? 'var(--cds-chart-status-critical)' : r.state === 'agreed' || on === r.id ? 'var(--cds-chart-categorical-1)' : 'var(--cds-chart-axis)'} strokeWidth={on === r.id ? 2.5 : 1.2} {...datum(r)}><title>{`${r.id}: ${r.label} (${r.state})`}</title></rect>
        <text x={X(r) + 10} y={Y(r) + 18} fontWeight='600' fill='var(--cds-text-primary)'>{r.id}</text>
        <text x={X(r) + W - 10} y={Y(r) + 18} textAnchor='end' fontSize='11' fill='var(--cds-text-secondary)'>{r.again === 'yes' ? 'look again' : r.state}</text>
        <text x={X(r) + 10} y={Y(r) + 35} fill='var(--cds-text-primary)'>{r.label}</text>
      </g>)}
    </svg>;
  }}</claude.Visualize>;
};
```
