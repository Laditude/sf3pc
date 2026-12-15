// tab.install (IA1, IA4, IA5, OS3): the PC install. Before one: the page's discs and translation (the Link step's fields, the
// same on both platforms), the install folder (portable or for this user) with its room, and Install. With one: what it was
// made from against the page's discs and translation (pcapp's update offer) with Update, Check files (and Repair), saves
// brought in from elsewhere, shortcuts, and another install to open. sf3install runs as the builder's job: the page's log
// and job chip follow it, and this tab shows its step and progress.
// ED1 (phase 3): an install is made for the edition chosen on the cards (the template's base: Base, or Definitive for Definitive
// and Enhanced); its scenario banks are built from it. An install of another edition says so and offers Install again (over it,
// or into another folder: the owner's "installing again when switching, or two installs" until profiles make their own data).

import { h, clear, icon, t, toast, store, get, post, pick, api, go, keep, refreshState, pcNow, call, follow, jobOf, jobRunning, jobLastLine,
         loadCurrent, updateBody, sizeText, errorText, baseOf, FILL } from './common.js';

// (the rows' order, both views: Scenario 1, 2, 3, the Premium Disc; the owner, 14 Dec 2026, R5. What is installed: toInstall)
const SLOTS = ['S1', 'S2', 'S3', 'PD'];
const slotRank = s => (SLOTS.includes(s) ? SLOTS.indexOf(s) : SLOTS.length);
const SLOT_NAME = { S1: () => t('pcapp.slot.s1'), S2: () => t('pcapp.slot.s2'), S3: () => t('pcapp.slot.s3'), PD: () => t('pcapp.slot.pd') };
// setup's own sizes (the installer's estimates, gui/static/app.js EST): Scenario 3 alone, and all three with the banks
const EST = { s3: { final: 0.45e9, peak: 0.5e9 }, all: { final: 3.3e9, peak: 4.5e9 } };
const KINDS = ['install', 'update', 'verify', 'saves-plan', 'saves-import'];

const I = { kind: 'portable', folder: '', touched: false, shortcuts: { desktop: false, startmenu: false }, noDefault: false,
            space: null, spaceFor: '', deep: false, savePaths: [], choice: {}, other: '', again: false, edition: null, editionFor: '' };

// the edition chosen on the cards (the template's base) and a template's name
const wantEdition = () => baseOf(store.template);
const tplName = id => (store.item(id) || {}).name || id || '';
// the install's edition (its banks' template, as an edition); none for Scenario 3 alone
const haveEdition = st => (st.install && st.install.banks_template ? baseOf(st.install.banks_template) : null);
// another edition than the install's is chosen: Install again (ED1)
export const otherEdition = st => { const have = st && st.installed ? haveEdition(st) : null, want = wantEdition(); return !!(have && want && have !== want); };

// whether this setup can make the chosen edition's banks (GET /api/pc/edition): asked once per edition, as the folder's room is
function checkEdition(el) {
  const want = wantEdition();
  if (!want || I.editionFor === want) return;
  I.editionFor = want;
  I.edition = null;
  get('/api/pc/edition?template=' + encodeURIComponent(want)).then(r => { if (I.editionFor === want) { I.edition = r; draw(el); } }).catch(() => {});
}

// the tab is drawn again when another edition is chosen on the cards (not at every new plan: the folder field keeps its focus)
let shown = null;
store.on('plan', () => { if (shown && shown.isConnected && wantEdition() !== I.drawnFor) draw(shown); });

export function mountInstall(el) {
  shown = el;
  keep(el, () => draw(el), { job: true });
  refreshState(true).catch(e => toast(errorText(e)));
  if (!store.discs) store.refreshDiscs().then(() => draw(el)).catch(() => {});
}

function draw(el) {
  I.drawnFor = wantEdition();
  const st = pcNow();
  const head = h('div', { class: 'page-head' }, h('div', null,
    h('h2', null, t('pcapp.install.title')),
    h('p', { class: 'lead' }, st && st.installed && !I.again ? t('pcapp.install.lead_installed') : t('pcapp.install.lead_new'))));
  if (!st) return clear(el, head, h('p', { class: 'muted' }, t('pcapp.common.loading')));
  if (!st.installed) I.again = false;
  clear(el, head, st.installed && !I.again ? installedView(st, el) : newView(st, el));
}

// ---- the job's step and progress (an sf3install run of this tab)
function progressCard(kinds) {
  const j = jobOf(...kinds);
  if (!j) return null;
  const r = j.result || {};
  const pr = r.progress;
  const running = j.status === 'running';
  const badge = { running: ['accent', t('pcapp.job.running')], done: ['ok', t('pcapp.job.done')], failed: ['bad', t('pcapp.job.failed')],
                  cancelled: ['warn', t('pcapp.job.cancelled')] }[j.status] || ['', j.status];
  const frac = pr && pr.total ? Math.max(0, Math.min(1, pr.done / pr.total)) : null;
  return h('div', { class: 'card', dataset: { pc: 'progress' }, style: { marginTop: '14px' } },
    h('div', { class: 'card-head' }, h('div', { class: 'card-icon' }, running ? h('span', { class: 'spinner' }) : icon(j.status === 'done' ? 'check' : 'alert')),
      h('div', null, h('h3', null, j.title), h('div', { class: 'sub' }, r.step ? t('pcapp.job.step', { step: r.step }) : '')),
      h('span', { class: 'badge ' + badge[0] }, badge[1])),
    frac !== null ? h('div', { class: 'meter' },
      h('div', { class: 'mtop' }, h('span', null, pr.text || pr.step || ''), h('span', { class: 'mval' }, h('b', null, String(pr.done)), ' / ' + pr.total)),
      h('div', { class: 'bar' }, h('span', { style: { width: Math.round(frac * 100) + '%' } }))) : null,
    running && jobLastLine() ? h('p', { class: 'mono small muted', style: { overflowWrap: 'anywhere' } }, jobLastLine()) : null,
    (r.problems || []).length ? h('ul', { class: 'reasons' }, r.problems.map(p => h('li', null, (p.file ? p.file + ': ' : '') + (p.why || '')))) : null,
    h('div', { class: 'card-foot' },
      running ? h('button', { class: 'btn btn-sm', type: 'button', onclick: () => call(api.cancel) }, icon('stop'), t('pcapp.job.cancel')) : null,
      h('button', { class: 'btn btn-sm btn-ghost', type: 'button', onclick: () => { go('build/build'); store.emit('logopen'); } }, t('pcapp.job.show_log'))));
}

// ---- before an install
function pageDiscs() {
  const out = {};
  for (const s of SLOTS) { const d = store.discs && store.discs.discs && store.discs.discs[s]; if (d && d.state === 'ok' && d.path) out[s] = d.path; }
  return out;
}
// the scenarios an install of the page's discs takes: Scenario 3 alone, or S1, S2 and S3 together (the banks)
function toInstall(st) {
  const have = pageDiscs(), ready = (st.slots && st.slots.ready) || ['S1', 'S2', 'S3'], banks = (st.slots && st.slots.banks) || ['S1', 'S2'];
  if (!have.S3) return {};
  const all = ['S3', ...banks].every(s => have[s] && ready.includes(s));
  const out = { S3: have.S3 };
  if (all) for (const s of banks) out[s] = have[s];
  return out;
}

function checkSpace(el) {
  const f = I.folder.trim();
  if (!f || I.spaceFor === f) return;
  I.spaceFor = f;
  post('/api/pc/space', { path: f, check: true }).then(r => { if (I.spaceFor === f) { I.space = r; draw(el); } }).catch(() => {});
}

function newView(st, el) {
  const again = I.again && st.installed && st.install;
  checkEdition(el);
  const want = wantEdition();
  const ed = I.editionFor === want ? I.edition : null;
  // (a portable install's suggested folder follows the edition on the cards: 'Shining Force III Base Edition', 11 Dec 2026)
  const portable = (ed && ed.portable) || (st.defaults || {}).portable || '';
  if (!I.touched || !I.folder) I.folder = again ? st.install.folder || '' : I.kind === 'portable' ? portable : (st.defaults || {}).per_user || '';
  checkSpace(el);
  const running = jobRunning();
  const go_ = toInstall(st);
  const all = Object.keys(go_).length > 1;
  const est = all ? EST.all : EST.s3;
  const sp = I.spaceFor === I.folder.trim() ? I.space : null;
  const lacks = sp && typeof sp.free === 'number' && sp.free < est.peak;
  const reasons = [];
  if (!go_.S3) reasons.push(t('pcapp.install.need_s3'));
  if (!I.folder.trim()) reasons.push(t('pcapp.install.need_folder'));
  if (sp && sp.problem) reasons.push(sp.problem);
  if (lacks) reasons.push(t('pcapp.install.no_room', { need: sizeText(est.peak), free: sizeText(sp.free) }));
  if (all && ed && ed.problem) reasons.push(ed.problem);       // (the edition's banks: Scenario 3 alone has none to build)
  const pd = store.discs && store.discs.patch;
  const discRows = SLOTS.map(s => {
    const d = store.discs && store.discs.discs && store.discs.discs[s];
    const ok = !!(d && d.state === 'ok');
    const taken = !!go_[s];
    return h('div', { class: 'disc-row ' + (taken ? 'ok' : ok ? '' : 'bad'), dataset: { slot: s } }, icon(taken ? 'checkCircle' : ok ? 'info' : 'xCircle'),
      h('div', null, h('b', null, SLOT_NAME[s]()), ' ', h('span', { class: 'what' }, ok ? (d.summary || d.path) : (d ? d.message || '' : t('pcapp.common.loading'))),
        ok && !taken ? h('div', { class: 'what' }, s === 'PD' ? t('pcapp.install.pd_later') : t('pcapp.install.needs_all_three')) : null));
  });
  const kindRadio = (k, label, help) => h('label', { class: 'check', style: { alignItems: 'flex-start', marginBottom: '6px' } },
    h('input', { type: 'radio', name: 'pc-kind', checked: I.kind === k, onchange: () => { I.kind = k; I.touched = false; draw(el); } }),
    h('span', null, h('b', null, label), h('span', { class: 'help muted small', style: { display: 'block' } }, help)));
  const folderIn = h('input', { class: 'input mono', value: I.folder, 'aria-label': t('pcapp.install.folder'), dataset: { pc: 'folder' },
    onchange: e => { I.folder = e.target.value.trim(); I.touched = true; draw(el); } });
  const tick = (on, label, fn) => h('label', { class: 'check', style: { marginRight: '14px' } }, h('input', { type: 'checkbox', checked: on, onchange: e => fn(e.target.checked) }), label);
  return h('div', { dataset: { pc: 'install-new' } },
    again ? h('div', { class: 'callout info', dataset: { pc: 'install-again-note' }, style: { marginBottom: '14px' } }, icon('refresh'),
      h('div', null, h('p', null, t('pcapp.install.again_text', { edition: tplName(want), have: tplName(haveEdition(st)), folder: st.install.folder || '' })),
        h('p', null, h('button', { class: 'btn btn-sm', type: 'button', dataset: { pc: 'install-again-back' }, onclick: () => { I.again = false; I.touched = false; draw(el); } },
          t('pcapp.install.again_back'))))) : null,
    h('div', { class: 'grid-cards', style: FILL },
      h('div', { class: 'card' },
        h('div', { class: 'card-head' }, h('div', { class: 'card-icon' }, icon('disc')),
          h('div', null, h('h3', null, t('pcapp.install.discs_title')), h('div', { class: 'sub' }, t('pcapp.install.discs_sub'))),
          h('span', { class: 'badge ' + (go_.S3 ? 'ok' : 'bad') }, all ? t('pcapp.install.all_three') : go_.S3 ? t('pcapp.install.s3_alone') : t('pcapp.install.no_s3'))),
        // (why this setup can't make the edition's banks: shown at once, and it stops Install once Scenarios 1-3 are linked)
        h('div', { class: 'disc-row ' + (ed && ed.problem ? 'bad' : 'ok'), dataset: { pc: 'edition', template: want || '' } }, icon(ed && ed.problem ? 'xCircle' : 'box'),
          h('div', null, h('b', null, t('pcapp.install.edition')), ' ', h('span', { class: 'what' }, tplName(want)),
            h('div', { class: 'what' }, ed && ed.problem ? ed.problem : t('pcapp.install.edition_help')))),
        discRows,
        h('div', { class: 'disc-row ' + (pd && pd.state === 'ok' ? 'ok' : '') }, icon(pd && pd.state === 'ok' ? 'checkCircle' : 'info'),
          h('div', null, h('b', null, t('pcapp.install.translation')), ' ', h('span', { class: 'what' }, pd ? (pd.state === 'ok' ? pd.path : pd.message || '') : ''))),
        h('div', { class: 'card-foot' }, h('a', { class: 'btn btn-sm', href: '#build/link' }, icon('edit'), t('pcapp.install.change_discs')))),
      h('div', { class: 'card' },
        h('div', { class: 'card-head' }, h('div', { class: 'card-icon' }, icon('folder')),
          h('div', null, h('h3', null, t('pcapp.install.where_title')), h('div', { class: 'sub' }, t('pcapp.install.where_sub')))),
        kindRadio('portable', t('pcapp.install.kind_portable'), t('pcapp.install.kind_portable_help')),
        kindRadio('per-user', t('pcapp.install.kind_per_user'), t('pcapp.install.kind_per_user_help')),
        h('div', { class: 'field', style: { marginBottom: '6px' } }, h('span', { class: 'field-label' }, t('pcapp.install.folder')),
          h('div', { class: 'path-row' }, folderIn, h('button', { class: 'btn', type: 'button', onclick: async () => {
            const p = await call(() => pick('folder', I.folder, t('pcapp.install.folder_pick')));
            if (p) { I.folder = p; I.touched = true; draw(el); }
          } }, t('pcapp.common.browse')))),
        h('div', { class: 'meter' + (lacks ? ' over' : '') },
          h('div', { class: 'mtop' }, h('span', null, t('pcapp.install.space')),
            h('span', { class: 'mval' }, sp && typeof sp.free === 'number' ? t('pcapp.install.space_value', { need: sizeText(est.peak), free: sizeText(sp.free) }) : t('pcapp.common.loading'))),
          h('div', { class: 'bar' }, h('span', { style: { width: sp && sp.free ? Math.min(100, Math.round(100 * est.peak / sp.free)) + '%' : '0%' } })),
          h('div', { class: 'mnote' }, t('pcapp.install.space_note', { peak: sizeText(est.peak), final: sizeText(est.final) }))),
        I.kind === 'portable'
          ? h('div', null, tick(I.shortcuts.desktop, t('pcapp.install.shortcut_desktop'), v => { I.shortcuts.desktop = v; }),
              tick(I.shortcuts.startmenu, t('pcapp.install.shortcut_startmenu'), v => { I.shortcuts.startmenu = v; }))
          : tick(I.noDefault, t('pcapp.install.no_default'), v => { I.noDefault = v; }))),
    h('div', { style: { display: 'grid', gap: '8px', marginTop: '14px', maxWidth: '520px' } },
      h('button', { class: 'btn btn-primary btn-big', type: 'button', disabled: running || reasons.length > 0, dataset: { pc: 'install' },
        onclick: () => install(el, st, go_) }, running && jobOf('install') ? [h('span', { class: 'spinner' }), t('pcapp.install.installing')] : [icon('box'), t('pcapp.install.install')]),
      reasons.length ? h('ul', { class: 'reasons', style: { marginTop: '6px' } }, reasons.map(r => h('li', null, r))) : null),
    progressCard(['install']));
}

// the install's request (POST /api/pc/install): the folder and its kind, the page's DISCS and translation folder, the shortcuts, and
// the edition chosen on the cards (template: the base of the template, ED1)
export function installBody(discs) {
  const pd = store.discs && store.discs.patch;
  return { folder: I.folder.trim(), kind: I.kind, discs, translation: pd && pd.state === 'ok' ? pd.path : undefined,
           shortcuts: I.kind === 'portable' ? Object.keys(I.shortcuts).filter(k => I.shortcuts[k]) : [], no_default: I.kind !== 'portable' && I.noDefault,
           template: wantEdition() || undefined };
}

async function install(el, st, discs) {
  const r = await call(() => post('/api/pc/install', installBody(discs)));
  if (!r) return;
  const j = await follow(r);
  if (j && j.status === 'done') { I.again = false; I.touched = false; await call(loadCurrent); toast(t('pcapp.install.done')); }
  draw(el);
}

// ---- with an install
function installedView(st, el) {
  const inst = st.install || {};
  const upd = st.update || { needed: false, discs: {} };
  const running = jobRunning();
  const pageD = (store.discs && store.discs.discs) || {};
  const rows = SLOTS.map(s => {
    const d = (st.discs || {})[s] || {}, p = pageD[s], u = (upd.discs || {})[s];
    return h('tr', { dataset: { slot: s } }, h('td', null, h('b', null, SLOT_NAME[s]())),
      // (the Premium Disc says why it isn't installed, linked or not: it joins the install later, the owner's 28 Nov decision; 14 Dec 2026, R5)
      h('td', null, d.installed ? (d.summary || d.path) : h('span', { class: 'muted' }, s === 'PD' ? t('pcapp.install.pd_later') : t('pcapp.install.not_installed'))),
      h('td', null, p && p.state === 'ok' ? (p.summary || p.path) : h('span', { class: 'muted' }, p ? p.message || '' : '')),
      h('td', null, u ? h('span', { class: 'badge warn' }, t('pcapp.install.will_update')) : d.installed && p && p.state === 'ok' ? h('span', { class: 'badge ok' }, t('pcapp.install.same')) : null));
  });
  const tr = upd.translation, pp = st.patch || {}, pagePatch = store.discs && store.discs.patch;
  rows.push(h('tr', { dataset: { slot: 'translation' } }, h('td', null, h('b', null, t('pcapp.install.translation'))),
    h('td', null, pp.state === 'ok' ? pp.message : h('span', { class: 'muted' }, pp.message || '')),
    h('td', null, pagePatch && pagePatch.state === 'ok' ? pagePatch.path : h('span', { class: 'muted' }, pagePatch ? pagePatch.message || '' : '')),
    h('td', null, tr ? h('span', { class: 'badge warn' }, tr.why === 'newer' ? t('pcapp.install.newer_translation') : t('pcapp.install.will_update'))
      : pp.state === 'ok' && pagePatch && pagePatch.state === 'ok' ? h('span', { class: 'badge ok' }, t('pcapp.install.same')) : null)));
  if (upd.program) rows.push(h('tr', { dataset: { slot: 'program' } }, h('td', null, h('b', null, t('pcapp.install.program'))),
    h('td', { class: 'mono small' }, upd.program.install || ''), h('td', { class: 'mono small' }, upd.program.page || ''),
    h('td', null, h('span', { class: 'badge warn' }, t('pcapp.install.will_update')))));
  const vj = jobOf('verify');
  const vr = vj && vj.status !== 'running' ? vj.result || {} : null;
  const sj = jobOf('saves-plan');
  const plan = sj && sj.status === 'done' ? (sj.result || {}).saves || [] : null;
  const prof = st.profile || {};
  const savesFolder = prof.saves || st.usual_saves || '';
  const savesIn = h('input', { class: 'input mono', value: '', placeholder: t('pcapp.install.saves_placeholder'), 'aria-label': t('pcapp.install.saves_add') });
  const addPath = p => { p = (p || '').trim().replace(/^"|"$/g, ''); if (p && !I.savePaths.includes(p)) I.savePaths.push(p); draw(el); };
  const stateBadge = s => ({ new: ['ok', t('pcapp.saves.new')], same: ['', t('pcapp.saves.same')], differs: ['warn', t('pcapp.saves.differs')], also: ['warn', t('pcapp.saves.also')] }[s.state] || ['', s.state]);
  const other = otherEdition(st);
  return h('div', { dataset: { pc: 'install-installed' } },
    other ? h('div', { class: 'callout warn', dataset: { pc: 'edition-other' }, style: { marginBottom: '14px' } }, icon('alert'),
      h('div', null, h('p', null, t('pcapp.install.edition_other', { have: tplName(haveEdition(st)), want: tplName(store.template), edition: tplName(wantEdition()) })),
        h('p', null, h('button', { class: 'btn btn-primary', type: 'button', disabled: running, dataset: { pc: 'install-again' },
          onclick: () => { I.again = true; I.touched = false; I.kind = inst.portable ? 'portable' : 'per-user'; draw(el); } },
          icon('box'), t('pcapp.install.install_again', { edition: tplName(wantEdition()) }))))) : null,
    h('div', { class: 'grid-cards', style: FILL },
      h('div', { class: 'card' },
        h('div', { class: 'card-head' }, h('div', { class: 'card-icon' }, icon('box')),
          h('div', null, h('h3', null, t('pcapp.install.this_install')), h('div', { class: 'sub' }, inst.portable ? t('pcapp.install.kind_portable') : t('pcapp.install.kind_per_user'))),
          h('span', { class: 'badge ok' }, t('pcapp.install.installed'))),
        h('dl', { class: 'kv' },
          h('dt', null, t('pcapp.install.folder')), h('dd', { class: 'mono small' }, inst.folder || ''),
          // (in SLOTS' order, as the table below: the install's record lists them as setup took them, Scenario 3 first; a slot
          // SLOTS doesn't know comes last. The owner, 14 Dec 2026, R5)
          h('dt', null, t('pcapp.install.scenarios')), h('dd', null, [...(inst.slots || [])].sort((a, b) => slotRank(a) - slotRank(b))
            .map(s => (SLOT_NAME[s] || (() => s))()).join(', ')),
          haveEdition(st) ? [h('dt', null, t('pcapp.install.edition')), h('dd', { dataset: { pc: 'install-edition' } }, tplName(haveEdition(st)))] : null,
          h('dt', null, t('pcapp.install.program')), h('dd', { class: 'mono small' }, inst.program || '')),
        h('div', { class: 'card-foot' },
          h('button', { class: 'btn btn-sm', type: 'button', onclick: () => call(() => api.reveal(inst.folder)) }, icon('folderOpen'), t('pcapp.install.show_folder')),
          h('button', { class: 'btn btn-sm', type: 'button', disabled: running, onclick: () => shortcut(['desktop']) }, t('pcapp.install.shortcut_desktop')),
          h('button', { class: 'btn btn-sm', type: 'button', disabled: running, onclick: () => shortcut(['startmenu']) }, t('pcapp.install.shortcut_startmenu')))),
      h('div', { class: 'card' },
        h('div', { class: 'card-head' }, h('div', { class: 'card-icon' }, icon('search')),
          h('div', null, h('h3', null, t('pcapp.install.check_title')), h('div', { class: 'sub' }, t('pcapp.install.check_sub')))),
        h('label', { class: 'check' }, h('input', { type: 'checkbox', checked: I.deep, onchange: e => { I.deep = e.target.checked; } }), t('pcapp.install.check_deep')),
        vr ? (vr.ok ? h('div', { class: 'disc-row ok' }, icon('checkCircle'), h('div', null, t('pcapp.install.check_ok')))
          : h('div', null, h('div', { class: 'disc-row bad' }, icon('xCircle'), h('div', null, t('pcapp.install.check_bad', { count: (vr.damaged || []).length }))),
              h('ul', { class: 'reasons' }, (vr.damaged || []).slice(0, 12).map(x => h('li', { class: 'mono' }, (x.state === 'missing' ? t('pcapp.install.missing') : t('pcapp.install.changed')) + ' ' + x.file))))) : null,
        h('div', { class: 'card-foot' },
          h('button', { class: 'btn', type: 'button', disabled: running, dataset: { pc: 'verify' }, onclick: () => verify(el) }, icon('search'), t('pcapp.install.check')),
          vr && !vr.ok ? h('button', { class: 'btn btn-primary', type: 'button', disabled: running, dataset: { pc: 'repair' }, onclick: () => update(el, {}) }, icon('refresh'), t('pcapp.install.repair')) : null))),
    h('div', { class: 'section-title' }, h('h3', null, t('pcapp.install.made_from'))),
    h('div', { class: 'table-wrap' }, h('table', { class: 'list', dataset: { pc: 'compare' } },
      h('thead', null, h('tr', null, [t('pcapp.install.col_scenario'), t('pcapp.install.col_install'), t('pcapp.install.col_page'), ''].map(x => h('th', null, x)))),
      h('tbody', null, rows))),
    upd.needed
      ? h('div', { class: 'callout warn', style: { marginTop: '12px' } }, icon('refresh'),
          // (the note names the reasons there are: the discs or translation, the program, or both; 15 Dec 2026)
          h('div', null, ((upd.notes && upd.notes.length) ? upd.notes : ['pcapp.install.update_needed']).map(k => h('p', null, t(k))),
            h('p', null, h('button', { class: 'btn btn-primary', type: 'button', disabled: running, dataset: { pc: 'update' }, onclick: () => update(el, updateBody(upd)) }, icon('refresh'), t('pcapp.install.update')))))
      : h('p', { class: 'small muted', style: { marginTop: '8px' } }, icon('check'), ' ', t('pcapp.install.up_to_date'),
          ' ', h('a', { href: '#build/link' }, t('pcapp.install.change_discs'))),
    h('div', { class: 'section-title' }, h('h3', null, t('pcapp.install.saves_title'))),
    h('div', { class: 'card' },
      h('p', null, t('pcapp.install.saves_text', { name: prof.name || prof.id || '', folder: savesFolder })),
      h('div', { class: 'path-row' }, savesIn,
        h('button', { class: 'btn', type: 'button', onclick: () => addPath(savesIn.value) }, t('pcapp.install.saves_add')),
        h('button', { class: 'btn', type: 'button', onclick: async () => addPath(await call(() => pick('file', '', t('pcapp.install.saves_pick')))) }, t('pcapp.common.browse'))),
      I.savePaths.length ? h('ul', { class: 'reasons' }, I.savePaths.map(p => h('li', { class: 'mono' }, p, ' ',
        h('button', { class: 'btn btn-sm btn-ghost', type: 'button', onclick: () => { I.savePaths = I.savePaths.filter(x => x !== p); draw(el); } }, t('pcapp.install.saves_remove'))))) : null,
      plan ? (plan.length ? h('table', { class: 'list' }, h('tbody', null, plan.map(s => {
        const b = stateBadge(s);
        return h('tr', null, h('td', { class: 'mono' }, s.id), h('td', null, s.comment || ''), h('td', null, h('span', { class: 'badge ' + b[0] }, b[1])),
          h('td', null, s.state === 'differs' ? ['keep', 'replace'].map(v => h('label', { class: 'check', style: { marginRight: '10px' } },
            h('input', { type: 'radio', name: 'pcs-' + s.id, checked: (I.choice[s.id] || 'keep') === v, onchange: () => { I.choice[s.id] = v; } }),
            v === 'keep' ? t('pcapp.saves.keep') : t('pcapp.saves.replace'))) : null));
      }))) : h('p', { class: 'muted small' }, t('pcapp.saves.none_found'))) : null,
      h('div', { class: 'card-foot' },
        h('button', { class: 'btn', type: 'button', disabled: running || !I.savePaths.length, onclick: () => saves(el, 'plan') }, t('pcapp.install.saves_look')),
        plan && plan.length ? h('button', { class: 'btn btn-primary', type: 'button', disabled: running, onclick: () => saves(el, 'import') }, t('pcapp.install.saves_import')) : null)),
    h('div', { class: 'section-title' }, h('h3', null, t('pcapp.install.other_title'))),
    h('div', { class: 'path-row', style: { maxWidth: '720px' } },
      h('input', { class: 'input mono', value: I.other, placeholder: t('pcapp.install.other_placeholder'), 'aria-label': t('pcapp.install.other_title'), onchange: e => { I.other = e.target.value.trim(); } }),
      h('button', { class: 'btn', type: 'button', onclick: async () => { const p = await call(() => pick('folder', I.other, t('pcapp.install.other_title'))); if (p) { I.other = p; draw(el); } } }, t('pcapp.common.browse')),
      h('button', { class: 'btn', type: 'button', disabled: running, onclick: () => openOther(el) }, t('pcapp.install.other_open'))),
    progressCard(KINDS.filter(k => k !== 'install')));
}

async function update(el, body) {
  const r = await call(() => post('/api/pc/update', body));
  if (!r) return;
  const j = await follow(r);
  if (j && j.status === 'done') toast(t('pcapp.install.updated'));
  await call(() => refreshState(true));
  store.refreshPlan(true);
  draw(el);
}
async function verify(el) {
  const r = await call(() => post('/api/pc/verify', { deep: I.deep }));
  if (r) await follow(r);
  draw(el);
}
async function shortcut(places) {
  const r = await call(() => post('/api/pc/shortcut', { places }));
  if (r) toast(r.ok ? t('pcapp.install.shortcut_made') : t('pcapp.install.shortcut_failed', { why: (r.lines || []).slice(-1)[0] || '' }));
}
async function saves(el, action) {
  const replace = Object.keys(I.choice).filter(k => I.choice[k] === 'replace');
  const r = await call(() => post('/api/pc/saves', action === 'plan' ? { action, from: I.savePaths } : { action, from: I.savePaths, replace_names: replace }));
  if (!r) return;
  const j = await follow(r);
  if (action === 'import' && j && j.status === 'done') { toast(t('pcapp.install.saves_done')); I.savePaths = []; I.choice = {}; }
  draw(el);
}
async function openOther(el) {
  if (!I.other) return;
  if (await call(() => post('/api/pc/open-install', { folder: I.other }))) { await call(loadCurrent); toast(t('pcapp.install.opened')); }
  draw(el);
}
