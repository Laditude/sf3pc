// build.launch (OS1, IA1, IA3), step.launch (OS1R A) and confirm.rows.
// - build.launch: Launch in place of Build on the last step, with the profile it starts (PC profiles are picked here: picking one
//   puts its choices in the page), "Update and Launch" while the page's discs or translation, or this setup's program, differ
//   from the install's.
// - step.launch: a small Launch button beside Previous / Next on every step (the page shows it while PC is chosen and installed).
// Both buttons start the one flow, launchFlow: the page's own warnings pause (clearToBuild) and confirm pop-up (confirmBuild),
// whose PC rows are confirm.rows (this PC, the profile, its saves folder, the profile's own data, the New game warning, round 19
// L7 (a), and the update first), then the update when one is needed, then Launch.

import { h, clear, icon, t, toast, store, post, go, keep, redraw, refreshState, pcNow, call, follow, jobRunning, useProfile, sizeText,
         errorText, updateBody, clearToBuild, confirmBuild } from './common.js';

let launching = false;

// what a Launch button can do now (both points): ST pcapp's state (pcNow()), PLAN the page's PC plan, RUNNING a job or a Launch
// going on. -> {show: 'loading' | 'install' | 'launch', can, update, program_only, unfinished, running, reason}: reason is why it can't (the
// plan's first reason), '' when it can. program_only (17 Dec 2026, HOTFIX 1's Update check: R5's notes fix reached the Install
// tab only): the update is this setup's program alone, as the Install step's note says (pcapp app.update_offer notes
// 'pcapp.install.update_program'); the Launch step's note and tip then say the program, not the discs or the translation.
// unfinished (17 Dec 2026, R8's Update check): the last Update was stopped part of the way and the discs and the translation are
// the install's (the note 'pcapp.install.update_unfinished' without 'pcapp.install.update_needed'): the note and tip say so
export function launchState(st, plan, running) {
  if (!st) return { show: 'loading', can: false, update: false, program_only: false, unfinished: false, running: !!running, reason: '' };
  if (!st.installed) return { show: 'install', can: false, update: false, program_only: false, unfinished: false, running: !!running, reason: t('pcapp.launch.install_first_text') };
  const ok = !!(plan && plan.can_build);
  const update = !!(st.update && st.update.needed);
  const notes = update ? (st.update.notes || []) : [];
  return { show: 'launch', can: ok && !running, update, running: !!running,
           program_only: notes.includes('pcapp.install.update_program'),
           unfinished: notes.includes('pcapp.install.update_unfinished') && !notes.includes('pcapp.install.update_needed'),
           reason: ok ? '' : ((plan && plan.reasons) || [])[0] || '' };
}

// The one Launch flow (build.launch's button and step.launch's). CTX: the point's ctx; it carries the page's clearToBuild and
// confirmBuild (step.launch's too since the decomp's c4854df3, R2); without them (an older page's step.launch) the page's own
// modules are used, imported by common.js: the same pause and the same pop-up either way. -> how it ended: 'busy' (a Launch already going), 'paused' (the warnings pause did not go on),
// 'cancelled' (Back in the pop-up), 'update_failed', 'refused' (pcapp's reasons, the first one in a toast), 'started' (the game
// runs as the page's job), 'error' (the message in a toast)
export async function launchFlow(ctx = {}) {
  if (launching) return 'busy';
  if (!await (ctx.clearToBuild || clearToBuild)()) return 'paused';
  const plan = store.currentPlan() || ctx.plan;
  if (!await (ctx.confirmBuild || confirmBuild)(plan)) return 'cancelled';
  launching = true;
  redraw();
  try {
    const st = pcNow();
    if (st && st.update && st.update.needed) {
      const job = await follow(await post('/api/pc/update', updateBody(st.update)));
      if (!job || job.status !== 'done') { toast(t('pcapp.launch.update_failed')); return 'update_failed'; }
      await refreshState(true);
    }
    const r = await post('/api/pc/launch', { selection: store.selection() });
    if (!r.ok) { toast((r.reasons || [t('pcapp.launch.not_started')])[0]); return 'refused'; }
    follow(r);
    return 'started';
  } catch (e) {
    toast(errorText(e));
    return 'error';
  } finally {
    launching = false;
    redraw();
    refreshState(true).catch(() => {});
  }
}

// ---- build.launch: the last step's Launch, with the profile it starts
export function mountLaunch(el, ctx) {
  keep(el, () => draw(el, ctx), { job: true });
  refreshState().catch(() => {});
}

function draw(el, ctx) {
  const st = pcNow();
  const plan = store.currentPlan() || ctx.plan;
  const s = launchState(st, plan, jobRunning() || launching);
  if (s.show === 'loading') return clear(el, h('button', { class: 'btn btn-primary btn-big', type: 'button', disabled: true }, h('span', { class: 'spinner' }), t('pcapp.common.loading')));
  if (s.show === 'install') {
    return clear(el, h('div', { class: 'callout info', style: { marginBottom: '10px' } }, icon('info'), h('div', null, h('p', null, t('pcapp.launch.install_first_text')))),
      h('button', { class: 'btn btn-primary btn-big', type: 'button', dataset: { pc: 'install-first' }, onclick: () => go('install') }, icon('box'), t('pcapp.launch.install_first')));
  }
  const profs = st.profiles || [];
  const cur = st.profile || {};
  const pick = h('select', { class: 'input', 'aria-label': t('pcapp.launch.profile'), disabled: s.running || profs.length < 2, dataset: { pc: 'launch-profile' },
    onchange: async e => { const id = e.target.value; if (!await call(() => useProfile(id))) draw(el, ctx); } },
    profs.map(p => h('option', { value: p.id, selected: p.id === cur.id }, p.name || p.id)));
  const label = s.running ? [h('span', { class: 'spinner' }), store.job && store.job.result && store.job.result.kind === 'update' ? t('pcapp.launch.updating') : t('launcher.play.running')]
    : [icon('play'), s.update ? t('pcapp.launch.update_and_launch') : t('launcher.play.launch')];
  clear(el,
    h('label', { class: 'field', style: { marginBottom: '10px' } }, h('span', null, t('pcapp.launch.profile')), pick,
      h('span', { class: 'help' }, t('pcapp.launch.profile_help', { saves: cur.saves || st.usual_saves || '' }))),
    s.update ? h('p', { class: 'small', style: { margin: '0 0 8px' } }, icon('refresh'), ' ',
      t(s.program_only ? 'pcapp.launch.update_note_program' : s.unfinished ? 'pcapp.launch.update_note_unfinished' : 'pcapp.launch.update_note')) : null,
    h('button', { class: 'btn btn-primary btn-big', type: 'button', disabled: !s.can, dataset: { pc: 'launch' }, onclick: () => launchFlow(ctx) }, label));
}

// ---- step.launch: the small Launch beside Previous / Next on every step (OS1R A): an icon and a short word; the profile, the
// update first or why it can't start in its tip. The same flow as the last step's (launchFlow); empty while nothing is installed
export function mountStepLaunch(el, ctx) {
  keep(el, () => drawStep(el, ctx), { job: true, plan: true });
  refreshState().catch(() => {});
}

function drawStep(el, ctx) {
  const st = pcNow();
  const s = launchState(st, store.currentPlan(), jobRunning() || launching);
  if (s.show !== 'launch') return clear(el);
  const name = (st.profile || {}).name || (st.profile || {}).id || '';
  const tip = s.running ? t('pcapp.step.busy_tip') : !s.can ? s.reason
    : s.update ? t(s.program_only ? 'pcapp.step.update_tip_program' : s.unfinished ? 'pcapp.step.update_tip_unfinished' : 'pcapp.step.update_tip', { name })
    : t('pcapp.step.launch_tip', { name });
  clear(el, h('button', { class: 'btn', type: 'button', disabled: !s.can, title: tip, 'aria-label': tip, dataset: { pc: 'step-launch', update: s.update ? '1' : '0' },
    onclick: () => launchFlow(ctx) },
    s.running ? h('span', { class: 'spinner' }) : icon(s.update ? 'refresh' : 'play'), t('pcapp.step.launch')));
}

// ---- the confirm pop-up's PC rows (drawn at once from what pcapp said last, then again with its answer)
export function mountConfirm(el, ctx) {
  keep(el, () => drawConfirm(el, ctx));
  refreshState(true).catch(() => {});
}

function drawConfirm(el, ctx) {
  const st = pcNow();
  const plan = ctx.plan || store.currentPlan() || {};
  if (!st) return clear(el, h('p', { class: 'muted small' }, t('pcapp.common.loading')));
  const cur = st.profile || {};
  const rows = [[t('pcapp.confirm.target'), (st.target || {}).name || '', (st.target || {}).text || '']];
  if (st.installed) {
    rows.push([t('launcher.confirm.profile'), cur.name || cur.id || '']);
    rows.push([t('launcher.confirm.saves'), cur.saves || st.usual_saves || '']);
  } else rows.push([t('pcapp.confirm.install'), t('pcapp.confirm.not_installed')]);
  const pd = plan.profile_data;
  if (pd) rows.push([t('pcapp.confirm.data'), pd.made ? t('pcapp.confirm.data_ready', { folder: pd.folder || '' })
    : t('pcapp.confirm.data_first', { seconds: pd.seconds ?? '?', size: sizeText(pd.bytes) })]);
  // (23 Dec 2026, R9's Update check) the row names the Update's reason as the Launch step's note does (launchState): the program
  // alone, an Update stopped part of the way, else the discs or the translation
  if (st.update && st.update.needed) {
    const ls = launchState(st, plan);
    rows.push([t('pcapp.confirm.update'), t(ls.program_only ? 'pcapp.confirm.update_text_program'
      : ls.unfinished ? 'pcapp.confirm.update_text_unfinished' : 'pcapp.confirm.update_text')]);
  }
  const ng = (plan.issues || []).find(x => (x.tech || '').startsWith('pc: new game switches'));
  if (ng) rows.push([t('pcapp.confirm.new_game'), ng.text, '', 'warn']);
  clear(el, h('dl', { class: 'cb-req', 'data-cb': 'requirements', dataset: { pc: 'confirm' } },
    rows.map(([k, v, sub, lvl]) => [h('dt', null, k), h('dd', { style: lvl === 'warn' ? { color: 'var(--warn)', fontWeight: '500' } : undefined },
      v, sub ? h('div', { class: 'muted small', style: { fontWeight: '400' } }, sub) : null)])));
}
