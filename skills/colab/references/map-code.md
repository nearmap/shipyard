# The map's code

Read the doc server's own guide on diagrams first: it wins over this code where they differ. Links inside the drawing must be written out in full, so it has none; people open an item from the text.

```jsx
export default () => {
  const [on, setOn] = useState('');
  return <claude.Visualize data-claude-component='room-map' sources={{
    items: {kind: 'data', data: [
      {"id": "Q1", "kind": "question", "state": "agreed", "again": "", "label": "Where the hours live"},
      {"id": "Q1a", "kind": "answer", "state": "agreed", "again": "", "label": "One shared calendar"},
      {"id": "Q1b", "kind": "answer", "state": "set aside", "again": "", "label": "A form each branch fills in"},
      {"id": "Q2", "kind": "question", "state": "open", "again": "", "label": "Who fixes a wrong hour"},
      {"id": "Q3", "kind": "question", "state": "agreed", "again": "", "label": "Who keeps the holidays"},
      {"id": "Q3a", "kind": "answer", "state": "decided", "again": "", "label": "The main branch keeps it"},
      {"id": "F1", "kind": "fact", "state": "checked", "again": "", "label": "All six use the calendar"},
      {"id": "F2", "kind": "fact", "state": "to find", "again": "", "label": "Two change hours weekly"},
      {"id": "A1", "kind": "axiom", "state": "held", "again": "", "label": "Hours are typed once"},
      {"id": "E1", "kind": "epic", "state": "ready", "again": "", "label": "The site shows live hours"}
    ]},
    links: {kind: 'data', data: [
      {"from": "F1", "to": "Q1a", "how": "for"},
      {"from": "A1", "to": "Q1a", "how": "for"},
      {"from": "F2", "to": "Q1a", "how": "against"},
      {"from": "F2", "to": "Q1b", "how": "for"},
      {"from": "A1", "to": "Q1b", "how": "against"},
      {"from": "F1", "to": "Q3a", "how": "for"},
      {"from": "Q1a", "to": "E1", "how": "rests on"}
    ]}
  }}>{({items, links, datum}) => {
    const of = kind => items.filter(r => r.kind === kind);
    const questionOf = id => id.replace(/[a-z]+$/, '');
    const questions = of('question');
    const answers = questions.flatMap(q => of('answer').filter(a => questionOf(a.id) === q.id));
    const sel = items.find(r => r.id === on);
    const mine = !sel || sel.kind === 'epic' ? [] : answers.filter(a => a.id === on || questionOf(a.id) === on).map(a => a.id);
    const right = mine.length ? items.filter(r => links.some(l => l.from === r.id && l.how !== 'rests on' && mine.includes(l.to))) : of('epic');
    const place = [];
    let rows = 0;
    questions.forEach(q => { const own = answers.filter(a => questionOf(a.id) === q.id); place.push({id: q.id, row: rows}); own.forEach((a, i) => { place.push({id: a.id, row: rows + i}); }); rows += Math.max(1, own.length); });
    const rowOf = id => (place.find(p => p.id === id) || {row: 0}).row;
    const first = mine.length ? Math.max(0, Math.min(rowOf(on), rows - right.length)) : 0;
    right.forEach((r, i) => { place.push({id: r.id, row: first + i}); });
    const X = r => r.kind === 'question' ? 12 : r.kind === 'answer' ? 246 : 556;
    const Y = r => 70 + rowOf(r.id) * 54;
    const W = 192;
    const cut = t => t.length > 28 ? `${t.slice(0, 27)}…` : t;
    const picks = r => r.kind !== 'fact' && r.kind !== 'axiom';
    const at = id => [...answers, ...right].find(r => r.id === id);
    const lines = links.filter((l, i) => links.findIndex(m => m.from === l.from && m.to === l.to && m.how === l.how) === i)
      .filter(l => mine.length ? mine.includes(l.to) && l.how !== 'rests on' : l.how === 'rests on')
      .map(l => ({l, a: at(mine.length ? l.to : l.from), b: at(mine.length ? l.from : l.to)})).filter(e => e.a && e.b);
    const side = (m, left) => left ? m.a : m.b;
    const end = (e, left) => { const all = lines.filter(m => side(m, left) === side(e, left)).sort((m, n) => rowOf(side(m, !left).id) - rowOf(side(n, !left).id)); return Y(side(e, left)) + 22 + (all.indexOf(e) - (all.length - 1) / 2) * Math.min(9, 36 / Math.max(1, all.length - 1)); };
    const rest = links.filter(l => l.to === on).map(l => l.from);
    const near = !sel ? [] : [on, questionOf(on), ...mine, ...rest, ...rest.map(id => questionOf(id)), ...(mine.length ? right.map(r => r.id) : [])];
    const lit = r => !sel || near.includes(r.id);
    const height = 84 + 54 * Math.max(rows, right.length);
    return <svg viewBox={`0 0 760 ${height}`} role='img' aria-label='Questions, answers and what rests on them' fontSize='12'>
      <text data-claude-text-id='title' x='12' y='22' fontSize='16' fontWeight='600' fill='var(--cds-text-primary)'>What rests on what</text>
      <text data-claude-text-id='hint' x='12' y='42' fill='var(--cds-text-secondary)'>Select a box to see what it rests on, and again to go back. Dashed red: against. Blue: agreed or decided. Red: look again.</text>
      <text data-claude-text-id='c1' x='12' y='62' fill='var(--cds-text-secondary)'>Questions</text>
      <text data-claude-text-id='c2' x='246' y='62' fill='var(--cds-text-secondary)'>Answers</text>
      {mine.length ? <text data-claude-text-id='c3-facts' x='556' y='62' fill='var(--cds-text-secondary)'>Facts and axioms behind it</text> : <text data-claude-text-id='c3-epics' x='556' y='62' fill='var(--cds-text-secondary)'>Epics</text>}
      <g data-claude-anchor='lines' fill='none'>
        {answers.map(a => { const q = questions.find(r => r.id === questionOf(a.id)); return <path key={a.id} d={`M${X(q) + W} ${Y(q) + 22} L${X(a)} ${Y(a) + 22}`} stroke='var(--cds-chart-axis)' strokeWidth='1.5' strokeOpacity={lit(a) && lit(q) ? 0.9 : 0.15} />; })}
        {lines.map(e => <path key={`${e.l.from}-${e.l.to}-${e.l.how}`} d={`M${X(e.a) + W} ${end(e, true)} L${X(e.b)} ${end(e, false)}`} stroke={e.l.how === 'against' ? 'var(--cds-chart-status-critical)' : 'var(--cds-chart-axis)'} strokeDasharray={e.l.how === 'against' ? '4 3' : '0'} strokeWidth='1.5' strokeOpacity={lit(e.a) && lit(e.b) ? 0.9 : 0.15}><title>{e.l.how === 'rests on' ? `${e.l.to} rests on ${e.l.from}` : `${e.l.from} counts ${e.l.how} ${e.l.to}`}</title></path>)}
      </g>
      {[...questions, ...answers, ...right].map(r => <g key={r.id} data-claude-anchor={`item-${r.id.toLowerCase()}`} opacity={lit(r) ? 1 : 0.3} style={{cursor: picks(r) ? 'pointer' : 'default'}} onClick={() => { if (picks(r)) setOn(on === r.id ? '' : r.id); }}>
        <rect x={X(r)} y={Y(r)} width={W} height='44' rx='7' fill='var(--cds-surface-1)' stroke={r.again === 'yes' && r.state !== 'set aside' ? 'var(--cds-chart-status-critical)' : ['agreed', 'decided'].includes(r.state) ? 'var(--cds-chart-categorical-1)' : 'var(--cds-chart-axis)'} strokeWidth={on === r.id ? 3 : 1.2} {...datum(r)}><title>{`${r.id}: ${r.label} (${r.state})`}</title></rect>
        <text x={X(r) + 10} y={Y(r) + 18} fontWeight='600' fill='var(--cds-text-primary)'>{r.id}</text>
        <text x={X(r) + W - 10} y={Y(r) + 18} textAnchor='end' fontSize='11' fill='var(--cds-text-secondary)'>{r.again === 'yes' && r.state !== 'set aside' ? 'look again' : r.state}</text>
        <text x={X(r) + 10} y={Y(r) + 35} fill='var(--cds-text-primary)'>{cut(r.label)}</text>
      </g>)}
    </svg>;
  }}</claude.Visualize>;
};
```
