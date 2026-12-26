// link.disc-detail (IA1): under each disc field of the Link step, what the PC install holds for that scenario. The disc fields
// work the same on both platforms; a disc that differs from the install's "will be updated" (the Install step's Update, and
// Launch reads "Update and Launch"). Before an install only a disc the PC does not take (26 Dec 2026, the owner: a .cue or an
// .iso only: pcapp disc_types, the plain message) or a saved link moved to its .cue (disc_moved).

import { h, clear, icon, t, keep, refreshState, pcNow } from './common.js';

export function mountDisc(el, ctx) {
  const slot = ctx.slot;
  keep(el, () => {
    const st = pcNow();
    if (!st || !slot) return clear(el);
    const refused = st.disc_types && st.disc_types[slot], moved = st.disc_moved && st.disc_moved[slot];
    if (refused) return clear(el, h('div', { class: 'lf-detail warn', dataset: { pc: 'disc-' + slot } }, icon('info'), ' ',
      t('pcapp.disc.refused', { message: refused })));
    const note = moved ? h('div', { class: 'lf-detail', dataset: { pc: 'disc-moved-' + slot } }, icon('info'), ' ',
      t('pcapp.disc.moved', { old: String(moved[0]).split(/[\\/]/).pop(), new: String(moved[1]).split(/[\\/]/).pop() })) : null;
    if (!st.installed) return clear(el, note);
    const d = (st.discs || {})[slot] || {};
    const upd = st.update && st.update.discs && st.update.discs[slot];
    const has = !!d.installed;
    clear(el, h('div', { class: 'lf-detail' + (upd ? ' warn' : ''), dataset: { pc: 'disc-' + slot } },
      icon(upd ? 'refresh' : has ? 'check' : 'info'), ' ',
      has ? t('pcapp.disc.in_install', { summary: d.summary || d.path || '' }) : t('pcapp.disc.not_in_install'),
      upd ? [' ', h('b', null, t('pcapp.disc.will_update'))] : null), note);
  });
  refreshState(true).catch(() => {});          // (one call for the four fields: a disc just changed changes the update)
}
