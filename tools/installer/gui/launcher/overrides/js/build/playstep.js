// SF3PC launcher: served in place of the builder's js/build/playstep.js (the wizard's last step; the builder's is "Test-play":
// the image just built in an emulator, and the images it made before). On PC there is no image and no emulator: the step
// shows the last launch (the profile, the switches file the program was given, the saves folder). Same export as the
// builder's module, so its wizard (js/build/view.js) mounts it unchanged.

import { h, clear, icon } from '../dom.js';
import { store } from '../store.js';
import { api } from '../api.js';
import { t } from '../wording.js';

export function mountPlay(page) {
  const root = h('section', { class: 'panel wiz-one', 'aria-labelledby': 'pl-h1' });
  page.append(h('div', { class: 'wiz-cols one-col' }, root));

  function render() {
    const j = store.job, r = j && j.result;
    const row = (label, path) => h('div', { class: 'sum-block' }, h('h4', null, label),
      h('div', { class: 'row' }, h('div', { class: 'grow' }, h('code', null, path)),
        h('button', { class: 'btn', type: 'button', onclick: () => api.reveal(path) }, icon('folderOpen'), t('launcher.lastrun.show'))));
    clear(root,
      h('h3', { class: 'gold', id: 'pl-h1' }, t('launcher.lastrun.title')),
      r && r.switches ? [
        h('p', { class: 'muted' }, j.status === 'running' ? t('launcher.lastrun.running') : j.status === 'done' ? t('launcher.lastrun.ended') : t('launcher.lastrun.failed')),
        row(t('launcher.lastrun.switches'), r.switches),
        row(t('launcher.play.saves'), r.folder)]
        : h('p', { class: 'muted' }, t('launcher.lastrun.none')));
  }
  store.on('job', render);
  render();
  return { onShow: render };
}
