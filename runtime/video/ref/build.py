"""Builds the CPU reference renderer's replay tool (vdpreplay.exe, x86-64) with the project's llvm-mingw clang.

    python -I runtime/video/ref/build.py [--out DIR] [-g]

DIR defaults to Work/sf3pc/vdp_ref/bin. The renderer itself (vdp1_ref, vdp2_ref, vdp_snapshot) is plain C++17 with no
platform dependencies, so the runtime's own build compiles the same files.
"""
import os, sys, argparse, subprocess
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.normpath(os.path.join(HERE, '..', '..', '..'))
PROJECT = os.path.normpath(os.path.join(REPO, '..'))
WORK = os.environ.get('SF3_WORK', os.path.join(PROJECT, 'Work'))
LLVM = os.path.normpath(os.environ.get('SF3PC_LLVM', os.path.join(
    PROJECT, 'Toolchain', 'llvm-mingw-20261117', 'llvm-mingw-20261117-ucrt-x86_64', 'bin')))
CXX = os.path.join(LLVM, 'x86_64-w64-mingw32-clang++.exe')
SOURCES = ['vdp_snapshot.cpp', 'vdp1_ref.cpp', 'vdp2_ref.cpp', 'png_write.cpp', 'replay.cpp']


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--out', default=os.path.join(WORK, 'sf3pc', 'vdp_ref', 'bin'))
    ap.add_argument('-g', dest='debug', action='store_true')
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    exe = os.path.join(a.out, 'vdpreplay.exe')
    flags = ['-std=c++17', '-Wall', '-Wextra', '-Wno-unused-parameter', '-static']
    flags += ['-g', '-O0'] if a.debug else ['-O2']
    cmd = [CXX, *flags, *[os.path.join(HERE, s) for s in SOURCES], '-o', exe]
    r = subprocess.run(cmd, capture_output=True, text=True)
    sys.stdout.write(r.stdout + r.stderr)
    if r.returncode: raise SystemExit('build failed')
    print(exe)


if __name__ == '__main__':
    main()
