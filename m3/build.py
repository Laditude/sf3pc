"""Builds the 64-bit program (route M3, docs/PC_NATIVE.md section 9; P1): sf3pc64.exe, from every unit of the game C
(m3/tools/units.py: S3's 1ST and engine modules, the PD's modules, the new overlays, EFFECT.BIN's blocks, the scene
files of S3, S1, S2 and the PD; read from the SF3Sync checkout named by SF3SYNC_ROOT) and the platform layer (p0/src,
with m3/src/memmap.cpp in place of M2's fixed-address map).

    python -I m3/build.py [--out DIR] [--units all|boot|NAME,...] [-g] [--jobs N] [--keep-going] [--clean] [--regen]
                          [--relink] [--units-dir DIR]

Steps (output in DIR, default Work/pc_p1/build):
1. **Units.** m3/tools/units.py writes the units and their symbol-address tables (Work/pc_p1/units) when they are
   missing or older than the game C or SF3Sync's build tools (--regen: always).
2. **Switches.** (P8) The runtime-switch transform (m3/tools/rt_switch.py, rt_transform.py; docs/PC_NATIVE.md section
   19) writes the build's copy of the game C into DIR/rt (decomp/ mirrored, the units' generated sources, the sound
   driver's C), every switch site it can following the runtime flags; the units compile from that copy (made again
   when the C, the units or the transform change; --no-rt, --preset and --image compile the C as written). sf3_opts.h
   (`extern int sf3_opt_<NAME>;` for every switch options.h and the registry headers define, which OPT(X) and the
   transformed copy read under PLATFORM_PC; the gated ORIG/DATA_AT macros) and opts.cpp (each defined with options.h's
   value, a name table, sf3_opt_set for --opt / --opts, sf3_opt_imply: options.h's implications applied once the
   switches are set, sf3_opt_conflict: the dropped #error checks, and pc_gate_holds: the transform's gate conditions).
3. **IR.** Per unit, the i686 front end as P0's (ILP32 layouts), -DPLATFORM_PC, P0's prelude and sf3_opts.h first.
4. **Data.** Each unit's C-defined data (tables, strings, state of the overlays) gets a place in the PC data region
   (0x18000000 up, outside the Saturn's address space): sizes from the IR, one block per unit.
5. **Rewrite.** m3/tools/ir_m3.py with the unit's symbol table, its data place and its PC function addresses
   (0x10000000 + 0x10000 x the unit's index, for functions without an ORIG() address whose address the C takes).
6. **Objects.** x86_64 clang -O2 (-O0 with -g) per unit; clang++ -O2 the platform layer.
7. **Link.** One relocatable 64-bit program; DIR/units_reg.cpp lists every unit (dispatch table, PC functions, data,
   the disc file its code is resident from) for p0/src/dispatch.cpp. The platform layer is p0/src (with m3/src/memmap.cpp),
   the SH-2 interpreter (runtime/sh2/sh2.cpp: the slave CPU, P1), the window (runtime/app), the sound (runtime/audio:
   the SCSP model, the 68000 driver's C built natively by runtime/audio/drv/build_drv.py into DIR/drv, SDL3's audio;
   SDL3.dll is copied next to the program) and the test entries linked into the program (tests/pc_funcdiff:
   `sf3pc64.exe --funcdiff`, tools/pc_funcdiff.py).
--units-dir DIR: the units and their tables there instead of Work/pc_p1/units (a build from another SF3Sync checkout,
such as tools/nightly_pc.py's, keeps its own).
--relink: steps 1-6 skipped; the platform layer is compiled again and linked with the units' objects of the last build
in DIR (its link.rsp, units_reg.cpp and opts.cpp), for work on the platform alone.
--image UNITS (P6, docs/PC_NATIVE.md section 18): a program for one image made by SF3Sync's builder, from the units
m3/tools/image_units.py prepared from the image and its build (UNITS/units.json, UNITS/image.json): each unit compiled
with the flags the image's build gave it, its code at the image's addresses (ir_m3 --layout), resident from the image's
file(s) by their own bytes (a scenario's own build of a module, _S1X007.BIN, is another row of the same unit), no
DATA_AT bytes written over a load (the image's files hold them), the switches' runtime values the image's, and 1ST's
moved functions listed for the platform (pc_image_remap: main, GFS's CPU copy).
DIR/results.json: per unit the step it reached and the first error. --units boot builds only 1ST, X001 and X002 (P0's
three, for a quick boot check); the default is every unit. --keep-going links what compiled (a unit that fails is left
out and reported) instead of stopping.
"""
import os, re, sys, json, time, shutil, argparse, subprocess, importlib.util, concurrent.futures
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
# the HD texture pack and texture service (SG3b): every .cpp of runtime/video/hd is part of the platform layer
HD_SOURCES = [os.path.join(REPO, 'runtime', 'video', 'hd', f)
              for f in sorted(os.listdir(os.path.join(REPO, 'runtime', 'video', 'hd'))) if f.endswith('.cpp')]
_spec = importlib.util.spec_from_file_location('p0build', os.path.join(REPO, 'p0', 'build.py'))
p0 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(p0)
_spec = importlib.util.spec_from_file_location('ir_m3', os.path.join(HERE, 'tools', 'ir_m3.py'))
ir = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ir)
_spec = importlib.util.spec_from_file_location('rt_switch', os.path.join(HERE, 'tools', 'rt_switch.py'))
rts = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(rts)
_spec = importlib.util.spec_from_file_location('pc_layer', os.path.join(HERE, 'tools', 'pc_layer.py'))
pc_layer = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pc_layer)
_spec = importlib.util.spec_from_file_location('units_mod', os.path.join(HERE, 'tools', 'units.py'))
units_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(units_mod)
_spec = importlib.util.spec_from_file_location('build_drv', os.path.join(REPO, 'runtime', 'audio', 'drv', 'build_drv.py'))
build_drv = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(build_drv)
_spec = importlib.util.spec_from_file_location('wcdata', os.path.join(REPO, 'tools', 'installer', 'wcdata.py'))
wcdata = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(wcdata)
CC64, CXX64 = p0.CC64, p0.CXX64          # (lists: the program and its target arguments; p0/targets.py)
UNITS_DIR = os.path.join(p0.WORK, 'pc_p1', 'units')
BOOT = ['s3_1st', 's3_x001', 's3_x002']
DATA_REGION = 0x18000000                   # the PC data region (C-defined data of the units), outside the SH-2's space
PCFN_REGION = 0x10000000                   # PC function addresses (functions with no ORIG() address used as values)
# (CR1 item 6f) dispatch values, never memory: the PC stack below them (m3/src/memmap.cpp PC_STACK_BASE) grows down from here
PCFN_STEP = 0x10000
BLOCK_AREA = units_mod.BLOCK_AREA          # the overlay data blocks' area (units.py): the PC data region ends below it
DSYMS = ('sgl_pc_record', 'sgl_pc_frame_end', 'sgl_slv_nlists')   # 1ST's variables the platform needs by address
WC_DSYMS = tuple(n for n, _, _ in wcdata.ARRAYS) + ('wc_head',)   # X014's weapon colours tables (tools/installer/wcdata.py; either layout): p0/src/wcdata.cpp fills them


def newest(paths):
    t = 0
    for p in paths:
        for d, _, fs in os.walk(p):
            for f in fs:
                if f.endswith(('.c', '.h', '.py')): t = max(t, os.path.getmtime(os.path.join(d, f)))
    return t


def preset_values(arg):
    """{NAME: value} of a preset (decomp/presets/<arg>.txt or a file): one switch a line, NAME or NAME=N, # comments"""
    if not arg: return {}
    p = arg if os.path.isfile(arg) else os.path.join(p0.ROOT, 'decomp', 'presets', arg + '.txt')
    out = {}
    for ln in open(p, encoding='utf-8'):
        ln = ln.split('#', 1)[0].strip()
        if not ln: continue
        k, _, v = ln.partition('=')
        out[k.strip()] = int(v, 0) if v.strip() else 1
    return out


def gen_units(regen, units_dir, cflags):
    man = os.path.join(units_dir, 'units.json')
    src = [os.path.join(p0.ROOT, 'decomp'), os.path.join(p0.ROOT, 'tools', 'decomp'), os.path.join(HERE, 'tools', 'units.py')]
    stale = regen or not os.path.exists(man) or json.load(open(man, encoding='utf-8')).get('root') != p0.ROOT \
        or json.load(open(man, encoding='utf-8')).get('cflags', '') != cflags
    if not stale:
        t = os.path.getmtime(man)
        stale = newest(src[:2]) > t or os.path.getmtime(src[2]) > t
    if stale:
        r = subprocess.run([sys.executable, '-I', os.path.join(HERE, 'tools', 'units.py'), '--out', units_dir,
                            '--cflags', cflags], capture_output=True, text=True)
        if r.returncode: raise SystemExit('units.py failed:\n' + r.stdout[-2000:] + r.stderr[-4000:])
        print(r.stdout.strip())
    return json.load(open(man, encoding='utf-8'))


RT_HAND = os.path.join(HERE, 'tools', 'rt_hand.json')


GEN_INC = []        # --gen-include folders (main sets them): the rewrite's __has_include finds the headers in them


def runtime_transform(man, units_dir, rt_dir, force):
    """(P8, m3/tools/rt_switch.py) the transformed copy of the game C in rt_dir, made again when the C, the units or
    the transform changed: {original path: transformed path} and the gates' conditions"""
    tools = [os.path.join(HERE, 'tools', f) for f in ('rt_switch.py', 'rt_model.py', 'rt_cscan.py', 'rt_transform.py')]
    pc_defs = pc_layer.generic_defines(p0.ROOT)           # (every unit of the generic program gets these: the transform must know them)
    key = dict(root=p0.ROOT, units=os.path.getmtime(os.path.join(units_dir, 'units.json')),
               tools=max(os.path.getmtime(t) for t in tools + [RT_HAND] if os.path.exists(t)),
               decomp=newest([os.path.join(p0.ROOT, 'decomp')]), defines=pc_defs,
               gen=[[d, sorted(os.listdir(d)) if os.path.isdir(d) else None] for d in GEN_INC])
    stamp = os.path.join(rt_dir, 'stamp.json')
    if not force and os.path.exists(stamp) and json.load(open(stamp, encoding='utf-8')) == key:
        d = json.load(open(os.path.join(rt_dir, 'rt_sites.json'), encoding='utf-8'))
        return json.load(open(os.path.join(rt_dir, 'paths.json'), encoding='utf-8')), d['gates'], start_checks(d['sites'])
    hand = json.load(open(RT_HAND, encoding='utf-8')) if os.path.exists(RT_HAND) else {}
    if os.path.isdir(rt_dir): shutil.rmtree(rt_dir)
    paths, gates, sites = rts.transform_build(p0.ROOT, man['units'], rt_dir,
                                              force_variants=[tuple(x) for x in hand.get('variants', [])],
                                              force_ct=hand.get('compile_time', []),
                                              fixed=sorted(hand.get('fixed', {})), defines=pc_defs, gen_dirs=GEN_INC,
                                              strict=True)
    paths = {os.path.normpath(k): v for k, v in paths.items()}
    json.dump(paths, open(os.path.join(rt_dir, 'paths.json'), 'w', encoding='utf-8'), indent=0)
    json.dump(dict(gates=gates, sites=sites), open(os.path.join(rt_dir, 'rt_sites.json'), 'w', encoding='utf-8'), indent=0)
    json.dump(key, open(stamp, 'w', encoding='utf-8'))
    return paths, gates, start_checks(sites)


def start_checks(sites):
    """the dropped `#error` checks of the game C (options.h's value ranges, the conflicts) as [(C condition over the
    flags, message)]: gen_opts writes them into opts.cpp, and the program refuses to start when one holds"""
    out = []
    for s in sites:
        for c in s.get('checks') or []:
            out.append((c['expr'], c['msg'] + ' [options: ' + ', '.join(c['switches']) + ']'))
    return out


def gen_opts(out, preset, gates=None, fixed=None, ids=None, checks=None):
    """sf3_opts.h and opts.cpp from options.h (and the registry headers' two): every switch a runtime flag (s32), with
    options.h's value (or the preset's); (P8) the runtime-switch transform's gates (pc_gate_holds) and its macros"""
    vals = rts.switch_defaults(p0.ROOT)
    t = open(os.path.join(p0.ROOT, 'decomp', 'include', 'options.h'), encoding='utf-8').read()
    first = re.findall(r'^#ifndef OPT_(\w+)', t, re.M)               # options.h's order, then the registry headers'
    names = [n for n in first if n in vals] + sorted(n for n in vals if n not in first)
    bad = sorted(set(preset) - set(names))
    if bad: raise SystemExit(f'the preset names switches options.h does not define: {", ".join(bad)}')
    vals.update(preset)
    h = ['/* generated by m3/build.py from decomp/include/options.h: every switch a runtime flag (OPT(X) reads sf3_opt_X'
         ' under PLATFORM_PC) */'] + [f'extern int sf3_opt_{n};' for n in names]
    # (P8, m3/tools/rt_transform.py) a gated ORIG() function or DATA_AT() data, and the stop for a combination of
    # conditions the transform did not expect
    h += ['#define ORIG_G(addr, g) __attribute__((section(".orig." #addr ".g" #g), noinline, used))',
          '#define ORIG_KEPT_G(addr, g) __attribute__((section(".orig." #addr ".g" #g), noinline, used))',
          '#define DATA_AT_G(addr, g) __attribute__((section(".data_at." #addr ".g" #g), used))',
          'void sf3_pc_rt_none(unsigned id);']
    if ids: h += ids[0]                     # (P6) the install's ids (m3/tools/pc_layer.py)
    c = ['// generated by m3/build.py from decomp/include/options.h: the switches as runtime flags, options.h\'s values',
         'struct Sf3Opt { const char *name; int *v; int def; };', 'extern "C" {']
    c += [f'int sf3_opt_{n} = {vals[n]};' for n in names]
    c += ['extern const Sf3Opt sf3_opt_table[] = {'] + [f'    {{"{n}", &sf3_opt_{n}, {vals[n]}}},' for n in names]
    c += ['};', f'extern const int sf3_opt_count = {len(names)};']
    # (P8, p0/src/switches.cpp: --opt, --opts) a switch by name: 1 set, 0 a name the build doesn't have, -1 a switch
    # this build keeps compile-time (m3/tools/rt_hand.json "fixed", or every switch without the transform) at another value
    fx = sorted(fixed if fixed is not None else names)
    c += ['static const char *const sf3_opt_fixed[] = {' + ''.join(f'"{n}", ' for n in fx) + '0};',
          'int sf3_opt_set(const char *name, int v) {',
          '    for (int i = 0; i < sf3_opt_count; i++)',
          '        if (!__builtin_strcmp(sf3_opt_table[i].name, name)) {',
          '            for (int k = 0; sf3_opt_fixed[k]; k++)',
          '                if (!__builtin_strcmp(sf3_opt_fixed[k], name) && v != sf3_opt_table[i].def) return -1;',
          '            *sf3_opt_table[i].v = v; return 1;', '        }',
          '    return 0;', '}']
    # (launcher, 9 Dec 2026; p0/src/switches.cpp --list-switches) each switch's class (m3/tools/rt_classes.json; one not
    # listed is New game, as rt_switch.py classes says) and whether this build keeps it fixed
    cls = json.load(open(os.path.join(HERE, 'tools', 'rt_classes.json'), encoding='utf-8'))['classes']
    c += ['extern const char *const sf3_opt_class[] = {' + ''.join(f'"{(cls.get(n) or ["New game"])[0]}", ' for n in names) + '0};',
          'int sf3_opt_is_fixed(const char *name) {',
          '    for (int k = 0; sf3_opt_fixed[k]; k++) if (!__builtin_strcmp(sf3_opt_fixed[k], name)) return 1;',
          '    return 0;', '}']
    # (P8) the gates: whether gate g's condition on the switches holds now (1-based; 0 always holds)
    # (rtgate, 4 Dec 2026) the game C's dropped `#error` checks (value ranges, conflicts): the message of the first that
    # holds, else 0; p0/src/main.cpp refuses to start on it, once the switches are set
    c += ['const char *sf3_opt_conflict(void) {']
    c += [f'    if ({e}) return {json.dumps(m)};' for e, m in checks or []]
    c += ['    return 0;', '}']
    # (optimp, 8 Dec 2026) options.h's implications (m3/tools/rt_model.py implications: a switch another brings, or one
    # forced off without the switch it needs), in options.h's order, as its preprocessor applies them after the defaults:
    # p0/src/main.cpp calls this once the switches are set (the install's, --opt, --opts), before sf3_opt_conflict. Every
    # build has it: OPT(X) reads the flags in a --preset or --image build too, whose C took them at compile time
    c += ['void sf3_opt_imply(void) {']
    for b in rts.implications(p0.ROOT, names=names):
        for k, (kw, cond, sets) in enumerate(b['arms']):
            head = 'if' if k == 0 else '} else' if kw == 'else' else '} else if'
            body = ' '.join(f'sf3_opt_{t} = {rts.imply_c(v)};' for t, v in sets)
            c += [f'    {head}' + ('' if kw == 'else' else f' ({rts.imply_c(cond)})') + f' {{    // options.h {b["line"]}',
                  f'        {body}']
        c += ['    }']
    c += ['}']
    c += ['int pc_gate_holds(int g) {', '    switch (g) {']
    c += [f'    case {k + 1}: return {e};' for k, e in enumerate(gates or [])]
    c += ['    default: return 1;', '    }', '}']
    c += ids[1] if ids else ['int sf3_pc_id_set(const char *name, int v) { (void)name; (void)v; return 0; }']
    c += ['}']
    open(os.path.join(out, 'sf3_opts.h'), 'w', newline='\n').write('\n'.join(h) + '\n')
    open(os.path.join(out, 'opts.cpp'), 'w', newline='\n').write('\n'.join(c) + '\n')
    return len(names)


def gen_trv(out, campaign=0):
    """trv.cpp (the translation's engine values, docs/PC_NATIVE.md "The translation's engine values"): sf3_trv[], the array
    decomp/include/transl_values.h's TRV(ID) reads under PLATFORM_PC, with the originals' values (TRV_DEFAULTS) in the
    order of data/translation/sites.json (TRVI_ order), and the names the install's data files use
    (p0/src/transl_values.cpp). CAMPAIGN is the scenario layer's campaign block (the active bank is its byte 1; 0 without the layer).
    An export without the site list has no values and gets an empty table"""
    sj = os.path.join(p0.ROOT, 'data', 'translation', 'sites.json')
    sites = json.load(open(sj, encoding='utf-8'))['sites'] if os.path.exists(sj) else []
    c = ['// generated by m3/build.py from data/translation/sites.json: the translation engine values (TRV)',
         'extern "C" {', f'extern const int sf3_trv_n = {len(sites)};',
         'int sf3_trv[%d] = {%s};' % (max(1, len(sites)), ', '.join(str(s['default']) for s in sites) or '0'),
         'extern const int sf3_trv_default[%d] = {%s};' % (max(1, len(sites)), ', '.join(str(s['default']) for s in sites) or '0'),
         'extern const char *const sf3_trv_names[] = {%s 0};' % ''.join(f'"{s["id"]}", ' for s in sites),
         f'extern const unsigned sf3_trv_campaign = 0x{campaign:08X}u;      // the layer campaign block (byte 1: the active bank)', '}']
    text = '\n'.join(c) + '\n'
    p = os.path.join(out, 'trv.cpp')
    if not os.path.exists(p) or open(p, encoding='utf-8').read() != text: open(p, 'w', newline='\n').write(text)
    return len(sites)


# (--warn-census) the front end's warnings instead of -Wno-everything; warnings change no IR
WARN_SET = ['-Wall', '-Wextra', '-Wno-unused-parameter', '-Wno-unused-variable', '-Wno-unused-function',
            '-Wno-unused-but-set-variable', '-Wdeprecated-non-prototype', '-Wstrict-prototypes', '-Wimplicit-function-declaration',
            '-Wint-conversion', '-Wincompatible-pointer-types', '-Wincompatible-function-pointer-types', '-Wreturn-type',
            '-Wuninitialized', '-Wsometimes-uninitialized', '-Warray-bounds', '-Wshift-count-overflow', '-Wshift-count-negative',
            '-Wconstant-conversion', '-Wunsequenced', '-Wparentheses', '-Wformat', '-Wsign-compare', '-Wtautological-compare',
            '-Wimplicit-fallthrough',
            # clang makes these errors once they are named (-Wno-everything had silenced them); the IR must stay the same
            '-Wno-error=implicit-function-declaration', '-Wno-error=int-conversion', '-Wno-error=incompatible-pointer-types',
            '-Wno-error=incompatible-function-pointer-types']


def run(cmd, **kw):
    r = subprocess.run(cmd, capture_output=True, text=True, **kw)
    return r.returncode, (r.stdout + r.stderr)


def first_error(text):
    for ln in text.splitlines():
        if 'error' in ln.lower():
            m = re.match(r'^(.*?):(\d+):\d+: error: (.*)$', ln.strip())      # the file and line first (a front end's report)
            return (f'{os.path.basename(m.group(1))}:{m.group(2)}: {m.group(3)}' if m else re.sub(r'^.*?error: ', '', ln).strip())[:300]
    return text.strip()[-300:]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--out', default=os.path.join(p0.WORK, 'pc_p1', 'build'))
    ap.add_argument('--units', default='all')
    ap.add_argument('--clean', action='store_true')
    ap.add_argument('--regen', action='store_true')
    ap.add_argument('--keep-going', action='store_true')
    ap.add_argument('--jobs', type=int, default=os.cpu_count() or 8)
    ap.add_argument('-g', dest='debug', action='store_true')
    ap.add_argument('--mem-checks', action='store_true', help='(CR1 6a, 6b) a TEST program: the platform\'s memory accessors '
                    'stop on an unmapped MB or a 2- or 4-byte access across a 1 MB edge into another range (p0/src/sat.h); never '
                    'for a release')
    ap.add_argument('--relink', action='store_true', help="the platform layer only, linked with the last build's units")
    ap.add_argument('--units-dir', help='the units and their tables (default Work/pc_p1/units)')
    ap.add_argument('--preset', help='the switches on (decomp/presets/<NAME>.txt or a file): compiled in as the Saturn '
                    'build does (-DOPT_X=N), and the runtime flags\' values')
    ap.add_argument('--stop-after', choices=['front', 'objects'], help='compile only, no link: stop after the IR front end (step 3) or '
                    'after the objects (step 6); exit 1 when a unit failed (tools/pc_check.py)')
    ap.add_argument('--image', help='a built image\'s units (m3/tools/image_units.py\'s folder): the program for that image')
    ap.add_argument('--no-rt', action='store_true', help='(P8) the switch sites compiled as options.h sets them, without '
                    'the runtime-switch transform (--preset and --image never use it)')
    ap.add_argument('--gen-include', action='append', default=[], metavar='DIR', help='repeatable: a folder of generated headers '
                    '(weapon_colours_gen.h, ...) put as -I DIR before the other include folders, for the compiles of the game units '
                    '(game C only, not the platform files); in the order given')
    ap.add_argument('--warn-census', metavar='DIR', help='the front end with a warning set instead of -Wno-everything: the '
                    'compiler output of each unit in DIR/<unit>.txt (tools/warn_census.py counts it); the IR written is the same')
    a = ap.parse_args()
    if a.warn_census: os.makedirs(a.warn_census, exist_ok=True)
    GEN_INC[:] = [os.path.abspath(d) for d in a.gen_include]
    wc_stub = False
    if not (a.stop_after or a.preset or a.image or a.no_rt) and not any(os.path.isfile(os.path.join(d, 'weapon_colours_gen.h')) for d in GEN_INC):
        # (wcpc) the program's weapon colours hook: the arrays at the caps' sizes, zeros; the install's file fills them (p0/src/wcdata.cpp)
        sd = os.path.join(os.path.abspath(a.out), 'gen_wc')
        os.makedirs(sd, exist_ok=True)
        open(os.path.join(sd, 'weapon_colours_gen.h'), 'w', newline=chr(10)).write(wcdata.stub_header())
        GEN_INC.append(sd)
        wc_stub = True
    t0 = time.time()
    out = a.out
    if a.clean and os.path.exists(out): shutil.rmtree(out)
    for d in ('obj', 'src', 'll'): os.makedirs(os.path.join(out, d), exist_ok=True)
    env = dict(os.environ)
    tmp = os.path.join(p0.WORK, 'tmp', 'pcp1')
    os.makedirs(tmp, exist_ok=True)
    env.update(TMP=tmp, TEMP=tmp, TMPDIR=tmp)
    g = ['-g'] if a.debug else []
    if a.relink:
        if not os.path.exists(os.path.join(out, 'link.rsp')): raise SystemExit(f'--relink: no earlier build in {out}')
        return link(a, out, env, g, time.time(), None, 0)
    image = None
    if a.image:                                   # (P6) the units of a built image, each with its own flags
        units_dir = os.path.abspath(a.image)
        man = json.load(open(os.path.join(units_dir, 'units.json'), encoding='utf-8'))
        image = json.load(open(os.path.join(units_dir, 'image.json'), encoding='utf-8'))
        preset, opt_flags = {k: int(v) for k, v in image['switch_values'].items()}, []
    else:
        preset = preset_values(a.preset)
        # (a builder define the generic program takes as a switch, rt_model.BUILDER_SWITCHES: BANK_SYNC, by its own name)
        opt_flags = [f'-D{"" if k in rts.BUILDER_SWITCHES else "OPT_"}{k}={v}' for k, v in sorted(preset.items())]
        units_dir = (a.units_dir or UNITS_DIR) + ('_' + os.path.splitext(os.path.basename(a.preset))[0] if a.preset else '')
        man = gen_units(a.regen, units_dir, ' '.join(opt_flags))
    # (P8) the runtime-switch transform of the build's copy of the C: every switch site it can follow the runtime flags
    rt_map, gates, fixed, checks = None, [], None, []
    if not (a.no_rt or a.preset or a.image):
        rt_map, gates, checks = runtime_transform(man, units_dir, os.path.join(out, 'rt'), a.regen)
        fixed = sorted(json.load(open(RT_HAND, encoding='utf-8')).get('fixed', {})) if os.path.exists(RT_HAND) else []
    t_units = time.time() - t0
    # (P6) the generic program: the scenario layer a unit of it, the install's ids runtime values (m3/tools/pc_layer.py)
    generic = rt_map is not None
    if generic:                                     # (the units' own C: source below) the headers' #if on install ids
        hd = os.path.join(p0.ROOT, 'decomp', 'include')
        bad = [f'{f}: {ln}' for f in sorted(os.listdir(hd)) if f.endswith('.h')
               for ln in pc_layer.id_ifs(open(os.path.join(hd, f), encoding='utf-8', errors='replace').read())]
        if bad: raise SystemExit(f'#if on an install id without PLATFORM_PC (reads 0 on PC): {bad}')
    nopt = gen_opts(out, preset, gates, fixed, pc_layer.opts_lines(p0.ROOT) if generic else None, checks)
    allu_index = {u['name']: k for k, u in enumerate(man['units'])}
    pc_defs = pc_layer.generic_defines(p0.ROOT) if generic else []
    gen_inc = os.path.join(out, 'gen_inc')
    allu = man['units']
    index = {u['name']: k for k, u in enumerate(allu)}             # a unit's PC function block follows its index
    want = BOOT if a.units == 'boot' else None if a.units == 'all' else a.units.split(',')
    units = [u for u in allu if 'src' in u and (want is None or u['name'] in want or (generic and u['name'] == 'ov_banks'))]
    res = {u['name']: dict(kind=u['kind'], step='', error=u.get('status')) for u in allu if 'src' not in u}
    prelude = os.path.join(REPO, 'p0', 'src', 'prelude.h')
    opts_h = os.path.join(out, 'sf3_opts.h')

    dec = os.path.normpath(os.path.join(p0.ROOT, 'decomp'))

    def mapped(p):
        """(P8) a source or include folder of the game C: its transformed copy"""
        if rt_map is None: return p
        q = os.path.normpath(p)
        if q in rt_map: return rt_map[q]
        if q == dec or q.startswith(dec + os.sep): return os.path.join(out, 'rt', 'decomp', os.path.relpath(q, dec))
        return p

    def source(u):
        """the unit's C, with P0's change to a copy where it applies (the SH return register in 1ST's clobber list)"""
        src = mapped(u['src'])
        if generic:
            bad = pc_layer.id_ifs(open(src, encoding='utf-8').read())
            if bad: raise SystemExit(f'{os.path.basename(src)}: #if on an install id without PLATFORM_PC (reads 0 on PC): {bad}')
        for f, old, new, why in p0.PREP + (pc_layer.PREP if generic else []):
            if os.path.basename(src) == f:
                s = open(src, encoding='utf-8').read()
                if old not in s: raise SystemExit(f'{f}: the text to change ({why}) is not there any more')
                src = os.path.join(out, 'src', f)
                open(src, 'w', encoding='utf-8', newline='\n').write(s.replace(old, new))
        return src

    def front(u):
        ll = os.path.join(out, 'll', u['name'] + '.ll')
        inc = [x for d in u['includes'] for x in ('-I', mapped(d))]
        # (P8) an overlay's own switch (-DOPT_X=1, units.py) is the runtime flag's in the transformed copy
        defs = [d for d in u.get('defines', []) if not (rt_map is not None and d.startswith('-DOPT_'))]
        inc = (['-I', gen_inc] if generic else []) + inc            # (P6) the generic program's banks_map.h first
        inc = [x for d in GEN_INC for x in ('-I', d)] + inc   # --gen-include: generated headers before all
        cflags = p0.GAME_CFLAGS if not a.warn_census else [f for f in p0.GAME_CFLAGS if f != '-Wno-everything'] + WARN_SET
        rc, txt = run([p0.CC, *cflags, *g, '-DPLATFORM_PC', *opt_flags, *pc_defs, *defs, '-include', prelude,
                       '-include', opts_h, *inc, '-S', '-emit-llvm', source(u), '-o', ll], env=env)
        if a.warn_census: open(os.path.join(a.warn_census, u['name'] + '.txt'), 'w', encoding='utf-8', newline=chr(10)).write(txt)
        if rc: open(os.path.join(out, 'll', u['name'] + '.err'), 'w', encoding='utf-8').write(txt)
        return u['name'], ll if rc == 0 else None, txt

    # 3. IR
    t1 = time.time()
    lls = {}
    # (P6) the generic program's scenario layer first: its entry points' PC addresses and its campaign block's place in
    # the PC data region (its first block) are the banks_map.h every other unit is compiled with
    bases, at, layer_syms = {}, DATA_REGION, {}
    lay_u = next((u for u in units if u['name'] == 'ov_banks'), None) if generic else None
    if lay_u:
        name, ll, txt = front(lay_u)
        if not ll: raise SystemExit(f'ov_banks (the scenario layer): {first_error(txt)}')
        lls[name] = ll
        pc_layer.expand_aliases(ll)      # (the absent bank ports are aliases of one trap since 30 Nov 2026)
        lines = open(ll, encoding='utf-8').read().split('\n')
        n = ir.data_size(lines)
        bases[name], at = DATA_REGION, (DATA_REGION + n + 0xFFF) & ~0xFFF
        layout, layer_syms = pc_layer.layer_map(ir.Module, lines, DATA_REGION, PCFN_REGION + PCFN_STEP * index[name],
                                                p0.ROOT, gen_inc)
        lp = os.path.join(out, 'll', 'ov_banks.layout.json')
        json.dump(layout, open(lp, 'w', encoding='utf-8'), indent=0)
        lay_u['layout'] = lp
    elif generic:
        raise SystemExit("the generic program needs the scenario layer's unit (ov_banks): not in this build's units")
    ntrv = gen_trv(out, layer_syms.get('bank_campaign', 0))      # (the translation's engine values: sf3_trv[])
    for u in units:                              # (P6) the overlays' entries at their bases (pc_layer.OVERLAY_ENTRIES)
        if generic and u['name'] in pc_layer.OVERLAY_ENTRIES and not u.get('layout'):
            fn, at_ = pc_layer.OVERLAY_ENTRIES[u['name']]
            lp = os.path.join(out, 'll', u['name'] + '.layout.json')
            json.dump(dict(fn_at={fn: at_}), open(lp, 'w', encoding='utf-8'), indent=0)
            u['layout'] = lp
    with concurrent.futures.ThreadPoolExecutor(a.jobs) as ex:
        for name, ll, txt in ex.map(front, [u for u in units if u is not lay_u]):
            if ll: lls[name] = ll
            else: res[name] = dict(kind=allu[index[name]]['kind'], step='front end', error=first_error(txt))
    t_fe = time.time() - t1
    if a.stop_after == 'front':                  # (tools/pc_check.py) the transform and the front end are the check
        for u in units: res.setdefault(u['name'], dict(kind=u['kind'], step='front end', error=None))
        for u in units:
            if u['name'] in lls: res[u['name']] = dict(kind=u['kind'], step='front end', error=None)
        json.dump(res, open(os.path.join(out, 'results.json'), 'w', encoding='utf-8'), indent=1)
        bad = [u['name'] for u in units if res[u['name']]['error']]
        print(f'{len(units)} units: {len(units) - len(bad)} compiled, {len(bad)} failed (units {t_units:.0f} s, IR {t_fe:.0f} s)')
        return 1 if bad else 0
    # (SG5) item 6's PC-only function with no ORIG() address, sgl_slave_resume (1st_sgl7.c): nothing in the game C takes its
    # address, so it would be dropped; the unit's layout gives it a fixed PC address (ir_m3's pcfn_at), which the registry's
    # pc_dsyms hands the platform (p0/src/sglnative.cpp)
    sg5_fn = {}
    u1 = next((u for u in units if u['name'] == 's3_1st' and u['name'] in lls), None)
    if u1 and re.search(r'^define .*@sgl_slave_resume\(', open(lls['s3_1st'], encoding='utf-8').read(), re.M):
        lay1 = json.load(open(u1['layout'], encoding='utf-8')) if u1.get('layout') else {}
        sg5_fn['sgl_slave_resume'] = PCFN_REGION + PCFN_STEP * index['s3_1st'] + 0xF000
        lay1.setdefault('pcfn_at', {}).update(sg5_fn)
        lp1 = os.path.join(out, 'll', 's3_1st.layout.json')
        json.dump(lay1, open(lp1, 'w', encoding='utf-8'), indent=0)
        u1['layout'] = lp1
    # 4. data places
    for u in units:
        if u['name'] not in lls or u['name'] in bases: continue
        try:
            n = ir.data_size(open(lls[u['name']], encoding='utf-8').read().split('\n'))
        except (ValueError, KeyError, IndexError) as e:
            res[u['name']] = dict(kind=u['kind'], step='data', error=f'the data\'s layout: {e}')
            del lls[u['name']]; continue
        if n:
            bases[u['name']] = at
            at = (at + n + 0xFFF) & ~0xFFF
    if at > BLOCK_AREA:           # (the overlay data blocks start there, m3/tools/units.py: the region must end below them)
        raise SystemExit(f'the PC data region is full: it ends at 0x{at:08X}, past the overlay block area '
                         f'(0x{BLOCK_AREA:08X}): {(at - BLOCK_AREA + 1023) >> 10} KB too much')

    # 5-6. rewrite and objects
    def back(u):
        name = u['name']
        m3 = os.path.join(out, 'll', name + '.m3.ll')
        o = os.path.join(out, 'obj', name + '.o')
        cmd = [sys.executable, '-I', os.path.join(HERE, 'tools', 'ir_m3.py'), lls[name], m3, '--module', name,
               '--pcfn-base', hex(PCFN_REGION + PCFN_STEP * index[name]),
               '--pcfn-end', hex(PCFN_REGION + PCFN_STEP * index[name] + (pc_layer.STUB_OFFSET if name == 'ov_banks' else PCFN_STEP)),
               '--stats']
        if name == 's3_1st' or (name == 's3_x014' and wc_stub): cmd += ['--dsyms', os.path.join(out, 'll', name + '.dsyms.json')]   # (SG5: pc_dsym; wcpc: X014's tables)
        if u.get('syms'): cmd += ['--syms', u['syms']]
        if name in bases: cmd += ['--data-base', hex(bases[name])]
        if len(u.get('bss_syms') or []) == 2 and not u.get('data_linked'): cmd += ['--bss-syms', ','.join(u['bss_syms'])]
        if u.get('layout'): cmd += ['--layout', u['layout']]
        rc, txt = run(cmd, env=env)
        if rc: return name, None, 'rewrite', first_error(txt), ''
        stats = txt.strip()
        rc, txt = run([*CC64, '-O0' if a.debug else '-O2', *g, '-Wno-everything', '-c', m3, '-o', o], env=env)
        if rc: return name, None, 'x86-64 compile', first_error(txt), stats
        return name, o, 'object', None, stats

    t2 = time.time()
    objs, stats = [], []
    with concurrent.futures.ThreadPoolExecutor(a.jobs) as ex:
        for name, o, step, err, st in ex.map(back, [u for u in units if u['name'] in lls]):
            res[name] = dict(kind=allu[index[name]]['kind'], step=step, error=err)
            if st: stats.append(st)
            if o: objs.append((name, o))
    t_back = time.time() - t2
    bad = [n for n in (u['name'] for u in units) if res[n]['error']]
    json.dump(res, open(os.path.join(out, 'results.json'), 'w', encoding='utf-8'), indent=1)
    json.dump({u['name']: dict(syms=u.get('syms'), bss_syms=u.get('bss_syms'), data_at=bases.get(u['name'])) for u in units},
              open(os.path.join(out, 'units_used.json'), 'w', encoding='utf-8'), indent=0)
    info = dict(units_dir=units_dir, preset=a.preset, image=image and image.get('image'), sound=image and image.get('sound'),
                rt=rt_map is not None, root=p0.ROOT, units=a.units,
                debug=a.debug, seconds_units=round(t_units), seconds_ir=round(t_fe), seconds_back=round(t_back))
    json.dump(info, open(os.path.join(out, 'build_info.json'), 'w', encoding='utf-8'), indent=1)
    open(os.path.join(out, 'ir_stats.txt'), 'w', encoding='utf-8', newline='\n').write('\n'.join(sorted(stats)) + '\n')
    print(f'{len(units)} units: {len(objs)} objects, {len(bad)} failed'
          f' (units {t_units:.0f} s, IR {t_fe:.0f} s, rewrite and objects {t_back:.0f} s)')
    for n in bad[:30]: print(f'  {n}: {res[n]["step"]}: {res[n]["error"]}')
    if a.stop_after == 'objects': return 1 if bad else 0
    if bad and not a.keep_going: raise SystemExit(f'{len(bad)} units failed (results.json); --keep-going links the rest')
    # 7. the unit registry and the link
    okn = {n for n, _ in objs}
    reg = ['// generated by m3/build.py: every unit linked into the program (p0/src/dispatch.cpp)', '#include "units.h"',
           'extern "C" {']
    rows = []
    if any(u.get('no_patches') for u in allu): reg += ['static const int pc_no_patch_n = 0;']
    for u in allu:
        n = u['name']
        if n not in okn: continue
        reg += [f'extern const PcDispEnt pc_disp_{n}[]; extern const int pc_disp_{n}_n;',
                f'extern const PcGateEnt pc_gate_{n}[]; extern const int pc_gate_{n}_n;',
                f'extern const PcDispEnt pc_pcfn_{n}[]; extern const int pc_pcfn_{n}_n;',
                f'extern const unsigned char pc_data_{n}[]; extern const unsigned pc_data_{n}_n; extern const unsigned pc_data_{n}_at;',
                f'extern const PcPatch pc_patch_{n}[]; extern const int pc_patch_{n}_n;']
        # (an image's units: the unit's own file, then each other file of the image that holds the same code, as a row
        # of its own; their DATA_AT bytes are in the files already)
        pn = 'pc_no_patch_n' if u.get('no_patches') else f'pc_patch_{n}_n'
        for k, (fn, off, size, crc) in enumerate([(u.get('file'), u.get('offset', 0), u.get('size', 0), u.get('crc', 0))]
                                                 + [tuple(x) for x in u.get('files') or []]):
            f = '"%s"' % fn if fn else '0'
            rows.append(f'    {{"{n if not k else n + "@" + fn}", "{u["kind"]}", "{u["disc"]}", {f}, 0x{off:X}u, 0x{size:X}u, '
                        f'0x{crc:08X}u, 0x{u.get("base") or 0:08X}u, '
                        f'pc_disp_{n}, &pc_disp_{n}_n, pc_pcfn_{n}, &pc_pcfn_{n}_n, pc_data_{n}, &pc_data_{n}_n, &pc_data_{n}_at, '
                        f'pc_patch_{n}, &{pn}, pc_gate_{n}, &pc_gate_{n}_n}},')
    reg += ['extern const PcUnit pc_units[] = {'] + rows + ['};', f'extern const int pc_units_n = {len(rows)};']
    # (P6) the image this program is for, and where its 1ST has the functions the platform names (none: the original)
    rm = sorted((image or {}).get('first_remap') or [])
    al = sorted((image or {}).get('aliases') or []) or pc_layer.aliases(layer_syms)   # (P6: SF3X's addresses -> the layer)
    pairs = lambda ps: ', '.join(f'{{0x{o:08X}u, 0x{n:08X}u}}' for o, n in ps) if ps else '{0, 0}'
    reg += [f'extern const char pc_image_name[] = "{((image or {}).get("image") or "").replace(chr(92), "/")}";',
            'extern const unsigned pc_image_remap[][2] = {' + pairs(rm) + '};', f'extern const int pc_image_remap_n = {len(rm)};',
            'extern const unsigned pc_image_alias[][2] = {' + pairs(al) + '};', f'extern const int pc_image_alias_n = {len(al)};']
    # (SG5) the addresses of 1ST's C-defined variables the platform sets or reads (sgl_pc_record ...): p0/src/dispatch.cpp pc_dsym
    ds = {}
    dj = os.path.join(out, 'll', 's3_1st.dsyms.json')
    if 's3_1st' in okn and os.path.exists(dj):
        allds = json.load(open(dj, encoding='utf-8'))
        ds = {k: allds[k] for k in DSYMS if k in allds}
        ds.update(sg5_fn)
    dj = os.path.join(out, 'll', 's3_x014.dsyms.json')
    if wc_stub and 's3_x014' in okn and os.path.exists(dj):       # (wcpc) the weapon colours tables' addresses, and the caps the file must hold
        allds = json.load(open(dj, encoding='utf-8'))
        ds.update({k: allds[k] for k in WC_DSYMS if k in allds})
    caps = wcdata.caps_list() if wcdata.symbols_complete(ds) else []
    reg += [f'extern const unsigned pc_wc_caps[] = {{{", ".join(str(c) for c in caps) or "0"}}};', f'extern const int pc_wc_caps_n = {len(caps)};']
    reg += ['extern const PcDsym pc_dsyms[] = {' + (', '.join(f'{{"{k}", 0x{v:08X}u}}' for k, v in sorted(ds.items())) or '{0, 0}') + '};',
            f'extern const int pc_dsyms_n = {len(ds)};']
    blk = sorted((k, v) for u in allu if u['name'] in okn for k, v in (u.get('data_blocks') or {}).items())
    reg += ['extern const PcBlock pc_blocks[] = {' + (', '.join(f'{{"{k}", 0x{v:08X}u}}' for k, v in blk) or '{0, 0}') + '};',
            f'extern const int pc_blocks_n = {len(blk)};', '}']
    open(os.path.join(out, 'units_reg.cpp'), 'w', newline='\n').write('\n'.join(reg) + '\n')
    rsp = os.path.join(out, 'link.rsp')
    open(rsp, 'w', newline='\n').write('\n'.join('"%s"' % o.replace('\\', '/') for _, o in objs) + '\n')
    link(a, out, env, g, t0, info, nopt, len(objs))


def frontend_gen(out):
    """DIR/gen for the window (runtime/app): the GPU renderer's shaders (runtime/video/gpu/build.py's step: DXC to DXIL
    and SPIR-V, embedded; done again only when a shader changed) and runtime/app/defaults' files as C strings"""
    spec = importlib.util.spec_from_file_location('gpubuild', os.path.join(REPO, 'runtime', 'video', 'gpu', 'build.py'))
    gpub = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gpub)
    gen = os.path.join(out, 'gen')
    os.makedirs(gen, exist_ok=True)
    sh = os.path.join(gen, 'shaders_gen.h')
    sdir = os.path.join(REPO, 'runtime', 'video', 'gpu', 'shaders')
    newest_shader = max(os.path.getmtime(os.path.join(sdir, f)) for f in os.listdir(sdir))
    if not os.path.exists(sh) or os.path.getmtime(sh) < max(newest_shader, os.path.getmtime(gpub.__file__)):
        gpub.compile_shaders(gen)
    lines = ['// generated by m3/build.py from runtime/app/defaults: the default settings files', '#pragma once']
    ddir = os.path.join(REPO, 'runtime', 'app', 'defaults')
    for f in sorted(os.listdir(ddir)):
        text = open(os.path.join(ddir, f), encoding='utf-8').read()
        body = '\n'.join('    "' + ln.replace('\\', '\\\\').replace('"', '\\"') + '\\n"' for ln in text.splitlines())
        lines.append(f'static const char def_{os.path.splitext(f)[0]}_ini[] =\n{body};')
    open(os.path.join(gen, 'app_defaults_gen.h'), 'w', newline='\n').write('\n'.join(lines) + '\n')
    # (11 Dec 2026) the Escape menu's switches (Live and On load) with their names, pages and value names from the SF3Sync
    # catalog (m3/tools/menu_switches.py); an export without the Builder's catalog gives an empty table (the menu's Game
    # pages then list the switches by their own names)
    sys.path.insert(0, os.path.join(HERE, 'tools'))
    try:
        import menu_switches
        try:
            menu_switches.write(p0.ROOT, os.path.join(gen, 'menu_switches_gen.h'))
        except Exception as e:                       # (the catalog is the Builder's: a broken one must not stop a build)
            print(f'menu switches: no names from the catalog ({e}); the menu shows the switch names')
            open(os.path.join(gen, 'menu_switches_gen.h'), 'w', newline='\n').write(menu_switches.header([]))
    finally:
        sys.path.pop(0)
    return gen, gpub


def link(a, out, env, g, t0, info, nopt, nunits=None):
    """the platform layer (p0/src, m3/src/memmap.cpp, the SH-2 interpreter, the build's registry and switches), the
    window (runtime/app with the GPU renderer, runtime/video/gpu, and the CPU reference's snapshot and PNG code; SDL3),
    the sound (runtime/audio: the SCSP model, SDL3's audio, the 68000 driver's C built natively into DIR/drv) and the
    link with the units' objects listed in DIR/link.rsp"""
    t3 = time.time()
    # (CR1 items 6a, 6b) --mem-checks: a test program, the platform's memory accessors checked (p0/src/sat.h mem_check); the
    # platform layer's files only (the units don't use them)
    mc = ['-DSF3PC_MEM_CHECKS'] if getattr(a, 'mem_checks', False) else []
    # (2 Dec 2026, bankguard) the bank files' head this program reads, from the export its units were built from (a relink:
    # the last build's; p0/src/cdfile.cpp bank_guard, docs/PC_NATIVE.md section 30)
    broot = (info or {}).get('root')
    if not broot and os.path.isfile(os.path.join(out, 'build_info.json')):
        broot = json.load(open(os.path.join(out, 'build_info.json'), encoding='utf-8')).get('root')
    broot = broot if broot and os.path.isdir(broot) else p0.ROOT
    bf = pc_layer.bank_format_cpp(broot)
    bfp = os.path.join(out, 'bankfmt.cpp')
    if not os.path.exists(bfp) or open(bfp, encoding='utf-8').read() != bf: open(bfp, 'w', newline='\n').write(bf)
    bh, bdt = pc_layer.bank_head(broot)
    print(f'bank files\' head: {bh} bytes, directory table {"at +%d" % bdt if bdt is not None else "none"} ({broot})')
    sh2 = os.path.join(REPO, 'runtime', 'sh2')
    tests = os.path.join(REPO, 'tests', 'pc_funcdiff')       # test entries linked into the program (--funcdiff)
    aud = os.path.join(REPO, 'runtime', 'audio')
    plat = [os.path.join(REPO, 'p0', 'src', f) for f in sorted(os.listdir(os.path.join(REPO, 'p0', 'src')))
            if f.endswith('.cpp') and f != 'memmap.cpp'] + [os.path.join(HERE, 'src', 'memmap.cpp'),
                                                            os.path.join(sh2, 'sh2.cpp'),
                                                            os.path.join(REPO, 'runtime', 'video', 'scene', 'scene_exact.cpp'),
                                                            os.path.join(REPO, 'runtime', 'video', 'enhanced', 'enhanced.cpp'),
                                                            os.path.join(REPO, 'runtime', 'video', 'enhanced', 'e2.cpp'),
                                                            os.path.join(REPO, 'runtime', 'video', 'enhanced', 'interp.cpp'),
                                                            os.path.join(REPO, 'runtime', 'video', 'scene', 'texkey.cpp'),
                                                            *HD_SOURCES,
                                                            os.path.join(out, 'units_reg.cpp'), os.path.join(out, 'opts.cpp'),
                                                            os.path.join(out, 'trv.cpp'), bfp]
    plat += [os.path.join(aud, 'sound.cpp'), os.path.join(aud, 'audio_out.cpp'), os.path.join(aud, 'scsp', 'scsp.cpp'),
             os.path.join(aud, 'scsp', 'scsp_dsp.cpp'), os.path.join(aud, 'drv', 'drv_native.cpp')]
    gen, gpub = frontend_gen(out)
    vid = os.path.join(REPO, 'runtime', 'video')
    fe = [os.path.join(REPO, 'runtime', 'app', f) for f in sorted(os.listdir(os.path.join(REPO, 'runtime', 'app')))
          if f.endswith('.cpp')] + [os.path.join(vid, 'gpu', f) for f in gpub.COMMON] \
        + [os.path.join(vid, 'ref', f) for f in gpub.REF_SOURCES]
    sdl_inc = os.path.join(gpub.SDL, 'include')
    # the renderer's objects are compiled again only when runtime/video or the shaders changed (its embedded shaders
    # make gpu_renderer.cpp slow to compile)
    # (13 Dec 2026, review) and runtime/video/enhanced, whose headers (fpoly.h) the renderer includes
    vid_t = max([os.path.getmtime(os.path.join(d, f)) for d in (os.path.join(vid, 'gpu'), os.path.join(vid, 'ref'), os.path.join(vid, 'enhanced'))
                 if os.path.isdir(d) for f in os.listdir(d) if os.path.isfile(os.path.join(d, f))]
                + [os.path.getmtime(os.path.join(gen, 'shaders_gen.h'))])
    if os.path.isdir(tests): plat += [os.path.join(tests, f) for f in sorted(os.listdir(tests)) if f.endswith('.cpp')]

    vflags = p0.version_flags()

    def plat_obj(f):
        if f in fe:
            o = os.path.join(out, 'obj', 'fe_' + os.path.basename(f)[:-4] + '.o')
            if f.startswith(vid) and os.path.exists(o) and os.path.getmtime(o) > vid_t and not g and not mc: return o
            cmd = [*CXX64, '-O2', *g, *mc, '-std=c++17', '-Wall', '-Wextra', '-Wno-unused-parameter', '-Wno-unused-function',
                   '-I', os.path.join(REPO, 'p0', 'src'), '-I', sdl_inc, '-I', gen, '-c', f, '-o', o]
        else:
            o = os.path.join(out, 'obj', 'plat_' + os.path.basename(f)[:-4] + '.o')
            cmd = [*CXX64, '-O2', *g, *mc, '-std=c++17', '-Wall', '-Wno-unused-function', '-DSF3PC_FRONTEND', *vflags,
                   '-I', os.path.join(REPO, 'p0', 'src'), '-I', sh2, '-I', aud, '-I', os.path.join(aud, 'scsp'),
                   '-I', os.path.join(aud, 'drv'), '-I', sdl_inc, '-c', f, '-o', o]
        rc, txt = run(cmd, env=env)
        if rc: raise SystemExit(f'{f}:\n{txt[-3000:]}')
        if txt.strip(): sys.stdout.write(txt)
        return o
    with concurrent.futures.ThreadPoolExecutor(a.jobs) as ex:
        pobjs = list(ex.map(plat_obj, plat + fe))
    sound = info.get('sound') if info else None             # (an image's driver: its switches, its data's places)
    rt_on = bool(info.get('rt')) if info else False
    if info is None and os.path.isfile(os.path.join(out, 'build_info.json')):      # (--relink: the last build's)
        last = json.load(open(os.path.join(out, 'build_info.json'), encoding='utf-8'))
        sound, rt_on = last.get('sound'), bool(last.get('rt'))
    # the sound driver's C (P8: the transformed copy's, its FIX_SND switches the runtime flags, for the original driver)
    dobjs = build_drv.build(os.path.join(out, 'drv'), jobs=a.jobs, debug=a.debug, env=env, sound=sound,
                            rt=(os.path.join(out, 'rt'), os.path.join(out, 'sf3_opts.h')) if rt_on else None)
    exe = os.path.join(out, 'sf3pc64' + p0.EXE)
    rsp = os.path.join(out, 'link.rsp')
    # (13 Dec 2026, review) the manifest (Windows: the UTF-8 code page, runtime/app/sf3pc64.manifest) as a resource object
    robjs = []
    if p0.T.get('windres'):
        wr = os.path.join(p0.LLVM, p0.T['windres']) if p0.LLVM else p0.T['windres']
        rcf = os.path.join(REPO, 'runtime', 'app', 'sf3pc64.rc')
        ro = os.path.join(out, 'obj', 'sf3pc64_res.o')
        os.makedirs(os.path.dirname(ro), exist_ok=True)
        rc, txt = run([wr, '-I', os.path.dirname(rcf), '-i', rcf, '-o', ro], env=env)
        if rc: raise SystemExit('the manifest resource failed:\n' + txt[-4000:])
        robjs = [ro]
    rc, txt = run([*CXX64, '-o', exe, '@' + rsp, *pobjs, *dobjs, *robjs, *g, os.path.join(gpub.SDL, p0.T['sdl_implib']),
                   *p0.T['link_flags']], env=env)
    if rc: raise SystemExit('link failed:\n' + txt[-4000:])
    shutil.copy2(os.path.join(gpub.SDL, p0.T['sdl_runtime']), out)
    if info is not None:
        info.update(seconds_link=round(time.time() - t3), seconds=round(time.time() - t0))
        json.dump(info, open(os.path.join(out, 'build_info.json'), 'w', encoding='utf-8'), indent=1)
    what = f'{nunits} units, {nopt} switches' if nunits is not None else "relinked with the last build's units"
    print(f'{exe} ({os.path.getsize(exe) // 1024} KB; {what}; platform and link '
          f'{time.time() - t3:.0f} s; total {time.time() - t0:.0f} s)')


if __name__ == '__main__':
    rc = main()                                  # --relink returns the program's path: only an int is an exit code
    sys.exit(rc if isinstance(rc, int) else 0)
