"""A built image as the PC's units (P6, docs/PC_NATIVE.md section 18): the game C's units as an image made by SF3Sync's
builder (a Definitive Standalone S1 or S2) has them, for `m3/build.py --image DIR`.

    python -I m3/tools/image_units.py IMAGE.cue --out DIR [--from-disc FOLDER] [--work FOLDER]

What it reads (all read-only):
- the image's build record, IMAGE.sf3sync.json (tools/builder/recipes.py write_record): the template, the switches;
- the builder's work folder beside the image, build_work/<the image's name> (--work): its copy of the code (copy/: the
  C and build tools the image was made from, with the scenario layer's banks_map.h) and every stage's builds (banks/:
  the flags each stage compiled with, the relinked modules' manifest, the scene files' relink maps, the layer's map, the
  bank report);
- the folder the builder made from the player's discs (--from-disc; the builder's data folder from_disc/<key>): S3's
  files and the scenario's port, which SF3Sync's own analysis reads (the library blocks a scene file holds, its symbols);
- the image itself: each built file's bytes (their size and CRC-32 are what the program checks at the start, so the
  program runs that image only).

What it writes in DIR: units.json (m3/build.py's units: m3/tools/units.py's run with the copy as SF3SYNC_ROOT and the
from-disc folder as SF3_WORK, then each unit changed to what the image has), image.json (the image, the switches'
values, 1ST's moved functions for the platform, the address aliases), syms/, layout/ (ir_m3 --layout), fn/, src/.

Per unit, as the image's build made it:
- **flags**: the engine modules and 1ST the relink's (banks/new_opt/relinked/flags.txt, with BANK_TITLE_SCENE when the
  scenario boots to its own title, as banks_build.py relink adds); the scenario's scene files their build's
  (banks/new_opt/<S>/flags.txt); S3's scene files none (banks_build `new S3`); EFFECT.BIN's blocks the switches
  (recipes.build_effects); the layer its own (banks_build.py layer: OPT_SCENARIO_BANKS, the bank files' ids, ...);
- **layout**: a relinked file (every module and 1ST, most scene files) has its functions laid out afresh: the map
  (manifest.json; <file>.map) gives each function's address in the image (ir_m3 --layout remap), the pins keep their
  ORIG address callable too; the C is compiled as the relink compiles it: numbers naming the file's own functions
  written FN() (relink_modules.symbolise, the modules), FN() a symbol at the function's new address (-DFN_LINKED), the
  symbols naming the file's functions where they now are, a grown scene file's variables moved up (relink.py GROW);
  a packed file (EFFECT.BIN's rebuilt blocks, scene files the relink didn't take) keeps every ORIG address; the layer
  (banks.c, linked normally) has its functions and data where its map says (fn_at, data_at);
- **files**: the unit's file on the image (a scenario's scene file under its port name, _SSxxxx.BIN), and the
  scenario's own builds of a module (_S1X007.BIN ...: the same code, its own tables and transplanted code) as more rows.
Units with no file on the image (other scenarios, the PD's modules, overlays the image doesn't carry) are left out.
The bestiary overlay (HQ_BESTIARY, _S1X004.BIN) is left out too (its link map isn't kept): its bytes run as SH-2 code.
"""
import os, re, sys, json, glob, zlib, shutil, struct, argparse, subprocess, types
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
SCENARIO_OF = {'definitive-s1': 'S1', 'definitive-s2': 'S2'}


def crc(b):
    return zlib.crc32(b) & 0xFFFFFFFF


def flags_of(path):
    return open(path, encoding='utf-8').read().split() if os.path.exists(path) else []


def name_of(prefix):
    """the builder's work folder name for an image (recipes.banks_run)"""
    return re.sub(r'[^A-Za-z0-9._-]+', '_', os.path.basename(prefix)).strip('_')


def run_units(out, only, cflags, env, seed):
    """m3/tools/units.py over the image's copy (one kind list, one set of flags) -> its units.json"""
    for disc, src in seed.items():                       # the builder's analysis cache, so nothing is analysed again
        dst = os.path.join(out, 'cache', 'scenes', disc)
        if os.path.isdir(src) and not os.path.isdir(dst): shutil.copytree(src, dst)
    r = subprocess.run([sys.executable, '-I', os.path.join(HERE, 'units.py'), '--out', out, '--only', only,
                        '--cflags', cflags], env=env, capture_output=True, text=True)
    if r.returncode: raise SystemExit(f'units.py ({only}) failed:\n{r.stdout[-2000:]}{r.stderr[-4000:]}')
    print(r.stdout.strip())
    return {u['name']: u for u in json.load(open(os.path.join(out, 'units.json'), encoding='utf-8'))['units']}


def read_map(path):
    """a scene file's relink map (relink.py): ({old: new} every function, grow or None)"""
    t = open(path, encoding='utf-8').read()
    pairs = {int(o, 16): int(n, 16) for o, n in re.findall(r'^([0-9A-F]{8}) -> ([0-9A-F]{8})$', t, re.M)}
    g = re.search(r'^grown: .*? after the end ([0-9A-F]{8}); the variables [0-9A-F]{8}-([0-9A-F]{8}) (\d+) bytes up', t, re.M)
    return pairs, (dict(E=int(g.group(1), 16), limit=int(g.group(2), 16), D=int(g.group(3))) if g else None)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('cue')
    ap.add_argument('--out', required=True)
    ap.add_argument('--work', help="the builder's work folder of the image (default: build_work/<name> beside it)")
    ap.add_argument('--from-disc', help="the folder the builder made from the player's discs (its data folder's "
                    "from_disc/<key>; default: the only one there with the scenario's port)")
    a = ap.parse_args()
    cue = os.path.abspath(a.cue)
    prefix = cue[:-4]
    rec = json.load(open(prefix + '.sf3sync.json', encoding='utf-8'))
    scen = SCENARIO_OF.get(rec.get('template'))
    if not scen: raise SystemExit(f'{rec.get("template")}: only the Definitive Standalone S1 / S2 images so far')
    bw = os.path.abspath(a.work or os.path.join(os.path.dirname(cue), 'build_work', name_of(prefix)))
    banks, copy = os.path.join(bw, 'banks'), os.path.join(bw, 'copy')
    fw = a.from_disc
    if not fw:
        data = os.environ.get('SF3SYNC_BUILDER_DATA') or os.path.join(os.path.dirname(cue), '..', 'builder')
        cand = [d for d in glob.glob(os.path.join(data, 'from_disc', '*')) if os.path.isdir(os.path.join(d, 'port', scen + 'bank'))]
        if len(cand) != 1: raise SystemExit(f'--from-disc: {len(cand)} candidate folders in {data}/from_disc')
        fw = cand[0]
    fw = os.path.abspath(fw)
    data_dir = os.path.dirname(os.path.dirname(fw))
    out = os.path.abspath(a.out)
    for d in ('syms', 'layout', 'fn', 'src'): os.makedirs(os.path.join(out, d), exist_ok=True)
    relinked_dir = os.path.join(banks, 'new_opt', 'relinked')
    mod_flags = flags_of(os.path.join(relinked_dir, 'flags.txt'))
    scen_flags = flags_of(os.path.join(banks, 'new_opt', scen, 'flags.txt'))
    if not mod_flags or not scen_flags: raise SystemExit(f'{banks}: no flags.txt of the relinked modules or the {scen} scenes')

    # 1. the units as SF3Sync's tools make them from the image's copy and the player's discs
    env = dict(os.environ, SF3SYNC_ROOT=copy, SF3_WORK=fw, PYTHONDONTWRITEBYTECODE='1')
    seed = {d: os.path.join(data_dir, 'banks_cache', 'analysis', d) for d in ('S3', scen)}
    opt = run_units(os.path.join(out, 'base_opt'), f'modules,effects,scenes_{scen.lower()}', ' '.join(scen_flags), env, seed)
    s3 = run_units(os.path.join(out, 'base_s3'), 'scenes_s3', '', env, seed)

    # SF3Sync's tools of the copy, read-only, with the build's own folders
    os.environ.update(SF3_WORK=fw, BANKS_DIR=banks, BANKS_NEW=copy, BANKS_REF=copy)
    sys.dont_write_bytecode = True
    for p in ('tools/decomp', 'emu', 'tools/sh2', 'tools/disc', 'tools/text', 'tools'):
        sys.path.insert(0, os.path.join(copy, *p.split('/')))
    import hybrid, relink, relink_modules, scenes, iso, x5lib
    import banks_build as bb

    # 2. the image's files
    disc = iso.Iso(x5lib.track1(cue))
    entries = {e['name'].split('/')[-1]: e for e in disc.walk()}
    def img(name):
        e = entries.get(name)
        return disc.read(e['lba'], e['size']) if e else None

    man = {e['module']: e for e in json.load(open(os.path.join(relinked_dir, 'manifest.json'), encoding='utf-8'))}
    bb.use_scenario(scen)
    bb.set_opt_flags([s for s in rec['switches']], scen)
    if set(bb.OPT_FLAGS.split()) != set(mod_flags):     # (the record's switches give the build's flags: a check)
        raise SystemExit(f'the record\'s switches give other flags than the build\'s: only the record '
                         f'{sorted(set(bb.OPT_FLAGS.split()) - set(mod_flags))}, only the build {sorted(set(mod_flags) - set(bb.OPT_FLAGS.split()))}')
    extra_mod = []
    if bb.own_title() and bb.SC.get('title'):         # (banks_build.relink: X002's boot scene, the scenario's own title)
        base, at = bb.SC['title']
        x2 = open(os.path.join(fw, scen, 'X002.BIN'), 'rb').read()
        extra_mod.append(f'-DBANK_TITLE_SCENE={struct.unpack_from(">I", x2, at - base)[0]}')
    units, report = [], []

    def write_syms(name, syms):
        p = os.path.join(out, 'syms', name + '.json')
        json.dump({k: syms[k] for k in sorted(syms)}, open(p, 'w'), indent=0)
        return p

    def write_layout(name, lay):
        p = os.path.join(out, 'layout', name + '.json')
        json.dump(lay, open(p, 'w'), indent=0)
        return p

    def fn_header(name, fns):
        p = os.path.join(out, 'fn', name + '.h')
        open(p, 'w', newline='\n').write(''.join(f'extern char _fn_0x{t}[];\n' for t in fns))
        return p

    def load_syms(u):
        return {k: int(v) for k, v in json.load(open(u['syms'], encoding='utf-8')).items()} if u.get('syms') else {}

    # 3a. 1ST and the engine modules: relinked (the manifest), their flags, the scenario's own builds as more rows
    for u in sorted(opt.values(), key=lambda u: u['name']):
        if u['kind'] != 'module' or 'src' not in u: continue
        m = u['file'][:-4]
        b = img(u['file'])
        if b is None: report.append(f'{u["name"]}: {u["file"]} not on the image'); continue
        e = dict(u, offset=0, size=len(b), crc=crc(b), no_patches=True, defines=mod_flags + extra_mod)
        e['files'] = [[f, 0, len(x), crc(x)] for f in (f'_{scen}{m}.BIN',) for x in [img(f)] if x is not None]
        mm = man.get(m)
        # 1ST for the directory table's place (banks_build.py cart1st / high1st): its own build and flag, when the
        # image's 1ST.BIN is that build's
        for folder, flag in (('modules_high', '-DBANK_DIR_HIGH=1'), ('modules_cart', '-DBANK_DIR_ON_CART=1')):
            p = os.path.join(banks, 'new_opt', folder)
            if m == '1ST' and os.path.exists(os.path.join(p, '1ST.BIN')) and open(os.path.join(p, '1ST.BIN'), 'rb').read() == b:
                mm = {x['module']: x for x in json.load(open(os.path.join(p, 'manifest.json'), encoding='utf-8'))}['1ST']
                e['defines'] = e['defines'] + [flag]
                report.append(f's3_1st: the image\'s 1ST is {folder}\'s ({flag})')
        if mm and mm.get('relinked'):
            remap = {o: n for o, n, _ in mm['map'] if o != n}
            # the pins: the functions kept at their address, and those reached through a jump left there (1ST)
            pins = sorted(set(mm.get('pinned') or []) | {j[0] for j in mm.get('jumps') or []})
            x = types.SimpleNamespace(c={o: None for o, _, _ in mm['map']}, sources=relink_modules.includes_of(u['src']),
                                      c_file=u['src'])
            work = os.path.join(out, 'src', u['name'])
            if os.path.isdir(work): shutil.rmtree(work)
            os.makedirs(work)
            main_c, fns, done = relink_modules.symbolise(x, work)
            syms = load_syms(u)
            syms.update({f'_fn_0x{t}': remap.get(v, v) for t, v in fns.items()})
            e.update(src=main_c, includes=[work] + u['includes'], syms=write_syms(u['name'], syms),
                     defines=e['defines'] + ['-DFN_LINKED', '-include', fn_header(u['name'], fns)],
                     layout=write_layout(u['name'], dict(remap=remap, pins=pins,
                                                             funcs=[o for o, _, _ in mm['map']])))
            report.append(f'{u["name"]}: relinked, {len(remap)} of {len(mm["map"])} functions moved, {len(pins)} '
                          f'pinned, {len(done)} numbers symbolised, {len(fns)} FN(); files {[u["file"]] + [f[0] for f in e["files"]]}')
        else:
            report.append(f'{u["name"]}: not relinked (ORIG addresses)')
        units.append(e)

    # 3b. the layer (banks.c linked normally at BANK_LAYER_ADDR): its own flags (banks_build.py layer), its map
    lay_dir = bb.LAYER
    lb = img('_BANKL.BIN')
    lu = opt.get('ov_banks')
    if lb is not None and lu and 'src' in lu:
        own = bb.FIRST_NEW + bb.NEW_FILES.index('_BANK%d.BIN' % bb.SC['bank'])
        ids = ([f'-DBANK_FILE_{scen}={own}', '-DBANK_BOOT=%d' % bb.SC['bank']] if 'standalone' in bb.SC else
               [f'-DBANK_FILE_S3={bb.BANK_S3_ID}', f'-DBANK_FILE_{scen}={bb.BANK_S1_ID}', '-DBANK_SAVES=%d' % bb.SC['bank']]
               + (['-DBANK_BOOT=%d' % bb.SC['bank']] if bb.own_title() else []))
        ids += [f for f in bb.OPT_FLAGS.split() if f.startswith('-DOPT_BANK_BATTLES=')]
        if bb.own_title() and 'standalone' not in bb.SC and 'SAVE_UNIFIED' in bb.on_switches():
            ids.append('-DBANK_BOOT_WORD=0x%X' % bb.new_game_values()[0])
        fn_at, data_at = {}, {}
        for ln in open(os.path.join(lay_dir, 'layer.map'), encoding='utf-8'):
            p = ln.split()
            if len(p) != 3 or not p[2].startswith('_') or p[2].startswith('_stub_'): continue
            (fn_at if p[1] in 'Tt' else data_at if p[1] in 'DdBbRr' else {})[p[2][1:]] = int(p[0], 16)
        # its residency covers its code and constants only: its state (.bss, written out as zeros) holds the buffer the
        # bank files load into, which must not end it (layer.txt: "code and constants N")
        m = re.search(r'code and constants (\d+)', open(os.path.join(lay_dir, 'layer.txt'), encoding='utf-8').read())
        code = int(m.group(1)) if m else len(lb)
        e = dict(lu, offset=0, size=code, crc=crc(lb[:code]), no_patches=True, data_linked=True,
                 defines=['-DOPT_SCENARIO_BANKS=1'] + ids + [f'-DBANK_BUFFER_BYTES={bb.BUFFER_BYTES}'],
                 layout=write_layout('ov_banks', dict(fn_at=fn_at, data_at=data_at)))
        units.append(e)
        report.append(f'ov_banks: _BANKL.BIN, {len(fn_at)} functions and {len(data_at)} data at the layer map\'s addresses; '
                      f'flags {" ".join(e["defines"])}')

    # 3c. EFFECT.BIN's blocks: the image's bytes at each block's place (rebuilt blocks are packed: ORIG addresses)
    eff = img('EFFECT.BIN')
    sw_flags = [f for f in mod_flags if f.startswith('-DOPT_') and f != '-DOPT_SCENARIO_BANKS=1']
    for u in sorted(opt.values(), key=lambda u: u['name']):
        if u['kind'] != 'effect' or 'src' not in u or eff is None: continue
        blk = eff[u['offset']:u['offset'] + u['size']]
        units.append(dict(u, crc=crc(blk), no_patches=True, defines=list(u.get('defines') or []) + sw_flags))

    # 3d. scene files: the scenario's (their port names on the image) and S3's own that the image keeps
    port = scenes.port_files(scen)                      # {X1 name: (port file path, rows)}
    def scene_units(base, disc, flags, build):
        n_rel = n_pack = 0
        for u in sorted(base.values(), key=lambda u: u['name']):
            if u['kind'] != 'scene' or u['disc'] != disc or 'src' not in u: continue
            x1 = u['file']
            fname = os.path.basename(port[x1][0]) if disc != 'S3' and x1 in port else x1 if disc == 'S3' else None
            b = img(fname) if fname else None
            if b is None: continue
            rel = os.path.join(build, 'relink', x1)
            pk = os.path.join(build, x1)
            # which build the image took: the relinked file or the packed one (the bank step may change words of
            # either afterwards: treasure rows, S1's cartridge addresses), by the fewer bytes apart
            def apart(p):
                if not os.path.exists(p): return None
                c = open(p, 'rb').read()
                return sum(1 for i in range(min(len(c), len(b))) if c[i] != b[i]) + abs(len(c) - len(b))
            dr, dp = apart(rel), apart(pk)
            e = dict(u, file=fname, offset=0, size=len(b), crc=crc(b), no_patches=True, defines=list(flags))
            if dr is not None and (dp is None or dr <= dp):
                pairs, grow = read_map(rel + '.map')
                text = open(u['src'], encoding='utf-8').read()
                shift = (lambda v: v + grow['D'] if grow['E'] <= v < grow['limit'] else v) if grow else (lambda v: v)
                if grow:
                    text, _ = relink.shift_numbers(text, grow['E'], grow['limit'], grow['D'])
                    src2 = os.path.join(out, 'src', u['name'] + '.c')
                    open(src2, 'w', encoding='utf-8', newline='\n').write(text)
                    e['src'] = src2
                    e['includes'] = [os.path.dirname(u['src'])] + u['includes']
                fns = hybrid.fn_refs(text)
                syms = {k: pairs.get(v, shift(v)) for k, v in load_syms(u).items()}
                syms.update({f'_fn_0x{t}': pairs.get(v, v) for t, v in fns.items()})
                e.update(syms=write_syms(u['name'], syms),
                         defines=e['defines'] + ['-DFN_LINKED', '-include', fn_header(u['name'], fns)],
                         layout=write_layout(u['name'], dict(remap={o: n for o, n in pairs.items() if o != n}, funcs=sorted(pairs))))
                n_rel += 1
                if dr: report.append(f'{u["name"]} ({fname}): relinked, {dr} bytes apart from the relink (the bank step\'s words)')
            else:
                n_pack += 1
                if dp: report.append(f'{u["name"]} ({fname}): packed, {dp} bytes apart from the build (the bank step\'s words)')
            units.append(e)
        report.append(f'{disc} scene files on the image: {n_rel} relinked, {n_pack} packed')
    scene_units(opt, scen, scen_flags, os.path.join(banks, 'new_opt', scen))
    scene_units(s3, 'S3', [], os.path.join(banks, 'new', 'S3'))

    # 4. address aliases: S1's engine functions the port placed in cartridge RAM (SF3X's addresses, which S1's scene
    # files name), where the image has them (banks_build.py link_s1: the transplant in its X007 / X013 build, the layer)
    aliases = {}
    if scen == 'S1':
        txt = open(os.path.join(bb.OUT_BANKS, 'banks.txt'), encoding='utf-8').read()
        moved = {int(o, 16): int(n, 16) for o, n in re.findall(r'([0-9A-F]{8}) -> ([0-9A-F]{8})', txt)}
        m = re.search(r"X013 S1's AI search at ([0-9A-F]{8})", txt)
        if m: moved[bb.S1_X013_EXTRA[0][1]] = int(m.group(1), 16)
        for cart, src in bb.S1_CART_FN.items():
            if src in moved: aliases[cart] = moved[src]
        lmap = open(os.path.join(copy, 'decomp', 'include', 'banks_map.h'), encoding='utf-8').read()
        stub = {k: int(v, 16) for k, v in re.findall(r'#define BANKSYM_(\w+) (0x[0-9A-Fa-f]+)', lmap)}
        for cart, n in bb.S1_CART_LAYER.items():
            if n in stub: aliases[cart] = stub[n]
        report.append(f'aliases (S1\'s cartridge addresses): {len(aliases)}')

    # 5. the switches' values, 1ST's moved functions
    vals = {'SCENARIO_BANKS': 1}
    for s in rec['switches']:
        k, _, v = s.partition('=')
        vals[k] = int(v, 0) if v else 1
    first = next((u for u in units if u['name'] == 's3_1st'), None)
    first_remap = sorted(json.load(open(first['layout']))['remap'].items()) if first and first.get('layout') else []
    # 6. the sound driver (the builder built it from its C with the FIX_SND switches): the native driver is built with the
    # same switches, its data at the build's own addresses (build_drv.py `sound`), and recognises this build's bytes
    snd_dir = os.path.join(banks, 'sound_' + scen.lower())
    snd = [k for k in rec['switches'] if k.startswith('FIX_SND_') and '=' not in k]
    sound = None
    if snd:
        sound = dict(env=os.path.join(snd_dir, 'SOUND.ENV'), syms=os.path.join(snd_dir, 'SOUND.ENV.syms.json'), switches=sorted(snd))
        for k in ('env', 'syms'):
            if not os.path.isfile(sound[k]): raise SystemExit(f'the image has FIX_SND switches but {sound[k]} is missing')
        report.append(f'sound: the native driver with {", ".join(sorted(snd))}, data at {os.path.basename(sound["syms"])}')
    image = dict(sound=sound, image=cue, record=prefix + '.sf3sync.json', template=rec['template'], scenario=scen, work=bw, from_disc=fw,
                 copy=copy, switch_values=vals, first_remap=[[int(o), n] for o, n in first_remap],
                 aliases=sorted([k, v] for k, v in aliases.items()), units=len(units))
    json.dump(image, open(os.path.join(out, 'image.json'), 'w', encoding='utf-8'), indent=1)
    json.dump(dict(root=copy, cflags='', image=cue, units=units), open(os.path.join(out, 'units.json'), 'w', encoding='utf-8'),
              indent=1)
    open(os.path.join(out, 'report.txt'), 'w', encoding='utf-8', newline='\n').write('\n'.join(report) + '\n')
    kinds = {}
    for u in units: kinds[u['kind']] = kinds.get(u['kind'], 0) + 1
    print(f'{len(units)} units for {os.path.basename(cue)} ({", ".join(f"{k} {v}" for k, v in sorted(kinds.items()))}); '
          f'{len(first_remap)} of 1ST\'s functions moved; {len(aliases)} aliases -> {out}')


if __name__ == '__main__':
    main()
