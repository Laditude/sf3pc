"""A built image as the PC's units (P6, docs/PC_NATIVE.md section 18): the game C's units as an image made by SF3Sync's
builder (a Definitive Standalone S1, S2) or by its project tools in the builder's format (the nightly's Definitive
Standalone PD) has them, for `m3/build.py --image DIR`.

    python -I m3/tools/image_units.py IMAGE.cue --out DIR [--src FOLDER] [--from-disc FOLDER] [--work FOLDER]

What it reads (all read-only):
- the image's build record, IMAGE.sf3sync.json (SF3Sync tools/builder/recipes.py write_record / write_tool_record): the
  template, the switches and (since SF3Sync's request 21, 26 Nov 2026) `build`: the SF3Sync commit, the SHA-1 of the C
  the image was compiled from (decomp_sha1), the build's work folder (`banks`, `banks_rel`), every stage's flags
  (`stages`) and every built file on the image (`files`: its stage, its layout relinked | packed | linked | driver |
  disc, the build it came from, its map, the SHA-1s);
- the C: the read-only export of that commit (--src; default Work/sf3pc/sf3sync_src/<commit>, else the export whose
  decomp/ with the layer's banks_map.h has the record's decomp_sha1: a builder run from an export records no commit);
- the files the record names in the build's folder: the maps (the relinked modules' <file>.map, the scene files'
  relink maps, the layer's and the bestiary's nm maps), the layer's banks_map.h, the bank report (S1's moved functions)
  and the sound driver with its symbol file;
- the folder the builder made from the player's discs (--from-disc; the builder's data folder from_disc/<key>, the
  newest with the scenario's port; for a project tool's image, the project's Work folder): S3's files and the
  scenario's port, which SF3Sync's own analysis reads (the library blocks a scene file holds, its symbols);
- the image itself: each built file's bytes (checked against the record's SHA-1; their size and CRC-32 are what the
  program checks at the start, so the program runs that image only).
A record without `build.files` (an image from before 26 Nov 2026) is read the old way, from the builder's work folder
beside the image (build_work/<name>, --work: its copy of the code, the stages' flags.txt, the relink manifest).

What it writes in DIR: units.json (m3/build.py's units: m3/tools/units.py's run with the C as SF3SYNC_ROOT and the
from-disc folder as SF3_WORK, then each unit changed to what the image has), image.json (the image, the C's root, the
switches' values, 1ST's moved functions for the platform, the address aliases, the sound driver), syms/, layout/
(ir_m3 --layout), fn/, src/, include/ (the layer's banks_map.h, when the C is an export), report.txt.

Per unit, as the image's build made it (from the record):
- **flags**: its stage's flags (the -D ones; hybrid.py's own and -mrelax are the Saturn compiler's);
- **layout**: relinked (1ST, the engine modules, most scene files: their functions laid out afresh; the map gives each
  function's address in the image (ir_m3 --layout remap), the pins (kept in place, or reached through a jump left at
  the old address) keep their ORIG address callable too; the C is compiled as the relink compiles it: numbers naming
  the file's own functions written FN() (relink_modules.symbolise, the modules), FN() a symbol at the function's new
  address (-DFN_LINKED), the symbols naming the file's functions where they now are, a grown scene file's variables
  moved up (relink.py GROW)); packed (EFFECT.BIN's rebuilt blocks, scene files the relink didn't take, the PD's own
  X026 / X032 / X044: every ORIG address kept); linked (the layer banks.c and the HQ bestiary bestiary.c, linked
  normally: their functions and data where their nm map says, fn_at / data_at); disc (the PD's EFFECT.BIN: the PD
  disc's blocks re-pointed, no C: its bytes run as SH-2 code); driver (the sound program, built natively from its C);
- **files**: the file on the image the record names, and the other files built from the same unit (a scenario's own
  builds of a module, _S1X007.BIN ...: the same code, its own tables and transplanted code) as more rows.
Units with no file on the image are left out.
"""
import os, re, sys, json, glob, zlib, shutil, struct, hashlib, argparse, subprocess, types
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
PROJECT = os.path.normpath(os.environ.get('SF3_PROJECT') or os.path.join(REPO, '..'))
WORK = os.environ.get('SF3_WORK', os.path.join(PROJECT, 'Work'))
SRC_DIR = os.environ.get('SF3PC_SF3SYNC_SRC') or os.path.join(PROJECT, 'Work', 'sf3pc', 'sf3sync_src')
SCENARIO_OF = {'definitive-s1': 'S1', 'definitive-s2': 'S2', 'definitive-pd': 'PD'}
SCENE_PREFIX = {'S3': 's3sc_', 'S1': 's1sc_', 'S2': 's2sc_', 'PD': 'pdsc_'}


def crc(b):
    return zlib.crc32(b) & 0xFFFFFFFF


def sha1(b):
    return hashlib.sha1(b).hexdigest()


def flags_of(path):
    return open(path, encoding='utf-8').read().split() if os.path.exists(path) else []


def dflags(flags):
    """the C's flags of a stage's: the -D / -U ones (hybrid.py's own and -mrelax are the Saturn compiler's)"""
    return [f for f in flags if f.startswith(('-D', '-U'))]


def dedupe(xs):
    return list(dict.fromkeys(xs))


def name_of(prefix):
    """the builder's work folder name for an image (recipes.banks_run)"""
    return re.sub(r'[^A-Za-z0-9._-]+', '_', os.path.basename(prefix)).strip('_')


def tree_sig(root, rels, overlay=None):
    """SF3Sync recipes._tree_sig (paths and contents of the files under ROOT's RELS), with OVERLAY {path under ROOT:
    a file} added: the record's decomp_sha1 is the build copy's decomp/, which is the commit's with the layer's map"""
    h = hashlib.sha1()
    for rel in rels:
        files = []
        for dp, dn, fn in os.walk(os.path.join(root, rel)):
            dn[:] = sorted(d for d in dn if d != '__pycache__')
            r = os.path.relpath(dp, root).replace(os.sep, '/')
            names = {f: os.path.join(dp, f) for f in fn if not f.endswith('.pyc')}
            for k, v in (overlay or {}).items():
                if k.rsplit('/', 1)[0] == r: names[k.rsplit('/', 1)[1]] = v
            files += [(r + '/' + f, names[f]) for f in sorted(names)]
        for rp, f in files:
            h.update(rp.encode() + b'\0')
            with open(f, 'rb') as fh: h.update(fh.read())
            h.update(b'\0')
    return h.hexdigest()


def run_units(out, only, cflags, env, seed):
    """m3/tools/units.py over the image's C (one kind list, one set of flags) -> its units"""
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


def read_module_map(path):
    """a relinked module's map (relink_modules.py <file>.map): (every function's [old, new] in order, the pins: the
    functions kept at their address and those reached through a jump left there), as the manifest's map / pinned / jumps"""
    t = open(path, encoding='utf-8').read()
    rows = re.findall(r'^([0-9A-F]{8}) -> ([0-9A-F]{8}) +\d+ bytes( +pinned)?$', t, re.M)
    if not rows: raise SystemExit(f'{path}: no function rows (not a relinked module\'s map)')
    pairs = [(int(o, 16), int(n, 16)) for o, n, _ in rows]
    pins = {int(o, 16) for o, n, p in rows if p and o == n} | {int(p, 16) for p in re.findall(r'^jump at ([0-9A-F]{8}) ', t, re.M)}
    return pairs, sorted(pins)


def read_nm_map(path, base):
    """an overlay linked normally (nm -n of its link: the layer's layer.map, the bestiary's bestiary.map): ({function:
    address}, {data: address}, the end of its code and constants = where its zero-initialised state starts)"""
    fn_at, data_at, bss = {}, {}, []
    for ln in open(path, encoding='utf-8'):
        p = ln.split()
        if len(p) != 3 or not p[2].startswith('_') or p[2].startswith('_stub_'): continue
        a = int(p[0], 16)
        if p[1] in 'Tt': fn_at[p[2][1:]] = a
        elif p[1] in 'DdBbRr': data_at[p[2][1:]] = a
        if p[1] in 'Bb' and a >= base: bss.append(a)
    return fn_at, data_at, (min(bss) if bss else None)


class Ctx:
    """what writing the units needs, whichever way the image's build is read"""
    def __init__(self, out):
        self.out = out
        self.units, self.report = [], []
        for d in ('syms', 'layout', 'fn', 'src'): os.makedirs(os.path.join(out, d), exist_ok=True)

    def write_syms(self, name, syms):
        p = os.path.join(self.out, 'syms', name + '.json')
        json.dump({k: syms[k] for k in sorted(syms)}, open(p, 'w'), indent=0)
        return p

    def write_layout(self, name, lay):
        p = os.path.join(self.out, 'layout', name + '.json')
        json.dump(lay, open(p, 'w'), indent=0)
        return p

    def fn_header(self, name, fns):
        p = os.path.join(self.out, 'fn', name + '.h')
        open(p, 'w', newline='\n').write(''.join(f'extern char _fn_0x{t}[];\n' for t in fns))
        return p

    @staticmethod
    def load_syms(u):
        return {k: int(v) for k, v in json.load(open(u['syms'], encoding='utf-8')).items()} if u.get('syms') else {}

    def relinked_module(self, e, u, pairs, pins, relink_modules):
        """unit E (a copy of the module unit U) at the image's layout: PAIRS [(old, new)] every function, PINS"""
        remap = {o: n for o, n in pairs if o != n}
        x = types.SimpleNamespace(c={o: None for o, _ in pairs}, sources=relink_modules.includes_of(u['src']), c_file=u['src'])
        work = os.path.join(self.out, 'src', u['name'])
        if os.path.isdir(work): shutil.rmtree(work)
        os.makedirs(work)
        main_c, fns, done = relink_modules.symbolise(x, work)
        syms = self.load_syms(u)
        syms.update({f'_fn_0x{t}': remap.get(v, v) for t, v in fns.items()})
        e.update(src=main_c, includes=[work] + e['includes'], syms=self.write_syms(u['name'], syms),
                 defines=e['defines'] + ['-DFN_LINKED', '-include', self.fn_header(u['name'], fns)],
                 layout=self.write_layout(u['name'], dict(remap=remap, pins=pins, funcs=[o for o, _ in pairs])))
        return f'relinked, {len(remap)} of {len(pairs)} functions moved, {len(pins)} pinned, {len(done)} numbers symbolised, {len(fns)} FN()'

    def relinked_scene(self, e, u, map_path, relink, hybrid):
        pairs, grow = read_map(map_path)
        text = open(u['src'], encoding='utf-8').read()
        shift = (lambda v: v + grow['D'] if grow['E'] <= v < grow['limit'] else v) if grow else (lambda v: v)
        if grow:
            text, _ = relink.shift_numbers(text, grow['E'], grow['limit'], grow['D'])
            src2 = os.path.join(self.out, 'src', u['name'] + '.c')
            open(src2, 'w', encoding='utf-8', newline='\n').write(text)
            e['src'] = src2
            e['includes'] = [os.path.dirname(u['src'])] + e['includes']
        fns = hybrid.fn_refs(text)
        syms = {k: pairs.get(v, shift(v)) for k, v in self.load_syms(u).items()}
        syms.update({f'_fn_0x{t}': pairs.get(v, v) for t, v in fns.items()})
        e.update(syms=self.write_syms(u['name'], syms),
                 defines=e['defines'] + ['-DFN_LINKED', '-include', self.fn_header(u['name'], fns)],
                 layout=self.write_layout(u['name'], dict(remap={o: n for o, n in pairs.items() if o != n}, funcs=sorted(pairs))))

    def linked_overlay(self, u, fname, data, map_path, flags, size_hint=None):
        """an overlay linked normally (the layer, the bestiary): its functions and data where its map says; resident
        over its code and constants only (its state, after them, may be where other files load: the layer's buffer)"""
        fn_at, data_at, state = read_nm_map(map_path, u['base'])
        code = size_hint or ((state - u['base']) if state else len(data))
        e = dict(u, file=fname, offset=0, size=code, crc=crc(data[:code]), no_patches=True, data_linked=True,
                 defines=dedupe(list(u.get('defines') or []) + flags),
                 layout=self.write_layout(u['name'], dict(fn_at=fn_at, data_at=data_at)))
        self.units.append(e)
        self.report.append(f'{u["name"]}: {fname}, {len(fn_at)} functions and {len(data_at)} data at its map\'s addresses, '
                           f'resident over {code} bytes; flags {" ".join(e["defines"])}')
        return e


def s1_aliases(bb, copy_map):
    """S1's engine functions the port placed in cartridge RAM (SF3X's addresses, which S1's scene files name), where the
    image has them (banks_build.py link_s1: the transplant in its X007 / X013 build, the layer's stubs)"""
    aliases = {}
    txt = open(os.path.join(bb.OUT_BANKS, 'banks.txt'), encoding='utf-8').read()
    moved = {int(o, 16): int(n, 16) for o, n in re.findall(r'([0-9A-F]{8}) -> ([0-9A-F]{8})', txt)}
    m = re.search(r"X013 S1's AI search at ([0-9A-F]{8})", txt)
    if m: moved[bb.S1_X013_EXTRA[0][1]] = int(m.group(1), 16)
    for cart, src in bb.S1_CART_FN.items():
        if src in moved: aliases[cart] = moved[src]
    lmap = open(copy_map, encoding='utf-8').read()
    stub = {k: int(v, 16) for k, v in re.findall(r'#define BANKSYM_(\w+) (0x[0-9A-Fa-f]+)', lmap)}
    for cart, n in bb.S1_CART_LAYER.items():
        if n in stub: aliases[cart] = stub[n]
    return aliases


def import_tools(copy, env):
    """SF3Sync's tools of the image's C, read-only, with the build's own folders"""
    os.environ.update(env)
    sys.dont_write_bytecode = True
    for p in ('tools/decomp', 'emu', 'tools/sh2', 'tools/disc', 'tools/text', 'tools'):
        sys.path.insert(0, os.path.join(copy, *p.split('/')))
    import hybrid, relink, relink_modules, scenes, iso, x5lib
    import banks_build as bb
    return types.SimpleNamespace(hybrid=hybrid, relink=relink, relink_modules=relink_modules, scenes=scenes, iso=iso,
                                 x5lib=x5lib, bb=bb)


def finish(ctx, cue, prefix, rec, scen, bw, fw, copy, aliases, sound, extra=None):
    """image.json, units.json, report.txt"""
    out, units = ctx.out, ctx.units
    vals = {'SCENARIO_BANKS': 1}
    for s in rec['switches']:
        k, _, v = s.partition('=')
        vals[k] = int(v, 0) if v else 1
    first = next((u for u in units if u['name'] == 's3_1st'), None)
    first_remap = sorted(json.load(open(first['layout']))['remap'].items()) if first and first.get('layout') else []
    image = dict(sound=sound, image=cue, record=prefix + '.sf3sync.json', template=rec['template'], scenario=scen, work=bw,
                 from_disc=fw, copy=copy, switch_values=vals, first_remap=[[int(o), n] for o, n in first_remap],
                 aliases=sorted([k, v] for k, v in aliases.items()), units=len(units), **(extra or {}))
    json.dump(image, open(os.path.join(out, 'image.json'), 'w', encoding='utf-8'), indent=1)
    json.dump(dict(root=copy, cflags='', image=cue, units=units), open(os.path.join(out, 'units.json'), 'w', encoding='utf-8'),
              indent=1)
    open(os.path.join(out, 'report.txt'), 'w', encoding='utf-8', newline='\n').write('\n'.join(ctx.report) + '\n')
    kinds = {}
    for u in units: kinds[u['kind']] = kinds.get(u['kind'], 0) + 1
    print(f'{len(units)} units for {os.path.basename(cue)} ({", ".join(f"{k} {v}" for k, v in sorted(kinds.items()))}); '
          f'{len(first_remap)} of 1ST\'s functions moved; {len(aliases)} aliases -> {out}')


# ---- the record's build section (26 Nov 2026 on) -----------------------------------------------------------------
def find_source(a, b, banks, files, bw):
    """(the C's root, the banks_map.h to add or None, how it was found): the export of the record's commit, else the
    export whose decomp/ with the layer's map has the record's decomp_sha1, else the work folder's copy"""
    layer = next((f for f in files.values() if os.path.basename(f.get('build') or '') == '_BANKL.BIN'), None)
    maps = dedupe([p for p in ([os.path.join(banks, layer['stage'], 'banks_map.h')] if layer else []) +
                   [os.path.join(banks, 'layer', 'banks_map.h')] if os.path.isfile(p)])
    want = b.get('decomp_sha1')
    if a.src: cands = [a.src]
    else:
        cands = [os.path.join(SRC_DIR, b['commit'][:8])] if b.get('commit') else []
        cands += sorted(d for d in glob.glob(os.path.join(SRC_DIR, '*')) if os.path.isdir(os.path.join(d, 'decomp')))
    tried = []
    for c in dedupe(os.path.abspath(c) for c in cands):
        if not os.path.isdir(os.path.join(c, 'decomp')): continue
        if not want:                                     # (a record with a commit and no SHA-1: the commit's export)
            return c, (maps[0] if maps else None), f'the export of the record\'s commit (no decomp_sha1 to check)'
        for m in maps + [None]:
            if tree_sig(c, ('decomp',), {'decomp/include/banks_map.h': m} if m else None) == want:
                return c, m, f'its decomp/ with {os.path.relpath(m, banks) if m else "nothing added"} has the record\'s decomp_sha1'
        tried.append(os.path.basename(c))
    copy = os.path.join(bw, 'copy')
    if os.path.isdir(os.path.join(copy, 'decomp')) and (not want or tree_sig(copy, ('decomp',)) == want):
        return copy, None, 'the builder\'s work folder\'s copy (no export has the record\'s decomp_sha1)'
    raise SystemExit(f'no C for the image: no export in {SRC_DIR} ({", ".join(tried) or "none"}) has the record\'s decomp_sha1 '
                     f'{want} (commit {b.get("commit")}); export it (git archive) or name it with --src')


def find_from_disc(a, rec, scen, cue):
    if a.from_disc: return os.path.abspath(a.from_disc)
    data = os.environ.get('SF3SYNC_BUILDER_DATA') or os.path.join(os.path.dirname(cue), '..', 'builder')
    port = os.path.join('pdstand', 'port') if scen == 'PD' else os.path.join('port', scen + 'bank')
    cand = [d for d in glob.glob(os.path.join(data, 'from_disc', '*')) if os.path.isdir(os.path.join(d, port))
            and os.path.isfile(os.path.join(d, '.done'))]
    if cand:            # (the newest: an older one is from other tools or other discs)
        return os.path.abspath(max(cand, key=lambda d: os.path.getmtime(os.path.join(d, '.done'))))
    if rec.get('made_by'):                               # a project tool's image (the nightly's PD): the project's Work
        return os.path.abspath(WORK)
    raise SystemExit(f'--from-disc: no folder with {port} in {data}/from_disc')


def main_record(a, cue, prefix, rec):
    b = rec['build']
    files = b['files']
    here = os.path.dirname(cue)
    banks = os.path.normpath(os.path.join(here, b['banks_rel'])) if b.get('banks_rel') else None
    if not (banks and os.path.isdir(banks)): banks = b.get('banks')
    if not (banks and os.path.isdir(banks)): raise SystemExit(f'the record\'s build folder is not there: {b.get("banks")}')
    scen = b.get('scenario') or SCENARIO_OF.get(rec.get('template'))
    if scen not in SCENE_PREFIX or scen == 'S3': raise SystemExit(f'{rec.get("template")}: scenario {scen} (only S1, S2, PD so far)')
    stages = {k: list(v.get('flags') or []) for k, v in (b.get('stages') or {}).items()}
    bw = a.work or os.path.dirname(banks)
    copy, bmap, how = find_source(a, b, banks, files, bw)
    fw = find_from_disc(a, rec, scen, cue)
    out = os.path.abspath(a.out)
    ctx = Ctx(out)
    ctx.report.append(f'the record\'s build: commit {b.get("commit")}, {len(files)} files, {len(stages)} stages; the C: {copy} ({how}); '
                      f'from the discs: {fw}')
    inc = None
    if bmap:                                             # (the layer's map the build copy had in decomp/include)
        inc = os.path.join(out, 'include')
        os.makedirs(inc, exist_ok=True)
        shutil.copyfile(bmap, os.path.join(inc, 'banks_map.h'))
    copy_map = os.path.join(inc, 'banks_map.h') if inc else os.path.join(copy, 'decomp', 'include', 'banks_map.h')

    # what is on the image: each record file to a unit
    def kind_of(name, f):
        base = os.path.basename(f.get('build') or name)
        if base.upper().startswith('X1'):
            d = f['stage'].rsplit('/', 1)[-1]
            disc = d if d in SCENE_PREFIX else scen
            return 'scene', disc, SCENE_PREFIX[disc] + base[:-4].lower()
        return 'module', None, ('pd_' if f['stage'].endswith('/pd_own') else 's3_') + base[:-4].lower()
    scene_stage = next((f['stage'] for n, f in files.items() if f['layout'] in ('relinked', 'packed') and kind_of(n, f)[:2] == ('scene', scen)), None)
    s3_scenes = any(f['layout'] in ('relinked', 'packed') and kind_of(n, f)[:2] == ('scene', 'S3') for n, f in files.items())
    eff = files.get('EFFECT.BIN')
    kinds = ['modules'] + (['effects'] if eff and eff['layout'] == 'packed' else []) + \
            ([f'scenes_{scen.lower()}'] if scene_stage else [])

    # 1. the units as SF3Sync's tools make them from the image's C and the player's discs
    env = dict(os.environ, SF3SYNC_ROOT=copy, SF3_WORK=fw, PYTHONDONTWRITEBYTECODE='1')
    data_dir = os.path.dirname(os.path.dirname(fw))
    seed = {d: os.path.join(data_dir, 'banks_cache', 'analysis', d) for d in ('S3', scen)}
    opt = run_units(os.path.join(out, 'base_opt'), ','.join(kinds), ' '.join(dflags(stages.get(scene_stage, []))), env, seed)
    s3 = run_units(os.path.join(out, 'base_s3'), 'scenes_s3', '', env, seed) if s3_scenes else {}
    T = import_tools(copy, dict(SF3_WORK=fw, BANKS_DIR=banks, BANKS_NEW=copy, BANKS_REF=copy))

    # 2. the image's files, checked against the record
    disc = T.iso.Iso(T.x5lib.track1(cue))
    entries = {e['name'].split('/')[-1]: e for e in disc.walk()}
    def img(name):
        e = entries.get(name)
        return disc.read(e['lba'], e['size']) if e else None
    bad, other = [], []
    for n, f in sorted(files.items()):
        x = img(n)
        if x is None: bad.append(f'{n}: not on the image')
        elif f.get('sha1') and sha1(x) != f['sha1']:
            # (a step after the image's file list can change words of a file: S1's voice trim, the space step, rewrites
            # the voice table of the five scene files that read the voice file; their record SHA-1 is the file before it)
            p = os.path.join(banks, f.get('changed_after') or f.get('build') or '')
            y = open(p, 'rb').read() if os.path.isfile(p) else b''
            k = sum(1 for i in range(min(len(x), len(y))) if x[i] != y[i]) + abs(len(x) - len(y))
            other.append(n)
            ctx.report.append(f'{n}: the image\'s bytes are not the record\'s (SHA-1); {k} bytes apart from its build '
                              f'{f.get("changed_after") or f.get("build")} (a later step\'s words): its unit takes the image\'s')
        if f.get('map') and f.get('map_sha1'):
            p = os.path.join(banks, f['map'])
            if not os.path.isfile(p) or sha1(open(p, 'rb').read()) != f['map_sha1']: bad.append(f'{f["map"]}: not the record\'s map')
    if other: print(f'{len(other)} file(s) with other bytes than the record\'s: {", ".join(other[:8])} (report.txt)')
    if len(other) > max(4, len(files) // 4): bad.append(f'{len(other)} of {len(files)} files with other bytes than the record\'s')
    if bad: raise SystemExit('the record does not describe this image: ' + '; '.join(bad[:8]))

    # the record's switches give the engine stage's switch flags (a check)
    bb = T.bb
    bb.use_scenario(scen)
    bb.set_opt_flags(list(rec['switches']), scen)
    mstage = (files.get('X002.BIN') or files.get('1ST.BIN') or {}).get('stage')
    if mstage:
        want = {f for f in bb.OPT_FLAGS.split() if f.startswith('-DOPT_')}
        have = {f for f in stages.get(mstage, []) if f.startswith('-DOPT_')}
        if want != have:
            raise SystemExit(f'the record\'s switches give other flags than its stage {mstage}\'s: only the switches '
                             f'{sorted(want - have)}, only the stage {sorted(have - want)}')

    # 3. units: by the record, each file to its unit (several files of one unit: its rows)
    by_unit, layer, best, sound = {}, None, None, None
    for n in sorted(files):
        f = files[n]
        lay, base = f['layout'], os.path.basename(f.get('build') or n)
        if lay == 'driver':
            sound = (n, f); continue
        if lay == 'disc':
            ctx.report.append(f'{n}: layout disc (the disc\'s own bytes re-pointed, no C): runs as SH-2 code'); continue
        if lay == 'linked':
            if base == '_BANKL.BIN': layer = (n, f)
            elif base.endswith('X004.BIN') and (f.get('map') or '').endswith('bestiary.map'): best = (n, f)
            else: ctx.report.append(f'{n}: built in {f["stage"]} (linked with its map), no code of its own: no unit')
            continue
        if n == 'EFFECT.BIN': continue                  # (its blocks: 3c)
        k, d, uname = kind_of(n, f)
        u = (s3 if d == 'S3' else opt).get(uname)
        if not u or 'src' not in u:
            ctx.report.append(f'{n}: {uname} has no C ({(u or {}).get("status", "no such unit")}): runs as SH-2 code'); continue
        by_unit.setdefault(uname, []).append((n, f))
    for uname, rows in sorted(by_unit.items()):
        u = (s3 if uname.startswith('s3sc_') else opt)[uname]
        rows.sort(key=lambda r: (r[0] != u['file'], r[0]))          # the unit's own file first
        n, f = rows[0]
        same = [r for r in rows[1:] if (r[1]['stage'], r[1]['layout'], r[1].get('map')) == (f['stage'], f['layout'], f.get('map'))]
        for r in rows[1:]:
            if r not in same: ctx.report.append(f'{r[0]}: {uname} with another stage or layout than {n}: left as SH-2 code')
        x = img(n)
        e = dict(u, file=n, offset=0, size=len(x), crc=crc(x), no_patches=True,
                 defines=dedupe(list(u.get('defines') or []) + dflags(stages.get(f['stage'], []))),
                 files=[[r[0], 0, len(y), crc(y)] for r in same for y in [img(r[0])]])
        if inc: e['includes'] = list(e['includes']) + [inc]
        what = f'{f["layout"]}'
        if f['layout'] == 'relinked' and f.get('map'):
            mp = os.path.join(banks, f['map'])
            if u['kind'] in ('module', 'pdmodule'):
                pairs, pins = read_module_map(mp)
                what = ctx.relinked_module(e, u, pairs, pins, T.relink_modules)
            else:
                ctx.relinked_scene(e, u, mp, T.relink, T.hybrid)
        elif f['layout'] == 'relinked':
            raise SystemExit(f'{n}: relinked and the record names no map')
        if u['kind'] != 'scene':
            ctx.report.append(f'{uname}: {what} ({f["stage"]}); files {[n] + [r[0] for r in same]}')
        ctx.units.append(e)
    nsc = {}
    for e in ctx.units:
        if e['kind'] == 'scene':
            key = (e['disc'], 'relinked' if e.get('layout') else 'packed')
            nsc[key] = nsc.get(key, 0) + 1
    for (d, l), c in sorted(nsc.items()): ctx.report.append(f'{d} scene files on the image: {c} {l}')

    # 3b. the linked overlays: the layer (banks.c) and the HQ bestiary (bestiary.c)
    for ov, unit in ((layer, 'ov_banks'), (best, 'ov_bestiary')):
        if not ov: continue
        n, f = ov
        u = opt.get(unit)
        if not u or 'src' not in u: ctx.report.append(f'{n}: no {unit} unit: runs as SH-2 code'); continue
        mp = os.path.join(banks, f['map'])
        hint = None
        if unit == 'ov_banks':                           # (layer.txt beside its map: "code and constants N")
            t = os.path.join(os.path.dirname(mp), 'layer.txt')
            m = re.search(r'code and constants (\d+)', open(t, encoding='utf-8').read()) if os.path.isfile(t) else None
            hint = int(m.group(1)) if m else None
        e = ctx.linked_overlay(u, n, img(n), mp, dflags(stages.get(f['stage'], [])), hint)
        if inc: e['includes'] = list(e['includes']) + [inc]

    # 3c. EFFECT.BIN's blocks (packed: every ORIG address; the image's bytes at each block's place)
    if eff and eff['layout'] == 'packed':
        blk_all = img('EFFECT.BIN')
        fl = dflags(stages.get(eff['stage'], []))
        for u in sorted(opt.values(), key=lambda u: u['name']):
            if u['kind'] != 'effect' or 'src' not in u: continue
            blk = blk_all[u['offset']:u['offset'] + u['size']]
            ctx.units.append(dict(u, crc=crc(blk), no_patches=True, defines=dedupe(list(u.get('defines') or []) + fl),
                                  **({'includes': list(u['includes']) + [inc]} if inc else {})))

    # 4. S1's cartridge-address aliases (the bank report and the layer's map)
    aliases = {}
    if scen == 'S1':
        aliases = s1_aliases(bb, copy_map)
        ctx.report.append(f'aliases (S1\'s cartridge addresses): {len(aliases)}')

    # 5. the sound driver (built by the builder from its C with the FIX_SND switches): the native driver with the same
    # switches, its data at the build's own addresses (build_drv.py `sound`), recognising this build's bytes
    snd = None
    if sound:
        n, f = sound
        env_p = os.path.join(banks, f['build'])
        sw = sorted(fl[len('-DOPT_'):].split('=')[0] for fl in stages.get(f['stage'], []) if fl.startswith('-DOPT_FIX_SND_'))
        snd = dict(env=env_p, syms=env_p + '.syms.json', switches=sw)
        for k in ('env', 'syms'):
            if not os.path.isfile(snd[k]): raise SystemExit(f'the record\'s driver build {snd[k]} is missing')
        rsw = sorted(k for k in rec['switches'] if k.startswith('FIX_SND_') and '=' not in k)
        if rsw != sw: raise SystemExit(f'the driver stage\'s switches {sw} are not the record\'s {rsw}')
        ctx.report.append(f'sound: the native driver with {", ".join(sw) or "no switch"}, data at {os.path.basename(snd["syms"])}')
    finish(ctx, cue, prefix, rec, scen, bw, fw, copy, aliases, snd,
           dict(record_build=True, commit=b.get('commit'), include=inc))


# ---- an image from before the record's build section: the builder's work folder -----------------------------------
def main_work(a, cue, prefix, rec):
    scen = SCENARIO_OF.get(rec.get('template'))
    if scen not in ('S1', 'S2'): raise SystemExit(f'{rec.get("template")}: only the Definitive Standalone S1 / S2 images so far')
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
    ctx = Ctx(out)
    report = ctx.report
    relinked_dir = os.path.join(banks, 'new_opt', 'relinked')
    mod_flags = flags_of(os.path.join(relinked_dir, 'flags.txt'))
    scen_flags = flags_of(os.path.join(banks, 'new_opt', scen, 'flags.txt'))
    if not mod_flags or not scen_flags: raise SystemExit(f'{banks}: no flags.txt of the relinked modules or the {scen} scenes')
    report.append(f'no build section in the record: the builder\'s work folder {bw}')

    # 1. the units as SF3Sync's tools make them from the image's copy and the player's discs
    env = dict(os.environ, SF3SYNC_ROOT=copy, SF3_WORK=fw, PYTHONDONTWRITEBYTECODE='1')
    seed = {d: os.path.join(data_dir, 'banks_cache', 'analysis', d) for d in ('S3', scen)}
    opt = run_units(os.path.join(out, 'base_opt'), f'modules,effects,scenes_{scen.lower()}', ' '.join(scen_flags), env, seed)
    s3 = run_units(os.path.join(out, 'base_s3'), 'scenes_s3', '', env, seed)
    T = import_tools(copy, dict(SF3_WORK=fw, BANKS_DIR=banks, BANKS_NEW=copy, BANKS_REF=copy))
    bb, relink_modules = T.bb, T.relink_modules

    # 2. the image's files
    disc = T.iso.Iso(T.x5lib.track1(cue))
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
            # the pins: the functions kept at their address, and those reached through a jump left there (1ST)
            pins = sorted(set(mm.get('pinned') or []) | {j[0] for j in mm.get('jumps') or []})
            what = ctx.relinked_module(e, u, [(o, n) for o, n, _ in mm['map']], pins, relink_modules)
            report.append(f'{u["name"]}: {what}; files {[u["file"]] + [f[0] for f in e["files"]]}')
        else:
            report.append(f'{u["name"]}: not relinked (ORIG addresses)')
        ctx.units.append(e)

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
        # its residency covers its code and constants only: its state (.bss, written out as zeros) holds the buffer the
        # bank files load into, which must not end it (layer.txt: "code and constants N")
        m = re.search(r'code and constants (\d+)', open(os.path.join(lay_dir, 'layer.txt'), encoding='utf-8').read())
        ctx.linked_overlay(lu, '_BANKL.BIN', lb, os.path.join(lay_dir, 'layer.map'),
                           ids + [f'-DBANK_BUFFER_BYTES={bb.BUFFER_BYTES}'], int(m.group(1)) if m else len(lb))

    # 3c. EFFECT.BIN's blocks: the image's bytes at each block's place (rebuilt blocks are packed: ORIG addresses)
    eff = img('EFFECT.BIN')
    sw_flags = [f for f in mod_flags if f.startswith('-DOPT_') and f != '-DOPT_SCENARIO_BANKS=1']
    for u in sorted(opt.values(), key=lambda u: u['name']):
        if u['kind'] != 'effect' or 'src' not in u or eff is None: continue
        blk = eff[u['offset']:u['offset'] + u['size']]
        ctx.units.append(dict(u, crc=crc(blk), no_patches=True, defines=list(u.get('defines') or []) + sw_flags))

    # 3d. scene files: the scenario's (their port names on the image) and S3's own that the image keeps
    port = T.scenes.port_files(scen)                    # {X1 name: (port file path, rows)}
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
                ctx.relinked_scene(e, u, rel + '.map', T.relink, T.hybrid)
                n_rel += 1
                if dr: report.append(f'{u["name"]} ({fname}): relinked, {dr} bytes apart from the relink (the bank step\'s words)')
            else:
                n_pack += 1
                if dp: report.append(f'{u["name"]} ({fname}): packed, {dp} bytes apart from the build (the bank step\'s words)')
            ctx.units.append(e)
        report.append(f'{disc} scene files on the image: {n_rel} relinked, {n_pack} packed')
    scene_units(opt, scen, scen_flags, os.path.join(banks, 'new_opt', scen))
    scene_units(s3, 'S3', [], os.path.join(banks, 'new', 'S3'))

    # 4. address aliases (S1)
    aliases = {}
    if scen == 'S1':
        aliases = s1_aliases(bb, os.path.join(copy, 'decomp', 'include', 'banks_map.h'))
        report.append(f'aliases (S1\'s cartridge addresses): {len(aliases)}')
    # 5. the sound driver (FIX_SND switches from the record, the build in the work folder's banks/sound_<scen>/)
    snd_dir = os.path.join(banks, 'sound_' + scen.lower())
    snd = [k for k in rec['switches'] if k.startswith('FIX_SND_') and '=' not in k]
    sound = None
    if snd:
        sound = dict(env=os.path.join(snd_dir, 'SOUND.ENV'), syms=os.path.join(snd_dir, 'SOUND.ENV.syms.json'), switches=sorted(snd))
        for k in ('env', 'syms'):
            if not os.path.isfile(sound[k]): raise SystemExit(f'the image has FIX_SND switches but {sound[k]} is missing')
        report.append(f'sound: the native driver with {", ".join(sorted(snd))}, data at {os.path.basename(sound["syms"])}')
    finish(ctx, cue, prefix, rec, scen, bw, fw, copy, aliases, sound)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('cue')
    ap.add_argument('--out', required=True)
    ap.add_argument('--src', help='the C the image was built from: the read-only export of the record\'s SF3Sync commit '
                    '(default: Work/sf3pc/sf3sync_src/<commit>, else the export with the record\'s decomp_sha1)')
    ap.add_argument('--work', help="the builder's work folder of the image (an image without the record's build section; "
                    "default: build_work/<name> beside it)")
    ap.add_argument('--from-disc', help="the folder the builder made from the player's discs (its data folder's "
                    "from_disc/<key>; default: the newest there with the scenario's port; a project tool's image: Work)")
    ap.add_argument('--work-folder', action='store_true', help='read the builder\'s work folder even when the record has '
                    'the build section (the old way; a check of the record path)')
    a = ap.parse_args()
    cue = os.path.abspath(a.cue)
    prefix = cue[:-4]
    rec = json.load(open(prefix + '.sf3sync.json', encoding='utf-8'))
    if (rec.get('build') or {}).get('files') and not a.work_folder: main_record(a, cue, prefix, rec)
    else: main_work(a, cue, prefix, rec)


if __name__ == '__main__':
    main()
