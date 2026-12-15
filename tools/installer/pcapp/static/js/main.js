// pcapp's page modules (SF3PC, phases 2 and 3; the decomp's docs/BUILDER_GUIDE.md "The PC page modules", CONTRACT.md 9).
// The page imports this file once when /api/state says platforms.pc.available and calls mount(point, element, ctx) each time
// a point is shown; a point may be mounted again into the same element (it is then drawn again).
//
//   tab.install       install.js    Install, Update, Check files; the install folder; the install's discs against the page's
//   tab.profiles      profiles.js   the profiles: new, rename, saves folder, share, delete, use; the mods of the one in use
//   header.profile    profiles.js   the profile in use, in the app bar
//   link.disc-detail  disc.js       under a disc field: what the install holds for that scenario
//   build.launch      launch.js     Launch (or Update and Launch) in place of Build, with the profile it starts
//   step.launch       launch.js     a small Launch beside Previous / Next on every step: the same flow (launchFlow)
//   confirm.rows      launch.js     the confirm pop-up's PC rows
//   config.pc         config.js     the Config page's PC-only rows, read and written in sf3pc.ini (/api/pc/config)
//   config.next       next.js       Next on the Config page: the profile's name, its dated copy, back to Build (ctx.next given:
//                                   the wizard's Config step, on to Review)

import { mountInstall } from './install.js';
import { mountProfiles, mountHeader } from './profiles.js';
import { mountDisc } from './disc.js';
import { mountLaunch, mountStepLaunch, mountConfirm } from './launch.js';
import { mountConfigPc, prefetchConfig } from './config.js';
import { mountNext } from './next.js';
import { refreshState } from './common.js';

export const version = 2;      // (R7) 2: config.next takes ctx.next (the wizard's Config step mounts it in place of its own Next)

const POINTS = {
  'tab.install': mountInstall,
  'tab.profiles': mountProfiles,
  'header.profile': mountHeader,
  'link.disc-detail': mountDisc,
  'build.launch': mountLaunch,
  'step.launch': mountStepLaunch,
  'confirm.rows': mountConfirm,
  'config.pc': mountConfigPc,
  'config.next': mountNext,
};

export function mount(point, element, ctx) {
  const fn = POINTS[point];
  if (fn) fn(element, ctx || {});
}

// (read once now: the points that must draw at once, the confirm rows and the Config rows, then have pcapp's answers)
refreshState(true).catch(() => {});
prefetchConfig();
