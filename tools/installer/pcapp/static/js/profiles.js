// tab.profiles and header.profile (IA2, IA3): the PC's profiles. A profile is a set of mods with their settings and its own
// saves folder; the one in use is what Launch starts and what the Mods tab shows and changes (the page saves a PC choice
// into it). The mods the program can change in a running or loaded game (its switch classes Live and On load, plan.classes)
// change freely; the others take full effect from a new game, and the plan warns when they differ from the last launch
// (round 19, L7 (a)).

import { h, clear, icon, t, toast, store, post, go, confirmBox, isPC, keep, refreshState, pcNow, call, ask, useProfile, loadCurrent,
         jobRunning, FILL } from './common.js';

// ---- the app bar: the profile in use (a click opens the Profiles tab)
export function mountHeader(el) {
  keep(el, () => {
    const st = pcNow();
    if (!isPC() || !st || !st.installed || !st.profile) return clear(el);
    clear(el, h('button', { class: 'chip', type: 'button', title: t('pcapp.profiles.header_tip'), dataset: { pc: 'profile-chip' }, onclick: () => go('profiles') },
      icon('user'), t('launcher.nav.profile_name', { name: st.profile.name || st.profile.id })));
  });
  refreshState().catch(() => {});
}

// ---- the Profiles tab
export function mountProfiles(el) {
  keep(el, () => draw(el), { job: true });
  refreshState(true).catch(e => toast(e.message));
}

function draw(el) {
  const st = pcNow();
  const head = h('div', { class: 'page-head' }, h('div', null, h('h2', null, t('launcher.profiles.title')), h('p', { class: 'lead' }, t('pcapp.profiles.lead'))));
  if (!st) return clear(el, head, h('p', { class: 'muted' }, t('pcapp.common.loading')));
  if (!st.installed) {
    return clear(el, head, h('div', { class: 'callout info' }, icon('info'),
      h('div', null, h('p', null, t('pcapp.profiles.no_install')), h('p', null, h('a', { href: '#install' }, t('pcapp.common.to_install'))))));
  }
  const busy = jobRunning();
  const cur = st.profile || {};
  const tplName = p => { const sel = p.selection || {}; const m = store.item(sel.template); return m ? m.name : t('launcher.profiles.default_template'); };
  const modsOn = p => { const sel = p.selection || {}; const by = sel.enabled_by_template || {}; const on = by[sel.template] || null; return on ? String(on.length) : t('launcher.profiles.defaults'); };
  const rows = (st.profiles || []).map(p => {
    const inUse = p.id === cur.id;
    return h('tr', { dataset: { profile: p.id } },
      h('td', null, h('b', null, p.name || p.id), inUse ? [' ', h('span', { class: 'badge ok' }, t('launcher.profiles.in_use'))] : null),
      h('td', null, tplName(p)),
      h('td', null, modsOn(p)),
      h('td', { class: 'mono small', style: { overflowWrap: 'anywhere' } }, p.saves || st.usual_saves || ''),
      h('td', null, h('div', { class: 'row', style: { flexWrap: 'wrap', gap: '4px' } },
        inUse ? null : h('button', { class: 'btn btn-sm btn-primary', type: 'button', disabled: busy, dataset: { act: 'use' }, onclick: () => use(p) }, t('launcher.profiles.use')),
        h('button', { class: 'btn btn-sm', type: 'button', disabled: busy, dataset: { act: 'rename' }, onclick: () => rename(p) }, t('launcher.profiles.rename')),
        h('button', { class: 'btn btn-sm', type: 'button', disabled: busy, dataset: { act: 'copy' }, title: t('pcapp.profiles.copy_tip'), onclick: () => create(p) }, t('pcapp.profiles.copy')),
        h('button', { class: 'btn btn-sm', type: 'button', disabled: busy, dataset: { act: 'saves' }, onclick: () => saves(p) }, t('launcher.profiles.saves_folder')),
        h('button', { class: 'btn btn-sm', type: 'button', dataset: { act: 'share' }, onclick: () => share(p) }, t('launcher.profiles.save_file')),
        (st.profiles || []).length > 1 ? h('button', { class: 'btn btn-sm btn-danger', type: 'button', disabled: busy, dataset: { act: 'delete' }, onclick: () => remove(p) }, t('launcher.profiles.delete')) : null)));
  });
  const fileIn = h('input', { type: 'file', accept: '.json,application/json', hidden: true, onchange: e => importFile(e.target.files[0]) });
  head.append(h('div', { class: 'actions' },
        h('button', { class: 'btn', type: 'button', disabled: busy, dataset: { act: 'new' }, onclick: () => create(cur) }, icon('copy'), t('launcher.profiles.new')),
        h('button', { class: 'btn', type: 'button', disabled: busy, dataset: { act: 'import' }, onclick: () => fileIn.click() }, icon('folderOpen'), t('launcher.profiles.load_file')), fileIn));
  clear(el, head,
    h('div', { class: 'table-wrap' }, h('table', { class: 'list' },
      h('thead', null, h('tr', null, [t('launcher.profiles.name'), t('launcher.profiles.template'), t('launcher.profiles.mods_on'), t('launcher.profiles.saves_folder'), ''].map(x => h('th', null, x)))),
      h('tbody', null, rows))),
    h('p', { class: 'small muted', style: { marginTop: '8px' } }, t('launcher.profiles.file_note')),
    st.data && st.data.copies ? h('p', { class: 'small muted', dataset: { pc: 'copies' } }, t('pcapp.profiles.copies', { folder: st.data.copies })) : null,
    inUseMods(cur));
}

// IA2: the mods of the profile in use, by what a change does to a game in progress
function inUseMods(cur) {
  const plan = store.currentPlan();
  const cls = plan && plan.classes;
  const title = h('div', { class: 'section-title' }, h('h3', null, t('pcapp.profiles.mods_title', { name: cur.name || cur.id || '' })));
  const change = h('a', { class: 'btn btn-sm', href: '#build/mods' }, icon('edit'), t('launcher.play.change_mods'));
  if (!isPC() || !plan) return h('div', null, title, h('p', { class: 'muted small' }, t('pcapp.profiles.mods_pc_only')));
  if (!cls) return h('div', null, title, h('p', { class: 'muted small' }, t('pcapp.profiles.no_classes')), change);
  const name = id => (store.item(id) || {}).name || id;
  const on = (plan.on || []).filter(id => cls.items[id]);
  const free = on.filter(id => (cls.free || []).includes(cls.items[id])).map(name).sort();
  const fixed = on.filter(id => !(cls.free || []).includes(cls.items[id])).map(name).sort();
  const warn = (plan.issues || []).find(x => (x.tech || '').startsWith('pc: new game switches'));
  return h('div', { dataset: { pc: 'profile-mods' } }, title,
    h('div', { class: 'grid-cards', style: FILL },
      h('div', { class: 'card' }, h('div', { class: 'card-head' }, h('div', { class: 'card-icon' }, icon('check')),
        h('div', null, h('h3', null, t('pcapp.profiles.free_title')), h('div', { class: 'sub' }, t('pcapp.profiles.free_text')))),
        h('p', null, free.length ? free.join(', ') : t('pcapp.profiles.none'))),
      h('div', { class: 'card' }, h('div', { class: 'card-head' }, h('div', { class: 'card-icon' }, icon('alert')),
        h('div', null, h('h3', null, t('pcapp.profiles.new_game_title')), h('div', { class: 'sub' }, t('pcapp.profiles.new_game_text')))),
        h('p', null, fixed.length ? fixed.join(', ') : t('pcapp.profiles.none')))),
    warn ? h('div', { class: 'callout warn', style: { marginTop: '12px' } }, icon('alert'), h('div', null, h('p', null, warn.text))) : null,
    h('div', { style: { marginTop: '12px' } }, change));
}

async function use(p) {
  if (await call(() => useProfile(p.id))) toast(t('pcapp.profiles.now_in_use', { name: p.name || p.id }));
}
async function create(cur) {
  const name = await ask(t('launcher.profiles.new_title'), t('launcher.profiles.new_text', { name: cur.name || cur.id || '' }), '', t('pcapp.common.make'));
  if (name === null) return;
  await new Promise(r => setTimeout(r, 450));        // (a change the page is about to save lands on the profile in use first)
  if (await call(() => post('/api/pc/profile', { action: 'new', id: cur.id, name }))) await call(loadCurrent);
}
async function rename(p) {
  const name = await ask(t('launcher.profiles.rename_title'), '', p.name || '', t('launcher.profiles.rename'));
  if (!name) return;
  if (await call(() => post('/api/pc/profile', { action: 'rename', id: p.id, name }))) await call(() => refreshState(true));
}
async function saves(p) {
  const st = pcNow();
  const folder = await ask(t('launcher.profiles.saves_title', { name: p.name || p.id }), t('pcapp.profiles.saves_text'), p.saves || st.usual_saves || '');
  if (!folder) return;
  if (await call(() => post('/api/pc/profile', { action: 'saves', id: p.id, saves: folder }))) await call(() => refreshState(true));
}
async function share(p) {
  const file = await call(() => post('/api/pc/profile', { action: 'share', id: p.id }));
  if (!file) return;
  const a = h('a', { href: URL.createObjectURL(new Blob([JSON.stringify(file, null, 2)], { type: 'application/json' })), download: (p.name || p.id).replace(/[\\/:*?"<>|]+/g, '_') + '.json' });
  document.body.append(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(a.href), 5000);
}
async function remove(p) {
  if (!await confirmBox(t('launcher.profiles.delete_title', { name: p.name || p.id }), t('launcher.profiles.delete_text', { saves: p.saves || pcNow().usual_saves || '' }), t('launcher.profiles.delete'))) return;
  await new Promise(r => setTimeout(r, 450));
  if (await call(() => post('/api/pc/profile', { action: 'delete', id: p.id }))) await call(loadCurrent);
}
async function importFile(f) {
  if (!f) return;
  let file;
  try { file = JSON.parse(await f.text()); } catch (e) { return toast(t('pcapp.profiles.not_a_file')); }
  const q = await call(() => post('/api/pc/profile', { action: 'import', file, name: (file.profile && file.profile.name) || f.name.replace(/\.json$/i, '') }));
  if (q) { toast(t('launcher.profiles.loaded', { name: q.name })); await call(() => refreshState(true)); }
}

