// pcapp's page modules (SF3PC, phase 2): what the mount points share.
//
// The page's own modules are imported by their URLs, so these are the instances the page itself uses (one store, one job
// log, the same token on every POST: /static/js/api.js sends X-SF3-Token from <meta name="sf3-token">). Every word is a key
// of SF3PC's tools/installer/gui/text/wording.xlsx (pcapp.*, launcher.*), served in /api/wording's own map; the Config rows'
// labels, helps and choices are the page's (ctx.rows, ui.config.row.*).

import { get, post, pick, api } from '/static/js/api.js';
import { store } from '/static/js/store.js';
import { h, clear, icon, toast, confirmBox } from '/static/js/dom.js';
import { t } from '/static/js/wording.js';
import { watchJob } from '/static/js/build/log.js';
import { go } from '/static/js/router.js';
import { onPlatform, isPC } from '/static/js/platform.js';
// the Build step's warnings pause and confirm pop-up (phase 3: step.launch's ctx has neither, so its Launch takes the page's own)
import { clearToBuild } from '/static/js/build/pause.js';
import { confirmBuild } from '/static/js/build/confirm.js';

export { get, post, pick, api, store, h, clear, icon, toast, confirmBox, t, watchJob, go, isPC, clearToBuild, confirmBuild };

// the edition a template is built as (ED1): its preset_of (Enhanced: the Definitive), else itself; the page's
// store.templateBase, which an older page lacks
export const baseOf = id => { const m = id && store.item(id); return (m && m.preset_of) || id || null; };

// ---- pcapp's state (GET /api/pc/state), kept for the points that draw at once (the confirm pop-up, the Config rows)
const S = { st: null, at: 0, inflight: null };
export const pcNow = () => S.st;
export const installed = () => !!(S.st ? S.st.installed : store.pcInstalled());

export function refreshState(force = false) {
  if (S.inflight) return S.inflight;
  if (!force && S.st && Date.now() - S.at < 1500) return Promise.resolve(S.st);
  // (the page's api.js notes every /api/pc/ answer's state itself: step.launch shows once an install is made or opened here)
  S.inflight = get('/api/pc/state').then(st => { S.st = st; S.at = Date.now(); S.inflight = null; redraw(); return st; },
    e => { S.inflight = null; throw e; });
  return S.inflight;
}

// ---- the points drawn now: redrawn when pcapp's state changes (and, with job: true, at each tick of the job; with plan: true,
// when the page has a new plan)
const live = new Map();          // element -> {draw, job, plan}
export function keep(el, draw, opts = {}) {
  live.set(el, { draw, job: !!opts.job, plan: !!opts.plan });
  draw();
}
export function redraw(jobTick = false, planOnly = false) {
  for (const [el, x] of [...live]) {
    if (!el.isConnected) { live.delete(el); continue; }
    if (jobTick && !x.job) continue;
    if (planOnly && !x.plan) continue;
    try { x.draw(); } catch (e) { console.error('pcapp: ', e); }
  }
}
store.on('plan', () => redraw(false, true));

// ---- jobs: pcapp's runs (sf3install, the game) are the builder's RUNNER jobs; the page's log and job chip follow them
const waiters = new Map();       // job id -> [resolve]
let lastStatus = null;
store.on('job', j => {
  if (!j) return;
  const running = j.status === 'running';
  if (!running) for (const fn of waiters.get(j.id) || []) fn(j);
  if (!running) waiters.delete(j.id);
  const ended = lastStatus === 'running' && !running;
  lastStatus = j.status;
  if (ended) refreshState(true).catch(() => {});
  redraw(true);
});

// the newest line of the job's log (the page's log module reads /api/job; its lines come here too)
let lastLine = '';
store.on('joblines', ls => { const x = ls && ls[ls.length - 1]; if (x) lastLine = String(x[2] ?? ''); });
store.on('jobreset', () => { lastLine = ''; });
export const jobLastLine = () => lastLine;

// a pcapp answer {job} becomes the page's job (its log opens); resolves to the job as it ended
export function follow(answer, open = true) {
  const j = answer && answer.job;
  if (!j) return Promise.resolve(null);
  const done = new Promise(resolve => { const w = waiters.get(j.id) || []; w.push(resolve); waiters.set(j.id, w); });
  store.job = j;
  lastStatus = j.status;
  store.emit('job', j);
  watchJob(open);
  redraw();
  return done;
}
export const jobRunning = () => !!(store.job && store.job.status === 'running');
// the job's result when it is one of pcapp's KINDS (an sf3install run: install, update, verify, saves-plan ...)
export function jobOf(...kinds) {
  const j = store.job, r = j && j.result;
  return r && kinds.includes(r.kind) ? j : null;
}

// /api/pc/update's body for pcapp's update offer UPD: the page's discs that differ from the install's, and its translation folder
// when that differs (or the install's own, when the folder holds a newer translation): sf3install upgrade keeps the rest
export function updateBody(upd) {
  const discs = {};
  for (const [slot, d] of Object.entries((upd && upd.discs) || {})) if (d && d.page) discs[slot] = d.page;
  const tr = upd && upd.translation ? (upd.translation.page || upd.translation.install || '') : '';
  return tr ? { discs, translation: tr } : { discs };
}

// ---- small pieces in the page's own classes
// the page's .grid-cards fills a 1080 px page with three 300 px tracks; two cards take the row (auto-fit drops the empty track)
export const FILL = { gridTemplateColumns: 'repeat(auto-fit, minmax(300px, 1fr))' };
export const T = (s, cls) => h('span', { class: 't' + (cls ? ' ' + cls : '') }, s);
export function errorText(e) { return (e && e.message) || String(e); }
export async function call(fn) {
  try { return await fn(); } catch (e) { toast(errorText(e)); return null; }
}
export function sizeText(bytes) {
  if (typeof bytes !== 'number') return '';
  return bytes >= 1e9 ? t('pcapp.common.gb', { n: (bytes / 1e9).toFixed(1) }) : t('pcapp.common.mb', { n: Math.max(1, Math.round(bytes / 1e6)) });
}
// a name or a path asked for in the page's own pop-up; resolves to the text, or null
export function ask(title, text, value = '', okText = t('pcapp.common.ok')) {
  return new Promise(resolve => {
    const inp = h('input', { class: 'input', value, 'aria-label': title });
    const d = h('dialog', { class: 'modal' },
      h('form', { method: 'dialog' },
        h('div', { class: 'mbody' }, h('h3', null, title), text ? h('p', null, text) : null, inp),
        h('div', { class: 'mfoot' },
          h('button', { class: 'btn', type: 'button', onclick: () => d.close('no') }, t('pcapp.common.cancel')),
          h('button', { class: 'btn btn-primary', value: 'yes' }, okText))));
    d.addEventListener('close', () => { resolve(d.returnValue === 'yes' ? inp.value.trim() : null); d.remove(); });
    document.body.append(d);
    d.showModal();
    inp.select();
  });
}

// ---- a PC profile's selection in the page (IA3: each PC profile keeps its own choices; the Saturn keeps the builder's one).
// The page holds one selection: on PC its changes go to the profile in use (/api/settings with platform pc). So when PC is
// chosen the profile's own choices are put in the page, and when the Saturn is chosen again its own come back: the Saturn's
// as they stood before PC was chosen (kept here, never saved anywhere else).
let applying = false;
let saturnSel = null;
let lastPlatform = store.platform;

function selectionNow(platform) {
  return JSON.parse(JSON.stringify({
    template: store.template, platform, enabled_by_template: store.enabledBy, defaults_seen_by_template: store.seenBy,
    disabled_by_template: store.disabledBy, settings: store.modSettings, target_by_template: store.targetBy,
    save_target_by_template: store.saveTargetBy, config_values: store.configValues, config_preset: store.configPreset,
    config_custom: store.configCustom }));
}

// a page that switches the choices itself when the platform changes (page-chain-2, the decomp's answer to request (b)):
// entering PC it loads the profile's selection, leaving it puts the Saturn's back, never writing the Saturn's into a
// profile; another profile's selection is put in with store.setPcSelection (nothing saved). An older page: pcapp does it
const PAGE_SWITCHES = typeof store.setPcSelection === 'function';

// SEL (the saved selection's form) becomes the page's choice for PLATFORM, with the template chosen now
export function applySelection(sel, platform) {
  if (PAGE_SWITCHES && platform === 'pc') { store.setPcSelection(sel || {}); lastPlatform = store.platform; return; }
  const selection = Object.assign({}, sel || {}, { platform, template: store.template });
  applying = true;
  try {
    store.load({ catalog: store.catalog, settings: Object.assign({}, store.settings, { selection }), defaults: store.defaults,
      version: store.info.version, from_repo: store.info.from_repo, data_dir: store.info.data_dir, user_mods: store.info.user_mods,
      art: store.info.art, platforms: store.platforms, job: store.job });
  } finally { applying = false; }
  lastPlatform = store.platform;
  store.persist();                 // (a save the page had waiting is made with this choice)
}

function noteSaturn() { if (!applying && store.platform !== 'pc') saturnSel = selectionNow('saturn'); }
if (!PAGE_SWITCHES) {
  store.on('selection', noteSaturn);
  store.on('config', noteSaturn);
  if (store.platform !== 'pc') noteSaturn();
}

async function enterPc() {
  let st;
  try { st = await refreshState(true); } catch (e) { return; }
  if (store.platform !== 'pc') return;
  if (st.installed && st.profile) applySelection(st.profile.selection || {}, 'pc');
  else if (st.selection && typeof st.selection === 'object' && Object.keys(st.selection).length) applySelection(st.selection, 'pc');
}
function leavePc() {
  if (saturnSel) applySelection(saturnSel, 'saturn');
}
if (!PAGE_SWITCHES) {
  onPlatform(p => {
    if (applying) return;
    const was = lastPlatform;
    lastPlatform = p;
    if (p === 'pc' && was !== 'pc') enterPc();
    else if (p !== 'pc' && was === 'pc') leavePc();
  });
  if (store.platform === 'pc') enterPc();        // (the page opened on PC)
}

// the profile ID in use, its choices in the page (the Profiles tab, the header, Launch's list)
export async function useProfile(id) {
  await new Promise(r => setTimeout(r, 450));    // (the page's own save of a change just made lands on the profile it was made for)
  await post('/api/pc/profile', { action: 'use', id });
  const prof = await get('/api/pc/profile?id=' + encodeURIComponent(id));
  if (isPC()) applySelection(prof.selection || {}, 'pc');
  await refreshState(true);
  return prof;
}
// after a profile action that may have changed which one is in use (new, delete): its choices in the page
export async function loadCurrent() {
  const st = await refreshState(true);
  if (isPC() && st.installed && st.profile) applySelection(st.profile.selection || {}, 'pc');
  return st;
}
