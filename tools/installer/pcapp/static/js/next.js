// config.next (CF2, the owner, 12 Dec 2026): Next at the bottom right of the Config tab, back to Build. It asks first whether
// the choice is right and what the profile should be called. A copy is kept under the date and time whether or not a name is
// given (/api/pc/profile-copy): the file Export Selection would write, so Import Selection puts it back.
// (15 Dec 2026, R7: the wizard runs Link > Config > Review > Build on a PC card too) mounted in the wizard's Config step, ctx.next is
// the step's own move: the pop-up's button reads "Continue to Review" and the copy saved, ctx.next() moves on; on the Config tab (no
// ctx.next) it goes back to Build as before.

import { h, clear, t, toast, store, get, post, go, refreshState, errorText } from './common.js';

let asking = false;

export function mountNext(el, ctx = {}) {
  const next = typeof ctx.next === 'function' ? ctx.next : null;
  el.pcNext = next;                              // (mounted again into the same element: the newest ctx's move)
  if (el.childElementCount) return;
  clear(el, h('button', { class: 'btn btn-gold', type: 'button', dataset: { pc: 'config-next' }, onclick: () => ask(el.pcNext) }, t('pcapp.next.next')));
}

async function ask(next) {
  if (asking) return;
  asking = true;
  store.flushPersist();                          // (a change just made is the profile's before it is named)
  let copy;
  try { copy = await get('/api/pc/profile-copy'); } catch (e) { asking = false; return toast(errorText(e)); }
  const name = h('input', { class: 'input', type: 'text', placeholder: t('pcapp.next.name'), 'aria-label': t('pcapp.next.name'), autocomplete: 'off', spellcheck: 'false' });
  const bad = h('p', { class: 'bad', role: 'alert', hidden: true });
  const on = h('button', { class: 'btn btn-gold' }, t(next ? 'pcapp.next.go_review' : 'pcapp.next.go'));
  const d = h('dialog', { class: 'modal happy' },
    h('form', { onsubmit: send },
      h('div', { class: 'mbody' }, h('h3', null, t('pcapp.next.title')), h('p', null, t('pcapp.next.text')), name,
        h('p', { class: 'small', title: copy.folder }, t('pcapp.next.copy', { name: copy.name })), bad),
      h('div', { class: 'mfoot' },
        h('button', { class: 'btn', type: 'button', onclick: done }, t('pcapp.next.keep')), on)));
  async function send(e) {
    e.preventDefault();
    on.disabled = true;
    try { await post('/api/pc/profile-copy', { file: store.exportSelection(), as: copy.name, name: name.value.trim() }); }
    catch (x) { bad.textContent = errorText(x); bad.hidden = false; on.disabled = false; return; }       // (not kept: the player stays here and reads why)
    done();
    refreshState(true).catch(() => {});           // (the profile's new name in the app bar)
    if (next) next();                             // the wizard's Config step: on to Review
    else go('build');
  }
  function done() { asking = false; d.remove(); }
  d.addEventListener('close', done);             // (Esc)
  document.body.append(d);
  d.showModal();
}
