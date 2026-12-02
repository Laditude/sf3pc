#!/usr/bin/env python
"""gfxtour: one save record per S3 battle run (the player's saves, copied into the scratch folder, never committed) and the
pad script m2_runs makes for a save run.   python prep_saves.py PROGRAM OUTDIR RUN[,RUN...]   (RUN = m2_runs.json name)"""
import json, os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..'))
sys.dont_write_bytecode = True
import m2_runs as M

exe, out, names = sys.argv[1], sys.argv[2], sys.argv[3].split(',')
specs = {s['name']: s for s in json.load(open(os.path.join(HERE, '..', 'm2_runs.json')))['runs']}
for n in names:
    s = specs[n]
    d = os.path.join(out, n)
    os.makedirs(d, exist_ok=True)
    if 'save' in s:
        path, dev = M.one_record(exe, M.subst(s['save']), s['record'], os.path.join(d, 'save'))
        print(n, dev, path)
    if 'script' in s:
        open(os.path.join(d, 'script.txt'), 'w').write(open(M.subst(s['script'])).read())
    else:
        M.script_continue_ai(os.path.join(d, 'script.txt'), s['frames'])
    json.dump({k: s.get(k) for k in ('seed', 'frames', 'ai_from', 'record', 'save')}, open(os.path.join(d, 'spec.json'), 'w'))
