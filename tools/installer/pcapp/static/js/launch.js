// build.launch (OS1, IA1, IA3) and confirm.rows: Launch in place of Build on the last step, with the profile it starts (PC
// profiles are picked here: picking one puts its choices in the page), "Update and Launch" while the page's discs or
// translation differ from the install's. Launch goes through the page's own warnings pause (ctx.clearToBuild) and confirm
// pop-up (ctx.confirmBuild), whose PC rows are confirm.rows: this PC, the profile, its saves folder, the profile's own data,
// the New game warning (round 19, L7 (a)) and the update first.

import { h, clear, icon, t, toast, store, post, go, keep, refreshState, pcNow, call, follow, jobRunning, useProfile, sizeText, errorText,
         updateBody } from './common.js';

let launching = false;

export function mountLaunch(el, ctx) {
  keep(el, () => draw(el, ctx), { job: true });
  refreshState().catch(() => {});
}

function draw(el, ctx) {
  const st = pcNow();
  const plan = store.currentPlan() || ctx.plan;
  if (!st) return clear(el, h('button', { class: 'btn btn-primary btn-big', type: 'button', disabled: true }, h('span', { class: 'spinner' }), t('pcapp.common.loading')));
  if (!st.installed) {
    return clear(el, h('div', { class: 'callout info', style: { marginBottom: '10px' } }, icon('info'), h('div', null, h('p', null, t('pcapp.launch.install_first_text')))),
      h('button', { class: 'btn btn-primary btn-big', type: 'button', dataset: { pc: 'install-first' }, onclick: () => go('install') }, icon('box'), t('pcapp.launch.install_first')));
  }
  const running = jobRunning() || launching;
  const upd = !!(st.update && st.update.needed);
  const profs = st.profiles || [];
  const cur = st.profile || {};
  const pick = h('select', { class: 'input', 'aria-label': t('pcapp.launch.profile'), disabled: running || profs.length < 2, dataset: { pc: 'launch-profile' },
    onchange: async e => { const id = e.target.value; if (!await call(() => useProfile(id))) draw(el, ctx); } },
    profs.map(p => h('option', { value: p.id, selected: p.id === cur.id }, p.name || p.id)));
  const can = !!(plan && plan.can_build) && !running;
  const label = running ? [h('span', { class: 'spinner' }), store.job && store.job.result && store.job.result.kind === 'update' ? t('pcapp.launch.updating') : t('launcher.play.running')]
    : [icon('play'), upd ? t('pcapp.launch.update_and_launch') : t('launcher.play.launch')];
  clear(el,
    h('label', { class: 'field', style: { marginBottom: '10px' } }, h('span', null, t('pcapp.launch.profile')), pick,
      h('span', { class: 'help' }, t('pcapp.launch.profile_help', { saves: cur.saves || st.usual_saves || '' }))),
    upd ? h('p', { class: 'small', style: { margin: '0 0 8px' } }, icon('refresh'), ' ', t('pcapp.launch.update_note')) : null,
    h('button', { class: 'btn btn-primary btn-big', type: 'button', disabled: !can, dataset: { pc: 'launch' }, onclick: () => go_(ctx) }, label));
}

async function go_(ctx) {
  if (launching) return;
  if (!await ctx.clearToBuild()) return;
  const plan = store.currentPlan() || ctx.plan;
  if (!await ctx.confirmBuild(plan)) return;
  launching = true;
  try {
    const st = pcNow();
    if (st.update && st.update.needed) {
      const job = await follow(await post('/api/pc/update', updateBody(st.update)));
      if (!job || job.status !== 'done') { toast(t('pcapp.launch.update_failed')); return; }
      await refreshState(true);
    }
    const r = await post('/api/pc/launch', { selection: store.selection() });
    if (!r.ok) { toast((r.reasons || [t('pcapp.launch.not_started')])[0]); return; }
    follow(r);
  } catch (e) {
    toast(errorText(e));
  } finally {
    launching = false;
    refreshState(true).catch(() => {});
  }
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
  if (st.update && st.update.needed) rows.push([t('pcapp.confirm.update'), t('pcapp.confirm.update_text')]);
  const ng = (plan.issues || []).find(x => (x.tech || '').startsWith('pc: new game switches'));
  if (ng) rows.push([t('pcapp.confirm.new_game'), ng.text, '', 'warn']);
  clear(el, h('dl', { class: 'cb-req', 'data-cb': 'requirements', dataset: { pc: 'confirm' } },
    rows.map(([k, v, sub, lvl]) => [h('dt', null, k), h('dd', { style: lvl === 'warn' ? { color: 'var(--warn)', fontWeight: '500' } : undefined },
      v, sub ? h('div', { class: 'muted small', style: { fontWeight: '400' } }, sub) : null)])));
}
