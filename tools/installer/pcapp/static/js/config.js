// config.pc (OS3, PC_PARTS 1c): the Config page's PC-only rows, one mount for each group that has some (Mixer, Tests, Window,
// Image, Shape, Controls). sf3pc.ini beside the program is their source of truth: machine settings, not a profile's. They are
// read and written by each row's pc_key through /api/pc/config (pc_values, "@key", pc_scale: pcapp's app.py), and mirrored
// into the choice's config_values only so an exported selection carries them. Drawn in the page's own Config markup (.br rows,
// the game slider, the choice box), so the page's concept B look (.cfgb.sf3, from GET /theme/manifest.json) or its plain look
// applies as it does to the page's rows.
//
// The page checks the point right after mount: what is drawn now owns the group, so the rows are drawn at once from what
// pcapp said last (prefetched when the module loads), then again with its answer. A group whose PC rows have no key in the
// program and are not In development (Text Font) is left to the page. A row In development (status planned, or pc_later)
// shows so and can't be changed unless Developer Template is on (U1); one with no key in the program then keeps its value
// in the choice, as the page does.

import { h, clear, t, toast, store, get, post, keep, installed, jobRunning, T, errorText } from './common.js';

const C = { data: null, at: 0, inflight: null };
const shown = new Map();         // element -> draw

export function prefetchConfig() { load(true).catch(() => {}); }

function load(force) {
  if (C.inflight) return C.inflight;
  if (!force && C.data && Date.now() - C.at < 2000) return Promise.resolve(C.data);
  C.inflight = get('/api/pc/config').then(d => { C.data = d; C.at = Date.now(); C.inflight = null; redrawShown(); return d; },
    e => { C.inflight = null; throw e; });
  return C.inflight;
}
function redrawShown() {
  for (const [el, draw] of [...shown]) { if (el.isConnected) draw(); else shown.delete(el); }
}

const catalogRow = k => ((store.catalog && store.catalog.config && store.catalog.config.rows) || []).find(r => r.key === k) || {};
const planned = r => r.status === 'planned' || !!r.pc_later;
const choiceLabel = (r, i) => t(`ui.config.row.${r.key}.choice.${i}`);       // (the page's words for its rows' choices)
const same = (a, b) => String(a) === String(b);

export function mountConfigPc(el, ctx) {
  const rows = (ctx.rows || []).map(r => Object.assign({}, catalogRow(r.key), r));
  if (!rows.some(r => r.pc_key || planned(r))) return;
  const draw = () => drawGroup(el, ctx, rows);
  shown.set(el, draw);
  keep(el, draw);
  load(false).catch(e => console.warn('pcapp: /api/pc/config: ' + errorText(e)));
}

function drawGroup(el, ctx, rows) {
  const d = C.data;
  const inst = d ? d.installed : installed();
  const busy = d ? d.busy : jobRunning();
  // (the page's groups can have several runs of PC rows: the note stands once, over the first)
  const note = ctx.first === false ? '' : !inst ? t('pcapp.config.no_install') : busy ? t('pcapp.config.busy') : '';
  clear(el, note ? h('div', { class: 'bq', dataset: { pc: 'config-note' } }, T(note, 'c-d')) : null,
    rows.map(r => rowEl(r, ctx, d, inst, busy)));
}

// the page's cursor on its row (the page's own markup, as its rows have it)
const cursor = () => [h('span', { class: 'hl' }, h('b')), h('span', { class: 'cur' }, h('b', null, h('i'), h('i')))];

function rowEl(r, ctx, d, inst, busy) {
  const dev = store.showDeveloper();
  const isDev = planned(r);
  const keyed = !!r.pc_key;
  const off = (isDev && !dev) || (keyed && (!inst || busy));
  const v = keyed ? (d && d.values && r.key in d.values ? d.values[r.key] : r.d) : (r.key in store.configValues ? store.configValues[r.key] : r.d);
  const chips = [T(t('pcapp.config.badge_pc'), 'c-pc')];
  if (isDev) chips.push(h('span', { class: 'tagw', title: t('pcapp.config.in_development_tip') }, T(t('pcapp.config.in_development'), 'c-o')));
  const mod = !!r.t && r.t !== 'action' && !off && r.d != null && !same(v, r.d);
  const set = x => setRow(r, x, ctx);
  // (the choices this install has no file for, pc_files: left out of the list)
  const row = d && (d.rows || []).find(x => x.key === r.key), missing = row ? row.missing || [] : Object.keys(r.pc_files || {}).map(Number);
  // (selected, select: the page's cursor; a click on a row moves it there, so the window under the list tells about this row)
  const sel = ctx.selected === r.key;
  return h('div', { class: 'br' + (sel ? ' sel' : '') + (off ? ' dim' : '') + (r.pair ? ' two' : ''), role: 'listitem', dataset: { key: r.key, pc: 'row' }, 'aria-current': sel ? 'true' : undefined,
    onclick: ctx.select ? () => ctx.select(r.key) : undefined },
    sel ? cursor() : null,
    h('div', { class: 'bl' }, T(r.label || r.key, off ? 'c-d' : 'c-w'), h('span', { class: 'chips' }, chips)),
    h('div', { class: 'bh' }, T(r.help || '', 'c-d')),
    h('div', { class: 'bc' }, control(Object.assign({}, r, { missing }), v, off, set)),
    // the D (tooltip Default) of a changed row, in the last column every row of the page keeps (the owner, 12 Dec 2026)
    h('button', { class: 'rs' + (mod ? ' show' : ''), type: 'button', tabindex: mod ? undefined : '-1', 'aria-hidden': mod ? undefined : 'true', title: t('pcapp.config.default_tip'),
      'aria-label': t('pcapp.config.reset_row', { name: r.label || r.key }), onclick: e => { e.stopPropagation(); set(r.d); } }, T(t('pcapp.config.default_mark'), 'c-h')));
}

// ---- the game's pieces, as the page draws them: slider (track and knob), toggle, choice box, slider with its value
const slider = (w, f) => h('span', { class: 'sl', style: { width: w + 'px' } }, h('i', { class: 'tr' }),
  h('i', { class: 'kn', style: { left: Math.floor((w - 17) * Math.max(0, Math.min(1, f))) + 'px' } }));

const choiceBox = (opts, cur, off, name, fk, set) => h('span', { class: 'dd' + (off ? ' off' : ''), onclick: e => e.stopPropagation() },
  T((opts.find(o => o.value === cur) || opts[0] || { label: '' }).label, off ? 'c-d' : 'c-w'), T('↓', 'c-y arrow'),
  h('select', { 'aria-label': name, disabled: off || undefined, dataset: { fk }, onchange: e => set(Number(e.target.value)) },
    opts.map(o => h('option', { value: String(o.value), selected: o.value === cur }, o.label))));

function control(r, v, off, set) {
  const name = r.label || r.key, fk = r.key + ':v';
  if (r.t === 'toggle') {
    const on = v === true;
    return h('button', { class: 'tg', type: 'button', role: 'switch', 'aria-checked': String(on), 'aria-label': name, disabled: off || undefined, dataset: { fk },
      onclick: e => { e.stopPropagation(); set(!on); } }, slider(32, on ? 1 : 0), T(on ? t('pcapp.config.on') : t('pcapp.config.off'), off ? 'c-d' : 'c-w'));
  }
  const here = i => i === Number(v) || !(r.missing || []).includes(i);
  if (r.t === 'list' && r.pair) {
    // two lists (Text Font: the game's font, then its smoothing), as the page's pairControl: `pair` holds the row's values by [first][second], the second's names the first game font's
    const key = 'ui.config.row.' + r.key, cur = Number(v), a = Math.max(0, r.pair.findIndex(g => g.includes(cur)));
    const look = r.pair[a].filter(here), b = Math.max(0, r.pair[a].indexOf(cur));
    const fonts = r.pair.map((g, i) => ({ value: i, label: t(`${key}.font.${i}`) })).filter(o => r.pair[o.value].some(here));
    const part = (id, options, at, onSet) => h('span', { class: 'vgrp' }, T(t(`${key}.${id}`), 'c-d'), choiceBox(options, at, off, t(`${key}.${id}`), `${r.key}:${id}`, onSet));
    return [part('font', fonts, a, x => { const g = r.pair[x].filter(here); set(g[Math.min(b, g.length - 1)]); }),
      part('look', look.map(i => ({ value: i, label: choiceLabel(r, r.pair[0][r.pair[a].indexOf(i)]) })), cur, set)];
  }
  if (r.t === 'list') {
    const n = r.n || (r.pc_values || []).length;
    return choiceBox(Array.from({ length: n }, (_, i) => ({ value: i, label: choiceLabel(r, i) })).filter(o => here(o.value)), Number(v), off, name, fk, set);
  }
  if (r.t === 'slider') {
    const [lo, hi, step, unit] = r.range || [0, 100, 1, ''];
    const W = 96, frac = x => (hi > lo ? (x - lo) / (hi - lo) : 0), cur = Number(v);
    const val = T(String(cur) + (unit || ''), off ? 'c-d' : 'c-w');
    const sl = slider(W, frac(cur));
    const inp = h('input', { type: 'range', min: lo, max: hi, step, value: cur, disabled: off || undefined, 'aria-label': name, dataset: { fk },
      onclick: e => e.stopPropagation(),
      oninput: e => { const x = Number(e.target.value); sl.querySelector('.kn').style.left = Math.floor((W - 17) * frac(x)) + 'px'; val.textContent = x + (unit || ''); },
      onchange: e => set(Number(e.target.value)) });
    return [h('span', { class: 'rg' }, sl, inp), h('span', { class: 'val' }, val)];
  }
  if (r.t === 'action') {
    return h('button', { class: 'txb', type: 'button', disabled: off || undefined, dataset: { fk }, onclick: e => { e.stopPropagation(); toast(t('pcapp.config.not_made')); } },
      T(t('pcapp.config.open'), off ? 'c-d' : 'c-h'));
  }
  return null;
}

async function setRow(r, v, ctx) {
  if (!r.pc_key) { ctx.setValue(r.key, v); return; }      // (no key in the program yet: kept with the choice, as the page keeps it)
  try {
    const ans = await post('/api/pc/config', { [r.key]: v });
    if (C.data) C.data.values = Object.assign({}, C.data.values, ans.values || {});
    // the selection's config_values carry the PC's rows only so an exported selection shares them (sf3pc.ini is the machine's)
    if (ans.values && r.key in ans.values) ctx.setValue(r.key, ans.values[r.key]);
  } catch (e) {
    toast(errorText(e));
  }
  redrawShown();
  load(true).catch(() => {});
}
