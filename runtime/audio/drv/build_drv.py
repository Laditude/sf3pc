"""Builds the 68000 sound driver's C for the PC (P3, docs/ARCHITECTURE.md "Audio"): SF3Sync's decomp/drv68k, read at
build time from SF3SYNC_ROOT (nothing of it is copied into this repository), compiled through the same pipeline as the
game C, over the 68000's own address space.

    python -I runtime/audio/drv/build_drv.py [--out DIR] [-g]          (default Work/sf3pc/m1/drv)

m3/build.py calls build() for the program; tools/drv/build.py for the tick bench. Steps:

1. **IR.** Each driver C file through P0's i686 front end (ILP32 layouts, unoptimised IR, the driver's own
   ../include/options.h: its OPT_FIX_SND_* switches as options.h sets them, 0 = the original driver).
2. **The 68000's pieces.** The status register's two instructions (drv.h sr_get/sr_set: `move.w %sr` inline
   assembly) become calls of the platform's pc_drv_sr_get/pc_drv_sr_set (runtime/audio/drv/drv_native.cpp). Every
   function a file defines for the others gets an address in the driver's function range (FN_BASE, 4 apart, in name
   order; FN_BASE itself is start.S's drv_start, which the platform supplies), given to the rewrite as an ORIG()
   address: a call from another file goes through the platform's lookup by that address (no llvm-link in the
   toolchain), a call inside a file stays direct.
3. **Data.** The driver's C-defined data (drv_vectors, drv_midi_log) in the driver data region (DATA_BASE, a block a
   file); the data the original keeps in its code range (drvdata.py's items: pitch tables, cells, the 'SEGA' tag) at
   the original's addresses in sound RAM, as SF3Sync's routine tests place them (rtest.py). The game copies the
   original driver's 0x7E00 bytes to sound RAM 0 (1ST's sl_driver_start), so the native driver reads the player's own
   tables there and keeps its cells where the original keeps them: its work area and host interface are the
   original's byte for byte.
4. **Rewrite.** m3/tools/ir_m3.py, unchanged, then the platform names it uses renamed into the driver's space:
   pc_memmap -> drv_memmap (the 68000's address space at a base: sound RAM 0x000000, the chip's registers 0x100000,
   the data region, the escaping-locals stack), pc_io_* -> drv_io_* (the chip), pc_fn -> drv_fn, pc_ssp -> drv_ssp,
   pc_enter/pc_tick -> drv_enter/drv_tick, pc_mem* -> drv_mem*. Every load and store is big-endian through the map.
5. **Objects** (x86-64 clang -O2) and DIR/drv_reg.cpp: the files' dispatch tables, data blocks and the driver's
   function names with their addresses (runtime/audio/drv/drv_native.h).
"""
import os, re, sys, json, argparse, subprocess, importlib.util, concurrent.futures
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


p0 = _load('p0build', os.path.join(REPO, 'p0', 'build.py'))
ir = _load('ir_m3', os.path.join(REPO, 'm3', 'tools', 'ir_m3.py'))
CC64 = os.path.join(p0.LLVM, 'x86_64-w64-mingw32-clang.exe')

# the driver's address space beyond the 68000's own (sound RAM 0x000000-0x07FFFF, the chip 0x100000-0x100FFF):
# drv_native.h has the same numbers
DATA_BASE = 0x00200000          # the driver's C-defined data
STACK_TOP = 0x00310000          # its stack slots that escape (0x300000-0x30FFFF)
FN_BASE = 0x00400000            # its functions by address (never memory); FN_BASE + 0 is drv_start (start.S)
PCFN_BASE = 0x00500000          # a file's static functions whose address the C takes, 0x1000 a file

SR_GET = re.compile(r'call i16 asm sideeffect "move\.w %sr,\$0", "[^"]*"\(\)[^,\n]*((?:, ![\w.]+ ![0-9]+)*)$')
SR_SET = re.compile(r'call void asm sideeffect "move\.w \$0,%sr", "[^"]*"\(i16 (?:noundef )?(?:zeroext )?'
                    r'(%[\w.$-]+|-?\d+)\)[^,\n]*((?:, ![\w.]+ ![0-9]+)*)$')
EXT_DEFINE = re.compile(r'^define (?!.*\b(?:internal|private)\b)[^@]*@([\w.$-]+)\(')
RENAME = re.compile(r'@pc_(memmap|cyc_pending|ssp|fn|enter|tick|sr_get|sr_set|memcpy|memmove|memset|'
                    r'io_rd8|io_rd16|io_rd32|io_wr8|io_wr16|io_wr32)(?![\w.$-])')


def src_dir(root=None):
    return os.path.join(root or p0.ROOT, 'decomp', 'drv68k')


def drvdata_items(root=None):
    """drvdata.py's items (symbol, the original's address, size, kind, what) from the SF3Sync checkout"""
    m = _load('drvdata', os.path.join(root or p0.ROOT, 'tools', 'drv68k', 'drvdata.py'))
    return m.ITEMS


def run(cmd, env=None):
    r = subprocess.run(cmd, capture_output=True, text=True, env=env)
    if r.returncode:
        raise SystemExit(' '.join(f'"{c}"' if ' ' in c else c for c in cmd) + '\n' + (r.stdout + r.stderr)[-4000:])
    return r.stdout + r.stderr


def prepass(lines):
    """the status register's inline assembly into the platform's calls; (lines, used)"""
    out, used = [], False
    for ln in lines:
        if ' asm ' in ln:
            m = SR_GET.search(ln)
            if m:
                ln = ln[:m.start()] + 'call i16 @pc_drv_sr_get()' + m.group(1); used = True
            m = SR_SET.search(ln)
            if m:
                ln = ln[:m.start()] + f'call void @pc_drv_sr_set(i16 {m.group(1)})' + m.group(2); used = True
        out.append(ln)
    if used: out += ['declare i16 @pc_drv_sr_get()', 'declare void @pc_drv_sr_set(i16)']
    return out


def with_addresses(lines, fn_addr):
    """every function the file defines for the others gets its driver address as an ORIG() section"""
    out = []
    for ln in lines:
        m = EXT_DEFINE.match(ln)
        if m and ln.rstrip().endswith('{'):
            ln = ln.rstrip()[:-1].rstrip() + f' section ".orig.0x{fn_addr[m.group(1)]:08X}" {{'
        out.append(ln)
    return out


def build(out, root=None, jobs=8, debug=False, env=None, sound=None, rt=None):
    """the driver's objects and DIR/drv_reg.cpp compiled; returns the object paths (drv_reg.o last).

    SOUND: None for the original driver (its tables at the original's addresses, recognised by its version string), or an
    image's driver the SF3Sync builder built from this C (m3/tools/image_units.py's image.json "sound": {env, syms,
    switches}): the C compiled with the image's FIX_SND_* switches on, the tables where that build put them (its
    SOUND.ENV.syms.json), and the build's own bytes (SOUND.ENV from 0x1000 to its first variable, a CRC) what the
    platform recognises it by (drv_native.h DrvProfile)

    RT (P8, m3/tools/rt_switch.py): (the transformed copy's root, the build's sf3_opts.h) for the original driver: its
    FIX_SND_* switch sites read the runtime flags (sf3_opt_<NAME>), as the game C's do"""
    root = root or p0.ROOT
    src = src_dir(rt[0] if rt and not sound else root)
    for d in ('ll', 'obj'): os.makedirs(os.path.join(out, d), exist_ok=True)
    env = env or dict(os.environ)
    g = ['-g'] if debug else []
    files = sorted(f[:-2] for f in os.listdir(src) if f.endswith('.c'))
    cflags = list(p0.GAME_CFLAGS)
    if rt and not sound: cflags += ['-include', rt[1]]
    prof = 'extern const DrvProfile drv_profile = {0, 0, 0, 0, 0};'
    place = None
    if sound:
        place = json.load(open(sound['syms'], encoding='utf-8'))
        cflags += [f'-DOPT_{n}=1' for n in sound['switches']]
        envb = open(sound['env'], 'rb').read()
        lo, hi = 0x1000, place['drv_midi_log']       # text and read-only tables: the first variable ends them
        crc = __import__('zlib').crc32(envb[lo:hi]) & 0xFFFFFFFF
        prof = f'extern const DrvProfile drv_profile = {{1, {lo}, {hi}, 0x{crc:08X}u, 0x{place["drv_sega_tag"]:X}}};'
    if not files: raise SystemExit(f'no driver C in {src}')

    def front(f):
        ll = os.path.join(out, 'll', f'drv_{f}.ll')
        run([p0.CC, *cflags, *g, '-S', '-emit-llvm', os.path.join(src, f + '.c'), '-o', ll], env)
        return f, prepass(open(ll, encoding='utf-8').read().split('\n'))
    with concurrent.futures.ThreadPoolExecutor(jobs) as ex:
        mods = dict(ex.map(front, files))
    # 2. the functions' addresses (the driver's own names, unique across its files: the 68000 build links them so)
    names = sorted({m.group(1) for f in files for m in map(EXT_DEFINE.match, mods[f]) if m})
    fn_addr = {'drv_start': FN_BASE}
    for k, n in enumerate(names): fn_addr[n] = FN_BASE + 4 * (k + 1)
    # 3. data places: a block per file in the data region; the variables the files share, by address
    syms, bases, at = dict(fn_addr), {}, DATA_BASE
    for f in files:
        mod = ir.Module(mods[f])
        if mod.data_size:
            bases[f] = at
            for nm, (off, _) in mod.places.items():
                if any(re.match(rf'^@{re.escape(nm)} = (dso_local )?(global|constant) ', ln) for ln in mods[f]):
                    syms[nm] = at + off
            at = (at + mod.data_size + 0xFF) & ~0xFF
    if at - DATA_BASE > 0x100000: raise SystemExit('the driver data region is full')
    for sym, addr, *_ in drvdata_items(root):
        if place is not None:
            if sym not in place: raise SystemExit(f'{sound["syms"]}: no address for {sym}')
            addr = place[sym]
        syms[sym] = addr
    # 4-5. rewrite, rename, compile
    def back(k_f):
        k, f = k_f
        name = f'drv_{f}'
        stats = __import__('collections').Counter()
        lines = with_addresses(mods[f], fn_addr)
        res = ir.rewrite(lines, name, stats, syms, bases.get(f), PCFN_BASE + 0x1000 * k)
        text = RENAME.sub(r'@drv_\1', '\n'.join(res) + '\n')
        m3 = os.path.join(out, 'll', name + '.m3.ll')
        open(m3, 'w', encoding='utf-8', newline='\n').write(text)
        o = os.path.join(out, 'obj', name + '.o')
        run([CC64, '-O0' if debug else '-O2', *g, '-Wno-everything', '-c', m3, '-o', o], env)
        return o, name + ': ' + ', '.join(f'{a} {b}' for a, b in sorted(stats.items()))
    with concurrent.futures.ThreadPoolExecutor(jobs) as ex:
        res = list(ex.map(back, enumerate(files)))
    objs = [o for o, _ in res]
    open(os.path.join(out, 'ir_stats.txt'), 'w', newline='\n').write('\n'.join(s for _, s in res) + '\n')
    # the registry
    reg = ['// generated by runtime/audio/drv/build_drv.py: the native sound driver\'s files (drv_native.h)',
           '#include "drv_native.h"', 'extern "C" {']
    rows = []
    for f in files:
        n = f'drv_{f}'
        reg += [f'extern const PcDispEnt pc_disp_{n}[]; extern const int pc_disp_{n}_n;',
                f'extern const PcDispEnt pc_pcfn_{n}[]; extern const int pc_pcfn_{n}_n;',
                f'extern const unsigned char pc_data_{n}[]; extern const unsigned pc_data_{n}_n; '
                f'extern const unsigned pc_data_{n}_at;']
        rows.append(f'    {{"{f}", pc_disp_{n}, &pc_disp_{n}_n, pc_pcfn_{n}, &pc_pcfn_{n}_n, pc_data_{n}, &pc_data_{n}_n, '
                    f'&pc_data_{n}_at}},')
    reg += ['extern const DrvFile drv_files[] = {'] + rows + ['};', f'extern const int drv_files_n = {len(rows)};']
    reg += [prof, 'extern const DrvName drv_names[] = {'] + [f'    {{"{n}", 0x{a:08X}u}},' for n, a in sorted(syms.items())]
    reg += ['};', f'extern const int drv_names_n = {len(syms)};', '}']
    cpp = os.path.join(out, 'drv_reg.cpp')
    open(cpp, 'w', newline='\n').write('\n'.join(reg) + '\n')
    o = os.path.join(out, 'obj', 'drv_reg.o')
    run([os.path.join(p0.LLVM, 'x86_64-w64-mingw32-clang++.exe'), '-O2', *g, '-std=c++17', '-I', HERE,
         '-I', os.path.join(REPO, 'p0', 'src'), '-c', cpp, '-o', o], env)
    json.dump({n: a for n, a in sorted(syms.items())}, open(os.path.join(out, 'drv_syms.json'), 'w'), indent=0)
    return objs + [o]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--out', default=os.path.join(p0.WORK, 'sf3pc', 'm1', 'drv'))
    ap.add_argument('-g', dest='debug', action='store_true')
    a = ap.parse_args()
    objs = build(a.out, debug=a.debug)
    print(f'{len(objs)} objects in {a.out}')


if __name__ == '__main__':
    main()
