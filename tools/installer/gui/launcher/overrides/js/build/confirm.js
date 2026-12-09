// SF3PC launcher override of the builder's js/build/confirm.js (served at the builder's own path, so its buildstep.js
// imports this one; docs/INSTALL.md "The launcher", override O6). The confirmation before Launch on the Mods page: the
// builder's dialog, its classes and its mods list, with the PC's rows in place of the Saturn's (the 4 MB cartridge, the
// save size, spare RAM, disc and code space mean nothing on the PC): where the game runs, the profile and its saves folder.
// Same exports as the builder's module.

import { h } from '../dom.js';
import { store } from '../store.js';
import { t } from '../wording.js';
import { pcState } from '/launcher/pcstate.js';

const NAME_ORDER = (a, b) => a.localeCompare(b);

// the mods the plan has on, by the section the tree shows them under (as the builder's own confirmation lists them)
export function modsInUse(plan, cat) {
  const groups = new Map();
  for (const id of plan.on) {
    const m = cat.items[id];
    if (!m || m.kind !== 'mod' || m.extension) continue;
    const g = (m.category && m.category[0]) || t('ui.summary.other');
    if (!groups.has(g)) groups.set(g, []);
    groups.get(g).push(m.name || id);
  }
  return [...groups.entries()].sort((a, b) => NAME_ORDER(a[0], b[0])).map(([g, names]) => [g, names.sort(NAME_ORDER)]);
}

// the PC's rows: [label, value]
export function requirements(plan, cat) {
  const pc = pcState.pc || {};
  const prof = pc.profile || {};
  const target = cat.targets[plan.target] || { name: plan.target };
  return [
    [t('ui.build.confirm.target'), target.name],
    [t('launcher.confirm.profile'), prof.name || ''],
    [t('launcher.confirm.saves'), prof.saves || pc.usual_saves || ''],
  ];
}

export function confirmBuild(plan) {
  const cat = store.catalog;
  return new Promise(resolve => {
    const groups = modsInUse(plan, cat);
    const count = groups.reduce((n, g) => n + g[1].length, 0);
    const d = h('dialog', { class: 'modal confirm-build', 'aria-labelledby': 'cb-h' },
      h('div', { class: 'mbody' },
        h('h3', { id: 'cb-h' }, t('ui.build.confirm.title')),
        h('p', { class: 'muted small' }, t('ui.build.confirm.intro', { template: cat.items[plan.template].name })),
        h('h4', null, t('launcher.confirm.requirements')),
        h('dl', { class: 'cb-req', 'data-cb': 'requirements' }, requirements(plan, cat).map(([k, v]) => [h('dt', null, k), h('dd', null, v)])),
        h('h4', null, t('ui.build.confirm.mods_in_use', { count })),
        h('div', { class: 'cb-mods', 'data-cb': 'mods', tabindex: '0' },
          groups.length ? groups.map(([g, names]) => h('div', { class: 'cb-group' }, h('div', { class: 'cb-gname' }, `${g} (${names.length})`), h('div', { class: 'cb-names' }, names.join(', ')))) :
            h('p', { class: 'muted small' }, t('ui.build.confirm.no_mods'))),
      ),
      h('div', { class: 'mfoot' },
        h('button', { class: 'btn', type: 'button', 'data-cb': 'back', onclick: () => d.close('no') }, t('ui.build.confirm.back')),
        h('button', { class: 'btn btn-primary', type: 'button', 'data-cb': 'go', onclick: () => d.close('yes') }, t('ui.build.confirm.build'))));
    d.addEventListener('close', () => { resolve(d.returnValue === 'yes'); d.remove(); });
    document.body.append(d);
    d.showModal();
  });
}
