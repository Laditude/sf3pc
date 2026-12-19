// link.disc-detail (IA1): under each disc field of the Link step, what the PC install holds for that scenario. The disc fields
// work the same on both platforms; a disc that differs from the install's "will be updated" (the Install step's Update, and
// Launch reads "Update and Launch"). Nothing before an install.

import { h, clear, icon, t, keep, refreshState, pcNow } from './common.js';

export function mountDisc(el, ctx) {
  const slot = ctx.slot;
  keep(el, () => {
    const st = pcNow();
    if (!st || !st.installed || !slot) return clear(el);
    const d = (st.discs || {})[slot] || {};
    const upd = st.update && st.update.discs && st.update.discs[slot];
    const has = !!d.installed;
    clear(el, h('div', { class: 'lf-detail' + (upd ? ' warn' : ''), dataset: { pc: 'disc-' + slot } },
      icon(upd ? 'refresh' : has ? 'check' : 'info'), ' ',
      has ? t('pcapp.disc.in_install', { summary: d.summary || d.path || '' }) : t('pcapp.disc.not_in_install'),
      upd ? [' ', h('b', null, t('pcapp.disc.will_update'))] : null));
  });
  refreshState(true).catch(() => {});          // (one call for the four fields: a disc just changed changes the update)
}
