// The launcher's page (gui/launcher.py): Play, Profiles and Mods. The Mods page is the SF3Sync builder's Build tab itself:
// its modules are imported from the builder's own files (/static/js/..., served unmodified from SF3SYNC_ROOT), so they are
// the same module instances the builder's wizard uses (one store, one api, one wording). This file is the launcher's main
// (the builder's main.js mounts the builder's other tabs, which the launcher hasn't): the theme switch is main.js's.

import { h, clear, icon, toast, confirmBox } from '/static/js/dom.js';
import { store } from '/static/js/store.js';
import { api, post, pick } from '/static/js/api.js';
import { show as showBuilderTab } from '/static/js/router.js';
import { mountBuild } from '/static/js/build/view.js';
import { build } from '/static/js/build/summary.js';
import { watchJob } from '/static/js/build/log.js';
import { t, applyStatic } from '/static/js/wording.js';
import { pcState } from '/launcher/pcstate.js';

const $ = id => document.getElementById(id);
const PAGES = ['play', 'profiles'];                                   // the launcher's own pages; #build... is the builder's
const BUILDER_ONLY = ['randomizer', 'editors', 'discs', 'patch', 'settings'];   // the builder's tabs the launcher hasn't
let pc = null;                                                        // the server's pc block (the install, the profiles)

// theme: auto (the system's), light, dark (as the builder's main.js)
const THEMES = ['auto', 'light', 'dark'];
const THEME_ICON = { auto: 'auto', light: 'sun', dark: 'moon' };
function getTheme() { try { return localStorage.getItem('sf3b.theme') || 'auto'; } catch (e) { return 'auto'; } }
function setTheme(theme) {
  try { localStorage.setItem('sf3b.theme', theme); } catch (e) { /* private window */ }
  if (theme === 'auto') document.documentElement.removeAttribute('data-theme'); else document.documentElement.setAttribute('data-theme', theme);
  const b = $('theme-btn');
  clear(b, icon(THEME_ICON[theme]));
  b.title = t('ui.app.theme_theme_click_to_change', { theme: theme === 'auto' ? t('ui.app.as_your_system') : theme });
}

// ---- the pages: the builder's router shows #build...; for the launcher's own pages (an address its router doesn't know,
// which it takes as #build) this runs after it and shows the page instead
function page() { return location.hash.replace('#', '').split('/')[0]; }

function route() {
  const p = page();
  if (BUILDER_ONLY.includes(p)) {                       // a builder link to a tab the launcher hasn't (the Link step's discs link)
    history.replaceState(null, '', '#build/link');
    toast(t('launcher.msg.not_in_launcher'));
    showBuilderTab();
  }
  if (!PAGES.includes(page())) return;
  document.querySelectorAll('.tabs [data-tab]').forEach(a => a.setAttribute('aria-selected', String(a.dataset.tab === page())));
  document.querySelectorAll('#views > .view').forEach(v => { v.hidden = v.dataset.tab !== page(); });
  (shown[page()] || (() => {}))();
}
const shown = {};

function profileChip() {
  const c = $('profile-chip');
  const p = pc && pc.profile;
  c.hidden = !p;
  if (p) c.textContent = t('launcher.nav.profile_name', { name: p.name });
}

// a folder path that wraps only after its separators (a long path never breaks inside a folder's name)
const pathBreaks = path => String(path || '').split(/(?<=[\\/])/).flatMap((part, i) => [i ? h('wbr') : null, h('span', { class: 'lp-seg' }, part)]);

const templateName = id => ((store.catalog && store.catalog.items[id]) || {}).name || id || '';

// ---- Play: the profile in use and Launch (the builder's own Build call, which is Launch here). Starting the game this way
// asks nothing more: the Mods page's Launch keeps the builder's confirmation
function mountPlay(view) {
  const root = h('div', { class: 'page' });
  view.append(root);
  function render() {
    const plan = store.currentPlan(), prof = pc.profile, j = store.job;
    const running = j && j.status === 'running';
    const warns = plan ? plan.issues.filter(x => x.level === 'warn' || x.level === 'error') : [];
    clear(root,
      h('div', { class: 'page-head' }, h('div', null, h('h2', null, t('launcher.play.title')),
        h('p', { class: 'lead' }, t('launcher.play.lead')))),
      h('div', { class: 'card lp-card' },
        h('div', { class: 'card-head' }, h('div', { class: 'card-icon' }, icon('play')),
          h('div', null, h('h3', null, prof.name), h('div', { class: 'sub' }, plan ? t('launcher.play.template_count', { template: templateName(plan.template), count: plan.on.length }) : t('ui.common.working_out_your_build'))),
          plan ? h('span', { class: 'badge ' + (plan.can_build ? 'ok' : 'warn') }, plan.can_build ? t('ui.common.ready') : t('launcher.play.not_ready')) : null),
        h('dl', { class: 'lp-facts' },
          h('dt', null, t('launcher.play.saves')), h('dd', null, h('code', null, prof.saves || pc.usual_saves)),
          h('dt', null, t('launcher.play.install')), h('dd', null, h('code', null, pc.install))),
        plan && plan.reasons.length ? h('ul', { class: 'reasons' }, plan.reasons.map(r => h('li', null, r))) : null,
        warns.length ? h('div', { class: 'callout warn' }, icon('alert'), h('div', null, warns.map(x => h('p', null, x.text)))) : null,
        h('div', { class: 'lp-actions' },
          h('button', { class: 'btn btn-primary btn-big', type: 'button', disabled: !plan || !plan.can_build || running, onclick: launch },
            running ? [h('span', { class: 'spinner' }), t('launcher.play.running')] : [icon('play'), t('launcher.play.launch')]),
          h('a', { class: 'btn', href: '#build/mods' }, icon('box'), t('launcher.play.change_mods')),
          h('a', { class: 'btn', href: '#profiles' }, icon('layers'), t('launcher.play.change_profile'))),
        j && j.status !== 'none' && j.status !== 'running' ? h('p', { class: 'small muted' },
          j.status === 'done' ? t('launcher.play.last_ended') : t('launcher.play.last_failed', { error: (j.lines || []).slice(-1).map(x => x[2]).join('') })) : null));
  }
  async function launch() {
    try { await build(store.currentPlan()); } catch (e) { toast(e.message); }
  }
  ['plan', 'job'].forEach(ev => store.on(ev, render));
  shown.play = render;
  render();
}

// ---- Profiles: the list, Use, New, Rename, the saves folder, Save as a file, Load a file, Delete
function mountProfiles(view) {
  const root = h('div', { class: 'page' });
  view.append(root);
  let list = pc.profiles;
  const file = h('input', { type: 'file', accept: '.json,application/json', hidden: true, onchange: loadFile });

  async function call(body) {
    // (the page's last change to the mods is saved 0.4 s after it: wait for it before the profile changes)
    await new Promise(r => setTimeout(r, 450));
    return post('/api/pc/profile', body);
  }
  async function refresh() { const st = await api.state(); pc = pcState.pc = st.pc; list = pc.profiles; render(); }
  async function act(body, reload) {
    try { const r = await call(body); if (reload) { location.reload(); return r; } await refresh(); return r; }
    catch (e) { toast(e.message); return null; }
  }
  async function ask(title, text, value) {
    return new Promise(resolve => {
      const inp = h('input', { class: 'input', value: value || '', 'aria-label': title });
      const d = h('dialog', { class: 'modal' },
        h('div', { class: 'mbody' }, h('h3', null, title), h('p', { class: 'muted small' }, text), inp),
        h('div', { class: 'mfoot' },
          h('button', { class: 'btn', type: 'button', onclick: () => d.close('no') }, t('ui.common.cancel')),
          h('button', { class: 'btn btn-primary', type: 'button', onclick: () => d.close('yes') }, t('ui.common.ok'))));
      d.addEventListener('close', () => { resolve(d.returnValue === 'yes' ? inp.value.trim() : null); d.remove(); });
      document.body.append(d);
      d.showModal();
      inp.focus();
    });
  }
  async function loadFile() {
    const f = file.files[0];
    file.value = '';
    if (!f) return;
    let obj;
    try { obj = JSON.parse(await f.text()); } catch (e) { toast(t('launcher.msg.not_a_profile_file')); return; }
    const r = await act({ action: 'import', file: obj });
    if (r) toast(t('launcher.profiles.loaded', { name: r.name }));
  }
  async function saveFile(p) {
    const r = await act({ action: 'share', id: p.id });
    if (!r) return;
    const blob = new Blob([JSON.stringify(r, null, 1)], { type: 'application/json' });
    const a = h('a', { href: URL.createObjectURL(blob), download: `sf3pc-profile-${p.id}.json` });
    document.body.append(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  }
  async function savesFolder(p) {
    try {
      const folder = await pick('folder', p.saves || '', t('launcher.profiles.saves_title', { name: p.name }));
      if (folder) await act({ action: 'saves', id: p.id, saves: folder }, p.id === pc.profile.id);
    } catch (e) { toast(e.message); }
  }

  function render() {
    const cur = pc.profile.id;
    clear(root,
      h('div', { class: 'page-head' }, h('div', null, h('h2', null, t('launcher.profiles.title')),
        h('p', { class: 'lead' }, t('launcher.profiles.lead'))),
        h('div', { class: 'actions' },
          h('button', { class: 'btn btn-primary', type: 'button', onclick: async () => {
            const name = await ask(t('launcher.profiles.new_title'), t('launcher.profiles.new_text', { name: pc.profile.name }), '');
            if (name !== null) await act({ action: 'new', name }, true);
          } }, icon('copy'), t('launcher.profiles.new')),
          h('button', { class: 'btn', type: 'button', onclick: () => file.click() }, icon('folderOpen'), t('launcher.profiles.load_file')), file)),
      h('div', { class: 'table-wrap' }, h('table', { class: 'list lp-profiles' },
        h('thead', null, h('tr', null, h('th', null, t('launcher.profiles.name')), h('th', null, t('launcher.profiles.template')),
          h('th', null, t('launcher.profiles.mods_on')), h('th', null, t('launcher.play.saves')), h('th', null, ''))),
        h('tbody', null, list.map(p => {
          const sel = p.selection || {}, tpl = sel.template;
          const on = ((sel.enabled_by_template || {})[tpl] || []).length;
          return h('tr', { class: p.id === cur ? 'lp-current' : '' },
            h('td', { class: 'lp-nowrap' }, h('b', null, p.name), p.id === cur ? h('span', { class: 'badge ok', style: { marginLeft: '8px' } }, t('launcher.profiles.in_use')) : null),
            h('td', { class: 'lp-nowrap' }, templateName(tpl) || t('launcher.profiles.default_template')),
            h('td', { class: 'lp-nowrap' }, tpl ? String(on) : t('launcher.profiles.defaults')),
            h('td', { class: 'lp-saves' }, h('code', { class: 'small' }, pathBreaks(p.saves || pc.usual_saves))),
            h('td', { class: 'lp-actions-cell' }, h('div', { class: 'lp-row-actions' },
              p.id !== cur ? h('button', { class: 'btn btn-sm btn-primary', type: 'button', onclick: () => act({ action: 'use', id: p.id }, true) }, t('launcher.profiles.use')) : null,
              h('button', { class: 'btn btn-sm', type: 'button', onclick: async () => {
                const name = await ask(t('launcher.profiles.rename_title'), '', p.name);
                if (name) await act({ action: 'rename', id: p.id, name }, p.id === cur);
              } }, t('launcher.profiles.rename')),
              h('button', { class: 'btn btn-sm', type: 'button', onclick: () => savesFolder(p) }, t('launcher.profiles.saves_folder')),
              h('button', { class: 'btn btn-sm', type: 'button', onclick: () => saveFile(p) }, t('launcher.profiles.save_file')),
              list.length > 1 ? h('button', { class: 'btn btn-sm', type: 'button', onclick: async () => {
                if (await confirmBox(t('launcher.profiles.delete_title', { name: p.name }), t('launcher.profiles.delete_text', { saves: p.saves || pc.usual_saves }), t('launcher.profiles.delete')))
                  await act({ action: 'delete', id: p.id }, p.id === cur);
              } }, t('launcher.profiles.delete')) : null)));
        })))),
      h('p', { class: 'small muted' }, icon('info'), ' ', t('launcher.profiles.file_note')));
  }
  shown.profiles = refresh;
  render();
}

async function boot() {
  applyStatic();
  setTheme(new URLSearchParams(location.search).get('theme') || getTheme());
  $('theme-btn').addEventListener('click', () => setTheme(THEMES[(THEMES.indexOf(getTheme()) + 1) % THEMES.length]));
  let state;
  try { state = await api.state(); }
  catch (e) {
    clear($('views'), h('div', { class: 'page' }, h('div', { class: 'callout bad' }, icon('alert'), h('div', null, t('ui.app.the_builder_s_server_isn_t')))));
    return;
  }
  pc = pcState.pc = state.pc;
  if (!location.hash) history.replaceState(null, '', '#play');      // the launcher opens on Play
  store.load(state);
  mountBuild($('view-build'));
  mountPlay($('view-play'));
  mountProfiles($('view-profiles'));
  profileChip();
  window.addEventListener('hashchange', route);                       // (after the builder's router's own listener)
  showBuilderTab();
  route();
  store.refreshPlan(true);
  store.refreshDiscs().catch(e => toast(e.message));
  if (state.job && state.job.status === 'running') watchJob(false);
  if (state.catalog.problems.length) console.warn('Catalog problems:\n' + state.catalog.problems.join('\n'));
}

boot();
