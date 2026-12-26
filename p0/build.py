"""Builds the native PC version's P0 spike (docs/PC_NATIVE.md): sf3pc.exe, from the game's C (1ST, X001, X002; read from
the SF3Sync checkout named by SF3SYNC_ROOT) and the platform layer in p0/src.

    python -I p0/build.py [--out DIR] [--clean]

Steps (output in DIR, default Work/pc_build):
1. **Sources.** decomp/include and the three modules' C copied to DIR/src. The game's C is used as it is; one change
   is made to the copies, because clang refuses it before any code exists: the register name "pr" in the clobber list
   of 1ST's DSP-interrupt wrapper (0x060103EC; GCC's SH name for the return register).
2. **IR.** clang (i686) writes each module's unoptimised IR (-O2 -Xclang -disable-llvm-passes, -fno-strict-aliasing
   -fwrapv as the Saturn build, p0/src/prelude.h included first).
3. **Rewrite.** p0/tools/ir_be.py: big-endian loads and stores through the register check, calls by address through
   the dispatcher, the status register, the entry probes, the module's dispatch table (the counts in DIR/ir_stats.txt).
4. **Objects.** clang -O2 compiles each rewritten module; clang++ -O2 the platform layer (C++17).
5. **Link.** lld: a 32-bit large-address-aware program with its image at 0x10000000 and no relocation
   (memmap.cpp says why), static C/C++ runtime.
"""
import os, re, sys, shutil, argparse, subprocess
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)                 # SF3PC
# The game's C is not in this repository: SF3SYNC_ROOT names the SF3Sync checkout (the folder holding decomp/).
ROOT = os.path.normpath(os.environ.get('SF3SYNC_ROOT', os.path.join(REPO, '..', 'SF3Sync', 'sf3sync')))
# the project folder holding Work/ and Toolchain/: this repository's parent (any worktree of it sits there), not
# SF3SYNC_ROOT's, which may be a worktree elsewhere (Work/tmp/<name>/wt); SF3_PROJECT overrides
PROJECT = os.path.normpath(os.environ.get('SF3_PROJECT') or os.path.join(REPO, '..'))
WORK = os.environ.get('SF3_WORK', os.path.join(PROJECT, 'Work'))
import importlib.util
_spec = importlib.util.spec_from_file_location('sf3pc_targets', os.path.join(HERE, 'targets.py'))
targets = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(targets)
T = targets.get(PROJECT)                     # the platform table's row (p0/targets.py; SF3PC_TARGET, default windows)
LLVM = T['llvm']
CC = os.path.join(LLVM, T['cc32']) if LLVM else T['cc32']
CXX = os.path.join(LLVM, T['cxx32']) if LLVM else T['cxx32']
CC64 = [os.path.join(LLVM, T['cc64']) if LLVM else T['cc64'], *T['back_args']]     # x86-64 compilers (+ their target arguments)
CXX64 = [os.path.join(LLVM, T['cxx64']) if LLVM else T['cxx64'], *T['back_args']]
EXE = T['exe']
MODULES = [('1ST', '1st.c'), ('X001', 'x001.c'), ('X002', 'x002.c')]
BASES = {'1ST': 0x06004000, 'X001': 0x060F6000, 'X002': 0x0602A000}
GAME_CFLAGS = ['-O2', '-Xclang', '-disable-llvm-passes', '-fno-strict-aliasing', '-fwrapv', '-ffreestanding',
               '-fno-builtin', '-Wno-everything', *T['front_args']]
# changes to the copies only (the sources stay as they are): (file, old, new, why)
PREP = [('1st.c', '::: "memory", "pr");', '::: "memory");', 'the SH return register in a clobber list'),]


def version_flags():
    """-D flags naming this build for the save containers (p0/src/saves.cpp): SF3PC's commit (git describe) and the
    SF3Sync commit the game C came from"""
    def git(d, *a):
        try:
            r = subprocess.run(['git', '-C', d, *a], capture_output=True, text=True, timeout=30)
            return r.stdout.strip() if r.returncode == 0 else ''
        except Exception:
            return ''
    me = git(REPO, 'describe', '--always', '--dirty') or 'unknown'
    # (26 Dec 2026) an export (no .git of its own: a setup's sf3sync_src, a package's) names its commit in tools/builder/COMMIT;
    # git there would find no repository, or one around the export that is not its own
    cf = os.path.join(ROOT, 'tools', 'builder', 'COMMIT')
    sync = ''
    if not os.path.exists(os.path.join(ROOT, '.git')) and os.path.isfile(cf):
        sync = open(cf, encoding='ascii', errors='replace').read().strip()
        if not (len(sync) == 40 and all(c in '0123456789abcdef' for c in sync)): sync = ''
    sync = sync or git(ROOT, 'rev-parse', 'HEAD') or 'unknown'
    return [f'-DSF3PC_VERSION="sf3pc {me}"', f'-DSF3SYNC_COMMIT="{sync}"']


def run(cmd, **kw):
    r = subprocess.run(cmd, capture_output=True, text=True, **kw)
    if r.returncode:
        sys.stderr.write(' '.join(f'"{c}"' if ' ' in c else c for c in cmd) + '\n' + r.stdout + r.stderr)
        raise SystemExit(f'failed: {os.path.basename(cmd[0])}')
    return r


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--out', default=os.path.join(WORK, 'pc_build'))
    ap.add_argument('--clean', action='store_true')
    a = ap.parse_args()
    out = a.out
    if a.clean and os.path.exists(out): shutil.rmtree(out)
    src = os.path.join(out, 'src')
    os.makedirs(src, exist_ok=True); os.makedirs(os.path.join(out, 'obj'), exist_ok=True)
    env = dict(os.environ)
    tmp = os.path.join(WORK, 'tmp', 'pcp0')
    os.makedirs(tmp, exist_ok=True)
    env.update(TMP=tmp, TEMP=tmp, TMPDIR=tmp)
    # 1. sources
    for d in (os.path.join(ROOT, 'decomp', 'include'), os.path.join(ROOT, 'decomp', 's3')):
        for f in os.listdir(d):
            if f.endswith('.h') or (d.endswith('s3') and (f.startswith('1st') or f in ('x001.c', 'x002.c'))):
                shutil.copyfile(os.path.join(d, f), os.path.join(src, f))
    for f, old, new, why in PREP:
        p = os.path.join(src, f)
        s = open(p, encoding='utf-8').read()
        if old not in s: raise SystemExit(f'{f}: the text to change ({why}) is not there any more')
        open(p, 'w', encoding='utf-8', newline='\n').write(s.replace(old, new))
    objs, stats = [], []
    prelude = os.path.join(HERE, 'src', 'prelude.h')
    for mod, c in MODULES:
        ll = os.path.join(out, 'obj', mod.lower() + '.ll')
        be = os.path.join(out, 'obj', mod.lower() + '.be.ll')
        o = os.path.join(out, 'obj', mod.lower() + '.o')
        # 2. IR
        run([CC, *GAME_CFLAGS, '-include', prelude, '-I', src, '-S', '-emit-llvm', os.path.join(src, c), '-o', ll], env=env)
        # 3. rewrite
        r = run([sys.executable, '-I', os.path.join(HERE, 'tools', 'ir_be.py'), ll, be, '--module', mod, '--stats'], env=env)
        stats.append(r.stdout.strip())
        # 4. object
        run([CC, '-O2', '-Wno-everything', '-c', be, '-o', o], env=env)
        objs.append(o)
    # the unit registry dispatch.cpp reads (units.h): the three modules, with no PC functions or data of their own
    reg = ['// generated by p0/build.py: the units linked into the program (p0/src/dispatch.cpp)', '#include "units.h"',
           'extern "C" {', 'static const PcDispEnt none_fn[1] = {}; static const int none_n = 0;',
           'static const unsigned char none_data[1] = {}; static const unsigned none_u = 0;',
           'static const PcPatch none_patch[1] = {};']
    rows = []
    for mod, c in MODULES:
        m = mod.lower()
        reg.append(f'extern const PcDispEnt pc_disp_{m}[]; extern const int pc_disp_{m}_n;')
        rows.append(f'    {{"s3_{m}", "module", "S3", "{mod}.BIN", 0, 0, 0, 0x{BASES[mod]:08X}u, pc_disp_{m}, &pc_disp_{m}_n, '
                    f'none_fn, &none_n, none_data, &none_u, &none_u, none_patch, &none_n}},')
    reg += ['extern const PcUnit pc_units[] = {'] + rows + ['};', f'extern const int pc_units_n = {len(rows)};',
            'extern const char pc_image_name[] = ""; extern const unsigned pc_image_remap[][2] = {{0, 0}};',
            'extern const int pc_image_remap_n = 0; extern const unsigned pc_image_alias[][2] = {{0, 0}};',
            'extern const int pc_image_alias_n = 0;',            # (P6: no built image, m3/build.py --image)
            'int pc_gate_holds(int g) { return 1; }',            # (P8: no gates; the transform is M3's)
            'int sf3_opt_set(const char *, int) { return 0; }', 'const char *sf3_opt_conflict(void) { return 0; }',
            'void sf3_opt_imply(void) {}',                       # (optimp: options.h's implications are M3's opts.cpp)
            'extern const char *const sf3_opt_class[] = {0}; int sf3_opt_is_fixed(const char *) { return 0; }',   # (launcher: --list-switches)
            'int sf3_trv[1] = {0}; extern const int sf3_trv_default[1] = {0}; extern const char *const sf3_trv_names[] = {0};',
            'extern const int sf3_trv_n = 0; extern const unsigned sf3_trv_campaign = 0;',     # (no translation values in P0)
            'int sf3_pc_id_set(const char *, int) { return 0; }',
            'extern const int sf3_pc_bank_head = 0; extern const int sf3_pc_bank_dirtab = -1;',   # (no bank guard: P0 has no installs' banks)
            'extern const PcBlock pc_blocks[] = {{0, 0}}; extern const int pc_blocks_n = 0;',
            'extern const PcDsym pc_dsyms[] = {{0, 0}}; extern const int pc_dsyms_n = 0;', '}']   # (P6: an install's ids are M3's)
    open(os.path.join(out, 'units_reg.cpp'), 'w', newline='\n').write('\n'.join(reg) + '\n')
    sh2 = os.path.join(REPO, 'runtime', 'sh2')              # the SH-2 interpreter (the slave CPU, kept code: P1)
    vflags = version_flags()
    for f in [os.path.join(HERE, 'src', f) for f in sorted(os.listdir(os.path.join(HERE, 'src'))) if f.endswith('.cpp')] \
            + [os.path.join(sh2, 'sh2.cpp'), os.path.join(out, 'units_reg.cpp'),
               os.path.join(REPO, 'runtime', 'video', 'scene', 'scene_exact.cpp'),
               os.path.join(REPO, 'runtime', 'video', 'enhanced', 'enhanced.cpp'),
               os.path.join(REPO, 'runtime', 'video', 'enhanced', 'e2.cpp'),
               os.path.join(REPO, 'runtime', 'video', 'enhanced', 'interp.cpp'),
               os.path.join(REPO, 'runtime', 'video', 'scene', 'texkey.cpp'),
               *[os.path.join(REPO, 'runtime', 'video', 'hd', f) for f in sorted(os.listdir(os.path.join(REPO, 'runtime', 'video', 'hd')))
                 if f.endswith('.cpp')],
               os.path.join(REPO, 'runtime', 'video', 'ref', 'vdp1_ref.cpp'),
               os.path.join(REPO, 'runtime', 'audio', 'sound_standin_only.cpp')]:   # the sound: no native driver in M2
        o = os.path.join(out, 'obj', os.path.basename(f)[:-4] + '.o')
        run([CXX, '-O2', '-std=c++17', '-Wall', '-Wno-unused-function', *vflags, '-I', os.path.join(HERE, 'src'), '-I', sh2,
             '-c', f, '-o', o], env=env)
        objs.append(o)
    # 5. link
    exe = os.path.join(out, 'sf3pc' + EXE)
    run([CXX, '-o', exe, *objs, *T['p0_link_flags']], env=env)
    open(os.path.join(out, 'ir_stats.txt'), 'w', encoding='utf-8', newline='\n').write('\n'.join(stats) + '\n')
    print('\n'.join(stats))
    print(exe)


if __name__ == '__main__':
    main()
