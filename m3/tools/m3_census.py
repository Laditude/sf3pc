"""The whole game C against the 64-bit build (route M3, PC_NATIVE.md section 9; P1): every .c under SF3Sync's decomp/
(the 68000 driver aside: its own build) and the unit or units the Saturn build compiles it in (m3/tools/units.py), with
what m3/build.py made of each unit (DIR/results.json): front end, data layout, rewrite, x86-64 object, link.

    python -I m3/tools/m3_census.py [--build DIR ...] [--out FILE]

A file passes when every unit that compiles it made an object and the program linked (DIR/sf3pc64.exe newer than the
results). Also listed: the library blocks (scene and effect libraries) no unit compiles, the own scene files no disc
file takes, and per build the units that failed with their first error, and the rewrite's counts (DIR/ir_stats.txt).
Writes FILE (default Work/pc_p1/census.json) and prints a summary per build. Nothing is written into decomp/.
"""
import os, re, sys, json, argparse, collections, importlib.util
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
_s = importlib.util.spec_from_file_location('p0build', os.path.join(REPO, 'p0', 'build.py'))
p0 = importlib.util.module_from_spec(_s); _s.loader.exec_module(p0)


def all_c(root):
    dec = os.path.join(root, 'decomp')
    out = []
    for d, _, fs in os.walk(dec):
        if 'drv68k' in d: continue
        out += [os.path.relpath(os.path.join(d, f), dec).replace(os.sep, '/') for f in fs if f.endswith('.c')]
    return sorted(out)


def one(build):
    info = json.load(open(os.path.join(build, 'build_info.json'), encoding='utf-8'))
    man = json.load(open(os.path.join(info['units_dir'], 'units.json'), encoding='utf-8'))
    res = json.load(open(os.path.join(build, 'results.json'), encoding='utf-8'))
    exe = os.path.join(build, 'sf3pc64.exe')
    linked = os.path.exists(exe) and os.path.getmtime(exe) >= os.path.getmtime(os.path.join(build, 'results.json'))
    files = all_c(man['root'])
    by_file = collections.defaultdict(list)
    for u in man['units']:
        for f in u.get('covers', []): by_file[f].append(u['name'])
    verdict = {}
    for f in files:
        us = by_file.get(f, [])
        if not us: verdict[f] = 'in no unit'; continue
        bad = [n for n in us if res.get(n, {}).get('error')]
        verdict[f] = 'ok' if not bad and linked else (f'{len(bad)} of {len(us)} units failed: ' + ', '.join(
            f'{n} ({res[n]["step"]}: {res[n]["error"][:120]})' for n in bad[:3]) if bad else 'not linked')
    blocks = set()
    for u in man['units']: blocks |= set(u.get('blocks', []))
    unbuilt = {k: sorted(set(v) - blocks) for k, v in man['extra'].items() if not k.startswith('own')}
    own_used = set()
    for u in man['units']: own_used |= set(u.get('covers', []))
    own_unused = sorted(f for k, v in man['extra'].items() if k.startswith('own') for f in v if f not in own_used)
    stats = collections.Counter()
    for ln in open(os.path.join(build, 'ir_stats.txt'), encoding='utf-8'):
        if ': ' not in ln: continue
        for kv in ln.split(': ', 1)[1].strip().split(', '):
            k, v = kv.rsplit(' ', 1)
            stats[k] += int(v)
    failed = {n: f'{r["step"]}: {r["error"]}' for n, r in res.items() if r.get('error')}
    kinds = collections.Counter(u['kind'] for u in man['units'])
    return dict(build=build, preset=info.get('preset'), root=man['root'], linked=linked, exe_kb=os.path.getsize(exe) // 1024
                if os.path.exists(exe) else 0, units=len(man['units']), unit_kinds=dict(kinds), units_failed=failed,
                files=len(files), files_ok=sum(v == 'ok' for v in verdict.values()), verdict=verdict,
                blocks_in_no_unit=unbuilt, own_files_in_no_unit=own_unused, rewrite=dict(stats),
                build_seconds=info.get('seconds'))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--build', action='append', default=[])
    ap.add_argument('--out', default=os.path.join(p0.WORK, 'pc_p1', 'census.json'))
    a = ap.parse_args()
    builds = a.build or [os.path.join(p0.WORK, 'pc_p1', 'build')]
    rep = [one(b) for b in builds]
    json.dump(rep, open(a.out, 'w', encoding='utf-8'), indent=1)
    for r in rep:
        print(f'{r["build"]} (switches: {r["preset"] or "none, options.h defaults"}): {r["files_ok"]}/{r["files"]} C files '
              f'compile and link; {r["units"] - len(r["units_failed"])}/{r["units"]} units '
              f'({", ".join(f"{k} {v}" for k, v in sorted(r["unit_kinds"].items()))}); program '
              f'{"linked, " + str(r["exe_kb"]) + " KB" if r["linked"] else "NOT linked"}'
              + (f'; build {r["build_seconds"]:.0f} s' if r.get('build_seconds') else ''))
        for f, v in r['verdict'].items():
            if v != 'ok': print(f'    {f}: {v}')
        for n, e in list(r['units_failed'].items())[:20]: print(f'    unit {n}: {e[:200]}')
        for k, v in r['blocks_in_no_unit'].items():
            if v: print(f'    library blocks no unit compiles ({k}): {", ".join(v)}')
        if r['own_files_in_no_unit']: print(f'    own files no disc file takes: {", ".join(r["own_files_in_no_unit"])}')
        s = r['rewrite']
        print('    rewrite: ' + ', '.join(f'{k} {s.get(k, 0)}' for k in (
            'symbol_refs', 'calls_by_symbol', 'indirect_calls', 'dispatch_entries', 'data_items', 'data_bytes', 'data_at',
            'pc_functions', 'asm', 'asm_barrier', 'asm_pass_through', 'memcpy', 'memset', 'stack_address', 'dwarf_cfa',
            'pc_stack_slots', 'struct_64bit_fields')))
    print(f'-> {a.out}')


if __name__ == '__main__':
    main()
