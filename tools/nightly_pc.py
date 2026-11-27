"""Nightly PC check (SF3PC; docs/PLAN.md "a moving source: nightly PC build from SF3Sync head"): one SF3Sync commit
through the PC's gates, with a one-page summary.

    python -I tools/nightly_pc.py OUT_DIR [--ref main] [--sf3sync REPO] [--disc S3.cue] [--frames 15500]
                                  [--reference EMU.logic] [--jobs N] [--skip-build BUILD_DIR]
                                  [--runs quick|all|none] [--runs-jobs N]

Steps (each timed; the first failure doesn't stop the later steps that can still run):
1. export: SF3Sync's tree at --ref (default main's HEAD) by `git archive`
   (SF3Sync's repository is only read: no checkout, no worktree; one folder, Work/pc_tests/nightly/src, reused while
   the commit is the same);
2. build: the 64-bit program from it (m3/build.py, its own units folder Work/pc_tests/nightly/units, made again when
   the commit changed), with the test entries linked in;
3. boot: the program headless from power-on with the test-only seed (`--headless --rng-seed SEED`: the emulator's SGL
   random state where X002's new-game data starts the start-up records' rolls, docs/DECISIONS.md "the boot's random
   seed"; SEED from the reference's .seed file, as `lockstep_pc.py beetle` writes it) for --frames frames, which must end
   without a stop, reach the title and go round the attract loop: the title's scene file (X1OPMOV, which also holds
   the opening film) is loaded at the film (frame 67), at the title (6,176) and at the title again after the logos and
   the film (14,471 on 26 Nov 2026);
4. lockstep: its game-logic log against the stored Beetle reference (p0/tools/lockstep_pc.py compare): EQUAL, or
   equal apart from stretches where the runs part and meet again (the reset's halfway states);
5. funcdiff: the PC funcdiff quick set (tools/pc_funcdiff.py --quick on the P1 modules);
6. runs (P5): tools/m2_runs.py's scripted runs headless, checked for faults (stops, crashes, unmapped accesses: a
   warning) and hangs, with the hang detector's own check: --runs quick (default: the opening's battle AI vs AI from
   power-on, the Destonia town walk, battle 10 AI vs AI from the player's Ch3 save, selftest_cd_stall; about 4 minutes
   with 4 jobs), all (every run in tools/m2_runs.json: 51, the 9 story stretches 10-25 minutes each; about 1.5 hours
   with 4 jobs) or none. A run whose input isn't there (the player's saves are never in git) is skipped and listed,
   not failed. Every run also checks gate E0 of the SGL-level path (m2_runs.py --sgl-check: the exact back end's list
   from the scene list equal to VDP1's at every drawing start).
OUT_DIR/summary.txt (one page: pass or fail per step, its time, the first difference) and summary.json, with the
build's log, the boot's log, lockstep's verdict and the funcdiff output. The build itself is kept in
Work/pc_tests/nightly/build between runs (the window's renderer objects are compiled again only when they change).
Exit 0 when every step passed, 1 otherwise (a skipped run is not a failure; a run with a fault, a hang, or a hang
self-check that saw none fails step 6).

--reference: the Beetle logic log from power-on (default Work/pc_tests/ref/emu_20000.logic, with its seed in
emu_20000.logic.seed; make both with `python -I p0/tools/lockstep_pc.py beetle S3.cue OUT.logic --frames 20000`, about
15 minutes). --skip-build: use an existing build folder (steps 1-2 skipped; SF3SYNC_ROOT names its tree).
"""
import os, re, sys, json, time, shutil, tarfile, argparse, subprocess, io
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
PROJECT = os.path.normpath(os.environ.get('SF3_PROJECT') or os.path.join(REPO, '..'))
WORK = os.environ.get('SF3_WORK', os.path.join(PROJECT, 'Work'))
SF3SYNC = os.path.join(PROJECT, 'SF3Sync', 'sf3sync')
DISC = os.path.join(PROJECT, 'SF3Sync', 'Shining Force III - Scenario 3 - Hyouheki no Jashinguu (Japan).cue')
REFERENCE = os.path.join(WORK, 'pc_tests', 'ref', 'emu_20000.logic')
SEED_DEFAULT = '1AD5FE49'                  # Beetle's, at the first entry of 0x0602BBB4 (P1's poke, M1's seed file)
EXPORT_DIRS = ['decomp', 'tools', 'emu', 'patches', 'data', 'scenes', 'roster', 'assets']
LOOP_UNIT = 's3sc_x1opmov'                 # the film's and the title's scene file: its third load is the title again


def sh(cmd, env=None, cwd=None, timeout=None):
    t = time.time()
    r = subprocess.run(cmd, capture_output=True, text=True, errors='replace', env=env, cwd=cwd, timeout=timeout)
    return r, time.time() - t


def git(repo, *a):
    r = subprocess.run(['git', '-C', repo, *a], capture_output=True, text=True, errors='replace')
    if r.returncode: raise RuntimeError(f'git {" ".join(a)}: {r.stderr.strip()}')
    return r.stdout.strip()


def export(repo, ref, dest_root):
    """SF3Sync's tree at ref into dest_root/src (one folder: the build's units are made again only when the commit
    changes; the same commit again is reused as it is). Returns the commit, its subject, the folder and whether it
    changed since the last run"""
    commit = git(repo, 'rev-parse', ref + '^{commit}')
    subject = git(repo, 'log', '-1', '--format=%s', commit)
    dest = os.path.join(dest_root, 'src')
    mark = os.path.join(dest, '.commit')
    if os.path.exists(mark) and open(mark).read().strip() == commit:
        return commit, subject, dest, False
    tmp = dest + '.new'
    if os.path.exists(tmp): shutil.rmtree(tmp)
    have = set(git(repo, 'ls-tree', '--name-only', commit).split('\n'))
    dirs = [d for d in EXPORT_DIRS if d in have]
    data = subprocess.run(['git', '-C', repo, 'archive', '--format=tar', commit, *dirs], capture_output=True).stdout
    with tarfile.open(fileobj=io.BytesIO(data)) as tf:
        tf.extractall(tmp, filter='data')
    open(os.path.join(tmp, '.commit'), 'w').write(commit + '\n')
    if os.path.exists(dest): shutil.rmtree(dest)
    os.rename(tmp, dest)
    return commit, subject, dest, True


def logic_ranges(root):
    sys.path.insert(0, os.path.join(root, 'emu'))
    try:
        from lockstep import LOGIC
    finally:
        sys.path.pop(0)
    return ','.join(f'{a:08X}:{n:X}' for a, n in LOGIC)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('out')
    ap.add_argument('--ref', default='main')
    ap.add_argument('--sf3sync', default=SF3SYNC)
    ap.add_argument('--disc', default=DISC)
    ap.add_argument('--frames', type=int, default=15500)
    ap.add_argument('--reference', default=REFERENCE)
    ap.add_argument('--jobs', type=int, default=os.cpu_count() or 8)
    ap.add_argument('--skip-build', help='an existing build folder (steps 1-2 skipped)')
    ap.add_argument('--runs', choices=['quick', 'all', 'none'], default='quick',
                    help="step 6: tools/m2_runs.py's quick set (default), every run, or none")
    ap.add_argument('--runs-jobs', type=int, default=4, help='runs at once in step 6')
    a = ap.parse_args()
    out = os.path.abspath(a.out)
    os.makedirs(out, exist_ok=True)
    t0 = time.time()
    steps = []                                             # (name, ok, seconds, detail)
    info = dict(date=time.strftime('%Y-%m-%d %H:%M'), sf3pc=git(REPO, 'rev-parse', '--short=10', 'HEAD'),
                sf3pc_branch=git(REPO, 'rev-parse', '--abbrev-ref', 'HEAD'))
    first_diff = []

    def step(name, ok, secs, detail):
        steps.append(dict(step=name, ok=ok, seconds=round(secs, 1), detail=detail))
        print(f'{name}: {"PASS" if ok else "FAIL"} ({secs:.0f} s) {detail}', flush=True)

    env = dict(os.environ)
    root = None
    build = a.skip_build
    # 1. export
    if not build:
        t = time.time()
        try:
            commit, subject, root, changed = export(a.sf3sync, a.ref, os.path.join(WORK, 'pc_tests', 'nightly'))
            info.update(sf3sync_ref=a.ref, sf3sync_commit=commit, sf3sync_subject=subject, sf3sync_root=root)
            step('export', True, time.time() - t, f'{a.ref} = {commit[:10]} ({subject[:80]})'
                 + ('' if changed else '; the same commit as the last run: its export reused'))
        except Exception as e:
            step('export', False, time.time() - t, str(e)[:300])
    else:
        root = os.environ.get('SF3SYNC_ROOT')
        info.update(sf3sync_root=root, build=build)
    if root: env['SF3SYNC_ROOT'] = root
    # 2. build
    if not a.skip_build and root:
        build = os.path.join(WORK, 'pc_tests', 'nightly', 'build')
        units = os.path.join(WORK, 'pc_tests', 'nightly', 'units')
        umark = os.path.join(units, '.commit')
        regen = not (os.path.exists(umark) and open(umark).read().strip() == info.get('sf3sync_commit'))
        r, secs = sh([sys.executable, '-I', os.path.join(REPO, 'm3', 'build.py'), '--out', build, '--units-dir', units,
                      '--jobs', str(a.jobs)] + (['--regen'] if regen else []), env=env)
        if r.returncode == 0 and info.get('sf3sync_commit'):
            open(umark, 'w').write(info['sf3sync_commit'] + '\n')
        open(os.path.join(out, 'build.log'), 'w', encoding='utf-8').write(r.stdout + r.stderr)
        ok = r.returncode == 0 and os.path.exists(os.path.join(build, 'sf3pc64.exe'))
        m = re.search(r'(\d+) units: (\d+) objects, (\d+) failed', r.stdout)
        detail = f'{m.group(2)} of {m.group(1)} units compiled, {m.group(3)} failed' if m else ''
        if not ok:
            err = (r.stdout + r.stderr).strip().split('\n')
            detail += ('; ' if detail else '') + ' | '.join(x.strip() for x in err[-4:])[:400]
            first_diff.append('build: ' + detail)
        step('build', ok, secs, detail)
    exe = os.path.join(build, 'sf3pc64.exe') if build else None
    have_exe = bool(exe and os.path.exists(exe))
    # 3. boot to the attract loop, with the logic log for 4
    logic = os.path.join(out, 'pc.logic')
    if have_exe and root:
        env_run = dict(env, SF3PC_DEBUG='1')
        try:
            ranges = logic_ranges(root)
            sf = a.reference + '.seed'
            seed = open(sf).read().split()[0] if os.path.exists(sf) else SEED_DEFAULT
            r, secs = sh([exe, a.disc, '--headless', '--frames', str(a.frames), '--rng-seed', seed, '--logic-log',
                          logic, '--logic', ranges], env=env_run, timeout=900)
            txt = r.stdout + r.stderr
            open(os.path.join(out, 'boot.log'), 'w', encoding='utf-8').write(txt)
            done = 'frames done' in txt and r.returncode == 0
            frames_at = [int(m[1]) for m in re.findall(r'%s resident \(load (\d+), frame (\d+)\)' % LOOP_UNIT, txt)]
            looped = len(frames_at) >= 3
            stop = '' if done else (re.findall(r'sf3pc: (.*)', txt) or ['no end line'])[-1][:200]
            detail = (f'{a.frames} frames' + (f'; the title at frame {frames_at[1]}' if len(frames_at) > 1 else '; no title')
                      + (f', the title again (the attract loop round) at {frames_at[2]}' if looped else '; the attract loop did not come round')
                      + (f'; stopped: {stop}' if stop else ''))
            ok = done and looped
            if not ok: first_diff.append('boot: ' + detail)
            step('boot', ok, secs, detail)
        except Exception as e:
            step('boot', False, 0, f'{type(e).__name__}: {e}'[:300])
    else:
        step('boot', False, 0, 'no program to run')
    # 4. lockstep
    if os.path.exists(logic) and os.path.exists(a.reference):
        js = os.path.join(out, 'lockstep.json')
        r, secs = sh([sys.executable, '-I', os.path.join(REPO, 'p0', 'tools', 'lockstep_pc.py'), 'compare', a.reference,
                      logic, '--json', js], env=env)
        res = json.load(open(js)) if os.path.exists(js) else {}
        v = res.get('verdict', (r.stdout + r.stderr).strip()[-200:])
        ok = r.returncode == 0 and v.startswith('EQUAL')
        detail = v
        if res.get('split'):
            detail += '; ' + '; '.join(f'{s["kind"]} at emu frames {s["emu_frames"][0]}-{s["emu_frames"][1]}, PC '
                                       f'{s["pc_frames"][0]}-{s["pc_frames"][1]} ({", ".join(s["ranges_changed"])})'
                                       for s in res['split'])
        if not ok and res:
            first_diff.append(f'lockstep: state {res.get("state")}, emu frame {res.get("emu_frame")}, PC frame '
                              f'{res.get("pc_frame")}: ' + '; '.join(res.get('first_bytes', [])[:6]))
        step('lockstep', ok, secs, detail)
    else:
        step('lockstep', False, 0, 'no PC logic log' if not os.path.exists(logic) else f'no reference {a.reference}')
    # 5. funcdiff quick set
    if have_exe and root:
        fdo = os.path.join(out, 'funcdiff')
        r, secs = sh([sys.executable, '-I', os.path.join(HERE, 'pc_funcdiff.py'), '--build', build, '--disc', a.disc,
                      '--quick', '--modules', 'p1', '--out', fdo, '--jobs', str(a.jobs)], env=env)
        res_line = next((x for x in r.stdout.split('\n') if x.startswith('Result: ')), '')
        parts = []
        try:                                       # per module: equal of the functions run, known differences
            known = json.load(open(os.path.join(HERE, 'pc_funcdiff_known.json'), encoding='utf-8'))
            for unit, res in json.load(open(os.path.join(fdo, 'summary.json'), encoding='utf-8')).items():
                v = res.get('verdict')
                if not v: parts.append(f'{unit}: {res.get("error") or res.get("note")}'); continue
                if not res.get('cases'): parts.append(f'{unit}: no captured calls'); continue
                nk = sum(1 for x in v['differ_list'] if x in known.get(unit, {}))
                parts.append(f'{unit}: {v["same"]} of {v["run"]} equal' + (f', {v["differ"]} differ ({nk} known)'
                                                                            if v['differ'] else ''))
        except (OSError, ValueError, KeyError):
            pass
        detail = (re.sub(r'; first: .*', '', res_line[8:]) + ' | ' if res_line else '') + \
            ('; '.join(parts) or (r.stdout + r.stderr).strip()[-300:])
        ok = r.returncode == 0
        if not ok:
            bad = [x.strip() for x in r.stdout.split('\n') if '[NEW]' in x]
            first_diff.append('funcdiff: ' + (bad[0] if bad else detail)[:400])
        step('funcdiff', ok, secs, detail)
    else:
        step('funcdiff', False, 0, 'no program to run')
    # 6. the scripted runs: faults and hangs (tools/m2_runs.py)
    if a.runs != 'none':
        if have_exe and root:
            ro = os.path.join(out, 'runs')
            t = time.time()
            try:
                r, secs = sh([sys.executable, '-I', os.path.join(HERE, 'm2_runs.py'), ro, '--exe', exe, '--set', a.runs,
                              '--jobs', str(a.runs_jobs), '--slim', '--sgl-check'], env=env,
                             timeout=7200 if a.runs == 'all' else 1800)
            except subprocess.TimeoutExpired:
                r, secs = subprocess.CompletedProcess([], 1, '', 'the runs step timed out'), time.time() - t
            try:
                res = json.load(open(os.path.join(ro, 'summary.json'), encoding='utf-8'))
                runs = res['runs']
            except (OSError, ValueError, KeyError):
                res, runs = {}, []
            count = {}
            for x in runs: count[x['result']] = count.get(x['result'], 0) + 1
            ok = r.returncode == 0 and bool(runs) and res.get('ok', False)
            detail = f'{a.runs} set: ' + (', '.join(f'{v} {k}' for k, v in sorted(count.items())) or 'no runs')
            bad = [x for x in runs if x['result'] not in ('PASS', 'WARN', 'SKIP')]
            warn = [x for x in runs if x['result'] == 'WARN']
            if bad:
                first = bad[0]
                what = '; '.join(f'{f["kind"]}: {f["what"]}' for f in first.get('faults', [])) or first['result']
                detail += f'; {first["name"]}: {what}'[:300]
                first_diff.append(f'runs: {first["name"]}: {what}'[:400])
            elif warn:
                detail += '; warnings: ' + '; '.join(f'{x["name"]}: ' + ', '.join(f["what"][:60] for f in x['faults'])
                                                     for x in warn)[:250]
            if not runs: detail += '; ' + (r.stdout + r.stderr).strip()[-200:]
            step('runs', ok, secs, detail)
        else:
            step('runs', False, 0, 'no program to run')
    # summary
    if build and os.path.exists(os.path.join(build, 'build_info.json')) and not a.skip_build:
        shutil.copy2(os.path.join(build, 'build_info.json'), out)
    total = time.time() - t0
    ok = all(s['ok'] for s in steps)
    L = [f'SF3PC nightly check, {info["date"]}: {"PASS" if ok else "FAIL"} ({total:.0f} s)',
         f'SF3Sync {info.get("sf3sync_ref", "-")} = {info.get("sf3sync_commit", "-")[:10]} '
         f'({info.get("sf3sync_subject", "")[:90]})',
         f'SF3PC {info["sf3pc_branch"]} {info["sf3pc"]}', '',
         f'{"step":<10} {"result":<6} {"time":>7}  detail']
    for s in steps:
        L.append(f'{s["step"]:<10} {"PASS" if s["ok"] else "FAIL":<6} {s["seconds"]:>6.0f}s  {s["detail"]}')
    L += ['', 'First difference: ' + (first_diff[0] if first_diff else 'none')]
    for x in first_diff[1:]: L.append('                  ' + x)
    L += ['', f'Logs: {out} (build.log, boot.log, lockstep.json, funcdiff/summary.txt, runs/summary.txt)']
    open(os.path.join(out, 'summary.txt'), 'w', encoding='utf-8').write('\n'.join(L) + '\n')
    json.dump(dict(info, ok=ok, seconds=round(total), steps=steps, first_difference=first_diff),
              open(os.path.join(out, 'summary.json'), 'w', encoding='utf-8'), indent=1)
    print('\n'.join(L))
    sys.exit(0 if ok else 1)


if __name__ == '__main__':
    main()
