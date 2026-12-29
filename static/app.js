'use strict';
const PLACES = { fridge: 'Fridge', freezer: 'Freezer', pantry: 'Pantry' };
const ICONS = {
  fridge: 'M6 3h12v18H6zM6 10h12M9 6v1.500M9 13v3', freezer: 'M12 3v18M4.200 7.500l15.600 9M19.800 7.500l-15.600 9M9.500 4.500L12 7l2.500-2.500M9.500 19.500L12 17l2.500 2.500',
  pantry: 'M8 3h8v4H8zM7 7h10l1 3v11H6V10zM6 13h12', bag: 'M5 8h14l-1 13H6zM9 10V6a3 3 0 0 1 6 0v4', plus: 'M12 5v14M5 12h14', x: 'M5 5l14 14M19 5L5 19', week: 'M4 6h16v14H4zM4 10h16M8 3v4M16 3v4', log: 'M4 12a8 8 0 1 0 2.5-5.8L4 8.5M4 4v4.5h4.5M12 8v4.5l3 2',
};
const app = document.getElementById('app');
const ui = { paste: '', delivery: null, data: null, place: 'fridge', sheet: null, toast: null, error: '', q: '', own: '', hits: [], draft: null, bought: null, busy: false, saved: '', ticks: [], ticked: {}, failed: {}, meals: [], week: null, days: null, start: '', lang: localStorage.getItem('lang') || 'de', addPlace: localStorage.getItem('addPlace') };

const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
const svg = (icon, size = 24) => `<svg width="${size}" height="${size}" viewBox="0 0 24 24" aria-hidden="true"><path d="${ICONS[icon]}"></path></svg>`;
const btn = (act, label, cls = 'btn', extra = '') => `<button class="${cls}" data-act="${act}" ${extra}${ui.busy ? ' disabled' : ''}>${label}</button>`;
const nice = (iso) => new Date(iso + 'T12:00:00').toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: new Date(iso) - Date.now() > 330 * 864e5 ? 'numeric' : undefined });
const first = (e) => (ui.lang === 'de' && e.de) || e.food;
const second = (e) => { const other = ui.lang === 'de' ? e.food : e.de; return other && other.toLowerCase() !== first(e).toLowerCase() ? other : ''; };
const title = (e) => `<b>${esc(first(e))}</b>${second(e) ? `<i>${esc(second(e))}</i>` : ''}`;
const langBtn = () => btn('lang', ui.lang.toUpperCase(), 'tool', `aria-label="Names in ${ui.lang === 'de' ? 'German' : 'English'} first. Switch"`);
const num = (n) => String(Math.round(n * 100) / 100);
const amount = (e) => {
  const text = e.unit === 'g' && e.amount >= 1000 ? `${num(e.amount / 1000)} kg` : e.unit === 'ml' && e.amount >= 1000 ? `${num(e.amount / 1000)} l`
    : `${num(e.amount)} ${e.unit === 'piece' && e.amount > 1 ? 'pieces' : e.unit === 'package' && e.amount > 1 ? 'packages' : e.unit || ''}`;
  return (e.guessed ? 'about ' : '') + text.trim();
};
const when = (e) => {
  if (e.days === null) return 'no date';
  const about = e.estimated ? 'about ' : '';
  if (e.days < 0) return 'past its date';
  if (e.days === 0) return 'use today';
  return e.days <= 14 ? `${about}${e.days} day${e.days === 1 ? '' : 's'} left` : `until ${about}${nice(e.date)}`;
};

function row(e) {
  const fill = e.basic ? { have: 100, low: 25, out: 0 }[e.state] : Math.min(100, 100 * e.amount / (e.full || 1));
  const label = e.saving ? '<span>Saving…</span>' : e.basic
    ? `<span>${{ have: '', low: 'Running low', out: 'Out' }[e.state]}</span>`
    : `<span>${esc(amount(e))}, </span><span class="${e.days !== null && e.days <= 3 ? 'soon' : ''}">${esc(when(e))}</span>`;
  const on = `data-id="${e.id}" aria-label`;
  const act = (a, text) => btn(a, text, 'act', `${on}="${esc(text + ': ' + first(e))}"`);
  const set = (a, text) => btn(a, text, 'act' + (e.state === a ? ' sel' : ''), `data-id="${e.id}" aria-pressed="${e.state === a}"`);
  const acts = e.basic ? set('have', 'Have it') + set('low', 'Low') + set('out', 'Out')
    : act('used', 'Used up') + act('half', 'Half left') + act('move', e.place === 'freezer' ? 'To fridge' : 'To freezer');
  const html = `<div class="row"><div class="level" style="width:${fill}%"></div>${btn('open', `${title(e)}${label}`, 'food', `data-id="${e.id}"`)}<div class="acts">${acts}</div></div>`;
  return e.id < 0 ? html.replaceAll('<button ', '<button disabled ') : html;
}

function column(place) {
  const mine = ui.data.entries.filter((e) => e.place === place);
  const rows = mine.filter((e) => !e.basic).sort((a, b) => (a.days ?? 99999) - (b.days ?? 99999) || first(a).localeCompare(first(b)));
  const basics = mine.filter((e) => e.basic).sort((a, b) => first(a).localeCompare(first(b)));
  const past = rows.filter((e) => e.days !== null && e.days < 0);
  const rest = rows.filter((e) => !past.includes(e));
  const soon = rest.filter((e) => e.days !== null && e.days <= 3).length;
  const ask = past.map((e) => `<div class="ask"><b>Is the ${esc(first(e))} still good?</b><p>${esc(amount(e))}. Best before ${e.estimated ? 'about ' : ''}${nice(e.date)}.</p>
    <div class="two">${btn('toss', 'Throw away', 'btn', `data-id="${e.id}"`)}${btn('good', 'Still good', 'btn main', `data-id="${e.id}"`)}</div></div>`).join('');
  return `<section class="col ${place}${ui.place === place ? ' on' : ''}" aria-label="${PLACES[place]}">
    <div class="head"><div><h2>${PLACES[place]}</h2><p>${soon ? soon + ' to use soon' : past.length ? past.length + ' to check' : 'Nothing urgent'}</p></div>
      <div class="tools">${langBtn()}${btn('log', svg('log'), 'tool', 'aria-label="Recent changes"')}</div></div>
    <div class="list" data-scroll="${place}">${ask}${rest.map(row).join('')}
      ${rows.length ? '' : '<div class="empty">Nothing here with an amount. Tap Add to put something in.</div>'}
      ${basics.length ? '<h3>Basics, no amounts needed</h3>' + basics.map(row).join('') : ''}
      ${place === 'pantry' ? `<p class="athome">Always counted as at home: ${esc(ui.data.staples.map(first).join(', '))}.</p>${btn('basics', 'Tick basics', 'btn wide')}` : ''}
    </div></section>`;
}

const toast = (cls) => !ui.toast ? '' : `<div class="toast ${cls}"><p>${esc(ui.toast.text)}</p>
  ${ui.sheet === 'add' && ui.toast.entry ? btn('change', 'Change', '') : ''}${ui.toast.log ? btn('undo', 'Undo', '', `data-log="${ui.toast.log}"`) : ''}${btn('dismiss', svg('x', 20), 'x', 'aria-label="Dismiss"')}</div>`;
const sheet = (label, close, body, tall = '') => `<div class="shade"><div class="sheet ${tall}" data-scroll="sheet:${label}" role="dialog" aria-modal="true" aria-label="${label}">
  <header><h2>${label}</h2>${btn('close', close)}</header>${ui.error ? `<div class="ask" role="alert">${esc(ui.error)}</div>` : ''}${body}</div></div>`;

function hitList() {
  const to = ui.addPlace; // the usual shelf life says nothing about the freezer
  const hits = ui.hits.map((h, i) => btn('add', `<span>${title(h)}</span><small>${h.basic ? 'Basic' : esc(`${amount(h)}${h.days && to !== 'freezer' ? ', ' + h.days + ' days' : ''}`)}</small><div class="dot">${svg(to)}</div>`, `hit ${to}`, `data-hit="${i}"`)).join('');
  const q = ui.q.trim();
  const fresh = q && !ui.hits.some((h) => [h.food, h.de].some((n) => n && n.toLowerCase() === q.toLowerCase()));
  return `<div class="lab">${!q ? 'Bought often' : hits ? 'Tap to add' : 'Not known yet'}</div>${hits}${fresh ? btn('new', `Add “${esc(q)}” as a new food`, 'btn wide') : ''}`;
}

function editSheet() {
  const d = ui.draft;
  const seg = (field, value, text) => btn('set', text, 'btn' + (d[field] === value ? ' sel' : ''), `data-field="${field}" data-value="${value}" aria-pressed="${d[field] === value}"`);
  const units = [...new Set([...ui.data.units, d.unit].filter(Boolean))];
  return sheet(esc(first(d)), 'Cancel', `<div class="lab">Place</div><div class="seg">${Object.entries(PLACES).map(([k, v]) => seg('place', k, v)).join('')}</div>
    <div class="lab">Keep track of</div><div class="seg">${seg('basic', false, 'Amount and date')}${seg('basic', true, 'Have, low or out')}</div>
    ${d.basic ? '' : `<div class="two"><div><label for="amount">Amount</label><input id="amount" data-field="amount" type="number" inputmode="decimal" min="0" step="any" value="${esc(d.amount)}"></div>
      <div><label for="unit">Unit</label><select id="unit" data-field="unit">${units.map((u) => `<option${u === d.unit ? ' selected' : ''}>${esc(u)}</option>`).join('')}</select></div></div>
      <label for="best-before">Best before (optional)</label><input id="best-before" data-field="expires" type="date" value="${esc(d.expires)}">`}
    <div class="two"><div><label for="de">German name</label><input id="de" data-field="de" value="${esc(d.de)}"></div>
      <div><label for="en">English name</label><input id="en" data-field="en" value="${esc(d.en)}"></div></div>
    ${btn('save', 'Save', 'btn main wide', 'style="margin-top:20px"')}`);
}

const DAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];
const food = (f) => esc(first(f));
const day = (iso) => new Date(iso + 'T12:00:00').toLocaleDateString('en-GB', { weekday: 'short', day: 'numeric', month: 'short' });

function stockCheck() {
  const rank = (e) => (e.days !== null && e.days < 0 ? 0 : e.days !== null && e.days <= 3 ? 1 : e.guessed ? 2 : 3);
  const look = ui.data.entries.filter((e) => !e.basic && rank(e) < 3).sort((a, b) => rank(a) - rank(b) || (a.days ?? 99999) - (b.days ?? 99999)).slice(0, 5);
  return look.length ? `<div class="check"><b>Quick stock check first?</b><p>Still there, in this amount: ${look.map(food).join(', ')}?</p>${btn('close', 'Check stock')}</div>` : '';
}

const picture = (m) => (m.picture ? `<img src="${esc(m.picture)}" alt="" loading="lazy">` : '');

function mealCard(m, i) {
  const list = (label, items) => (items.length ? `<p><em>${label}</em> ${items.join(', ')}</p>` : '');
  const tag = (mark, text) => btn('mark', text, 'btn' + (m.mark === mark ? ' sel' : ''), `data-i="${i}" data-value="${mark}" aria-pressed="${m.mark === mark}"`);
  return `<div class="meal">${picture(m)}<small>${day(m.date)}, ${m.meal}${m.cooked ? ', cooked' : m.hand ? ', entered by hand' : ''}${m.new && m.recipe ? ', not saved' : ''}</small>
    <b>${esc(m.name)}</b>${m.minutes ? `<small>${m.minutes} min</small>` : ''}
    ${list('Uses', m.uses.map(food))}${list('Side', m.side.map((f) => `${food(f)} ${f.grams} g${f.dish ? ' ' + esc(f.dish) : ''}`))}${list('Buy', m.buy.map(food))}
    <div class="marks">${m.hand ? '' : btn('swap', 'Swap', 'btn', `data-i="${i}" aria-label="Swap ${esc(m.name)}"`)}${m.recipe ? tag('yes', 'Would cook') + tag('no', 'Would not') : ''}</div></div>`;
}

function weekSheet() {
  const w = ui.week;
  if (!w) return sheet('Plan the week', 'Close', '<p role="status">Loading…</p>', 'tall');
  const pick = (kind) => `<div class="lab">${kind === 'lunch' ? 'Lunches' : 'Dinners'}</div><div class="days">${DAYS.map((d) => btn('day', d, 'btn' + (ui.days[kind].includes(d) ? ' sel' : ''), `data-field="${kind}" data-value="${d}" aria-pressed="${ui.days[kind].includes(d)}"`)).join('')}</div>`;
  const shop = w.shopping.map((f) => `<li>${food(f)} ${esc(f.amount)}</li>`).join('');
  return sheet('Plan the week', 'Close', `${btn('openWeek', 'Back to the week', 'btn wide')}${w.draft ? '' : stockCheck()}
    <label for="start">From</label><input id="start" type="date" value="${esc(ui.start)}">${pick('dinner')}${pick('lunch')}
    ${btn('plan', ui.busy ? 'Working…' : w.draft ? 'Plan again' : 'Plan these meals', 'btn wide' + (w.draft ? '' : ' main'), 'style="margin-top:14px"')}
    ${w.plan.map(mealCard).join('') || '<p>Nothing planned for this week yet.</p>'}
    ${shop ? `<div class="lab">To buy</div><ul class="shop">${shop}</ul>` : ''}
    ${!w.draft && w.plan.length ? `${toast('')}${btn('shopping', 'Update shopping list', 'btn main wide', 'style="margin-top:14px"')}` : ''}
    ${w.draft ? `<div class="two save">${btn('discard', 'Discard')}${btn('saveWeek', 'Save to Tandoor', 'btn main')}</div>` : ''}`, 'tall');
}

// Planning reads every recipe, so it takes a few seconds; the buttons stay off meanwhile.
async function week(path, body) {
  if (ui.busy) return;
  ui.busy = true; ui.error = ''; render();
  try {
    const w = await call(path, body);
    ui.week = w; ui.start = w.start;
    if (!ui.days) ui.days = w.meals;
  } catch (e) {
    ui.error = e.message;
    try { ui.week = await call('/api/week?start=' + ui.start); } catch { /* the message above stands */ }
  }
  ui.busy = false; render();
}

function todayCards() {
  return ui.meals.map((m) => `<div class="today">${picture(m)}<span><b>${esc(m.name)}</b><small>${m.cooked ? 'Cooked today' : m.pending ? 'Saving was interrupted' : 'Planned today, ' + esc(m.type.toLowerCase())}</small></span>
    ${!m.cooked ? btn('cook', m.pending ? 'Finish' : 'Cooked', 'btn main', `data-meal="${m.meal}"`) : m.log ? btn('undo', 'Undo', 'btn', `data-log="${m.log}"`) : ''}</div>`).join('');
}

function cookSheet() {
  const m = ui.meals.find((x) => x.meal === ui.draft.meal);
  if (!m || m.cooked) return '';
  const lines = m.lines.map((l) => {
    const small = [l.for ? 'instead of ' + l.for : '', l.recipe.length ? 'recipe: ' + l.recipe.join(' + ') : '', `${num(l.have)} ${l.unit || ''} in stock`].filter(Boolean).join(', ');
    return `<div class="use"><label for="use${l.id}">${title(l)}<small>${esc(small)}</small></label>
      <input id="use${l.id}" data-use="${l.id}" type="number" inputmode="decimal" min="0" max="${l.have}" step="any" value="${esc(ui.draft.amounts[l.id] ?? l.take)}"${m.pending ? ' disabled' : ''}><span>${esc(l.unit || '')}</span></div>`;
  }).join('');
  return sheet(esc(m.name), 'Cancel', `<div class="lab">Takes out of stock</div>${lines || '<p>Nothing from stock.</p>'}
    ${m.missing.length ? `<p>Not in stock: ${esc(m.missing.map(first).join(', '))}.</p>` : ''}
    ${btn('saveCook', m.pending ? 'Finish saving' : 'Save as cooked', 'btn main wide', 'style="margin-top:20px"')}
    ${m.pending ? btn('undo', 'Undo what was saved', 'btn wide', `data-log="${m.log}"`) : ''}`);
}

function awaySheet() {
  const items = ui.bought;
  if (!items) return sheet('Put away', 'Close', '<p role="status">Loading…</p>', 'tall');
  const places = (i, on) => Object.entries(PLACES).map(([k, v]) => `<option value="${k}"${k === on ? ' selected' : ''}>${v}</option>`).join('');
  const rows = items.map((f, i) => `<div class="away"><label class="tick"><input type="checkbox" data-away="${i}" data-key="on"${f.on ? ' checked' : ''}><span>${title(f)}</span></label>
    <div class="three">${f.basic ? '<span>Basic</span>' : `<input type="number" inputmode="decimal" min="0" step="any" aria-label="Amount of ${esc(first(f))}, ${esc(f.unit)}" data-away="${i}" data-key="amount" value="${esc(f.amount)}"><span>${esc(f.unit)}</span>`}
    <select aria-label="Place for ${esc(first(f))}" data-away="${i}" data-key="place">${places(i, f.place)}</select></div>
    ${f.basic ? '' : `<input type="date" aria-label="Best before, ${esc(first(f))}" data-away="${i}" data-key="expires" value="${esc(f.expires)}">`}</div>`).join('');
  return sheet('Put away', 'Close', `${toast('')}${rows || '<p>Nothing ticked. Tick what you bought on the shopping list in Tandoor or kitshn.</p>'}
    ${items.length ? `<div class="save">${btn('putAway', 'Put in stock', 'btn main wide')}</div>` : ''}`, 'tall');
}

async function openAway() {
  ui.sheet = 'away'; ui.bought = null; ui.error = ''; render();
  try { ui.bought = (await call('/api/bought')).map((i) => ({ ...i, on: true })); } catch (e) { ui.error = e.message; ui.bought = []; }
  if (ui.sheet === 'away') render();
}

// Paste a SoLaWi delivery: read the text, check every item, save all at once.
function deliverySheet() {
  const d = ui.delivery;
  if (!d) {
    return sheet('SoLaWi delivery', 'Cancel', `<label for="paste">Paste the delivery text</label><textarea id="paste" rows="8">${esc(ui.paste)}</textarea>
      ${btn('readDelivery', 'Read it', 'btn main wide', 'style="margin-top:14px"')}`, 'tall');
  }
  const opt = (value, text, sel) => `<option value="${esc(value)}"${value === sel ? ' selected' : ''}>${esc(text)}</option>`;
  const rows = d.items.map((x, i) => {
    const on = (key) => `data-item="${i}" data-key="${key}"`;
    const seg = (value, text) => btn('keep', text, 'btn' + (x.keep === value ? ' sel' : ''), `data-i="${i}" data-value="${value}" aria-pressed="${x.keep === value}"`);
    return `<div class="item" role="group" aria-label="${esc(x.text)}"><b>${esc(x.text)}</b>
      ${x.known ? '' : '<p>Not recognised. Add it as a new food (you can correct the name), or leave it out.</p>'}${x.either ? '<p>The text says “or”. Leave out what did not come.</p>' : ''}
      <div class="seg">${seg(true, 'Add')}${seg(false, 'Leave out')}</div>
      ${x.keep === false ? '' : `<input ${on('name')} aria-label="Food" value="${esc(x.name)}">
      <div class="trio"><input ${on('amount')} aria-label="Amount" type="number" inputmode="decimal" min="0" step="any" value="${esc(x.amount)}">
      <select ${on('unit')} aria-label="Unit">${[...new Set([...ui.data.units, x.unit])].map((u) => opt(u, u, x.unit)).join('')}</select>
      <select ${on('place')} aria-label="Place">${d.places.map((p) => opt(p, PLACES[p], x.place)).join('')}</select></div>
      ${x.guessed ? '<small>The amount is a guess.</small>' : ''}`}</div>`;
  }).join('');
  const open = d.items.filter((x) => x.keep === null).length;
  const count = d.items.filter((x) => x.keep).length;
  return sheet('Check the delivery', 'Cancel', `${rows}<div class="save">${btn('saveDelivery', open ? `Decide ${open} more` : `Add ${count} to stock`, 'btn main wide', open || !count ? 'data-off' : '')}</div>`, 'tall');
}

// Ticked items stay where they are, so the list does not jump under the finger.
const unticked = (name) => ui.data.basics.some((b) => b.food === name);
function tickRow(n) {
  const on = !unticked(n.food);
  const note = !on ? (ui.failed['tick:' + n.food] ? 'Not saved. Tap again' : 'Add') : queue.has('tick:' + n.food) ? '✓ Saving…' : '✓ Ticked';
  return btn('tick', `<span>${title(n)}</span><small>${note}</small>`, 'hit' + (on ? ' ticked' : ''), `data-name="${esc(n.food)}" aria-pressed="${on}"`);
}

function sheets() {
  if (ui.sheet === 'delivery') return deliverySheet();
  if (ui.sheet === 'away') return awaySheet();
  if (ui.sheet === 'week') return gridView();
  if (ui.sheet === 'plan') return weekSheet();
  if (ui.sheet === 'cook') return cookSheet();
  if (ui.sheet === 'add') return sheet('Add food', 'Done', `<input id="search" type="text" autocomplete="off" aria-label="Food name" placeholder="Type the first letters" value="${esc(ui.q)}"><div class="lab" id="to">Add to</div><div class="seg" role="group" aria-labelledby="to">${Object.entries(PLACES).map(([k, v]) => btn('addPlace', v, 'btn' + (ui.addPlace === k ? ' sel' : ''), `data-place="${k}" aria-pressed="${ui.addPlace === k}"`)).join('')}</div>${btn('openDelivery', 'Paste a SoLaWi delivery', 'btn wide', 'style="margin-top:8px"')}${toast('')}<div id="hits">${hitList()}</div>`, 'tall');
  if (ui.sheet === 'edit') return editSheet();
  if (ui.sheet === 'log') {
    const log = ui.data.log.map((l) => `<div class="hit" style="min-height:60px;border-bottom:1px solid #d3d9e0"><span>${esc(l.text)}<small>${nice(l.time.slice(0, 10))}, ${l.time.slice(11, 16)}</small></span>${btn('undo', 'Undo', 'btn', `data-log="${l.id}"`)}</div>`).join('');
    return sheet('Recent changes', 'Close', log || '<p>No changes yet. Everything you tap shows up here, and you can undo it.</p>');
  }
  if (ui.sheet === 'basics') return sheet('Which basics do you keep?', 'Done', `<label for="own">Your own basic</label>
    <div class="two"><input id="own" type="text" autocomplete="off" value="${esc(ui.own)}">${btn('own', 'Add', 'btn')}</div>${toast('')}
    <div class="lab">Tick what you keep</div>${ui.ticks.map(tickRow).join('') || '<p>All ticked.</p>'}`, 'tall');
  return '';
}

function render() {
  const scroll = {};
  if (grid.drag) return;
  app.querySelectorAll('[data-scroll]').forEach((el) => { scroll[el.dataset.scroll] = [el.scrollTop, el.scrollLeft]; });
  if (!ui.data) {
    app.innerHTML = `<div class="head"><div><h2>Kitchen Flow</h2><p role="status">${esc(ui.error || 'Loading…')}</p></div></div>${ui.error ? btn('reload', 'Try again', 'btn wide') : ''}`;
    return;
  }
  app.innerHTML = `<div class="top"><h1><img src="/logo.svg" alt="Kitchen Flow" width="162" height="36"></h1>${langBtn()}${btn('openWeek', 'Week plan', 'tool')}${btn('openAway', 'Put away', 'tool')}${btn('log', 'Recent changes', 'tool')}${btn('openAdd', svg('plus') + 'Add food', 'add')}</div>
    <div class="todays">${todayCards()}</div>
    <main class="cols">${Object.keys(PLACES).map(column).join('')}</main>
    <div aria-live="polite">${ui.sheet ? '' : (ui.error ? `<div class="toast page-toast" role="alert"><p>${esc(ui.error)}</p>${btn('dismiss', svg('x', 20), 'x', 'aria-label="Dismiss"')}</div>` : toast('page-toast'))}</div>
    <nav class="nav" aria-label="Places">${Object.entries(PLACES).map(([k, v]) => btn('tab', svg(k) + v, `tab ${k}${ui.place === k ? ' on' : ''}`, `data-place="${k}" aria-pressed="${ui.place === k}"`)).join('')}${btn('openWeek', svg('week') + 'Plan', 'tab')}${btn('openAway', svg('bag') + 'Put away', 'tab')}${btn('openAdd', svg('plus') + 'Add', 'tab add')}</nav>
    ${sheets()}`;
  app.querySelectorAll('[data-scroll]').forEach((el) => { [el.scrollTop, el.scrollLeft] = scroll[el.dataset.scroll] || [0, 0]; });
}

async function call(path, body) {
  const res = await fetch(path, body ? { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Kitchen': '1' }, body: JSON.stringify(body) } : {}).catch(() => null);
  if (!res) throw new Error('No connection. Check before you tap again.');
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || 'That did not work');
  return data;
}

// Today's meals come second: stock must show even when the meal plan does not.
async function loadMeals() {
  try { ui.meals = await call('/api/today'); } catch (e) { ui.meals = []; ui.error = ui.error || e.message; }
}

async function fetchState() {
  const mine = taps;
  const data = await call('/api/state');
  if (mine !== taps) return; // tapped meanwhile: this answer is already old
  ui.data = data;
  ui.saved = JSON.stringify(data);
}

async function load() {
  try { await fetchState(); } catch (e) { ui.error = e.message; }
  render();
  await loadMeals();
  render();
}

// Quick taps show at once and save behind. Taps on the same thing keep their order.
const queue = new Map();
let saving = 0, taps = 0;
function tap(key, what, path, body, show, done) {
  if (ui.busy) return;
  ui.error = ''; ui.toast = null; taps++; saving++;
  delete ui.failed[key];
  show();
  const job = (queue.get(key) || Promise.resolve()).then(async () => {
    const send = typeof body === 'function' ? body() : body;
    try { if (send) done(await call(path, send)); } catch (e) { ui.failed[key] = true; ui.error = `${what} was not saved. ${e.message}`; }
  }).then(async () => {
    if (queue.get(key) === job) queue.delete(key);
    if (--saving) return redraw();
    try { await fetchState(); } catch (e) {
      if (Object.keys(ui.failed).length) ui.data = JSON.parse(ui.saved); // offline: drop what was not saved
      ui.error = ui.error || e.message;
    }
    redraw();
    await loadMeals();
    redraw();
  });
  queue.set(key, job);
  render();
}

// A save that ends while someone types must not close the keyboard.
const redraw = () => { if (ui.error || !document.activeElement?.matches('input, select, textarea')) render(); };

function book(id, action) {
  const e = ui.data.entries.find((x) => x.id === id);
  tap('entry:' + id, first(e), '/api/book', { id, action }, () => {
    if (e.basic) e.state = action;
    else if (action === 'used' || action === 'toss') ui.data.entries = ui.data.entries.filter((x) => x !== e);
    else {
      e.saving = true;
      if (action === 'half') e.amount /= 2;
      if (action === 'move') e.place = e.place === 'freezer' ? 'fridge' : 'freezer';
      e.days = null;
    }
  }, (r) => { ui.toast = r; });
}

function tick(name, n) {
  const key = 'tick:' + name;
  if (unticked(name)) {
    tap(key, first(n), '/api/add', { name, place: 'pantry', basic: true }, () => {
      ui.data.basics = ui.data.basics.filter((b) => b.food !== name);
      ui.data.entries.push({ ...n, id: -taps, place: 'pantry', basic: true, state: 'have', days: null });
    }, (r) => { ui.ticked[name] = r.log; });
  } else if (ui.ticked[name] || queue.has(key)) {
    tap(key, first(n), '/api/undo', () => ui.ticked[name] && { log: ui.ticked[name] }, () => {
      ui.data.basics.push(n);
      ui.data.entries = ui.data.entries.filter((x) => !(x.basic && x.food === n.food));
    }, () => { delete ui.ticked[name]; });
  }
}

// Everything else: buttons stay off until Tandoor answered and the list is fresh.
async function write(path, body, after, note) {
  if (ui.busy) return;
  ui.busy = true; ui.error = ''; if (note) ui.toast = { text: note }; render();
  await Promise.all(queue.values());
  try {
    ui.toast = await call(path, body);
    if (after) after(ui.toast);
  } catch (e) { ui.error = e.message; ui.toast = null; }
  try { await fetchState(); } catch (e) { ui.error = ui.error || e.message; }
  await loadMeals();
  ui.busy = false; render();
}

let searching = 0;
async function search() {
  const mine = ++searching;
  try {
    const hits = await call('/api/foods?q=' + encodeURIComponent(ui.q.trim()));
    if (mine !== searching) return;
    ui.hits = hits;
  } catch (e) { ui.error = e.message; }
  const box = document.getElementById('hits');
  if (box) box.innerHTML = hitList();
}

function edit(e) {
  ui.sheet = 'edit';
  ui.draft = { id: e.id, food: e.food, de: e.de || '', en: e.food, place: e.place, basic: e.basic, state: e.state || 'have', amount: e.basic ? 1 : num(e.amount), unit: e.unit || 'piece', expires: e.expires || '' };
}

function names() {
  const e = ui.data.entries.find((x) => x.id === ui.draft.id);
  return ui.draft.de === (e.de || '') && ui.draft.en === e.food ? { de: undefined, en: undefined } : {};
}

app.addEventListener('click', (ev) => {
  const b = ev.target.closest('[data-act]');
  if (!b) return;
  const { act, id, log, hit, name, place, field, value, meal } = b.dataset;
  const added = (t) => { const e = t.entry; ui.q = ''; searching++; if (e) setTimeout(search); };
  if (['used', 'half', 'move', 'toss', 'good', 'have', 'low', 'out'].includes(act)) return book(+id, act);
  if (act === 'undo') return write('/api/undo', { log }, () => { if (ui.sheet === 'cook') ui.sheet = null; if (ui.sheet === 'away') setTimeout(openAway); });
  if (act === 'saveCook') {
    const m = ui.meals.find((x) => x.meal === ui.draft.meal);
    const amounts = Object.fromEntries(m.lines.map((l) => [l.id, +(ui.draft.amounts[l.id] ?? l.take) || 0]));
    return write('/api/cook', { meal: m.meal, amounts }, () => { ui.sheet = null; });
  }
  if (act === 'openAway') return openAway();
  if (act === 'putAway') return write('/api/putaway', { items: ui.bought.filter((i) => i.on) }, () => { setTimeout(openAway); });
  if (act === 'shopping') return write('/api/shopping', { start: ui.start });
  if (act === 'readDelivery') {
    return write('/api/delivery/read', { text: ui.paste }, (d) => {
      // unknown items wait for a decision
      ui.delivery = { places: d.places, items: d.items.map((x) => { const shown = (ui.lang === 'de' && x.de) || x.food; return { ...x, name: shown, was: shown, keep: x.known ? true : null }; }) };
      ui.toast = null;
    });
  }
  if (act === 'saveDelivery') {
    if ('off' in b.dataset) return;
    // a changed name means another food
    const items = ui.delivery.items.filter((x) => x.keep).map((x) => ({ text: x.text, name: x.name, food_id: x.name === x.was ? x.food_id : null, amount: x.amount, unit: x.unit, place: x.place, guessed: x.guessed }));
    return write('/api/delivery/save', { items }, () => { ui.sheet = null; ui.delivery = null; ui.paste = ''; });
  }
  if (act === 'add') return write('/api/add', { food_id: ui.hits[+hit].food_id, place: ui.addPlace }, added, `Adding ${first(ui.hits[+hit])}…`);
  if (act === 'new') return write('/api/add', { name: ui.q.trim(), place: ui.addPlace }, added, `Adding ${ui.q.trim()}…`);
  if (act === 'tick') return tick(name, ui.ticks.find((n) => n.food === name));
  if (act === 'own') return ui.own.trim() ? write('/api/add', { name: ui.own.trim(), place: 'pantry', basic: true }, () => { ui.own = ''; }, `Adding ${ui.own.trim()}…`) : undefined;
  if (act === 'save') return write('/api/book', { ...ui.draft, ...names(), action: 'edit' }, () => { ui.place = ui.draft.place; ui.sheet = null; });
  if (act === 'basics') { ui.ticks = [...ui.data.basics]; ui.ticked = {}; ui.failed = {}; }
  if (act === 'openWeek') return openGrid();
  const start = ui.start;
  if (act === 'plan') return week('/api/plan', { start, meals: ui.days });
  if (act === 'saveWeek') return week('/api/save', { start });
  if (act === 'discard') return week('/api/discard', { start });
  if (act === 'swap' || act === 'mark') {
    const m = ui.week.plan[+b.dataset.i];
    if (act === 'swap') return week('/api/swap', { start, date: m.date, meal: m.meal });
    const mark = m.mark === value ? null : value;
    return tap('mark:' + m.recipe, m.name, '/api/mark', { start, recipe: m.recipe, mark }, () => {
      ui.week.plan.filter((x) => x.recipe === m.recipe).forEach((x) => { x.mark = mark; });
    }, () => {});
  }
  ui.error = '';
  if (act === 'day') ui.days[field] = ui.days[field].includes(value) ? ui.days[field].filter((d) => d !== value) : [...ui.days[field], value];
  else if (act === 'reload') load();
  else if (act === 'tab') ui.place = place;
  else if (act === 'lang') { ui.lang = ui.lang === 'de' ? 'en' : 'de'; localStorage.setItem('lang', ui.lang); }
  else if (act === 'dismiss') ui.toast = null;
  else if (act === 'close') { ui.sheet = null; ui.toast = null; }
  else if (act === 'cook') { ui.sheet = 'cook'; ui.toast = null; ui.draft = { meal: +meal, amounts: {} }; }
  else if (act === 'open') edit(ui.data.entries.find((e) => e.id === +id));
  else if (act === 'change') { const e = ui.data.entries.find((x) => x.id === ui.toast.entry); if (e) edit(e); }
  else if (act === 'set') ui.draft[field] = field === 'basic' ? value === 'true' : value;
  else if (act === 'log' || act === 'basics') { ui.sheet = act; ui.toast = null; }
  else if (act === 'openDelivery') { ui.sheet = 'delivery'; ui.delivery = null; ui.toast = null; }
  else if (act === 'keep') ui.delivery.items[+b.dataset.i].keep = value === 'true';
  else if (act === 'openAdd') { ui.sheet = 'add'; ui.q = ''; ui.hits = []; ui.toast = null; ui.addPlace = ui.addPlace || ui.place; }
  else if (act === 'addPlace') { ui.addPlace = place; localStorage.setItem('addPlace', place); }
  render();
  if (act === 'openAdd' || act === 'addPlace') document.getElementById('search').focus(); // keeps the keyboard up
  if (act === 'openAdd') search();
});
app.addEventListener('change', (ev) => {
  if (ev.target.id === 'start' && ev.target.value) { ui.start = ev.target.value; week('/api/week?start=' + ui.start); }
});
app.addEventListener('input', (ev) => {
  const { away, key } = ev.target.dataset;
  if (away !== undefined) ui.bought[+away][key] = key === 'on' ? ev.target.checked : ev.target.value;
  else if (ev.target.id === 'search') { ui.q = ev.target.value; search(); }
  else if (ev.target.id === 'own') ui.own = ev.target.value;
  else if (ev.target.id === 'paste') ui.paste = ev.target.value;
  else if (ev.target.dataset.item) {
    const x = ui.delivery.items[+ev.target.dataset.item];
    x[key] = ev.target.value;
    if (key === 'amount' || key === 'unit') x.guessed = false;
  }
  else if (ev.target.dataset.use) ui.draft.amounts[ev.target.dataset.use] = ev.target.value;
  else if (ev.target.dataset.field) ui.draft[ev.target.dataset.field] = ev.target.value;
});
document.addEventListener('keydown', (ev) => { if (ev.key === 'Escape' && ui.sheet) { ui.sheet = null; render(); } });
// The other phone may have booked something meanwhile.
document.addEventListener('visibilitychange', () => { if (!document.hidden && !ui.sheet && !ui.busy && !saving) { ui.toast = null; load(); }
  if (!document.hidden && ui.sheet === 'week') loadGrid(); });
