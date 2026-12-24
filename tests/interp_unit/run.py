"""The in-between pictures' sprite pairing and object poses (runtime/video/enhanced/interp.cpp, R9's flicker reports), a SYNTHETIC
unit test with hand-made scene lists:
builds each tests/interp_unit/*_test.cpp with interp.cpp (x86-64) and runs it. No disc and no game state are needed.

    python -I tests/interp_unit/run.py [--out DIR]

Passes (exit 0) when every case of every test passes (the cases: each test file's header).
"""
import os, sys, argparse, subprocess, importlib.util

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
_spec = importlib.util.spec_from_file_location('p0build', os.path.join(REPO, 'p0', 'build.py'))
p0 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(p0)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--out', default=os.path.join(p0.WORK, 'sf3pc', 'interp_unit'))
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    env = dict(os.environ)
    tmp = os.path.join(a.out, 'tmp')
    os.makedirs(tmp, exist_ok=True)
    env.update(TMP=tmp, TEMP=tmp, TMPDIR=tmp)
    cxx = os.path.join(p0.LLVM, 'x86_64-w64-mingw32-clang++.exe') if p0.LLVM else 'x86_64-w64-mingw32-clang++'
    enh = os.path.join(REPO, 'runtime', 'video', 'enhanced')
    failed = []
    for name in sorted(f for f in os.listdir(HERE) if f.endswith('_test.cpp')):
        exe = os.path.join(a.out, name[:-4] + '.exe')
        p0.run([cxx, '-O2', '-std=c++17', '-Wall', '-Wno-unused-function', '-I', enh, os.path.join(HERE, name),
                os.path.join(enh, 'interp.cpp'), '-o', exe, '-static'], env=env)
        print(f'== {name}', flush=True)
        if subprocess.run([exe]).returncode: failed.append(name)
    print('failed: ' + ', '.join(failed) if failed else 'all passed')
    sys.exit(1 if failed else 0)


if __name__ == '__main__':
    main()
