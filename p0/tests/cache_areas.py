"""The platform layer and the SH-2's cache areas, from the game's side: builds cache_areas.c through the IR rewrite (as
the game's C) with the platform layer and runs cache_areas_main.cpp's checks, for both memory models.

    python -I p0/tests/cache_areas.py [--model m3|m2|both] [--out DIR]

Passes when writes to the purge area (0x40000000-0x5FFFFFFF) and the address array (0x60000000-0x7FFFFFFF) change no
memory and are not reported as unmapped, ordinary stores land, and the data array (0xC0000000) keeps its bytes.
m3: x86-64, m3/src/memmap.cpp, m3/tools/ir_m3.py (v1). m2: i686, p0/src/memmap.cpp, p0/tools/ir_be.py (the cross-check).
"""
import os, re, sys, argparse, subprocess, importlib.util

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
_spec = importlib.util.spec_from_file_location('p0build', os.path.join(REPO, 'p0', 'build.py'))
p0 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(p0)
SRC = os.path.join(REPO, 'p0', 'src')


def build(model, out, env):
    os.makedirs(out, exist_ok=True)
    m3 = model == 'm3'
    cc = os.path.join(p0.LLVM, 'x86_64-w64-mingw32-clang.exe') if m3 else p0.CC
    cxx = os.path.join(p0.LLVM, 'x86_64-w64-mingw32-clang++.exe') if m3 else p0.CXX
    ll, rw, o = (os.path.join(out, 'cache_areas' + x) for x in ('.ll', '.rw.ll', '.o'))
    p0.run([p0.CC, *p0.GAME_CFLAGS, '-include', os.path.join(SRC, 'prelude.h'), '-S', '-emit-llvm',
            os.path.join(HERE, 'cache_areas.c'), '-o', ll], env=env)
    tool = os.path.join(REPO, 'm3', 'tools', 'ir_m3.py') if m3 else os.path.join(REPO, 'p0', 'tools', 'ir_be.py')
    p0.run([sys.executable, '-I', tool, ll, rw, '--module', 'CTEST'], env=env)
    if m3:   # since P1 the rewrite makes every definition internal (units sharing names): the test's own entries out again
        t = open(rw, encoding='utf-8').read()
        t = re.sub(r'^define internal (.*@ct_)', r'define \1', t, flags=re.M)
        open(rw, 'w', encoding='utf-8', newline='\n').write(t)
    p0.run([cc, '-O2', '-Wno-everything', '-c', rw, '-o', o], env=env)
    objs = [o]
    plat = [os.path.join(SRC, f) for f in sorted(os.listdir(SRC)) if f.endswith('.cpp') and f != 'main.cpp'
            and not (m3 and f == 'memmap.cpp')]
    if m3: plat.append(os.path.join(REPO, 'm3', 'src', 'memmap.cpp'))
    sh2 = os.path.join(REPO, 'runtime', 'sh2')                # the SH-2 interpreter (the platform's slave, kept code)
    reg = os.path.join(out, 'units_reg.cpp')                  # dispatch.cpp's unit registry (since P1): none here
    open(reg, 'w', newline='\n').write('#include "units.h"\nextern "C" { extern const PcUnit pc_units[1] = {}; '
                                       'extern const int pc_units_n = 0; extern const char pc_image_name[] = ""; '
                                       'extern const unsigned pc_image_remap[][2] = {{0, 0}}; '
                                       'extern const int pc_image_remap_n = 0; '
                                       'extern const unsigned pc_image_alias[][2] = {{0, 0}}; '
                                       'extern const int pc_image_alias_n = 0; }\n')
    plat += [os.path.join(sh2, 'sh2.cpp'), reg, os.path.join(HERE, 'cache_areas_main.cpp'),
             os.path.join(REPO, 'runtime', 'audio', 'sound_standin_only.cpp')]   # the sound without the native driver
    for f in plat:
        po = os.path.join(out, os.path.basename(os.path.dirname(f)) + '_' + os.path.basename(f)[:-4] + '.o')
        p0.run([cxx, '-O2', '-std=c++17', '-w', '-I', SRC, '-I', sh2, '-c', f, '-o', po], env=env)
        objs.append(po)
    exe = os.path.join(out, 'cache_areas.exe')
    link = ['-static'] if m3 else ['-static', '-Wl,--image-base,0x10000000', '-Wl,--disable-dynamicbase',
                                   '-Wl,--large-address-aware', '-Wl,--stack,0x10000', '-Wl,--heap,0x10000']
    p0.run([cxx, '-o', exe, *objs, *link], env=env)
    return exe


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--model', default='both', choices=('m3', 'm2', 'both'))
    ap.add_argument('--out', default=os.path.join(p0.WORK, 'sf3pc', 'cache_areas'))
    a = ap.parse_args()
    env = dict(os.environ)
    tmp = os.path.join(p0.WORK, 'tmp', 'cache_areas')
    os.makedirs(tmp, exist_ok=True)
    env.update(TMP=tmp, TEMP=tmp, TMPDIR=tmp)
    ok = True
    for model in (('m3', 'm2') if a.model == 'both' else (a.model,)):
        exe = build(model, os.path.join(a.out, model), env)
        r = subprocess.run([exe], capture_output=True, text=True)
        out = (r.stdout + r.stderr).strip()
        unmapped = [ln for ln in out.split('\n') if 'unmapped' in ln]
        passed = r.returncode == 0 and not unmapped
        ok = ok and passed
        print(f"{model}: {'pass' if passed else 'FAIL'} (exit {r.returncode})")
        for ln in out.split('\n'): print('   ', ln)
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
