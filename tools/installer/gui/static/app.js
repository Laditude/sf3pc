// The installer's window: five pages (your discs, where to, saves, installing, play), the builder's wizard frame.
// Nothing here installs anything: each button asks the local server (gui/server.py), which runs tools/installer/sf3install.py
// and passes its output on. The look comes from the builder's stylesheet and dom.js (/static/...), all text from /api/wording.

import { h, clear, icon, toast } from '/static/js/dom.js';
import { t, applyStatic } from '/static/js/wording.js';

const $ = id => document.getElementById(id);
const TOKEN = document.querySelector('meta[name=sf3-token]').content;

// the local server ended (nothing answers on its port): say so plainly, once, on every page; never the browser's "Failed to fetch"
function markGone() {
  if (S.gone) return;
  S.gone = true;
  $('views').prepend(h('div', { class: 'callout bad gone-banner', role: 'alert' }, icon('alert'),
    h('div', null, t('msg.server_gone'))));
  if (S.run) renderRun();
}

async function call(path, body) {
  let r;
  try {
    r = await fetch(path, body === undefined ? { cache: 'no-store', headers: { 'X-SF3-Token': TOKEN } } : {      // (every call carries the token, a GET too)
      method: 'POST', headers: { 'Content-Type': 'application/json', 'X-SF3-Token': TOKEN }, body: JSON.stringify(body),
    });
  } catch (e) {                                       // (a network error: the server is not there)
    markGone();
    throw Object.assign(new Error(t('msg.server_gone')), { gone: true });
  }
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

const mkSlots = () => Object.fromEntries(['S1', 'S2', 'S3', 'PD'].map(s => [s, { path: '', link: '' }]));
const S = {
  st: null, step: 0, maxStep: 0, started: false,
  discsFolder: '', slot: mkSlots(), skip: {}, dropped: {}, ident: new Map(), scanRes: null, patch: { path: '', info: null },      // (the paths the player linked, what each is, the folder search)
  install: '', noDefault: false, free: null,
  kind: 'portable', shortcut: false, installTouched: false, saveTouched: false,      // (portable by default: the folder next to the setup; the saves follow the install)
  savePaths: [], saveFolder: '', plan: null, planning: false, planNote: '', choice: {},
  run: null, result: null, earlier: [],       // (earlier: the tries before "Change the discs", their lines and log kept)
};

// ---------------------------------------------------------------- the discs
// One card per scenario slot (the SF3Sync builder's Discs tab): the path the player linked, Browse, what setup made of it.
// A slot takes either the original disc or the English translation's image. (9 Dec 2026, the owner: the second path for
// a translation image beside an original, "unnecessary clutter", is gone from the page; sf3install.py --linked stays for
// the checks.) The folder search below only fills empty paths.

const SLOTS = ['S1', 'S2', 'S3', 'PD'];
const EXPECT = { S1: 'ui.discs.expect_s1', S2: 'ui.discs.expect_s2', S3: 'ui.discs.expect_s3', PD: 'ui.discs.expect_pd' };
// Scenario 3 installs alone (quick); Scenarios 1 and 2 come with it, all three together, because their scenario banks are
// made from the three discs at once (the banks step). The PD is recognised only.
const clean = p => (p || '').trim().replace(/^"+|"+$/g, '');
const key = p => clean(p).toLowerCase();
const isTrans = d => !!(d && (d.translated || d.use === 'translation'));
const isUS = d => /^MK-/.test(d.product || '');

// what setup makes of the path in a row: { path, badge: [class, text], ok, translated, info, msg }
function judge(slot, path, role) {
  path = clean(path);
  const out = (badge, extra) => ({ path, badge, ok: false, ...extra });
  // (a saved link to a .bin with no .cue beside it that names it was left out: carryOn, S.dropped)
  if (!path) return out(['', t('ui.discs.not_chosen')], role === 'main' && S.dropped[slot] ? { msg: t('ui.discs.saved_dropped', { name: S.dropped[slot] }), note: true } : {});
  const info = S.ident.get(key(path));
  if (!info) return out(['', t('ui.discs.checking')], { busy: true });
  if (info.refused) return out(['bad', t('ui.discs.wrong_type')], { msg: info.refused });
  if (info.missing) return out(['bad', t('ui.discs.not_found')], { msg: t('ui.discs.not_found_help') });
  if (info.error) return out(['bad', t('ui.discs.not_this_disc')], { msg: info.error });
  if (info.state !== 'ok' || !info.slot) return out(['bad', t('ui.discs.not_this_disc')], { info, msg: info.message || t('ui.discs.not_a_game_disc') });
  if (info.slot !== slot) return out(['bad', t('ui.discs.another_scenario')], { info, msg: t('ui.discs.this_is_found_not_slot', { found: t('ui.slot.' + info.slot), slot: t('ui.slot.' + slot) }) });
  const tr = isTrans(info);
  if (role === 'link') return tr ? { path, info, ok: true, translated: true, badge: ['ok', t('ui.discs.ready')] }
    : out(['bad', t('ui.discs.not_translation')], { info, msg: t('ui.discs.not_translation_help') });
  if (tr) return { path, info, ok: true, translated: true, badge: ['accent', t('ui.discs.translated_source', { version: info.translation_version || '' })], msg: t('ui.discs.translated_help'), note: true };
  if (info.known && info.use !== 'install') return out(['warn', t('ui.discs.other_version')], { info, msg: info.message || t('ui.discs.other_version_help') });
  return { path, info, ok: true, translated: false, badge: info.known ? ['ok', t('ui.discs.ready')] : ['warn', t('ui.discs.unknown_dump')], msg: info.known ? '' : t('ui.discs.unknown_help') };
}
const main = slot => judge(slot, S.slot[slot].path, 'main');
const link = slot => judge(slot, S.slot[slot].link, 'link');

const installable = slot => S.st.ready_slots.includes(slot);
const valid = slot => installable(slot) && main(slot).ok && !S.skip[slot];
const setComplete = () => ['S3', ...S.st.banks_slots].every(valid);              // all of S3, S1 and S2 linked: the banks can be made
const active = slot => valid(slot) && (!S.st.banks_slots.includes(slot) || setComplete());
const ticked = () => ['S1', 'S2', 'S3'].filter(active).map(slot => ({ slot, path: clean(S.slot[slot].path), translated: main(slot).translated }));
const hasSlot = slot => ticked().some(d => d.slot === slot);
const banksMode = () => S.st.banks_slots.some(hasSlot);
// the translation image linked for each installed original (its English text for the pipeline; a translated image as the
// slot's disc needs no link: the image is the text input as well)
// (the page links none any more, see the cards above; "Carry on" keeps the links an existing install was made with, and
// the plan says so: ui.plan.linked)
const linkMap = () => !S.resume ? {} :
  Object.fromEntries(ticked().filter(d => !d.translated && link(d.slot).ok).map(d => [d.slot, clean(S.slot[d.slot].link)]));
// what the install takes: the figures measured on the owner's discs (docs/INSTALL.md "The banks")
const EST = { s3: { final: 0.45 * GB, peak: 0.5 * GB }, all: { final: 3.3 * GB, peak: 4.5 * GB } };
const est = () => banksMode() ? EST.all : EST.s3;
const need = () => est().peak;

// "Install this scenario": S1 and S2 go together (and with S3); S3 alone is the quick install
function setUse(slot, on) {
  const group = S.st.banks_slots.includes(slot) ? [...S.st.banks_slots] : [slot];
  if (on) { for (const s of group) S.skip[s] = false; if (group.length > 1) S.skip.S3 = false; }
  else { for (const s of group) S.skip[s] = true; if (slot === 'S3') for (const s of S.st.banks_slots) S.skip[s] = true; }
}

// ---- looking at images: one at a time (the server runs one job at a time)

let queue = Promise.resolve();
const inQueue = fn => (queue = queue.then(fn, fn));

// polls the running job until it ends; ON_LINES / ON_JOB are called with each update; resolves to the last view
async function watch(onLines, onJob) {
  let since = 0;
  for (;;) {
    const j = await call('/api/job?since=' + since);
    since = j.n ?? since;
    if (onLines && j.lines && j.lines.length) onLines(j.lines);
    if (onJob) onJob(j);
    if (j.status !== 'running') return j;
    await new Promise(r => setTimeout(r, 300));
  }
}

// what one path is, remembered by path; the page draws again when it is known
function identify(path) {
  path = clean(path);
  if (!path || S.ident.has(key(path))) return Promise.resolve();
  S.ident.set(key(path), null);
  return inQueue(async () => {
    let info;
    try {
      const r = await call('/api/scan', { file: path });
      if (r.started) info = (await watch()).discs[0] || { error: t('ui.discs.not_a_game_disc') };
      else if (r.refused) info = { refused: r.refused };      // (26 Dec 2026, the owner: a .cue or an .iso only) refused at once
      else info = { missing: true };
    } catch (e) { info = { error: e.message }; }
    S.ident.set(key(path), info);
    renderDiscs(); nav();
  });
}

function setPath(slot, field, path) {
  S.slot[slot][field] = clean(path);
  const p = S.slot[slot][field];
  identify(p);
  renderDiscs(); nav();
}

// ---- the folder helper: fills the slots that have no path yet, never one the player set

async function findIn(folder) {
  folder = clean(folder);
  if (!folder) return;
  const R = S.scanRes = { busy: true, folder, images: [], note: '', where: {} };
  renderDiscs(); nav();
  try {
    const r = await inQueue(() => call('/api/scan', { folder }));
    if (!r.started) { R.note = t('msg.no_cue_files'); }
    else {
      const j = await inQueue(() => watch(() => {}, job => { R.images = job.discs; renderDiscs(); }));
      R.images = j.discs;
      for (const d of R.images) if (!d.error) S.ident.set(key(d.path), d);
      fillFrom(R);
      if (!R.images.length) R.note = t('msg.no_cue_files');
    }
  } catch (e) { R.note = e.message; }
  R.busy = false;
  renderDiscs(); nav();
}

function fillFrom(R) {
  const good = R.images.filter(d => !d.error && d.state === 'ok' && d.slot).sort((a, b) => a.path.localeCompare(b.path));
  for (const slot of SLOTS) {
    const mine = good.filter(d => d.slot === slot);
    const orig = mine.find(d => !isTrans(d) && !(d.known && d.use !== 'install'));
    // (the newest translation when a folder holds several: an older backup sorts first by path)
    const ver = d => (String(d.translation_version || '').match(/\d+/g) || []).map(Number);
    const newer = (a, b) => { const x = ver(a), y = ver(b); for (let i = 0; i < Math.max(x.length, y.length); i++) if ((x[i] || 0) !== (y[i] || 0)) return (x[i] || 0) > (y[i] || 0); return false; };
    const tr = mine.filter(isTrans).reduce((best, d) => !best || newer(d, best) ? d : best, null);
    const e = S.slot[slot];
    // (9 Dec 2026) the translation's image first: with the link box gone it is the only way to English text until the
    // shared pipeline builds an original disc with the Patches folder's text (SF3 Decomp BUILDER_MODS.md "comes later")
    const pickd = tr || orig;
    if (!e.path && pickd) { e.path = pickd.path; R.where[pickd.path] = t('ui.discs.put_disc', { slot: t('ui.slot.' + slot) }); }
  }
}

async function browse(kind, start, title) {
  try { return (await call('/api/pick', { kind, start, title })).paths; }
  catch (e) { toast(e.message, 6000); return []; }
}

// ---- drawing

const bytesText = n => size(n);
// the six facts setup reads from a disc; with no disc yet the same rows hold dashes, so the card keeps its size
const DETAIL_KEYS = ['ui.discs.what_it_is', 'ui.discs.product_code', 'ui.discs.version', 'ui.discs.which_form', 'ui.discs.language', 'ui.discs.size'];
function detailsList(info) {
  if (!info) return h('div', { class: 'ident empty' }, h('dl', { class: 'kv' },
    DETAIL_KEYS.map(k => [h('dt', null, t(k)), h('dd', null, '—')])));
  const tr = isTrans(info);
  // (a value too long for its line ends in "…"; its whole text is the row's tooltip)
  requestAnimationFrame(() => document.querySelectorAll('.disc-card .kv > dd').forEach(d => { d.title = d.textContent; }));
  return h('div', { class: 'ident' }, h('dl', { class: 'kv' },
    h('dt', null, t('ui.discs.what_it_is')), h('dd', null, info.title || info.name || ''),
    h('dt', null, t('ui.discs.product_code')), h('dd', null, info.product || ''),
    h('dt', null, t('ui.discs.version')), h('dd', null, (info.version || '').replace(/^V/i, '')),
    h('dt', null, t('ui.discs.which_form')), h('dd', null, tr ? t('ui.discs.the_english_translation_s_image') : isUS(info) ? t('ui.discs.original_disc_us') : t('ui.discs.original_disc_japanese')),
    h('dt', null, t('ui.discs.language')), h('dd', null, tr ? t('ui.discs.english_translation_translation_version', { translation_version: info.translation_version }) : isUS(info) ? t('ui.common.english') : t('ui.common.japanese')),
    h('dt', null, t('ui.discs.size')), h('dd', null, bytesText(info.bytes || 0))));
}

// a path row: the full path in a box and Browse; the badge says what setup made of it
function pathRow(slot, field, j, label, pickTitle, showLabel, off) {
  const inp = h('input', { class: 'input mono', type: 'text', spellcheck: false, value: S.slot[slot][field], title: S.slot[slot][field], placeholder: t('ui.discs.path_placeholder'), 'aria-label': label,
    disabled: !!off, onchange: e => setPath(slot, field, e.target.value), onkeydown: e => { if (e.key === 'Enter') setPath(slot, field, e.target.value); } });
  return h('div', { class: 'link-row' + (off ? ' off' : '') },
    showLabel ? h('div', { class: 'link-label' }, h('span', null, label), j.path || j.busy ? h('span', { class: 'badge ' + j.badge[0] }, j.busy ? [h('span', { class: 'spinner' }), ' '] : null, j.badge[1]) : null) : null,
    h('div', { class: 'path-row' }, h('div', { style: { flex: 1, minWidth: 0 } }, inp),
      h('button', { class: 'btn', type: 'button', disabled: !!off, onclick: async () => {
        const p = await browse('disc', S.slot[slot][field] || S.discsFolder, pickTitle);
        if (p[0]) setPath(slot, field, p[0]);
      } }, t('ui.common.browse'))));
}

function discCard(slot) {
  const m = main(slot);
  const needsSet = installable(slot) && m.ok && S.st.banks_slots.includes(slot) && !setComplete() && !S.skip[slot];
  const waits = !installable(slot) && m.ok;
  const head = waits ? ['planned', t('ui.discs.waits')] : needsSet ? ['planned', t('ui.discs.needs_set')] : m.badge;
  const slotName = t('ui.slot.' + slot);
  const canUse = installable(slot) && m.ok;
  // every card draws the same parts in every state (details as dashes, the messages in a box of their own), so a card
  // keeps its size and place when a disc is added: the builder's fixed cards
  const msgs = [m.msg ? h('div', { class: 'msg ' + (m.note ? 'note' : m.ok ? 'warn' : 'bad') }, m.msg) : null,
    waits ? h('div', { class: 'msg note' }, t('ui.discs.waits_help')) : null,
    needsSet ? h('div', { class: 'msg note' }, t('ui.discs.needs_set_help')) : null];
  return h('div', { class: 'card disc-card' },
    h('div', { class: 'card-head' }, h('div', { class: 'card-icon' }, icon('disc')),
      h('div', null, h('h3', null, slotName), h('div', { class: 'sub' }, t('ui.discs.either_the_original_disc') + t(EXPECT[slot]) + t('ui.discs.or_the_translation_s_english_image'))),
      h('span', { class: 'badge ' + head[0] }, m.busy ? [h('span', { class: 'spinner' }), ' '] : null, head[1])),
    pathRow(slot, 'path', { ...m, badge: m.badge }, t('ui.discs.disc_image') + ' ' + slotName.toLowerCase(), t('ui.discs.choose_your_slot_disc_image', { slot: slotName })),
    detailsList(m.info && (m.ok || m.badge[1] === t('ui.discs.other_version')) ? m.info : null),
    h('div', { class: 'msgs' }, msgs),
    h('label', { class: 'check use-box' + (canUse ? '' : ' off') },
      h('input', { type: 'checkbox', checked: canUse && !S.skip[slot], disabled: !canUse,
        onchange: e => { setUse(slot, e.target.checked); renderDiscs(); nav(); } }),
      t(S.st.banks_slots.includes(slot) ? 'ui.discs.use_banks' : 'ui.discs.use_s3')));
}

function patchCard() {
  const p = S.patch, i = p.info;
  const badge = !p.path ? ['', t('ui.discs.not_chosen')] : !i ? ['', t('ui.discs.checking')] : i.state === 'ok' ? ['ok', t('ui.discs.ready')] : !i.found ? ['bad', t('ui.discs.not_found')] : ['bad', t('ui.discs.not_this_disc')];
  const inp = h('input', { class: 'input mono', type: 'text', spellcheck: false, value: p.path, placeholder: t('ui.discs.patch_placeholder'), 'aria-label': t('ui.discs.patch_title'),
    onchange: e => setPatch(e.target.value), onkeydown: e => { if (e.key === 'Enter') setPatch(e.target.value); } });
  const ok = i && i.state === 'ok';
  return h('div', { class: 'card disc-card patch-card' },
    h('div', { class: 'card-head' }, h('div', { class: 'card-icon' }, icon('folder')),
      h('div', null, h('h3', null, t('ui.discs.patch_title')), h('div', { class: 'sub' }, t('ui.discs.patch_sub'))),
      h('span', { class: 'badge ' + badge[0] }, badge[1])),
    h('div', { class: 'path-row' }, h('div', { style: { flex: 1, minWidth: 0 } }, inp),
      h('button', { class: 'btn', type: 'button', onclick: async () => { const x = await browse('folder', p.path || S.discsFolder, t('ui.discs.choose_patch')); if (x[0]) setPatch(x[0]); } }, t('ui.common.browse'))),
    h('div', { class: 'ident' + (ok ? '' : ' empty') }, h('dl', { class: 'kv' }, h('dt', null, t('ui.discs.patch_items')), h('dd', null, ok ? String(i.items) : '—'),
      h('dt', null, t('ui.discs.used')), h('dd', null, ok ? t('ui.discs.patch_used') : '—'))),
    h('div', { class: 'msgs short' }, i && i.state !== 'ok' && p.path ? h('div', { class: 'msg bad' }, t(i.found ? 'ui.discs.patch_none' : 'ui.discs.not_found_help')) : null),
    h('div', { class: 'msg note' }, t('ui.discs.patch_note')));
}

async function setPatch(path) {
  const p = S.patch;
  p.path = clean(path); p.info = null;
  renderDiscs(); nav();
  if (!p.path) return;
  try { p.info = await call('/api/patch', { path: p.path }); } catch (e) { p.info = { state: 'wrong', found: true, items: 0 }; }
  renderDiscs(); nav();
}

// ---------------------------------------------------------------- open an install (pmove, 10 Dec 2026)

// an install the player has already, chosen with the folder dialog: a portable install moved away from beside the setup is
// found by setup no more (server.py installed_folder). Its launcher opens in its own window (/api/launcher, as the last
// page's button); setup's closes
async function openInstall() {
  const p = await browse('folder', '', t('ui.discs.open_install_title'));
  if (!p[0]) return;
  try {
    await call('/api/launcher', { folder: p[0] });
    toast(t('ui.play.launcher_opened'), 6000);
    try { await call('/api/quit', {}); } catch (e) { /* gone already */ }
    window.close();
  } catch (e) { toast(e.message, 6000); }
}

// ---------------------------------------------------------------- carry on (an install folder that stopped)

// what the chosen folder already holds (its install record): offered as "Carry on" when its last run did not finish
let existingTimer = null;
async function checkExisting(folder) {
  folder = clean(folder);
  try { S.existing = folder ? await call('/api/existing', { folder }) : null; } catch (e) { S.existing = null; }
  if (S.existing) S.existing.folder = folder;
  if (S.onExisting) S.onExisting();
}
const stoppedAt = e => { const u = e.unfinished.filter(k => k !== 'record'); return (u.length ? u : e.unfinished).join(', '); };

function resumeCallout() {
  const e = S.existing;
  if (e && e.running && !S.started) return h('div', { class: 'callout warn resume-callout' }, icon('info'), h('div', null,
    h('b', null, t('ui.resume.running_head')), h('p', { class: 'small' }, t('ui.resume.running', { folder: e.folder }))));
  if (!e || !e.found || !e.readable || !e.unfinished.length || S.started) return null;
  const miss = e.missing || [];
  return h('div', { class: 'callout warn resume-callout' }, icon('info'), h('div', null,
    h('b', null, t('ui.resume.head')),
    h('p', { class: 'small' }, t('ui.resume.text', { folder: e.folder, steps: stoppedAt(e) })),
    miss.length ? h('p', { class: 'small bad-text' }, t('ui.resume.missing', { list: miss.map(base).join(', ') })) : null,
    h('button', { class: 'btn btn-primary', type: 'button', disabled: !!miss.length, onclick: carryOn }, icon('refresh'), t('ui.resume.button'))));
}

// fills the discs, the folder and the kind from the record, then goes to the saves page, where the button says "Carry on"
// (the discs page when a saved link was left out: a .bin with no .cue beside it that names it)
async function carryOn() {
  const e = S.existing;
  S.kind = e.kind; S.install = e.folder; S.installTouched = true; S.saveTouched = false; S.resume = true;
  for (const s of SLOTS) { S.slot[s] = { path: '', link: '' }; S.skip[s] = false; }
  // (26 Dec 2026, the owner: a .cue or an .iso only) the record's links as the page takes them now (setup_core.saved_disc): a
  // .bin moved to the .cue beside it that names it; a .bin without one is left out and its slot asks for a new file
  const pd = e.page_discs || e.discs || {}, pl = e.page_linked || e.linked || {};
  S.dropped = { ...(e.dropped || {}) };
  for (const [s, p] of Object.entries(pd)) if (p) S.slot[s].path = p;
  for (const [s, p] of Object.entries(pl)) if (p && p !== pd[s]) S.slot[s].link = p;
  await Promise.all(SLOTS.flatMap(s => [S.slot[s].path, S.slot[s].link]).filter(Boolean).map(identify));
  await queue;
  if (e.translation) await setPatch(e.translation); else { S.patch = { path: '', info: null }; }
  S.onExisting = null;
  goStep(Object.keys(S.dropped).length ? 0 : 2);
}

function scanBox() {
  const inp = h('input', { class: 'input mono', type: 'text', spellcheck: false, value: S.discsFolder, placeholder: t('ui.discs.folder_placeholder'), 'aria-label': t('ui.discs.folder_label'),
    oninput: e => { S.discsFolder = e.target.value; }, onkeydown: e => { if (e.key === 'Enter') findIn(S.discsFolder); } });
  const R = S.scanRes;
  return h('div', { class: 'scan-box' },
    h('p', { class: 'muted', style: { margin: 0 } }, t('ui.discs.where_help')),
    h('div', { class: 'row' }, h('div', { class: 'grow' }, inp),
      h('button', { class: 'btn', type: 'button', onclick: async () => { const p = await browse('folder', S.discsFolder, t('ui.discs.pick_title')); if (p[0]) { S.discsFolder = p[0]; findIn(p[0]); } } }, t('ui.common.browse')),
      h('button', { class: 'btn btn-primary', type: 'button', disabled: !!(R && R.busy), onclick: () => findIn(S.discsFolder) }, icon('search'), t('ui.discs.look'))),
    R ? scanResults(R) : null);
}

function scanResults(R) {
  const shown = R.images.filter(d => !d.error && d.state === 'ok' && d.slot);
  const others = R.images.length - shown.length;
  return h('div', null,
    R.busy ? h('p', { class: 'muted' }, h('span', { class: 'spinner' }), ' ', t('ui.discs.looking', { n: R.images.length })) : null,
    R.note ? h('p', { class: 'muted' }, R.note) : null,
    !R.busy && !R.note && !shown.length ? h('p', { class: 'muted' }, t('ui.discs.no_shining_force_iii_disc_images')) : null,
    shown.length ? h('div', { class: 'table-wrap' }, h('table', { class: 'list' },
      h('thead', null, h('tr', null, h('th', null, t('ui.discs.what_it_is')), h('th', null, t('ui.common.file')), h('th', null, ''))),
      h('tbody', null, shown.map(d => h('tr', null,
        h('td', null, icon('checkCircle'), ' ', t('ui.slot.' + d.slot), ' · ', isTrans(d) ? t('ui.discs.the_english_translation_s_image') : isUS(d) ? t('ui.discs.original_disc_us') : t('ui.discs.original_disc_japanese')),
        h('td', null, h('code', null, d.path.slice(R.folder.length).replace(/^[\\/]/, '') || base(d.path))),
        h('td', { style: { textAlign: 'right' } }, R.where[d.path] ? h('span', { class: 'badge ok' }, R.where[d.path]) : h('span', { class: 'small muted' }, t('ui.discs.not_placed')))))))) : null,
    others ? h('p', { class: 'small muted', style: { marginTop: '8px' } }, t('ui.discs.others', { n: others })) : null);
}

// what the install will do: the size and the time, before anything starts
function planPanel() {
  const e = est();
  return h('div', { class: 'callout plan' }, icon('info'), h('div', null,
    h('b', null, banksMode() ? t('ui.plan.all_head') : t('ui.plan.s3_head')),
    h('p', { class: 'small' }, banksMode()
      ? t('ui.plan.all', { final: size(e.final), peak: size(e.peak), time: t('ui.plan.time_all') })
      : t('ui.plan.s3', { final: size(e.final), time: t('ui.plan.time_s3') })),
    banksMode() ? h('p', { class: 'small muted' }, t('ui.plan.all_untick')) : (setComplete() ? h('p', { class: 'small muted' }, t('ui.plan.s3_tick')) : null),
    Object.keys(linkMap()).length ? h('p', { class: 'small muted' }, t('ui.plan.linked', { slots: Object.keys(linkMap()).map(s => t('ui.slot.' + s)).join(', ') })) : null,
    ticked().some(d => d.translated) ? h('p', { class: 'small muted' }, t('ui.plan.translated', { slots: ticked().filter(d => d.translated).map(d => t('ui.slot.' + d.slot)).join(', ') })) : null));
}

let discBox = null;
function renderDiscs() {
  if (!discBox) return;
  const top = discBox.parentElement ? discBox.parentElement.scrollTop : 0;
  clear(discBox,
    h('h3', { class: 'gold' }, t('ui.discs.your_discs')),
    h('p', { class: 'muted' }, t('ui.discs.intro')),
    h('p', { class: 'small muted open-install' }, t('ui.discs.open_install_lead'), ' ',
      h('button', { class: 'btn btn-sm', type: 'button', onclick: openInstall }, icon('folderOpen'), ' ', t('ui.discs.open_install'))),
    resumeCallout(),
    // the cards first, in fixed places (two columns, the patch folder across both); what the install will do comes after
    // them, so its panel growing never moves a card
    h('div', { class: 'grid-cards discs' }, SLOTS.map(discCard), patchCard()),
    ticked().length ? planPanel() : h('p', { class: 'small muted plan-none' }, t('ui.discs.none_yet')),
    h('div', { class: 'section-title' }, h('h3', null, t('ui.discs.find_discs_in_a_folder'))),
    scanBox());
  // long paths: show their end (the file's name)
  requestAnimationFrame(() => { discBox.querySelectorAll('.path-row .input').forEach(i => { i.scrollLeft = i.scrollWidth; }); if (discBox.parentElement) discBox.parentElement.scrollTop = top; });
}

function pageDiscs(page) {
  discBox = h('section', { class: 'panel wiz-one wiz-discs', 'aria-labelledby': 'wiz-title', 'aria-live': 'polite' });
  page.append(h('div', { class: 'wiz-cols one-col discs-cols' }, discBox));
  S.onExisting = renderDiscs;
  renderDiscs();
}

function pathField(value, onInput, { placeholder = '', onEnter, label }) {
  return h('input', { class: 'input mono', type: 'text', value, spellcheck: false, placeholder, 'aria-label': label,
    oninput: e => onInput(e.target.value), onkeydown: e => { if (e.key === 'Enter' && onEnter) onEnter(); } });
}

// ---------------------------------------------------------------- where to

function pageWhere(page) {
  const meter = h('div', { class: 'meter' });
  const note = h('div', { class: 'help' });
  async function space() {
    const n = need();
    let problem = '';
    try { const r = await call('/api/space', { path: S.install || '.', check: !!S.install.trim() }); S.free = r.free; problem = r.problem || ''; } catch (e) { S.free = null; }
    const over = S.free !== null && n > S.free;
    meter.className = 'meter' + (over ? ' over' : '');
    clear(meter, h('div', { class: 'mtop' }, h('span', null, t('ui.where.needs')), h('span', { class: 'mval' }, h('b', null, size(n)), S.free !== null ? ' ' + t('ui.where.of_free', { free: size(S.free) }) : '')),
      h('div', { class: 'bar' }, h('span', { style: { width: S.free ? Math.min(100, n * 100 / S.free) + '%' : '0%' } })),
      over ? h('div', { class: 'mnote bad-text' }, t('ui.where.not_enough')) : null,
      problem ? h('div', { class: 'mnote bad-text' }, problem) : null);        // (a drive root, a folder of other things, a path too long: the server's words)
    S.space_ok = !over && !problem; nav();
  }
  const resumeBox = h('div');
  S.onExisting = () => clear(resumeBox, resumeCallout());
  const input = pathField(S.install, v => { S.install = v; S.installTouched = true; clearTimeout(S.sp); S.sp = setTimeout(() => { space(); checkExisting(v); }, 300); nav(); }, { label: t('ui.where.folder_label') });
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
    resumeBox,
    h('h3', { class: 'gold' }, t('ui.where.kind')),
    h('fieldset', { class: 'ask' }, h('legend', { class: 'sr' }, t('ui.where.kind')), kindBox('portable'), kindBox('per-user')),
    h('hr', { class: 'wiz-rule' }),
    h('h3', { class: 'gold' }, t('ui.where.folder')),
    h('p', { class: 'muted' }, t('ui.where.folder_help', { slots: ticked().map(d => t('ui.slot.' + d.slot)).join(', ') })),
    h('p', { class: 'small muted' }, t(portable ? 'ui.where.folder_note_portable' : 'ui.where.folder_note_peruser')),
    h('div', { class: 'row' }, input,
      h('button', { class: 'btn', type: 'button', onclick: async () => { const p = await browse('folder', S.install, t('ui.where.pick_title')); if (p[0]) { S.install = p[0]; S.installTouched = true; input.value = p[0]; space(); checkExisting(p[0]); } } }, t('ui.common.browse'))),
    meter,
    h('p', { class: 'small muted' }, banksMode() ? t('ui.where.size_help_all', { final: size(est().final), peak: size(est().peak) }) : t('ui.where.size_help_s3', { final: size(est().final) })),
    banksMode() ? h('p', { class: 'small muted' }, t('ui.plan.time_note', { time: t('ui.plan.time_all') })) : null,
    ...(portable ? [h('hr', { class: 'wiz-rule' }),
      h('h3', { class: 'gold' }, t('ui.where.shortcut')),
      h('label', { class: 'check kind' }, h('input', { type: 'checkbox', id: 'shortcut-box', checked: S.shortcut, onchange: e => { S.shortcut = e.target.checked; } }),
        h('span', null, h('b', null, t('ui.where.shortcut_box')), h('span', { class: 'small muted block' }, t('ui.where.shortcut_help'))))] : []),
    ...(portable ? [] : [h('hr', { class: 'wiz-rule' }),
      h('h3', { class: 'gold' }, t('ui.where.default')),
      h('p', { class: 'muted' }, t('ui.where.default_help')),
      h('label', { class: 'check' }, h('input', { type: 'checkbox', checked: S.noDefault, onchange: e => { S.noDefault = e.target.checked; } }), t('ui.where.not_default'))]),
    note)));
  space();
  S.onExisting();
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
// What stopped a run, from the engine's own lines: its "failed:" lines, the builder's BAD line and the line before it ("builder said:"),
// and the log file's full path ("log file:"). Nothing recognised (a crash): the last words.
function causeOf(lines, facts) {
  const failed = lines.filter(l => /^\s*failed: /.test(l)).map(l => l.trim());
  const said = lines.filter(l => /^\s*builder said: /.test(l)).map(l => l.replace(/^\s*builder said: /, '').replace(/^\[\s*[\d.]+\]\s*/, ''));
  const lg = (facts || {}).log_file;                           // (an "@json" line: the path as it is, whatever characters it has)
  return { failed: failed.length || said.length ? failed : [lastWords(lines)], said, log: lg || '' };
}
const causeText = c => [...c.failed, ...(c.said.length ? [t('ui.run.builder_said'), ...c.said.map(s => '  ' + s)] : []), ...(c.log ? [t('ui.run.log_file') + ' ' + c.log] : [])].join('\n');
const dirOf = p => p.replace(/[\\/][^\\/]*$/, '');

async function runAll() {
  S.started = true;
  const again = !!(S.run && S.run.phase === 'failed' && !S.run.gone);       // "Try again": the same run goes on (its details stay), the engine resumes
  if (again) {
    const R0 = S.run;
    R0.history.push({ n: R0.attempt, cause: R0.cause });
    R0.attempt++;
    R0.lines.push('', '----- ' + t('ui.run.attempt', { n: R0.attempt }) + ' -----');
    Object.assign(R0, { from: R0.lines.length, phase: 'install', cause: null, progress: null, step: null, rc: null, elapsed: 0, refused: false });
  } else {
    S.run = { phase: 'install', lines: [], from: 0, attempt: 1, history: [], cause: null, progress: null, step: null, rc: null, savesNote: '', gone: false };
  }
  S.result = null;
  if (S.step !== 3) goStep(3); else { renderRun(); nav(); }
  const R = S.run;
  try {
    const discs = {};
    for (const d of ticked()) discs[d.slot] = d.path;
    const patch = S.patch.info && S.patch.info.state === 'ok' ? S.patch.info.path : '';
    await call('/api/install', { folder: S.install, kind: S.kind, discs, linked: linkMap(), translation: patch, no_default: S.noDefault, shortcut: S.kind === 'portable' && S.shortcut, pointer: S.st.defaults.pointer });
    const j = await watch(ls => { R.lines.push(...ls); renderRun(); }, j => { R.step = j.step; R.progress = j.progress; R.elapsed = j.elapsed; renderRun(); });
    R.rc = j.rc;
    if (j.status !== 'done') {
      R.phase = 'failed';
      R.cause = causeOf(R.lines.slice(R.from), j.facts);
      R.refused = !!(j.facts && j.facts.preflight_refused && j.facts.new_install);    // (the check refused a new install's discs: nothing built)
      renderRun(); nav(); return;
    }
    const ptr = (j.facts || {}).pointer;                        // (an "@json" line from the engine, not the text of the "pointer:" line)
    const sum = R.lines.map(l => /^\s+(\d+) files, (\d+) MB/.exec(l)).find(Boolean);
    S.result = { folder: S.install, kind: S.kind, noProgram: R.lines.some(l => /^program: sf3pc64\.exe is not beside/.test(l)), pointer: ptr || null, files: sum ? +sum[1] : 0, mb: sum ? +sum[2] : 0, saves: null };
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
  } catch (e) { R.phase = 'failed'; R.gone = !!e.gone; R.cause = { failed: [e.message], said: [], log: '' }; }
  renderRun(); nav();
}
const lastWords = lines => lines.filter(l => l.trim()).slice(-4).join('\n');
// (26 Dec 2026, the lead: A) "Change the discs": the check refused a new install's discs and nothing was built. What those tries
// made in the folder is removed (/api/forget), their lines and log stay in the page; back to the discs with every choice kept,
// the step buttons and Previous as before a run; the next Install is a new run.
async function changeDiscs() {
  const R = S.run;
  let kept;
  try { kept = await call('/api/forget', { folder: S.install }); } catch (e) { toast(e.message, 8000); return; }
  S.earlier.push({ n: S.earlier.length + 1, lines: R.lines.slice(), cause: { ...R.cause, log: '' }, log: kept.log || '' });     // (its log file is gone: its text is kept)
  S.run = null; S.result = null; S.started = false;
  goStep(0);
}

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
  const stageOf = step => step === null || step === undefined || step === 'preflight' ? 'identify' : step.startsWith('files') || step === 'trv' || step === 'wcdata' ? 'files' : step === 'pipeline:ports' ? 'ports'
    : step === 'banks' ? (p && p.step === 'banks:files' ? 'compose' : 'build') : step;
  const failed = R.phase === 'failed';
  // the engine goes on to the record after a step failed ("failed: banks (run again to retry)"): the failed stage is that one
  const failedStep = failed ? R.lines.slice(R.from).map(l => /^failed: ([^,(]+)/.exec(l)).filter(Boolean).map(m => m[1].trim())[0] : null;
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
  const keep = runBox.querySelector('details.run-main');
  const was = keep ? keep.open : false;
  clear(runBox,
    h('h3', { class: 'gold' }, R.phase === 'done' ? t('ui.run.done') : failed ? t('ui.run.stopped') : t('ui.run.working')),
    R.phase === 'install' && banks ? h('p', { class: 'small muted' }, t('ui.run.long_help', { time: t('ui.plan.time_all') })) : null,
    R.elapsed ? h('p', { class: 'small muted' }, t('ui.run.elapsed', { time: clock(R.elapsed) })) : null,
    h('ol', { class: 'stages' }, stages),
    failed ? h('div', { class: 'callout bad' }, icon('alert'), h('div', null,
      h('b', null, R.gone || S.gone ? t('ui.run.gone_head') : t('ui.run.failed_head')),
      h('div', { class: 'small muted' }, t('ui.run.cause_head')),
      h('pre', { class: 'errtext' }, causeText(R.cause)),
      !R.gone && !S.gone ? h('div', { class: 'row' },
        R.refused ? h('button', { class: 'btn', type: 'button', onclick: changeDiscs }, icon('disc'), t('ui.run.change_discs')) : null,
        h('button', { class: 'btn', type: 'button', onclick: () => call('/api/reveal', { path: R.cause.log ? dirOf(R.cause.log) : S.install + '\\logs' }).catch(e => toast(e.message, 6000)) }, icon('folderOpen'), t('ui.run.open_logs'))) : null,
      h('p', { class: 'small' }, R.gone || S.gone ? t('msg.server_gone') : t('ui.run.retry_help')))) : null,
    ...(R.phase === 'done' ? [] : R.history).map(x => h('details', { class: 'run-details' }, h('summary', null, t('ui.run.earlier', { n: x.n })), h('pre', { class: 'errtext' }, causeText(x.cause)))),
    ...S.earlier.map(x => h('details', { class: 'run-details' }, h('summary', null, t('ui.run.before_change', { n: x.n })),
      h('pre', { class: 'errtext' }, [causeText(x.cause), x.lines.join('\n'), x.log].filter(Boolean).join('\n\n')))),
    R.savesNote ? h('div', { class: 'callout warn' }, icon('alert'), h('div', null, t('ui.run.saves_problem'), h('pre', { class: 'errtext' }, R.savesNote))) : null,
    failed && !R.gone && !S.gone ? h('button', { class: 'btn btn-primary', type: 'button', onclick: runAll }, icon('refresh'), t('ui.run.retry')) : null,
    h('details', { class: 'run-details run-main', open: was }, h('summary', null, t('ui.run.details')), logBody));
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
    // (launcher, 9 Dec 2026) the launcher of this install (Play, Profiles, Mods) in its own window; setup's closes
    h('button', { class: 'btn btn-primary btn-big play-big', type: 'button', autofocus: true, onclick: async () => {
      try {
        await call('/api/launcher', { folder: r.folder });
        played.hidden = false; played.textContent = t('ui.play.launcher_opened');
        try { await call('/api/quit', {}); } catch (e) { /* gone already */ }
        window.close();
      } catch (e) { toast(e.message, 6000); }
    } }, icon('layers'), t('ui.play.open_launcher')),
    h('p', { class: 'small muted' }, t('ui.play.launcher_help')),
    h('button', { class: 'btn', type: 'button', onclick: async () => {
      try {
        await call('/api/play', { folder: r.folder, kind: r.kind, pointer: r.pointer, saves: S.saveFolder });
        played.hidden = false; played.textContent = t('ui.play.started');
      } catch (e) { toast(e.message, 6000); }
    } }, icon('play'), t('ui.play.play')),
    played,
    h('div', { class: 'row-note' }, h('button', { class: 'btn btn-ghost', type: 'button', onclick: () => call('/api/reveal', { path: r.folder }) }, icon('folderOpen'), t('ui.play.show_folder')),
      h('button', { class: 'btn btn-ghost', type: 'button', onclick: async () => { try { await call('/api/quit', {}); } catch (e) { if (!e.gone) { toast(e.message, 6000); return; } /* gone already */ } played.hidden = false; played.textContent = t('ui.play.closed'); window.close(); } }, t('ui.play.close'))))));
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
  els.next.textContent = i === 2 ? S.resume ? t('ui.steps.carry_on') : t('ui.steps.install') : t('ui.steps.next');
  els.next.disabled =
    i === 0 ? !ticked().length || !!(S.scanRes && S.scanRes.busy) :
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
  const ping = () => call('/api/ping').catch(() => {});
  setInterval(ping, 5000);
  document.addEventListener('visibilitychange', ping);      // (a hidden window's timers are slowed: ping the moment it is shown)
  frame();
  checkExisting(S.install);
  goStep(0);
  if (S.discsFolder) findIn(S.discsFolder);
}
boot();
