'use strict';
// The week as a grid: days across, meals down. Drag with the mouse, or hold and drag with a finger.
const MEALS = { breakfast: 'Breakfast', lunch: 'Lunch', dinner: 'Dinner' };
const grid = { start: '', data: null, form: null, undo: null, text: '', error: '', drag: false, queue: Promise.resolve(), asked: 0 };

const iso = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
const plus = (day, n) => { const d = new Date(day + 'T12:00:00'); d.setDate(d.getDate() + n); return iso(d); };
const monday = () => { const today = iso(new Date()); return plus(today, -((new Date().getDay() + 6) % 7)); };
const gbtn = (act, label, cls = 'btn', extra = '') => `<button type="button" class="${cls}" data-g="${act}" ${extra}>${label}</button>`;

function openGrid() {
  ui.sheet = 'week'; ui.toast = null; ui.error = '';
  Object.assign(grid, { start: grid.start || monday(), data: null, form: null, undo: null, text: '', error: '' });
  render();
  loadGrid();
}

async function loadGrid() {
  const mine = ++grid.asked;
  try {
    const data = await call('/api/grid?start=' + grid.start);
    if (mine !== grid.asked) return;
    grid.data = data; grid.error = '';
  } catch (e) { grid.error = e.message; }
  drawGrid();
}

// A redraw must not close the keyboard or pull the card from under a finger.
function drawGrid(force) {
  if (ui.sheet !== 'week' || grid.drag || (!force && document.activeElement?.matches('input, textarea, select'))) return;
  render();
}

function card(e) {
  return `<button type="button" class="card${e.recipe ? '' : ' free'}${e.cooked ? ' cooked' : ''}" data-entry="${e.id}" data-g="edit" data-id="${e.id}">
    <span>${esc(e.name)}</span>${e.note ? `<small>${esc(e.note)}</small>` : ''}${e.cooked ? '<small>Cooked</small>' : ''}</button>`;
}

function gridView() {
  const days = [0, 1, 2, 3, 4, 5, 6].map((n) => plus(grid.start, n));
  const all = grid.data?.start === grid.start ? grid.data.entries : [];
  const rows = Object.entries(MEALS);
  if (all.some((e) => !MEALS[e.meal])) rows.push(['other', 'Other']);
  const name = (d) => new Date(d + 'T12:00:00').toLocaleDateString('en-GB', { weekday: 'short' });
  const head = days.map((d) => `<div class="gday${d === iso(new Date()) ? ' now' : ''}"><b>${+d.slice(8)}</b> ${name(d)}</div>`).join('');
  const body = rows.map(([meal, label]) => `<div class="grow ${meal}"><div class="glabel"><span>${label}</span></div>${days.map((d) => {
    const here = all.filter((e) => e.date === d && (MEALS[e.meal] ? e.meal : 'other') === meal);
    return `<div class="cell" data-date="${d}" data-meal="${meal}">${here.map(card).join('')}${MEALS[meal] ? gbtn('new', '+', 'gadd', `data-date="${d}" data-meal="${meal}" aria-label="Add to ${day(d)}, ${label}"`) : ''}</div>`;
  }).join('')}</div>`).join('');
  const bar = grid.error ? `<div class="toast" role="alert"><p>${esc(grid.error)}</p>${gbtn('reload', 'Reload', '')}</div>`
    : grid.text ? `<div class="toast"><p>${esc(grid.text)}</p>${grid.undo ? gbtn('undo', 'Undo', '') : ''}${gbtn('hush', svg('x', 20), 'x', 'aria-label="Dismiss"')}</div>` : '';
  return `<div class="shade"><div class="sheet grid" role="dialog" aria-modal="true" aria-label="Week plan">
    <header><h2>Week plan</h2>${btn('close', 'Close')}</header>
    <div class="gbar">${gbtn('prev', '‹', 'btn', 'aria-label="Week before"')}<input id="gstart" type="date" value="${esc(grid.start)}" aria-label="First day">
      ${gbtn('next', '›', 'btn', 'aria-label="Week after"')}${gbtn('auto', 'Plan automatically', 'btn main')}</div>
    <div class="gscroll" data-scroll="grid">${grid.data ? `<div class="gtable"><div class="grow ghead"><div class="glabel"></div>${head}</div>${body}</div>` : '<p role="status">Loading…</p>'}</div>
    <div aria-live="polite">${bar}</div></div></div>${grid.form ? formView() : ''}`;
}

function ideaList() {
  const f = grid.form;
  if (f.loading) return '<p role="status">Looking at what is at home…</p>';
  if (!f.ideas) return gbtn('suggest', 'Suggest dishes', 'btn wide suggest');
  const list = (items) => items.map((x) => esc(first(x))).join(', ');
  return f.ideas.map((x, i) => gbtn('idea', `${picture(x)}<span><b>${esc(x.name)}</b>${x.minutes ? ` <small>${x.minutes} min</small>` : ''}</span>
      <small>At home: ${list(x.uses) || 'nothing'}</small><small class="${x.buy.length ? 'buy' : 'none'}">${x.buy.length ? 'Buy: ' + list(x.buy) : 'Nothing to buy'}</small>`, 'idea', `data-i="${i}"`)).join('')
    + (f.ideas.length ? '' : `<p>No recipe fits this meal.${f.meal === 'breakfast' ? ' Breakfast ideas come from recipes tagged "breakfast" in Tandoor.' : ''}</p>`)
    + (f.more ? gbtn('others', 'Show others', 'btn wide') : '');
}

const hitButtons = () => grid.form.hits.map((h, i) => gbtn('hit', esc(h.name), 'btn', `data-i="${i}"`)).join('');

function formView() {
  const f = grid.form;
  const pick = (id, label, value, options) => `<div><label for="${id}">${label}</label><select id="${id}" data-f="${id === 'gdate' ? 'date' : 'meal'}">${options.map(([v, t]) => `<option value="${v}"${v === value ? ' selected' : ''}>${esc(t)}</option>`).join('')}</select></div>`;
  const note = `<label for="gnote">Note (optional)</label><textarea id="gnote" rows="2" data-f="note">${esc(f.note)}</textarea>`;
  const head = `<header><h2>${f.id ? 'Edit' : 'Add'}, ${day(f.date)} ${f.meal}</h2>${gbtn('cancel', 'Cancel', '')}</header>${grid.error ? `<div class="ask" role="alert">${esc(grid.error)}</div>` : ''}`;
  if (!f.id) {
    return `<div class="shade over"><div class="sheet" data-scroll="gform" role="dialog" aria-modal="true" aria-label="Add a meal">${head}
      <div id="ideas">${ideaList()}</div>
      <label for="gname">Dish, or any text</label><input id="gname" type="text" maxlength="64" autocomplete="off" data-f="title" value="${esc(f.title)}">
      <div class="hits" id="ghits">${hitButtons()}</div>${note}
      ${gbtn('text', 'Add as typed', 'btn main wide', 'style="margin-top:14px"')}</div></div>`;
  }
  const days = [0, 1, 2, 3, 4, 5, 6].map((n) => plus(grid.start, n)).map((d) => [d, day(d)]);
  const meals = Object.entries(MEALS);
  if (!MEALS[f.meal]) meals.unshift([f.meal, f.meal]);
  return `<div class="shade over"><div class="sheet" data-scroll="gform" role="dialog" aria-modal="true" aria-label="Edit a meal">${head}
    ${f.recipe ? `<p><b>${esc(f.title)}</b></p>` : `<label for="gname">Text</label><input id="gname" type="text" maxlength="64" autocomplete="off" data-f="title" value="${esc(f.title)}">`}
    ${note}<div class="two">${pick('gdate', 'Day', f.date, days)}${pick('gmeal', 'Meal', f.meal, meals)}</div>
    ${gbtn('keep', 'Save', 'btn main wide', 'style="margin-top:16px"')}${gbtn('remove', 'Remove', 'btn wide danger', 'style="margin-top:8px"')}</div></div>`;
}

// Writes go one after the other, so quick moves land in the order they were made.
function gridSend(path, body, done) {
  const start = grid.start;
  grid.text = 'Saving…'; grid.undo = null; grid.error = '';
  grid.queue = grid.queue.then(async () => {
    try {
      const out = await call(path, { ...body, start });
      grid.asked++; // an older read must not overwrite this
      if (out.start === grid.start) grid.data = out;
      grid.text = out.text; grid.undo = path.endsWith('undo') ? null : out.undo;
      if (done) done();
    } catch (e) {
      grid.text = '';
      await loadGrid();
      grid.error = e.message;
    }
    drawGrid();
    await loadMeals();
    drawGrid();
  });
  return grid.queue;
}

function moveEntry(id, date, meal) {
  const e = grid.data.entries.find((x) => x.id === id);
  if (!e || !MEALS[meal] || (e.date === date && e.meal === meal)) return;
  Object.assign(e, { date, meal });
  gridSend('/api/grid/move', { id, date, meal });
  drawGrid(true);
}

async function suggest(page) {
  const f = grid.form;
  f.loading = true; grid.error = ''; drawGrid(true);
  try {
    const out = await call(`/api/suggest?start=${grid.start}&date=${f.date}&meal=${f.meal}&page=${page}`);
    Object.assign(f, out);
  } catch (e) { grid.error = e.message; }
  f.loading = false;
  if (grid.form === f) drawGrid(true);
}

function addMeal(more) {
  const f = grid.form;
  grid.form = null;
  gridSend('/api/grid/add', { date: f.date, meal: f.meal, note: f.note, ...more });
  drawGrid(true);
}

app.addEventListener('click', (ev) => {
  const b = ev.target.closest('[data-g]');
  if (!b) return;
  if (Date.now() - dropped < 400) return; // the click that ends a drag
  const { g, id, i, date, meal } = b.dataset;
  const f = grid.form;
  if (g === 'prev' || g === 'next') { grid.start = plus(grid.start, g === 'prev' ? -7 : 7); grid.data = null; grid.text = ''; drawGrid(true); return loadGrid(); }
  if (g === 'reload') { grid.error = ''; return loadGrid(); }
  if (g === 'auto') {
    const next = plus(iso(new Date()), 1);
    ui.sheet = 'plan'; ui.week = null; ui.start = grid.start > next ? grid.start : next;
    render();
    return week('/api/week?start=' + ui.start);
  }
  if (g === 'undo') return gridSend('/api/grid/undo', { undo: grid.undo });
  if (g === 'suggest') return suggest(0);
  if (g === 'others') return suggest(f.page + 1);
  if (g === 'idea') return addMeal({ recipe: f.ideas[+i].recipe });
  if (g === 'hit') return addMeal({ recipe: f.hits[+i].recipe });
  if (g === 'text') return f.title.trim() ? addMeal({ title: f.title }) : document.getElementById('gname').focus();
  if (g === 'keep') { grid.form = null; saveForm(f); }
  if (g === 'remove') { grid.form = null; gridSend('/api/grid/remove', { id: f.id }); }
  if (g === 'new') { grid.form = { date, meal, title: '', note: '', hits: [], ideas: null }; grid.error = ''; }
  if (g === 'edit') {
    const e = grid.data.entries.find((x) => x.id === +id);
    if (!e) return;
    grid.form = { id: e.id, recipe: e.recipe, title: e.name, note: e.note, date: e.date, meal: e.meal, was: e }; grid.error = '';
  }
  if (g === 'cancel') grid.form = null;
  if (g === 'hush') grid.text = '';
  drawGrid(true);
});

function saveForm(f) {
  const e = f.was;
  if (f.note !== e.note || (!e.recipe && f.title.trim() !== e.name)) gridSend('/api/grid/change', { id: f.id, title: f.title, note: f.note });
  if (f.date !== e.date || f.meal !== e.meal) gridSend('/api/grid/move', { id: f.id, date: f.date, meal: f.meal });
}

let finding = 0;
app.addEventListener('input', async (ev) => {
  const key = ev.target.dataset.f;
  if (!key || !grid.form) return;
  const f = grid.form;
  f[key] = ev.target.value;
  if (key !== 'title' || f.id) return;
  const mine = ++finding;
  try {
    const hits = f.title.trim().length > 1 ? await call('/api/recipes?q=' + encodeURIComponent(f.title.trim())) : [];
    if (mine !== finding || grid.form !== f) return;
    f.hits = hits;
    document.getElementById('ghits').innerHTML = hitButtons();
  } catch { /* the typed text can still be added */ }
});
app.addEventListener('change', (ev) => {
  if (ev.target.id !== 'gstart' || !ev.target.value) return;
  grid.start = ev.target.value; grid.data = null; grid.text = '';
  drawGrid(true); loadGrid();
});

// Dragging. Nothing is redrawn while a card is in the air; a finger has to rest first, so that a swipe still scrolls.
let dropped = 0, touched = 0, drop = null;

function startDrag(card, event, touch) {
  if (drop) drop();
  const scroller = card.closest('.gscroll');
  const point = (e) => (touch ? e.touches[0] || e.changedTouches[0] : e);
  const origin = point(event);
  let at = { x: origin.clientX, y: origin.clientY }, ghost = null, over = null, timer = null, scrolling = null;
  const from = { ...at };
  const show = () => {
    ghost.style.left = at.x + 'px';
    ghost.style.top = at.y + 'px';
    const cell = document.elementFromPoint(at.x, at.y)?.closest('.cell');
    if (cell === over) return;
    over?.classList.remove('over');
    over = cell && cell.dataset.meal !== 'other' ? cell : null;
    over?.classList.add('over');
  };
  const lift = () => {
    grid.drag = true;
    ghost = document.createElement('div');
    ghost.className = 'ghost';
    ghost.textContent = card.querySelector('span').textContent;
    app.append(ghost);
    card.classList.add('lifted');
    if (touch) navigator.vibrate?.(15);
    show();
    scrolling = setInterval(() => {
      const r = scroller.getBoundingClientRect();
      const dx = at.x > r.right - 44 ? 12 : at.x < r.left + 70 ? -12 : 0;
      const dy = at.y > r.bottom - 36 ? 10 : at.y < r.top + 70 ? -10 : 0;
      if (dx || dy) { scroller.scrollBy(dx, dy); show(); }
    }, 30);
  };
  const move = (e) => {
    const p = point(e);
    at = { x: p.clientX, y: p.clientY };
    if (!grid.drag) {
      if (Math.hypot(at.x - from.x, at.y - from.y) <= (touch ? 10 : 5)) return;
      if (touch) return finish(); // a swipe: let it scroll
      lift();
    }
    if (e.cancelable) e.preventDefault();
    show();
  };
  const end = (e) => {
    const was = grid.drag, cell = over;
    finish();
    if (!was) return;
    if (e.cancelable) e.preventDefault();
    dropped = Date.now();
    if (cell && e.type !== 'touchcancel') moveEntry(+card.dataset.entry, cell.dataset.date, cell.dataset.meal);
    drawGrid();
  };
  const names = touch ? ['touchmove', 'touchend', 'touchcancel'] : ['mousemove', 'mouseup'];
  const finish = () => {
    clearTimeout(timer); clearInterval(scrolling);
    names.forEach((n, i) => document.removeEventListener(n, i ? end : move));
    ghost?.remove(); over?.classList.remove('over'); card.classList.remove('lifted');
    grid.drag = false; drop = null;
  };
  names.forEach((n, i) => document.addEventListener(n, i ? end : move, { passive: false }));
  drop = finish;
  if (touch) timer = setTimeout(lift, 250);
}

app.addEventListener('touchstart', (ev) => {
  touched = Date.now();
  const card = ev.target.closest('[data-entry]');
  if (card && ev.touches.length === 1) startDrag(card, ev, true);
}, { passive: true });
app.addEventListener('mousedown', (ev) => {
  const card = ev.target.closest('[data-entry]');
  if (card && ev.button === 0 && Date.now() - touched > 800) startDrag(card, ev, false);
});
app.addEventListener('contextmenu', (ev) => { if (ev.target.closest('[data-entry]')) ev.preventDefault(); });

load(); // last, when the grid is here too
