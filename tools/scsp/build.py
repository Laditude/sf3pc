"""Builds the SCSP model's test tools (x86-64, the v1 target) from runtime/audio/scsp and the platform's memory layer
(m3/src/memmap.cpp, p0/src/sat.h): scsp_replay.exe (tools/scsp/scsp_replay.cpp) and scsp_selftest.exe
(tools/scsp/scsp_selftest.cpp, run after building; no game data needed).

    python tools/scsp/build.py [--out DIR] [--no-test]        (default Work/sf3pc/scsp/build)

The pinned llvm-mingw toolchain (SF3PC_LLVM, as p0/build.py and m3/build.py)."""
import os, sys, argparse, subprocess
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import scsp_case as K

LLVM = os.path.normpath(os.environ.get('SF3PC_LLVM', os.path.join(
    K.PROJECT, 'Toolchain', 'llvm-mingw-20261117', 'llvm-mingw-20261117-ucrt-x86_64', 'bin')))
CXX = os.path.join(LLVM, 'x86_64-w64-mingw32-clang++.exe')
MODEL = ['runtime/audio/scsp/scsp.cpp', 'runtime/audio/scsp/scsp_dsp.cpp', 'm3/src/memmap.cpp']
TOOLS = {'scsp_replay.exe': 'tools/scsp/scsp_replay.cpp', 'scsp_selftest.exe': 'tools/scsp/scsp_selftest.cpp',
         'dsp_run.exe': 'tools/scsp/dsp_run.cpp'}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--out', default=os.path.join(K.WORK, 'sf3pc', 'scsp', 'build'))
    ap.add_argument('--no-test', action='store_true')
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    for exe, src in TOOLS.items():
        exe = os.path.join(a.out, exe)
        cmd = [CXX, '-O2', '-g', '-std=c++17', '-Wall', '-Wextra', '-Wno-unused-parameter', '-Wno-unused-function',
               '-I', os.path.join(K.REPO, 'p0', 'src'), '-I', os.path.join(K.REPO, 'runtime', 'audio', 'scsp'),
               *[os.path.join(K.REPO, s) for s in MODEL + [src]], '-static', '-o', exe]
        r = subprocess.run(cmd, capture_output=True, text=True)
        sys.stdout.write(r.stdout + r.stderr)
        if r.returncode: raise SystemExit('build failed')
        print(exe)
    if not a.no_test:
        r = subprocess.run([os.path.join(a.out, 'scsp_selftest.exe')], capture_output=True, text=True)
        sys.stdout.write(r.stdout)
        if r.returncode: raise SystemExit('self-test failed')


if __name__ == '__main__':
    main()
