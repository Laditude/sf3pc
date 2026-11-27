// The installer's window: five pages (your discs, where to, saves, installing, play), the builder's wizard frame.
// Nothing here installs anything: each button asks the local server (gui/server.py), which runs tools/installer/sf3install.py
// and passes its output on. The look comes from the builder's stylesheet and dom.js (/static/...), all text from /api/wording.

import { h, clear, icon, toast } from '/static/js/dom.js';
import { t, applyStatic } from '/static/js/wording.js';

const $ = id => document.getElementById(id);
const TOKEN = document.querySelector('meta[name=sf3-token]').content;

async function call(path, body) {
  const r = await fetch(path, body === undefined ? { cache: 'no-store' } : {
    method: 'POST', headers: { 'Content-Type': 'application/json', 'X-SF3-Token': TOKEN }, body: JSON.stringify(body),
  });
  let data = null;
  try { data = await r.json(); } catch (e) { /* empty */ }
  if (!r.ok) throw new Error((data && data.error) || t('msg.server_answered', { status: r.status }));
  return data;
}

const STEPS = [
  { id: 'discs', icon: 'disc' }, { id: 'where', icon: 'folder' }, { id: 'saves', icon: 'copy' },
  { id: 'install', icon: 'layers' }, { id: 'play', icon: 'play' },
];
const base = p => p.split(/[\\/]/).pop();
const GB = 1024 ** 3, MB = 1024 ** 2;
const size = b => b >= GB ? t('msg.gb', { n: (b / GB).toFixed(1) }) : t('msg.mb', { n: Math.round(b / MB) });

const S = {
  st: null, step: 0, maxStep: 0, started: false,
  discsFolder: '', found: [], scanning: false, scanNote: '', tick: {},
  install: '', noDefault: false, free: null,
  kind: 'portable', installTouched: false, saveTouched: false,      // (portable by default: the folder next to the setup; the saves follow the install)
  savePaths: [], saveFolder: '', plan: null, planning: false, planNote: '', choice: {},
  run: null, result: null,
};

// ---------------------------------------------------------------- the discs

function kindOf(d) {
  if (d.error) return 'other';
  if (d.translated || d.use === 'translation') return d.slot && d.state === 'ok' ? 'translation' : 'other';   // (a translated release: the install source only where the slot has no original, srcOf)
  if (d.known) return d.use === 'install' ? 'original' : 'unused';
  return d.slot && d.state === 'ok' ? 'unknown' : 'other';
}
// Scenario 3 installs alone (quick); Scenarios 1 and 2 come with it, all three together, because their scenario banks are
// made from the three discs at once (the banks step). So S1 and S2 tick together, and need S3.
const ready = d => S.st.ready_slots.includes(d.slot);
const inBanks = d => (S.st.banks_slots || []).includes(d.slot);
const origOf = slot => S.found.find(x => x.slot === slot && kindOf(x) === 'original' && ready(x));
// a scenario with no original disc here is installed from the translation's own image (a translated release: its files and
// text; the game runs its own code for every unit the patcher changed): the first image found for the slot
const translatedSrc = slot => origOf(slot) ? null : S.found.filter(x => x.slot === slot && kindOf(x) === 'translation' && ready(x)).sort((a, b) => a.path.localeCompare(b.path))[0] || null;
const isSrcT = d => kindOf(d) === 'translation' && translatedSrc(d.slot) === d;
const srcOf = slot => origOf(slot) || translatedSrc(slot);
const setComplete = () => ['S3', ...(S.st.banks_slots || [])].every(srcOf);      // all of S3, S1 and S2 found: the banks can be made
const tickable = d => (['original', 'unknown'].includes(kindOf(d)) || isSrcT(d)) && ready(d) && (!inBanks(d) || setComplete());
const ticked = () => S.found.filter(d => S.tick[d.path] && tickable(d)).sort((a, b) => a.slot.localeCompare(b.slot));      // (S1, S2, S3)
const hasSlot = slot => ticked().some(d => d.slot === slot);
const banksMode = () => (S.st.banks_slots || []).some(hasSlot);
// the translation image linked for each ticked slot (its English text for the pipeline): the first found for the slot
// (a slot installed from its translation image needs no link: the image is the text input as well)
const linkFor = slot => hasSlot(slot) && !ticked().some(d => d.slot === slot && isSrcT(d)) ? S.found.filter(d => kindOf(d) === 'translation' && d.slot === slot).sort((a, b) => a.path.localeCompare(b.path))[0] : null;
const linkMap = () => Object.fromEntries(ticked().map(d => [d.slot, linkFor(d.slot)]).filter(([, l]) => l).map(([s, l]) => [s, l.path]));
const isLinked = d => linkFor(d.slot) === d;
// what the install takes: the figures measured on the owner's discs (docs/INSTALL.md "The banks")
const EST = { s3: { final: 0.45 * GB, peak: 0.5 * GB }, all: { final: 3.3 * GB, peak: 4.5 * GB } };
const est = () => banksMode() ? EST.all : EST.s3;
const need = () => est().peak;

function setTick(d, on) {
  const pick = slot => { const o = srcOf(slot); if (o) S.tick[o.path] = true; };
  const clearSlots = slots => { for (const o of S.found) if (slots.includes(o.slot)) S.tick[o.path] = false; };
  if (on) {
    for (const o of S.found) if (o.slot === d.slot) S.tick[o.path] = false;
    S.tick[d.path] = true;
    if (inBanks(d)) { S.st.banks_slots.forEach(pick); if (!hasSlot('S3')) pick('S3'); }      // (S1 and S2 together, with S3)
  } else if (inBanks(d)) { clearSlots(S.st.banks_slots); S.tick[d.path] = false; }
  else { S.tick[d.path] = false; if (d.slot === 'S3') clearSlots(S.st.banks_slots); }       // (S1 and S2 need S3)
}

function autoTick() {
  S.tick = {};
  for (const slot of ['S3', ...(S.st.banks_slots || [])]) {
    const d = srcOf(slot);
    if (d && tickable(d)) S.tick[d.path] = true;
  }
}

async function scan(body) {
  if (S.scanning) return;                         // one look at a time (the server runs one job at a time)
  S.scanning = true; S.scanNote = ''; renderPage(); nav();
  try {
    const r = await call('/api/scan', body);
    if (!r.started) { S.scanning = false; S.scanNote = t('msg.no_cue_files'); renderPage(); nav(); return; }
    const j = await watch(() => {}, job => { S.found = mergeFound(body.file ? S.found : [], job.discs); renderDiscList(); });
    S.found = mergeFound(body.file ? S.found : [], j.discs);
    S.scanning = false;
    autoTick();
    if (!S.found.length) S.scanNote = t('msg.no_cue_files');
  } catch (e) { S.scanning = false; S.scanNote = e.message; }
  renderPage(); nav();
}
function mergeFound(old, add) {
  const m = new Map(old.map(d => [d.path, d]));
  for (const d of add) m.set(d.path, d);
  return [...m.values()];
}

// polls the running job until it ends; ON_LINES / ON_JOB are called with each update; resolves to the last view
async function watch(onLines, onJob) {
  let since = 0;
  for (;;) {
    const j = await call('/api/job?since=' + since);
    since = j.n ?? since;
    if (onLines && j.lines && j.lines.length) onLines(j.lines);
    if (onJob) onJob(j);
    if (j.status !== 'running') return j;
    await new Promise(r => setTimeout(r, 400));
  }
}

async function browse(kind, start, title) {
  try { return (await call('/api/pick', { kind, start, title })).paths; }
  catch (e) { toast(e.message, 6000); return []; }
}

function pathField(value, onInput, { placeholder = '', onEnter, label }) {
  const input = h('input', { class: 'input mono', type: 'text', value, spellcheck: false, placeholder, 'aria-label': label,
    oninput: e => onInput(e.target.value), onkeydown: e => { if (e.key === 'Enter' && onEnter) onEnter(); } });
  return input;
}

function discRow(d) {
  const k = kindOf(d), can = tickable(d);
  const src = ['original', 'unknown'].includes(k) || isSrcT(d);
  const waiting = src && !ready(d);
  const needsSet = src && ready(d) && !can;
  const badge = waiting ? h('span', { class: 'badge planned' }, t('ui.discs.waits'))
    : needsSet ? h('span', { class: 'badge planned' }, t('ui.discs.needs_set'))
    : isSrcT(d) ? h('span', { class: 'badge accent' }, t('ui.discs.translated_source', { version: d.translation_version || '' }))
    : k === 'original' ? h('span', { class: 'badge ok' }, t('ui.discs.recognised'))
    : k === 'unknown' ? h('span', { class: 'badge warn' }, t('ui.discs.unknown_dump'))
    : h('span', { class: 'badge' }, t('ui.discs.other_version'));
  const box = h('input', { type: 'checkbox', checked: !!S.tick[d.path] && can, disabled: !can,
    'aria-label': t('ui.discs.use_this_disc', { name: d.name || base(d.path) }),
    onchange: e => { setTick(d, e.target.checked); renderDiscList(); nav(); } });
  return h('label', { class: 'disc-pick' + (can ? '' : ' off') + (S.tick[d.path] && can ? ' on' : '') },
    box,
    h('span', { class: 'disc-main' },
      h('span', { class: 'disc-name' }, t('ui.slot.' + d.slot), ' ', badge),
      h('span', { class: 'disc-sub' }, d.name || base(d.path), ' · ', d.title || '', ' · ', size(d.bytes)),
      isSrcT(d) ? h('span', { class: 'disc-sub' }, t('ui.discs.translated_help')) : null,
      h('span', { class: 'disc-sub mono' }, d.path)));
}

function linkedRow(d) {
  return h('div', { class: 'disc-pick off linked' },
    h('span', { class: 'disc-main' },
      h('span', { class: 'disc-name' }, t('ui.slot.' + d.slot), ' ',
        h('span', { class: 'badge accent' }, t('ui.discs.translation_image', { version: d.translation_version || '' })), ' ',
        h('span', { class: 'badge' + (isLinked(d) ? ' ok' : '') }, isLinked(d) ? t('ui.discs.linked_yes') : t('ui.discs.linked_no'))),
      h('span', { class: 'disc-sub' }, d.name || base(d.path), ' · ', d.title || '', ' · ', size(d.bytes)),
      h('span', { class: 'disc-sub mono' }, d.path)));
}

let discList = null;
function renderDiscList() {
  if (!discList) return;
  const order = d => ['S3', 'S1', 'S2', 'PD'].indexOf(d.slot) * 10 + ['original', 'translation', 'unknown', 'unused'].indexOf(kindOf(d));
  const linkedImgs = S.found.filter(d => kindOf(d) === 'translation' && !isSrcT(d)).sort((a, b) => order(a) - order(b) || a.path.localeCompare(b.path));
  const shown = S.found.filter(d => !['other', 'translation'].includes(kindOf(d)) || isSrcT(d)).sort((a, b) => order(a) - order(b) || a.path.localeCompare(b.path));
  const other = S.found.filter(d => kindOf(d) === 'other');
  clear(discList,
    S.scanning ? h('p', { class: 'muted' }, h('span', { class: 'spinner' }), ' ', t('ui.discs.looking', { n: S.found.length })) : null,
    !S.scanning && ticked().length ? planPanel() : null,
    !S.scanning && !shown.length ? h('p', { class: 'muted' }, S.scanNote || t('ui.discs.none_yet')) : null,
    shown.map(discRow),
    linkedImgs.length ? h('div', { class: 'linked-discs' },
      h('h4', null, t('ui.discs.linked_heading')),
      h('p', { class: 'small muted' }, t('ui.discs.linked_help')),
      linkedImgs.map(linkedRow)) : null,
    other.length ? h('details', { class: 'other-discs' }, h('summary', null, t('ui.discs.other_files', { n: other.length })),
      h('ul', null, other.map(d => h('li', { class: 'small muted' }, base(d.path), ' — ', d.error || d.message || t('ui.discs.not_a_game_disc'))))) : null,
    shown.some(d => !ready(d)) ? h('p', { class: 'small muted' }, icon('info'), ' ', t('ui.discs.waits_help')) : null,
    shown.some(d => ready(d) && inBanks(d) && !tickable(d)) ? h('p', { class: 'small muted' }, icon('info'), ' ', t('ui.discs.needs_set_help')) : null);
}

// what the ticks will do: the size and the time, before anything starts
function planPanel() {
  const e = est();
  return h('div', { class: 'callout plan' }, icon('info'), h('div', null,
    h('b', null, banksMode() ? t('ui.plan.all_head') : t('ui.plan.s3_head')),
    h('p', { class: 'small' }, banksMode()
      ? t('ui.plan.all', { final: size(e.final), peak: size(e.peak), time: t('ui.plan.time_all') })
      : t('ui.plan.s3', { final: size(e.final), time: t('ui.plan.time_s3') })),
    banksMode() ? h('p', { class: 'small muted' }, t('ui.plan.all_untick')) : (setComplete() ? h('p', { class: 'small muted' }, t('ui.plan.s3_tick')) : null),
    Object.keys(linkMap()).length ? h('p', { class: 'small muted' }, t('ui.plan.linked', { slots: Object.keys(linkMap()).map(s => t('ui.slot.' + s)).join(', ') })) : null,
    ticked().some(isSrcT) ? h('p', { class: 'small muted' }, t('ui.plan.translated', { slots: ticked().filter(isSrcT).map(d => t('ui.slot.' + d.slot)).join(', ') })) : null));
}

function pageDiscs(page) {
  discList = h('div', { class: 'disc-list', 'aria-live': 'polite' });
  const folder = pathField(S.discsFolder, v => { S.discsFolder = v; }, { placeholder: t('ui.discs.folder_placeholder'), label: t('ui.discs.folder_label'), onEnter: () => scan({ folder: S.discsFolder }) });
  page.append(h('div', { class: 'wiz-cols one-col' }, h('section', { class: 'panel wiz-one', 'aria-labelledby': 'wiz-title' },
    h('h3', { class: 'gold' }, t('ui.discs.where')),
    h('p', { class: 'muted' }, t('ui.discs.where_help')),
    h('div', { class: 'row' }, folder,
      h('button', { class: 'btn', type: 'button', onclick: async () => { const p = await browse('folder', S.discsFolder, t('ui.discs.pick_title')); if (p[0]) { S.discsFolder = p[0]; folder.value = p[0]; scan({ folder: p[0] }); } } }, t('ui.common.browse')),
      h('button', { class: 'btn btn-primary', type: 'button', disabled: S.scanning, onclick: () => scan({ folder: S.discsFolder }) }, icon('search'), t('ui.discs.look'))),
    h('div', { class: 'row-note' }, h('button', { class: 'btn btn-ghost btn-sm', type: 'button', onclick: async () => { const p = await browse('disc', S.discsFolder, t('ui.discs.pick_file_title')); if (p[0]) scan({ file: p[0] }); } }, icon('disc'), t('ui.discs.add_file'))),
    h('h3', { class: 'gold' }, t('ui.discs.found')),
    discList)));
  renderDiscList();
}

// ---------------------------------------------------------------- where to

function pageWhere(page) {
  const meter = h('div', { class: 'meter' });
  const note = h('div', { class: 'help' });
  async function space() {
    const n = need();
    try { S.free = (await call('/api/space', { path: S.install || '.' })).free; } catch (e) { S.free = null; }
    const over = S.free !== null && n > S.free;
    meter.className = 'meter' + (over ? ' over' : '');
    clear(meter, h('div', { class: 'mtop' }, h('span', null, t('ui.where.needs')), h('span', { class: 'mval' }, h('b', null, size(n)), S.free !== null ? ' ' + t('ui.where.of_free', { free: size(S.free) }) : '')),
      h('div', { class: 'bar' }, h('span', { style: { width: S.free ? Math.min(100, n * 100 / S.free) + '%' : '0%' } })),
      over ? h('div', { class: 'mnote bad-text' }, t('ui.where.not_enough')) : null);
    S.space_ok = !over; nav();
  }
  const input = pathField(S.install, v => { S.install = v; S.installTouched = true; clearTimeout(S.sp); S.sp = setTimeout(space, 300); nav(); }, { label: t('ui.where.folder_label') });
  const portable = S.kind === 'portable';
  // the kind: portable (the default) or per user; the suggested folder follows the kind until the player has chosen one
  const kindBox = v => h('label', { class: 'check kind' },
    h('input', { type: 'radio', name: 'kind', checked: S.kind === v, onchange: () => {
      S.kind = v;
      if (!S.installTouched) S.install = v === 'portable' ? S.st.defaults.install : S.st.defaults.install_peruser;
      renderPage(); nav();
    } }),
    h('span', null, h('b', null, t(v === 'portable' ? 'ui.where.kind_portable' : 'ui.where.kind_peruser')),
      h('span', { class: 'small muted block' }, t(v === 'portable' ? 'ui.where.kind_portable_help' : 'ui.where.kind_peruser_help'))));
  page.append(h('div', { class: 'wiz-cols one-col' }, h('section', { class: 'panel wiz-one', 'aria-labelledby': 'wiz-title' },
    h('h3', { class: 'gold' }, t('ui.where.kind')),
    h('fieldset', { class: 'ask' }, h('legend', { class: 'sr' }, t('ui.where.kind')), kindBox('portable'), kindBox('per-user')),
    h('hr', { class: 'wiz-rule' }),
    h('h3', { class: 'gold' }, t('ui.where.folder')),
    h('p', { class: 'muted' }, t('ui.where.folder_help', { slots: ticked().map(d => t('ui.slot.' + d.slot)).join(', ') })),
    h('p', { class: 'small muted' }, t(portable ? 'ui.where.folder_note_portable' : 'ui.where.folder_note_peruser')),
    h('div', { class: 'row' }, input,
      h('button', { class: 'btn', type: 'button', onclick: async () => { const p = await browse('folder', S.install, t('ui.where.pick_title')); if (p[0]) { S.install = p[0]; S.installTouched = true; input.value = p[0]; space(); } } }, t('ui.common.browse'))),
    meter,
    h('p', { class: 'small muted' }, banksMode() ? t('ui.where.size_help_all', { final: size(est().final), peak: size(est().peak) }) : t('ui.where.size_help_s3', { final: size(est().final) })),
    banksMode() ? h('p', { class: 'small muted' }, t('ui.plan.time_note', { time: t('ui.plan.time_all') })) : null,
    ...(portable ? [] : [h('hr', { class: 'wiz-rule' }),
      h('h3', { class: 'gold' }, t('ui.where.default')),
      h('p', { class: 'muted' }, t('ui.where.default_help')),
      h('label', { class: 'check' }, h('input', { type: 'checkbox', checked: S.noDefault, onchange: e => { S.noDefault = e.target.checked; } }), t('ui.where.not_default'))]),
    note)));
  space();
}

// ---------------------------------------------------------------- saves

async function planSaves() {
  if (!S.savePaths.length) { S.plan = null; renderPage(); nav(); return; }
  S.planning = true; S.planNote = ''; S.plan = null; renderPage(); nav();
  try {
    await call('/api/saves', { action: 'plan', paths: S.savePaths, saves: S.saveFolder });
    const j = await watch();
    if (j.status !== 'done') S.planNote = (j.lines.slice(-3).join(' ') || t('ui.saves.plan_failed'));
    S.plan = { items: j.saves, problems: j.problems };
    S.choice = {};
  } catch (e) { S.planNote = e.message; }
  S.planning = false; renderPage(); nav();
}

// the save folder suggested for the kind: a portable install's own saves folder, else the user's
function usualSaves() {
  if (S.st.saves_fixed) return S.st.defaults.saves;
  return S.kind === 'portable' ? S.install.trim().replace(/[\\/]+$/, '') + '\\saves' : S.st.default_saves;
}
function pageSaves(page) {
  if (!S.saveTouched) S.saveFolder = usualSaves();
  const stateBadge = it => ({
    new: h('span', { class: 'badge ok' }, t('ui.saves.new')),
    same: h('span', { class: 'badge' }, t('ui.saves.same')),
    also: h('span', { class: 'badge warn' }, t('ui.saves.also')),
  }[it.state]);
  const ask = it => h('fieldset', { class: 'ask' },
    h('legend', { class: 'sr' }, t('ui.saves.ask_legend', { name: it.name })),
    ['keep', 'replace'].map(v => h('label', { class: 'check' },
      h('input', { type: 'radio', name: 'c-' + it.id, checked: (S.choice[it.id] || 'keep') === v, onchange: () => { S.choice[it.id] = v; } }),
      t('ui.saves.' + v))));
  const items = S.plan ? S.plan.items : [];
  const counts = k => items.filter(i => i.state === k).length;
  const folder = pathField(S.saveFolder, v => { S.saveFolder = v; S.saveTouched = true; }, { label: t('ui.saves.folder_label') });
  const addTyped = () => { const v = addBox.value.trim().replace(/^"|"$/g, ''); if (v) { S.savePaths = [...new Set([...S.savePaths, v])]; planSaves(); } };
  const addBox = pathField('', () => {}, { label: t('ui.saves.typed_label'), placeholder: t('ui.saves.typed_placeholder'), onEnter: addTyped });
  page.append(h('div', { class: 'wiz-cols one-col' }, h('section', { class: 'panel wiz-one', 'aria-labelledby': 'wiz-title' },
    h('h3', { class: 'gold' }, t('ui.saves.bring')),
    h('p', { class: 'muted' }, t('ui.saves.bring_help')),
    h('div', { class: 'row' },
      h('button', { class: 'btn', type: 'button', onclick: async () => { const p = await browse('files', S.savePaths[0] ? S.savePaths[0] : '', t('ui.saves.pick_files_title')); if (p.length) { S.savePaths = [...new Set([...S.savePaths, ...p])]; planSaves(); } } }, icon('copy'), t('ui.saves.add_files')),
      h('button', { class: 'btn', type: 'button', onclick: async () => { const p = await browse('folder', '', t('ui.saves.pick_folder_title')); if (p.length) { S.savePaths = [...new Set([...S.savePaths, ...p])]; planSaves(); } } }, icon('folder'), t('ui.saves.add_folder')),
      S.savePaths.length ? h('button', { class: 'btn btn-ghost', type: 'button', onclick: () => { S.savePaths = []; S.plan = null; renderPage(); nav(); } }, t('ui.saves.clear')) : null),
    h('div', { class: 'row' }, addBox, h('button', { class: 'btn', type: 'button', onclick: addTyped }, t('ui.saves.add_typed'))),
    S.savePaths.length ? h('ul', { class: 'paths' }, S.savePaths.map(p => h('li', { class: 'mono small' }, p))) : h('p', { class: 'small muted' }, t('ui.saves.skip_help')),
    S.planning ? h('p', { class: 'muted' }, h('span', { class: 'spinner' }), ' ', t('ui.saves.checking')) : null,
    S.planNote ? h('div', { class: 'callout bad' }, icon('alert'), h('div', null, S.planNote)) : null,
    S.plan ? [
      h('p', null, t('ui.saves.summary', { total: items.length, fresh: counts('new'), same: counts('same'), differ: counts('differs') })),
      S.plan.problems.map(p => h('div', { class: 'callout warn' }, icon('alert'), h('div', null, t('ui.saves.problem', { file: p.file }), ' ', h('span', { class: 'small muted' }, p.why)))),
      items.length ? h('div', { class: 'table-wrap save-table' }, h('table', { class: 'list' },
        h('thead', null, h('tr', null, h('th', null, t('ui.saves.col_name')), h('th', null, t('ui.saves.col_what')), h('th', null, t('ui.saves.col_from')), h('th', null, t('ui.saves.col_do')))),
        h('tbody', null, items.map(it => h('tr', null,
          h('td', null, h('code', null, it.name), h('div', { class: 'small muted' }, t('ui.saves.dev_' + it.device))),
          h('td', null, it.comment || '', h('div', { class: 'small muted' }, it.date || '')),
          h('td', { class: 'small muted' }, it.file),
          h('td', null, it.state === 'differs' ? ask(it) : stateBadge(it))))))) : null] : null,
    h('hr', { class: 'wiz-rule' }),
    h('h3', { class: 'gold' }, t('ui.saves.folder')),
    h('p', { class: 'small muted' }, t('ui.saves.folder_help')),
    h('div', { class: 'row' }, folder,
      h('button', { class: 'btn', type: 'button', onclick: async () => { const p = await browse('folder', S.saveFolder, t('ui.saves.folder_pick_title')); if (p[0]) { S.saveFolder = p[0]; S.saveTouched = true; folder.value = p[0]; if (S.savePaths.length) planSaves(); } } }, t('ui.common.browse'))))));
}

// ---------------------------------------------------------------- installing

const clock = sec => sec >= 3600 ? t('ui.run.hm', { h: Math.floor(sec / 3600), m: Math.floor(sec % 3600 / 60) }) : sec >= 60 ? t('ui.run.m', { m: Math.floor(sec / 60) }) : t('ui.run.s', { s: sec });
async function runAll() {
  S.started = true;
  S.run = { phase: 'install', lines: [], progress: null, step: null, error: null, rc: null, savesNote: '' };
  S.result = null;
  goStep(3);
  const R = S.run;
  try {
    const discs = {};
    for (const d of ticked()) discs[d.slot] = d.path;
    await call('/api/install', { folder: S.install, kind: S.kind, discs, linked: linkMap(), no_default: S.noDefault, pointer: S.st.defaults.pointer });
    const j = await watch(ls => { R.lines.push(...ls); renderRun(); }, j => { R.step = j.step; R.progress = j.progress; R.elapsed = j.elapsed; renderRun(); });
    R.rc = j.rc;
    if (j.status !== 'done') { R.phase = 'failed'; R.error = j.status === 'cancelled' ? t('ui.run.cancelled') : lastWords(R.lines); renderRun(); nav(); return; }
    const ptr = R.lines.map(l => /^pointer: (.+?) -> /.exec(l)).find(Boolean);
    const sum = R.lines.map(l => /^\s+(\d+) files, (\d+) MB/.exec(l)).find(Boolean);
    S.result = { folder: S.install, kind: S.kind, noProgram: R.lines.some(l => /^program: sf3pc64\.exe is not beside/.test(l)), pointer: ptr ? ptr[1] : null, files: sum ? +sum[1] : 0, mb: sum ? +sum[2] : 0, saves: null };
    if (S.savePaths.length) {
      R.phase = 'saves'; R.step = 'saves'; renderRun();
      const replace = Object.keys(S.choice).filter(k => S.choice[k] === 'replace');
      await call('/api/saves', { action: 'import', paths: S.savePaths, saves: S.saveFolder, replace });
      const k = await watch(ls => { R.lines.push(...ls); renderRun(); });
      const m = R.lines.map(l => /(\d+) save\(s\) imported/.exec(l)).filter(Boolean).pop();
      S.result.saves = m ? +m[1] : 0;
      if (k.status !== 'done') { R.savesNote = lastWords(R.lines); }
    }
    R.phase = 'done';
  } catch (e) { R.phase = 'failed'; R.error = e.message; }
  renderRun(); nav();
}
const lastWords = lines => lines.filter(l => l.trim()).slice(-4).join('\n');

let runBox = null;
function stageRow(label, state, extra) {
  return h('li', { class: 'stage ' + state },
    state === 'done' ? icon('checkCircle') : state === 'active' ? h('span', { class: 'spinner' }) : state === 'bad' ? icon('xCircle') : icon('dots'),
    h('div', { class: 'stage-main' }, h('div', null, label), extra || null));
}
function renderRun() {
  if (!runBox || !S.run) return;
  const R = S.run;
  const banks = banksMode();
  const order = ['identify', 'files', ...(banks ? ['ports', 'build', 'compose'] : []), 'record'];
  const p = R.progress;
  const stageOf = step => step === null || step === undefined ? 'identify' : step.startsWith('files') ? 'files' : step === 'pipeline:ports' ? 'ports'
    : step === 'banks' ? (p && p.step === 'banks:files' ? 'compose' : 'build') : step;
  const failed = R.phase === 'failed';
  // the engine goes on to the record after a step failed ("failed: banks (run again to retry)"): the failed stage is that one
  const failedStep = failed ? R.lines.map(l => /^failed: ([^,(]+)/.exec(l)).filter(Boolean).map(m => m[1].trim())[0] : null;
  const at = order.indexOf(stageOf(failedStep || R.step));
  const st = id => { const i = order.indexOf(id); return R.phase === 'done' ? 'done' : failed && i === Math.max(at, 0) ? 'bad' : i < at ? 'done' : i === at ? 'active' : 'wait'; };
  // the bar of the stage that is running, from the engine's latest @progress line (its step names the stage)
  const barFor = (id, label) => {
    const mine = p && p.total && ({ files: p.step.startsWith('files:'), ports: p.step === 'pipeline:ports', build: p.step === 'banks:build', compose: p.step === 'banks:files' })[id];
    return mine ? h('div', { class: 'meter' }, h('div', { class: 'mtop' }, h('span', null, ''), h('span', { class: 'mval' }, label(p))),
      h('div', { class: 'bar' }, h('span', { style: { width: Math.round(p.done * 100 / p.total) + '%' } })),
      id === 'files' || id === 'compose' || !p.text ? null : h('div', { class: 'small muted run-note' }, p.text)) : null;
  };
  const filesLabel = q => t('ui.run.files_of', { done: q.done, total: q.total });
  const stagesLabel = q => t('ui.run.stages_of', { done: q.done, total: q.total });
  const slots = ticked().map(d => t('ui.slot.' + d.slot)).join(', ');
  const rows = {
    identify: () => stageRow(t('ui.run.identify'), st('identify')),
    files: () => stageRow(t('ui.run.files', { slots }), st('files'), st('files') === 'active' ? barFor('files', filesLabel) : null),
    ports: () => stageRow(t('ui.run.ports'), st('ports'), st('ports') === 'active' ? barFor('ports', stagesLabel) : null),
    build: () => stageRow(t('ui.run.build'), st('build'), st('build') === 'active' ? [h('div', { class: 'small muted' }, t('ui.run.build_help')), barFor('build', stagesLabel)] : null),
    compose: () => stageRow(t('ui.run.compose'), st('compose'), st('compose') === 'active' ? barFor('compose', filesLabel) : null),
    record: () => stageRow(t('ui.run.record'), st('record')),
  };
  const stages = order.map(id => rows[id]());
  if (S.savePaths.length) stages.push(stageRow(t('ui.run.saves'), R.phase === 'saves' ? 'active' : R.phase === 'done' ? 'done' : 'wait'));
  const logBody = h('div', { class: 'log-body run-log', role: 'log' }, R.lines.map(l => h('div', { class: 'log-line k-out' }, l)));
  const keep = runBox.querySelector('details');
  const was = keep ? keep.open : false;
  clear(runBox,
    h('h3', { class: 'gold' }, R.phase === 'done' ? t('ui.run.done') : failed ? t('ui.run.stopped') : t('ui.run.working')),
    R.phase === 'install' && banks ? h('p', { class: 'small muted' }, t('ui.run.long_help', { time: t('ui.plan.time_all') })) : null,
    R.elapsed ? h('p', { class: 'small muted' }, t('ui.run.elapsed', { time: clock(R.elapsed) })) : null,
    h('ol', { class: 'stages' }, stages),
    failed ? h('div', { class: 'callout bad' }, icon('alert'), h('div', null, h('b', null, t('ui.run.failed_head')), h('pre', { class: 'errtext' }, R.error), h('p', { class: 'small' }, t('ui.run.retry_help')))) : null,
    R.savesNote ? h('div', { class: 'callout warn' }, icon('alert'), h('div', null, t('ui.run.saves_problem'), h('pre', { class: 'errtext' }, R.savesNote))) : null,
    failed ? h('button', { class: 'btn btn-primary', type: 'button', onclick: runAll }, icon('refresh'), t('ui.run.retry')) : null,
    h('details', { class: 'run-details', open: was }, h('summary', null, t('ui.run.details')), logBody));
  logBody.scrollTop = logBody.scrollHeight;
}
function pageInstall(page) {
  runBox = h('section', { class: 'panel wiz-one', 'aria-labelledby': 'wiz-title', 'aria-live': 'polite' });
  page.append(h('div', { class: 'wiz-cols one-col' }, runBox));
  renderRun();
}

// ---------------------------------------------------------------- play

function pageDone(page) {
  const r = S.result || {};
  const played = h('p', { class: 'muted', hidden: true });
  page.append(h('div', { class: 'wiz-cols one-col' }, h('section', { class: 'panel wiz-one', 'aria-labelledby': 'wiz-title' },
    h('h3', { class: 'gold' }, t('ui.play.ready')),
    h('div', { class: 'sum-block' },
      h('div', { class: 'disc-row ok' }, icon('checkCircle'), h('div', null, t('ui.play.installed', { slots: ticked().map(d => t('ui.slot.' + d.slot)).join(', '), files: r.files, size: size((r.mb || 0) * MB) }), h('div', { class: 'what mono' }, r.folder))),
      r.kind === 'portable' ? h('div', { class: 'disc-row ok' }, icon('checkCircle'), h('div', null, t('ui.play.portable'))) :
      r.pointer ? h('div', { class: 'disc-row ok' }, icon('checkCircle'), h('div', null, t('ui.play.default_set'), h('div', { class: 'what mono' }, r.pointer))) :
        h('div', { class: 'disc-row' }, icon('info'), h('div', null, t('ui.play.default_not_set'))),
      r.noProgram ? h('div', { class: 'callout warn' }, icon('alert'), h('div', null, t('ui.play.program_missing'))) : null,
      r.saves !== null && r.saves !== undefined ? h('div', { class: 'disc-row ok' }, icon('checkCircle'), h('div', null, t('ui.play.saves_imported', { n: r.saves }), h('div', { class: 'what mono' }, S.saveFolder))) : null),
    h('button', { class: 'btn btn-primary btn-big play-big', type: 'button', autofocus: true, onclick: async () => {
      try {
        await call('/api/play', { folder: r.folder, kind: r.kind, pointer: r.pointer, saves: S.saveFolder });
        played.hidden = false; played.textContent = t('ui.play.started');
      } catch (e) { toast(e.message, 6000); }
    } }, icon('play'), t('ui.play.play')),
    played,
    h('div', { class: 'row-note' }, h('button', { class: 'btn btn-ghost', type: 'button', onclick: () => call('/api/reveal', { path: r.folder }) }, icon('folderOpen'), t('ui.play.show_folder')),
      h('button', { class: 'btn btn-ghost', type: 'button', onclick: async () => { try { await call('/api/quit', {}); } catch (e) { /* gone already */ } played.hidden = false; played.textContent = t('ui.play.closed'); window.close(); } }, t('ui.play.close'))))));
}

// ---------------------------------------------------------------- the frame

const els = {};
function frame() {
  els.title = h('h2', { class: 'wiz-title', id: 'wiz-title', tabIndex: -1 });
  els.count = h('div', { class: 'wiz-count' });
  els.mark = h('div', { class: 'wiz-mark' });
  els.stepper = h('ol', { class: 'wiz-steps', 'aria-label': t('ui.steps.steps') }, STEPS.map((s, i) => h('li', null, h('button', {
    class: 'wiz-step', type: 'button', onclick: () => { if (canGo(i)) goStep(i); }, 'aria-label': t('ui.steps.step_label', { step: i + 1, steps: STEPS.length, label: t('ui.steps.' + s.id) }),
  }, h('span', { class: 'n' }, String(i + 1)), h('span', { class: 'l' }, t('ui.steps.' + s.id))))));
  els.pages = h('div', { class: 'wiz-pages' });
  els.prev = h('button', { class: 'btn', type: 'button', onclick: () => goStep(S.step - 1) }, t('ui.steps.previous'));
  els.next = h('button', { class: 'btn btn-primary', type: 'button', onclick: onNext }, t('ui.steps.next'));
  $('view-setup').append(
    h('header', { class: 'wiz-head' }, els.mark, h('div', { class: 'wiz-titles' }, els.title, els.count), els.stepper),
    els.pages,
    h('footer', { class: 'wiz-foot' }, h('div', { class: 'wiz-foot-left' }), h('div', { class: 'wiz-foot-right' }, els.prev, els.next)));
}
const canGo = i => !S.started && i <= S.maxStep && i < 3;
function goStep(i) {
  S.step = i; S.maxStep = Math.max(S.maxStep, i);
  renderPage(); nav();
  els.title.focus({ preventScroll: true });
}
function renderPage() {
  const s = STEPS[S.step];
  els.title.textContent = t('ui.steps.title_' + s.id);
  els.count.textContent = t('ui.steps.count', { step: S.step + 1, steps: STEPS.length });
  clear(els.mark, icon(s.icon));
  els.stepper.querySelectorAll('.wiz-step').forEach((b, j) => {
    b.setAttribute('aria-current', j === S.step ? 'step' : 'false');
    b.classList.toggle('done', j < S.step);
    b.disabled = !canGo(j) && j !== S.step;
  });
  const page = h('div', { class: 'wiz-page' });
  clear(els.pages, page);
  [pageDiscs, pageWhere, pageSaves, pageInstall, pageDone][S.step](page);
}
function nav() {
  const i = S.step;
  els.prev.hidden = i === 0 || i >= 3;
  els.next.hidden = i === 4;
  els.next.textContent = i === 2 ? t('ui.steps.install') : t('ui.steps.next');
  els.next.disabled =
    i === 0 ? !ticked().length || S.scanning :
    i === 1 ? !S.install.trim() || S.space_ok === false :
    i === 2 ? S.planning :
    i === 3 ? !(S.run && S.run.phase === 'done') : false;
  if (i === 4) { els.next.hidden = true; }
}
async function onNext() {
  if (S.step === 2) return runAll();
  if (S.step === 4) return;
  goStep(S.step + 1);
}

// the theme: auto (the system's), light, dark
const THEMES = ['auto', 'light', 'dark'], THEME_ICON = { auto: 'auto', light: 'sun', dark: 'moon' };
function getTheme() { try { return localStorage.getItem('sf3b.theme') || 'auto'; } catch (e) { return 'auto'; } }
function setTheme(theme) {
  try { localStorage.setItem('sf3b.theme', theme); } catch (e) { /* private window */ }
  if (theme === 'auto') document.documentElement.removeAttribute('data-theme'); else document.documentElement.setAttribute('data-theme', theme);
  clear($('theme-btn'), icon(THEME_ICON[theme]));
}

async function boot() {
  applyStatic();
  setTheme(new URLSearchParams(location.search).get('theme') || getTheme());
  $('theme-btn').addEventListener('click', () => setTheme(THEMES[(THEMES.indexOf(getTheme()) + 1) % THEMES.length]));
  try { S.st = await call('/api/state'); }
  catch (e) { clear($('view-setup'), h('div', { class: 'page' }, h('div', { class: 'callout bad' }, icon('alert'), h('div', null, t('msg.server_gone'))))); return; }
  S.discsFolder = S.st.defaults.discs; S.install = S.st.defaults.install; S.saveFolder = S.st.defaults.saves; S.kind = S.st.defaults.kind;
  setInterval(() => { call('/api/ping').catch(() => {}); }, 5000);
  frame();
  goStep(0);
  if (S.discsFolder) scan({ folder: S.discsFolder });
}
boot();
