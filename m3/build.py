"""Builds the 64-bit spike (route M3, docs/PC_NATIVE.md section 9): sf3pc64.exe, from the same game C as P0 (1ST, X001, X002, read
from the SF3Sync checkout named by SF3SYNC_ROOT) and the same platform layer (p0/src, with m3/src/memmap.cpp in place
of M2's fixed-address map).

    python -I m3/build.py [--out DIR] [--clean] [-g]

Steps (output in DIR, default Work/pc_m3/build):
1. **Sources.** As p0/build.py (the game's C copied; one clobber-list change in the copy).
2. **IR.** The same clang front end and flags as P0 (i686: ILP32 layouts), P0's prelude.
3. **Rewrite.** m3/tools/ir_m3.py: game pointers become 32-bit Saturn addresses (x86 address space 271), every
   access goes through the base-table helpers with the byte swap, escaping stack slots move to the PC stack, the
   module is retargeted to x86-64 (counts in DIR/ir_stats.txt).
4. **Objects.** x86_64 clang -O2 compiles each rewritten module; clang++ -O2 the platform layer.
5. **Link.** An ordinary 64-bit program: relocatable (ASLR, high-entropy addresses), static C/C++ runtime. No address
   of the process is fixed.
-g keeps debug information (the game C's lines and native locals) for lldb, and compiles the game C at -O0.
"""
import os, sys, shutil, argparse, importlib.util
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
_spec = importlib.util.spec_from_file_location('p0build', os.path.join(REPO, 'p0', 'build.py'))
p0 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(p0)
CC64 = os.path.join(p0.LLVM, 'x86_64-w64-mingw32-clang.exe')
CXX64 = os.path.join(p0.LLVM, 'x86_64-w64-mingw32-clang++.exe')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--out', default=os.path.join(p0.WORK, 'pc_m3', 'build'))
    ap.add_argument('--clean', action='store_true')
    ap.add_argument('-g', dest='debug', action='store_true')
    a = ap.parse_args()
    out = a.out
    if a.clean and os.path.exists(out): shutil.rmtree(out)
    src = os.path.join(out, 'src')
    os.makedirs(src, exist_ok=True); os.makedirs(os.path.join(out, 'obj'), exist_ok=True)
    env = dict(os.environ)
    tmp = os.path.join(p0.WORK, 'tmp', 'pcm3')
    os.makedirs(tmp, exist_ok=True)
    env.update(TMP=tmp, TEMP=tmp, TMPDIR=tmp)
    g = ['-g'] if a.debug else []
    # 1. sources
    for d in (os.path.join(p0.ROOT, 'decomp', 'include'), os.path.join(p0.ROOT, 'decomp', 's3')):
        for f in os.listdir(d):
            if f.endswith('.h') or (d.endswith('s3') and (f.startswith('1st') or f in ('x001.c', 'x002.c'))):
                shutil.copyfile(os.path.join(d, f), os.path.join(src, f))
    for f, old, new, why in p0.PREP:
        p = os.path.join(src, f)
        s = open(p, encoding='utf-8').read()
        if old not in s: raise SystemExit(f'{f}: the text to change ({why}) is not there any more')
        open(p, 'w', encoding='utf-8', newline='\n').write(s.replace(old, new))
    objs, stats = [], []
    prelude = os.path.join(REPO, 'p0', 'src', 'prelude.h')
    for mod, c in p0.MODULES:
        ll = os.path.join(out, 'obj', mod.lower() + '.ll')
        m3 = os.path.join(out, 'obj', mod.lower() + '.m3.ll')
        o = os.path.join(out, 'obj', mod.lower() + '.o')
        # 2. IR (the i686 front end: the game's C as ILP32)
        p0.run([p0.CC, *p0.GAME_CFLAGS, *g, '-include', prelude, '-I', src, '-S', '-emit-llvm', os.path.join(src, c), '-o', ll], env=env)
        # 3. rewrite
        r = p0.run([sys.executable, '-I', os.path.join(HERE, 'tools', 'ir_m3.py'), ll, m3, '--module', mod, '--stats'], env=env)
        stats.append(r.stdout.strip())
        # 4. object (x86-64)
        p0.run([CC64, '-O0' if a.debug else '-O2', *g, '-Wno-everything', '-c', m3, '-o', o], env=env)
        objs.append(o)
    plat = [os.path.join(REPO, 'p0', 'src', f) for f in sorted(os.listdir(os.path.join(REPO, 'p0', 'src')))
            if f.endswith('.cpp') and f != 'memmap.cpp'] + [os.path.join(HERE, 'src', 'memmap.cpp')]
    for f in plat:
        o = os.path.join(out, 'obj', 'plat_' + os.path.basename(f)[:-4] + '.o')
        p0.run([CXX64, '-O2', *g, '-std=c++17', '-Wall', '-Wno-unused-function', '-I', os.path.join(REPO, 'p0', 'src'),
                '-c', f, '-o', o], env=env)
        objs.append(o)
    # 5. link: an ordinary relocatable 64-bit program
    exe = os.path.join(out, 'sf3pc64.exe')
    p0.run([CXX64, '-o', exe, *objs, *g, '-static', '-Wl,--dynamicbase', '-Wl,--high-entropy-va'], env=env)
    open(os.path.join(out, 'ir_stats.txt'), 'w', encoding='utf-8', newline='\n').write('\n'.join(stats) + '\n')
    print('\n'.join(stats))
    print(exe)


if __name__ == '__main__':
    main()
