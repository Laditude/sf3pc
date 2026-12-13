"""The game C's build units, as SF3Sync's own Saturn build makes them, and each unit's symbol-address table (P1; shared
by the 64-bit build, m3/, and the 32-bit cross-check, p0/).

    python -I m3/tools/units.py [--out DIR] [--jobs N] [--only KIND,...]

Nothing is written into SF3Sync (SF3SYNC_ROOT): its build tools are imported read-only, with their analysis caches
pointed at copies in DIR/cache (made from the Saturn session's caches the first time, then kept up to date by the tools
themselves). A unit is one compile of the Saturn build:

| Kind | What | Source and symbols from |
|---|---|---|
| module | S3's 1ST and engine modules, the libraries (X009, X039, X049) | tools/decomp/build_modules.py MODULES: decomp/s3/<m>.c (its own #include'd parts) at its base |
| pdmodule | the PD's own X026, X032, X044 | tools/decomp/pd_base.py OWN: decomp/pd/<m>.c at the PD's address |
| overlay | the new overlays: banks.c (the layer), bestiary.c, campsel.c (splitbtl.c is X039's since the Synchronology's phase 3: part of that module) | their build tools' addresses; compiled with their own switch on (with it off each is empty) |
| effect | EFFECT.BIN's 69 blocks | tools/decomp/effects.py resolve() + source(): the library blocks present at each copy's address, the block's own C, its LIBSYM addresses |
| scene | every scene file of S3, S1, S2 and the PD | tools/decomp/scenes.py resolve() + source() per disc: the same |

The symbol-address table of a unit (DIR/syms/<unit>.json, {name: Saturn address}) is what the Saturn link gets as
PROVIDE() lines (hybrid.py's syms= plus its LIBGCC helpers): the scene files' and effect blocks' variables and the
library copies a file keeps original, at that file's addresses. Every other address the passes need is in the C itself
(ORIG() sections, the numbers in CALLF/MEM macros).

DIR/units.json lists every unit: name, kind, disc, file (the disc file the unit's code is resident from) and offset in
it, size and crc (CRC-32) of the original bytes its C stands for (the run checks the player's disc against them: a file
that differs, a translation's changed module say, runs from its own bytes instead), base, the source to compile (decomp's own file, or the generated one in DIR/src), extra -D flags, the include
folders, the decomp C files it compiles (covers), and the library blocks present; a scene or block the Saturn build
doesn't build either (problems, or no C at all) is listed with its reason.
"""
import os, re, sys, json, zlib, shutil, argparse, subprocess, collections, importlib.util
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
_s = importlib.util.spec_from_file_location('p0build', os.path.join(REPO, 'p0', 'build.py'))
p0 = importlib.util.module_from_spec(_s); _s.loader.exec_module(p0)
ROOT = p0.ROOT                                         # the SF3Sync checkout (the folder holding decomp/ and tools/)
DEC = os.path.join(ROOT, 'decomp')
TOOLS = os.path.join(ROOT, 'tools', 'decomp')
DEFAULT_OUT = os.path.join(p0.WORK, 'pc_p1', 'units')
# the overlays' own switches (with each off, its file compiles to nothing) and their addresses
OVERLAYS = {'banks': ('BANKS', 'OPT_SCENARIO_BANKS', '_BANKL.BIN'), 'bestiary': ('BESTIARY', 'OPT_HQ_BESTIARY', 'X004.BIN'),
            'campsel': ('CAMPSEL', 'OPT_CAMPAIGN_SELECT', '_CAMPSEL.BIN'),
            'bprep': ('BPREP', 'OPT_BATTLE_PREP', '_BPREP.BIN'),
            'emblem': ('EMBLEM', 'OPT_SYNC_EMBLEM', '_EMBLEM.BIN')}        # (13 Dec 2026) the Synchronology's switch emblem
# an overlay's data block (a binary its build tool makes from the player's discs and links after the code under a
# symbol: `.global _NAME` / `.incbin "block.bin"` in the tool's head): a place of its own in the PC's block area, 1 MB
# each, where the loader puts the block when the overlay is used (not yet: the overlays run with their switches, P8)
BLOCK_AREA, BLOCK_STEP = 0x1C000000, 0x100000
BLOCK_END = 0x1CF00000                                 # the split battles' record (pc_layer.SPLIT_REC_ADDR): the area ends here
# a block's reserved room in MB (default 1: BLOCK_STEP); the loader maps the block's real size (dispatch.cpp) and refuses one
# that outgrows its room. A block that needs more than 1 MB is listed here by name and the next ones step further up.
BLOCK_ROOM_MB = {}


def rel(p):
    return os.path.relpath(p, DEC).replace('\\', '/')


def c_includes(path, seen=None):
    """path and every .c file it #includes (recursively; "..." includes in its own folder)"""
    seen = seen if seen is not None else []
    if path in seen or not os.path.exists(path): return seen
    seen.append(path)
    for m in re.finditer(r'^\s*#\s*include\s+"([^"]+\.c)"', open(path, encoding='utf-8').read(), re.M):
        c_includes(os.path.join(os.path.dirname(path), m.group(1)), seen)
    return seen


def tool(name):
    """one of SF3Sync's build tools, imported from its checkout (read only). SF3_WORK names the project's Work folder
    for them (their default is two levels above their checkout, which for a worktree under Work/tmp is not it)"""
    os.environ['SF3_WORK'] = p0.WORK
    for p in (TOOLS, os.path.join(ROOT, 'emu'), os.path.join(ROOT, 'tools', 'sh2'), os.path.join(ROOT, 'tools', 'disc'),
              os.path.join(ROOT, 'tools', 'text')):
        if p not in sys.path: sys.path.insert(0, p)
    sys.dont_write_bytecode = True                      # no __pycache__ written into SF3Sync's tools
    return importlib.import_module(name)


# ---- modules and overlays ----------------------------------------------------------------------------------------
def original(u, data):
    """the unit's original bytes: their size and CRC-32 (none known: 0, 0)"""
    u.update(size=len(data), crc=zlib.crc32(data)) if data else u.update(size=0, crc=0)
    return u


def module_file(disc, f):
    p = os.path.join(p0.WORK, disc, f)
    return open(p, 'rb').read() if f and os.path.exists(p) else b''


def modules():
    bm = tool('build_modules')
    pdb = tool('pd_base')
    hyb = tool('hybrid')
    units = []
    for m, (base, _) in sorted(bm.MODULES.items()):
        c = os.path.join(DEC, 's3', m.lower() + '.c')
        units.append(original(dict(name='s3_' + m.lower(), kind='module', disc='S3', file=m + '.BIN', offset=0, base=base,
                          src=c, defines=[], includes=[os.path.join(DEC, 'include'), os.path.dirname(c)],
                          covers=[rel(x) for x in c_includes(c)], syms=dict(hyb.LIBGCC)), module_file('S3', m + '.BIN')))
    for n, (base, c, _) in sorted(pdb.OWN.items()):
        c = os.path.join(DEC, 'pd', c)
        units.append(original(dict(name='pd_' + n[:-4].lower(), kind='pdmodule', disc='PD', file=n, offset=0, base=base, src=c,
                          defines=[], includes=[os.path.join(DEC, 'include'), os.path.dirname(c)],
                          covers=[rel(x) for x in c_includes(c)], syms=dict(hyb.LIBGCC)), module_file('PD', n)))
    # the overlays (their build tools link them normally: .text/.data/.bss after a head; the PC gives their functions
    # and data addresses of its own, so only the base is taken)
    bases = {'banks': None, 'bestiary': None, 'campsel': None, 'bprep': None, 'emblem': None}
    try: bases['bestiary'] = tool('bestiary_build').BASE
    except Exception: pass
    try: bases['campsel'] = tool('campsel_build').BASE
    except Exception: pass
    m = re.search(r'#define\s+BPREP_BASE\s+(0x[0-9A-Fa-f]+)', open(os.path.join(DEC, 'include', 'battle_prep.h'), encoding='utf-8').read())
    bases['bprep'] = int(m.group(1), 16) if m else None
    hp = os.path.join(DEC, 'include', 'sync_emblem.h')             # (an SF3Sync checkout from before the switch emblem: none)
    m = os.path.exists(hp) and re.search(r'#define\s+EMBLEM_BASE\s+(0x[0-9A-Fa-f]+)', open(hp, encoding='utf-8').read())
    bases['emblem'] = int(m.group(1), 16) if m else None
    t = open(os.path.join(DEC, 'include', 'banks.h'), encoding='utf-8').read()
    m = re.search(r'#define\s+BANK_LAYER_ADDR\s+(0x[0-9A-Fa-f]+)', t)
    bases['banks'] = int(m.group(1), 16) if m else None
    nblock = 0
    for n, (tag, opt, f) in OVERLAYS.items():
        c = os.path.join(DEC, 's3', n + '.c')
        if bases[n] is None and not os.path.exists(c): continue     # (an SF3Sync checkout from before the overlay)
        syms, blocks, bss = {}, {}, []
        bt = os.path.join(TOOLS, n + '_build.py')
        if os.path.exists(bt):
            t = open(bt, encoding='utf-8').read()
            for b in re.findall(r"\\t\.global _(\w+)', '_\1:', '\\t\.incbin", t):
                at = BLOCK_AREA + nblock
                room = max(1, BLOCK_ROOM_MB.get(b, 1)) * BLOCK_STEP
                if at + room > BLOCK_END:
                    raise SystemExit(f'units: the overlay data blocks run into the split battle record: block {b} would end at '
                                     f'0x{at + room:08X}, past 0x{BLOCK_END:08X} (units.py BLOCK_AREA, BLOCK_ROOM_MB)')
                syms[b] = blocks[b] = at
                nblock += room
            # the linker script's bounds of the C's zero-initialised state: `.bss (NOLOAD) : { _x = .; ... _x_end = .; }`
            m = re.search(r"\.bss \(NOLOAD\) : \{([^}']*)\}", t)
            if m: bss = re.findall(r'\b_(\w+) = \.;', m.group(1))
        units.append(original(dict(name='ov_' + n, kind='overlay', disc='S3', file=f, offset=0, base=bases[n], src=c,
                          defines=[f'-D{opt}=1'], includes=[os.path.join(DEC, 'include'), os.path.dirname(c)],
                          covers=[rel(x) for x in c_includes(c)], syms=syms, data_blocks=blocks, bss_syms=bss), b''))
    return units


# ---- effect blocks -----------------------------------------------------------------------------------------------
def effects(out):
    cache = os.path.join(out, 'cache', 'effect')
    os.environ['EFFECT_OUT'] = cache                    # effects.py: ORIGINALS and its analysis cache there
    ef = tool('effects')
    sc = ef._sc
    bl, lib = ef.Blocks(), ef.Library()
    units = []
    os.makedirs(os.path.join(out, 'src'), exist_ok=True)
    for block in sorted(bl.data):
        name = 'fx_' + block.lower()
        present, syms, problems, kept = ef.resolve(bl, lib, block)
        own = ef.own_source(block)
        u = original(dict(name=name, kind='effect', disc='S3', file='EFFECT.BIN', offset=int(block[1:]) * ef.SLOT, base=ef.BASE,
                 defines=[f'-DEFFECT_BLOCK={int(block[1:])}'],
                 includes=[os.path.join(DEC, 'include'), ef.SRC], kept=kept), bl.data[block])
        if problems:
            u.update(status='not built (Saturn build too): ' + '; '.join(problems)[:300]); units.append(u); continue
        if not present and not own:
            u.update(status='no C (the original block)'); units.append(u); continue
        src = os.path.join(out, 'src', name + '.c')
        open(src, 'w', encoding='utf-8', newline='\n').write(sc.aligned_syms(ef.source(bl, lib, block, present), syms))
        files = sorted({lib.blocks[i]['path'] for i in present} | {p[1] for p in lib.parts if p[0] == 'text'})
        u.update(src=src, syms=syms, covers=sorted({rel(x) for x in files + ([own] if own else [])}),
                 blocks=sorted(f'{rel(lib.blocks[i]["path"])}:{lib.blocks[i]["name"]}' for i in present))
        units.append(u)
    blocks = sorted(f'{rel(b["path"])}:{b["name"]}' for b in lib.blocks)
    return units, {'effect': blocks}


# ---- scene files -------------------------------------------------------------------------------------------------
def scenes(out, disc):
    os.environ['SCENES_CACHE'] = os.path.join(out, 'cache', 'scenes')
    sc_mod = tool('scenes')

    def originals_ro(d=None):
        """scenes.originals() without its writes: the files as the Saturn build last laid them out (S3's from
        Work/S3/scenes, a port's from Work/decomp_build/<disc>/originals)"""
        folder = sc_mod.folders(d or sc_mod.DISC)[0]
        if not os.path.isdir(folder): sys.exit(f'{folder}: no scene files (the Saturn build makes them)')
        return {n: open(os.path.join(folder, n), 'rb').read() for n in sorted(os.listdir(folder))
                if n.startswith('X1') and n.endswith('.BIN')}
    sc_mod.originals = originals_ro
    sc_mod.set_disc(disc)
    sc, lib = sc_mod.Scenes(), sc_mod.Library()
    prefix = {'S3': 's3sc_', 'S1': 's1sc_', 'S2': 's2sc_', 'PD': 'pdsc_'}[disc]
    units = []
    os.makedirs(os.path.join(out, 'src'), exist_ok=True)
    incs = [os.path.join(DEC, 'include'), sc_mod.SRC] + ([sc_mod.disc_src(disc)] if disc != 'S3' else [])
    for file in sorted(sc.data):
        name = prefix + file[:-4].lower()
        present, syms, problems, kept = sc_mod.resolve(sc, lib, file)
        own = sc_mod.own_source(file, disc)
        u = original(dict(name=name, kind='scene', disc=disc, file=file, offset=0, base=sc_mod.BASE, defines=[], includes=incs,
                 kept=kept), sc.data[file])
        if problems:
            u.update(status='not built (Saturn build too): ' + '; '.join(problems)[:300]); units.append(u); continue
        if not present and not own:
            u.update(status='no C (the original file)'); units.append(u); continue
        src = os.path.join(out, 'src', name + '.c')
        open(src, 'w', encoding='utf-8', newline='\n').write(sc_mod.aligned_syms(sc_mod.source(sc, lib, file, present), syms))
        files = sorted({lib.blocks[i]['path'] for i in present} | {p[1] for p in lib.parts if p[0] == 'text'})
        u.update(src=src, syms=syms, covers=sorted({rel(x) for x in files + ([own] if own else [])}),
                 blocks=sorted(f'{rel(lib.blocks[i]["path"])}:{lib.blocks[i]["name"]}' for i in present))
        units.append(u)
    blocks = sorted(f'{rel(b["path"])}:{b["name"]}' for b in lib.blocks if b['disc'] == disc)
    own = sorted(rel(os.path.join(sc_mod.disc_src(disc), f)) for f in os.listdir(sc_mod.disc_src(disc))
                 if f.endswith('.c') and not f.startswith('lib'))
    return units, {'scene_' + disc: blocks, 'own_' + disc: own}


def part(kind, out):
    """one kind's units (run in its own process: effects.py changes scenes.py's module settings)"""
    if kind == 'modules': return modules(), {}
    if kind == 'effects': return effects(out)
    return scenes(out, kind.split('_')[1].upper())


KINDS = ['modules', 'effects', 'scenes_s3', 'scenes_s1', 'scenes_s2', 'scenes_pd']


def seed_caches(out):
    """the analysis caches copied from the Saturn session's the first time (so its folders are only read)"""
    w = p0.WORK
    for d in ('S3', 'S1', 'S2', 'PD'):
        src, dst = os.path.join(w, 'decomp_build', d, 'scenes', 'cache'), os.path.join(out, 'cache', 'scenes', d)
        if os.path.isdir(src) and not os.path.isdir(dst): shutil.copytree(src, dst)
    src, dst = os.path.join(w, 'decomp_build', 'S3', 'effect', 'cache'), os.path.join(out, 'cache', 'effect', 'cache')
    if os.path.isdir(src) and not os.path.isdir(dst): shutil.copytree(src, dst)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--out', default=DEFAULT_OUT)
    ap.add_argument('--only', default=','.join(KINDS))
    ap.add_argument('--cflags', default='', help='the build\'s switches (-DOPT_X=N ...): scenes.py takes an own function an '
                    'option adds in place of the library copy only with the option on (its active_text)')
    ap.add_argument('--part', help=argparse.SUPPRESS)        # (a worker: one kind, JSON to stdout)
    a = ap.parse_args()
    os.environ['HYBRID_EXTRA_CFLAGS'] = a.cflags
    os.makedirs(a.out, exist_ok=True)
    if a.part:
        units, extra = part(a.part, a.out)
        sys.stdout.write('\n@@UNITS@@' + json.dumps(dict(units=units, extra=extra)))
        return
    seed_caches(a.out)
    kinds = [k for k in a.only.split(',') if k]
    procs = {k: subprocess.Popen([sys.executable, '-I', os.path.abspath(__file__), '--out', a.out, '--part', k,
                                  '--cflags', a.cflags],
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding='utf-8')
             for k in kinds}
    units, extra, bad = [], {}, 0
    for k in kinds:
        so, se = procs[k].communicate()
        if procs[k].returncode or '@@UNITS@@' not in so:
            bad += 1; sys.stderr.write(f'{k}: failed\n{so[-2000:]}{se[-3000:]}\n'); continue
        r = json.loads(so.split('@@UNITS@@', 1)[1])
        units += r['units']; extra.update(r['extra'])
    if bad: raise SystemExit(f'{bad} kinds failed')
    os.makedirs(os.path.join(a.out, 'syms'), exist_ok=True)
    for u in units:
        if 'syms' in u:
            json.dump({k: u['syms'][k] for k in sorted(u['syms'])}, open(os.path.join(a.out, 'syms', u['name'] + '.json'), 'w'),
                      indent=0)
            u['syms'] = os.path.join(a.out, 'syms', u['name'] + '.json')
    man = dict(root=ROOT, cflags=a.cflags, units=units, extra=extra)
    json.dump(man, open(os.path.join(a.out, 'units.json'), 'w', encoding='utf-8'), indent=1)
    st = collections.Counter(u.get('status', 'C').split(' (')[0].split(':')[0] for u in units)
    print(f'{len(units)} units ({", ".join(f"{k} {v}" for k, v in st.items())}) -> {os.path.join(a.out, "units.json")}')
    per = collections.Counter(u['kind'] for u in units if 'status' not in u)
    print('  with C: ' + ', '.join(f'{k} {v}' for k, v in sorted(per.items())))


if __name__ == '__main__':
    main()
