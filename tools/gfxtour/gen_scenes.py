#!/usr/bin/env python
"""gfxtour: writes scenes.json (the tour's runs and the frames of their pictures; paths and frames only, no game data).
Paths use {base} = the tour's scratch folder (prep\\ holds the saves and pad scripts prep_saves.py made, v = the
viewchecks replays of a story run: pad script + pokes), {work}.
  python gen_scenes.py > scenes.json"""
import json

S3DISC = r'{project}\SF3Sync\Shining Force III - Scenario 3 - Hyouheki no Jashinguu (Japan).cue'   # run.py fills {project}
INSTALL = r'{install}'   # run.py and survey.py fill {install} from --install (default {work}\sf3pc\release_test\smoke_us)
VC = r'{work}\sf3pc\v2\viewchecks'
PD_DISC = r'{work}\nightly\2026-11-26pcreq21\img_pd\banks\images\pd\SF3 Definitive Standalone PD.cue'


def grid(a, b, step):
    return list(range(a, b + 1, step))


runs = []


def s3(rid, name, what, frames, group='s3', **kw):
    d = dict(id=rid, scenario='S3', group=group, disc=S3DISC, input=r'{base}\prep\%s\script.txt' % name,
             seed='1AD5FE49@0602BBB4', cpu_budget=16, rtc='2026-11-22T12:00', cartridge=1, what=what,
             how='m2_runs.json "%s" (the player\'s save, AI vs AI, pad script of m2_runs.script_continue_ai)' % name, frames=frames)
    if name != 'opening_battle1_ai':
        d['save'] = r'{base}\prep\%s\save.bcr' % name
    d.update(kw)
    runs.append(d)


# S3: the opening (power-on, new game: intro film, the ship, battle 1) - the Start press is in the m2 script;
s3('s3_opening', 'opening_battle1_ai', 'power-on, new game: the intro (ship scene about 10,500-13,500), the opening scenes, battle 1 (combat 20,000-30,000)',
   grid(2000, 9000, 1000) + grid(9500, 14000, 250) + grid(15000, 40000, 1000), core=1)
runs[-1]['input'] = r'{work}\sf3pc\wide\wide4\runs\quick0\opening_battle1_ai\script.txt'
s3('s3_town_destonia', 'town_destonia', 'the Destonia church save: the town, the priest menu, out into the port town', grid(8800, 11500, 150), core=1)
for name, what in [
        ('battle_s4_1_ch1_01', 'S3 scene 4.1 (battle 1)'), ('battle_s5_1_ch1_03', 'S3 scene 5.1'),
        ('battle_s6_1_ch1_07', 'S3 scene 6.1'), ('battle_s8_1_ch2_01', 'S3 scene 8.1'),
        ('battle_s10_1_ch2_06', 'S3 scene 10.1'), ('battle_s12_1_ch3_01', 'S3 scene 12.1'),
        ('battle_s13_4_ch3_02', 'S3 scene 13.4 (the usual one)'), ('battle_s16_1_ch3_12', 'S3 scene 16.1'),
        ('battle_s19_1_ch4_04', 'S3 scene 19.1'), ('battle_s22_1_ch5_03', 'S3 scene 22.1'),
        ('battle_s24_3_ch5_07', 'S3 scene 24.3'), ('battle_s26_1_ch6_01', 'S3 scene 26.1'),
        ('battle_s28_0_ch6_09', 'S3 scene 28.0'), ('battle_s31_1_ch7_03', 'S3 scene 31.1'),
        ('battle_s39_1_ch7_01', 'S3 scene 39.1 (last battle)'),
        # (2 Dec, the wide-ids review's R3) two more saves for the X006 hook scenes on the m2 routes
        ('battle_s15_1_ch3_09', 'S3 scene 15.1, then X1BORO (137.4) and X1BTL313 (16.1)'),
        ('battle_s23_1_ch5_05', 'S3 scene 23.1, then X1BTLAHL (141.6)')]:
    s3('s3_' + name[len('battle_'):name.index('_ch')], name, what + ': the map, the units, combat scenes as the AI fights',
       grid(9000, 24000, 400), core=int(name in ('battle_s4_1_ch1_01', 'battle_s13_4_ch3_02', 'battle_s22_1_ch5_03', 'battle_s31_1_ch7_03')))

# The scenes that draw X006's block window from their own hook (the wide-ids review, A2: 33 shipped scene files; the
# window's tables moved on the PC in export 7e59f50a, the S3 ship's missing deck). Runs that reach one name it in
# "hooks" (file, scene row; frames of the m2 reference recording at CPU budget 1, 431d4a4f). The complete list with the
# routes and the ones no tour run reaches: docs/GFXTOUR.md "Hook scenes".
HOOKS = {
    's3_opening': 'X1HNSNOP 43.4 (the ship), X1BTL301 4.1 (battle 1)',
    's3_s4_1': 'X1BTL301 4.1, X1HNSNOP 43.5 (after the win, 20,628)',
    's3_s6_1': 'X1BTL303 6.1', 's3_s16_1': 'X1BTL313 16.1, X1BORO 137.5 (23,268)',
    's3_s22_1': 'X1BTL319 22.1', 's3_s28_0': 'X1BTL325 28.0',
    's3_s15_1': 'X1BORO 137.4 (11,703), X1BTL313 16.1 (17,701)', 's3_s23_1': 'X1BTLAHL 141.6 (15,654)',
}
for r in runs:
    if r['id'] in HOOKS: r['hooks'] = HOOKS[r['id']]

# S1, S2: the install (campaign select) replays of viewchecks (a story run's pad and writes, recorded once)
runs.append(dict(id='s1_battle1', scenario='S1', group='s1', disc=INSTALL, input=VC + r'\s1\input.txt', pokes=VC + r'\s1\pokes.txt',
                 cartridge=0, core=1, what='S1 via the install\'s campaign select: the opening scenes, S1 battle 1 (town backdrop: combat 30,700-34,900)',
                 how='viewchecks/rec_story.py (p6b_s1_battle1 story rules), replayed with --input and --poke',
                 frames=grid(3000, 27000, 3000) + grid(27500, 35000, 300)))
runs.append(dict(id='s2_battle1', scenario='S2', group='s2', disc=INSTALL, input=VC + r'\s2\input.txt', pokes=VC + r'\s2\pokes.txt',
                 cartridge=0, core=1, what='S2 via the install\'s campaign select: the opening, battle 1 on the ship (combat 13,900-22,600)',
                 how='viewchecks/rec_story.py (p6b_s2 story rules), replayed with --input and --poke',
                 frames=grid(4000, 12000, 2000) + grid(12500, 23000, 300)))
# PD: an image program per exe (exe_<label> in the run): the Definitive PD image of the nightly, the player's S3 complete save
runs.append(dict(id='pd_special1', scenario='PD', group='pd', disc=PD_DISC, input=VC + r'\pd\input.txt', pokes=VC + r'\pd\pokes.txt',
                 save=VC + r'\pd\save.bkr', cartridge=0, core=1,
                 what='PD: Mode Select, Special Battles, battle 1 (map, combat)',
                 how='viewchecks/rec_story.py --pd (p6_pd_battle1 rules), replayed with --input, --poke and the saved party',
                 frames=grid(3000, 15000, 300)))
# CPU budget: the play default (the window's CPU_BUDGET_PLAY, 4 since 27 Nov: what the owner sees) on both sides and every
# run (coordinator, 2 Dec). Timing faults show only there: S1's speckled backdrop is a race that budget 1 (the headless
# default) wins (PC_NATIVE 29). A run may name `ref_cpu_budget` for the reference side alone (run.timing_args).
for r in runs:
    r['cpu_budget'] = 4
print(json.dumps(dict(note='gfxtour scene list: runs and the frames of their pictures; no game data', moments=[
    dict(r, shots=','.join(str(f) for f in r.pop('frames'))) for r in runs]), indent=1))
