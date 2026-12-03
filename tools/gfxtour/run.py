#!/usr/bin/env python
"""gfxtour runner: window runs of one program over the tour's moments, one folder of pictures per (moment, settings).

  python run.py --exe PROGRAM --label NAME --set A [--only ID,ID] [--scenes scenes.json] [--out DIR] [--base DIR]

The scene list (scenes.json, paths and frames only, no game data) names each moment's disc, pad script, saves and the
frames to take pictures at.  Paths in it may use {base} (the tour's scratch folder, --base), {project}, {work}, {saves}
({project} / {work}: SF3_PROJECT / SF3_WORK, else the folder above the repository, as tools/m2_runs.py).
Settings sets (SETS below): A exact path, scale 2, filter off; B exact, scale 1; C enhanced 3D (sgl_enhanced 1,
sgl_persp 1), scale 2; D enhanced at 60 frames a second.  A program that lacks a switch (an older one) just does not
get it: the set then draws as the program's only path (so C and D of an older program equal A).
Pictures: OUT/LABEL/SET/ID/shots/*.png.  One run at a time, after gate.ps1 (Work\\sf3pc\\limits\\agent_rules.md).
Timing (timing_args, the same in survey.py's headless runs, so a window run's frames are the survey's frames): the
side's CPU budget (the run's `cpu_budget`; on the reference side `ref_cpu_budget` when the run names one), the RTC (the
run's, else the headless default 2026-11-22T12:00) and --quick-enemy-turns 0 for a program that knows it (the window's
default 1 skips the AI's waits: the AI's course would part from the reference's).
--side ref|new (default: ref for a label starting with "ref"); --burst 0,2,4: each frame of the list and these after it;
--shots-from LABEL: the frames are a survey's (survey\\LABEL\\ID\\shots.txt: where that program reached the reference's
moments).  Every window run also writes the game-state log (logic.bin: WATCH's ranges whenever they change), so
compare.py keys each picture by the game's state, not by its frame number."""
import argparse, json, os, re, subprocess, sys, shutil, time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PROJECT = os.path.normpath(os.environ.get('SF3_PROJECT') or os.path.join(REPO, '..'))   # as tools/m2_runs.py
WORK = os.environ.get('SF3_WORK', os.path.join(PROJECT, 'Work'))
GATE = os.path.join(WORK, 'sf3pc', 'bdata', 'gate.ps1')
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from gstate import WATCH            # the game-state ranges a window run logs (gstate.py: the key of a moment)
HEADLESS_RTC = '2026-11-22T12:00'
DEFAULT_INSTALL = os.path.join(WORK, 'sf3pc', 'release_test', 'smoke_us')   # the S1/S2 runs' install ({install}) unless --install


def timing_args(sc, flags, side):
    budget = sc.get('ref_cpu_budget', sc.get('cpu_budget')) if side == 'ref' else sc.get('cpu_budget')
    out = []
    if budget: out += ['--cpu-budget', str(budget)]
    out += ['--rtc', sc.get('rtc') or HEADLESS_RTC]
    if '--quick-enemy-turns' in flags: out += ['--quick-enemy-turns', '0']
    return out

# set -> (ini [video] lines, program args needing the program to know the switch: (flag, value))
SETS = {
    'A': (dict(scale=2, texture_filter=0), []),
    'B': (dict(scale=1, texture_filter=0), []),
    'C': (dict(scale=2, texture_filter=0), [('--sgl-enhanced', '1'), ('--sgl-persp', '1'), ('--scene-list', '1')]),
    'D': (dict(scale=2, texture_filter=0), [('--sgl-enhanced', '1'), ('--sgl-persp', '1'), ('--scene-list', '1'),
                                            ('--window-sync', '1'), ('--frame-rate', '60')]),
}


def known_flags(exe):
    b = open(exe, 'rb').read()
    return set(m.group(0).decode() for m in re.finditer(rb'--[a-z][a-z0-9-]{2,30}', b))


def sub(s, a):
    return s.replace('{install}', getattr(a, 'install', '') or DEFAULT_INSTALL).replace('{base}', a.base).replace('{project}', PROJECT).replace('{work}', WORK).replace('{saves}', WORK + r'\saves')


def gate(n):
    subprocess.run(['powershell', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', GATE, str(n)], check=False)


def run_one(a, sc, exe, flags, setname, out):
    d = os.path.join(out, sc['id'])
    shutil.rmtree(d, ignore_errors=True)
    os.makedirs(os.path.join(d, 'saves'))
    tmp = os.path.join(a.base, 'tmp'); os.makedirs(tmp, exist_ok=True)
    env = dict(os.environ, TMP=tmp, TEMP=tmp)
    vid, extra = SETS[setname]
    ini = os.path.join(d, 'sf3pc.ini')
    open(ini, 'w').write('[video]\n' + ''.join(f'{k} = {v}\n' for k, v in vid.items()) + '[audio]\nenabled = 0\n')
    exe_args = []
    for f, v in extra:
        if f in flags: exe_args += [f, v]
    disc = sub(sc['disc'], a)
    prog = sub(sc.get('exe_' + a.label, ''), a) or exe          # a moment may name its own program per label (images)
    if sc.get('save'):
        subprocess.run([prog, '--saves', os.path.join(d, 'saves'), '--import-saves', sub(sc['save'], a)],
                       env=env, stdout=open(os.path.join(d, 'import.txt'), 'w'), stderr=subprocess.STDOUT)
    shots = sc['shots'] if isinstance(sc['shots'], str) else ','.join(sc['shots'])
    if getattr(a, 'shots_from', ''):
        f = os.path.join(a.base, 'survey', a.shots_from, sc['id'], 'shots.txt')
        shots = open(f).read().strip() if os.path.exists(f) else ''
        if not shots:
            print(f'{a.label} {setname} {sc["id"]}: no frames in {f}', flush=True); return
    elif getattr(a, 'burst', ''):
        bs = [int(x) for x in a.burst.split(',') if x]
        shots = ','.join(str(v) for v in sorted({int(x) + b for x in shots.split(',') for b in bs}))
    last = max(int(x) for x in re.split('[,-]', shots)) + 4
    logic = ','.join(f'{ad:08X}:{n:X}' for ad, n in WATCH)
    cmd = [prog, disc, '--window', '--config', ini, '--no-save', '--pacing', '0', '--vsync', '0', '--frames', str(last),
           '--input', sub(sc['input'], a), '--saves', os.path.join(d, 'saves'), '--cartridge', str(sc.get('cartridge', 0)),
           '--ai-vs-ai', '1', '--hang-frames', '3600', '--shots', os.path.join(d, 'shots'), '--shot-at', shots,
           '--frame-log', os.path.join(d, 'frames.csv'), '--logic-log', os.path.join(d, 'logic.bin'), '--logic', logic]
    if sc.get('pokes') and os.path.exists(sub(sc['pokes'], a)):
        cmd += ['--poke', open(sub(sc['pokes'], a)).read().strip()]
    elif sc.get('poke'):
        cmd += ['--poke', sc['poke']]
    if sc.get('seed'): cmd += ['--rng-seed', sc['seed']]
    cmd += timing_args(sc, flags, getattr(a, 'side', 'ref' if a.label.startswith('ref') else 'new'))
    cmd += exe_args
    t = time.time()
    with open(os.path.join(d, 'stdout.txt'), 'w') as so:
        r = subprocess.run(cmd, env=env, stdout=so, stderr=subprocess.STDOUT, timeout=a.timeout)
    n = len([f for f in os.listdir(os.path.join(d, 'shots'))]) if os.path.isdir(os.path.join(d, 'shots')) else 0
    open(os.path.join(d, 'done.txt'), 'w').write(f'exit {r.returncode}\nseconds {time.time() - t:.0f}\nshots {n}\nargs {" ".join(exe_args)}\n')
    print(f'{a.label} {setname} {sc["id"]}: exit {r.returncode}, {n} pictures, {time.time() - t:.0f} s', flush=True)


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--exe', required=True); p.add_argument('--label', required=True)
    p.add_argument('--set', default='A'); p.add_argument('--only', default='')
    p.add_argument('--scenes', default=os.path.join(os.path.dirname(os.path.abspath(__file__)), 'scenes.json'))
    p.add_argument('--base', default=os.path.join(WORK, r'sf3pc\v2\gfxtour'))
    p.add_argument('--out', default=''); p.add_argument('--timeout', type=int, default=5400)
    p.add_argument('--no-gate', action='store_true'); p.add_argument('--skip-done', action='store_true')
    p.add_argument('--side', choices=('ref', 'new')); p.add_argument('--burst', default='')
    p.add_argument('--install', default='', help='the install folder the S1/S2 runs start from ({install} in scenes.json); default release_test\\smoke_us')
    p.add_argument('--shots-from', default='', help="a survey label: the frames are its shots.txt's (aligned moments)")
    a = p.parse_args()
    a.side = a.side or ('ref' if a.label.startswith('ref') else 'new')
    a.out = a.out or os.path.join(a.base, 'runs')
    scenes = json.load(open(a.scenes))['moments']
    only = [x for x in a.only.split(',') if x]
    flags = known_flags(a.exe)
    for s in a.set.split(','):
        out = os.path.join(a.out, a.label, s)
        for sc in scenes:
            if only and not any(sc['id'] == o or sc['id'].startswith(o + '_') or sc.get('group') == o for o in only): continue
            if a.skip_done and os.path.exists(os.path.join(out, sc['id'], 'done.txt')): continue
            if not a.no_gate: gate(2)
            try: run_one(a, sc, a.exe, flags, s, out)
            except Exception as e: print(f'{a.label} {s} {sc["id"]}: FAILED {e}', flush=True)


if __name__ == '__main__': main()
