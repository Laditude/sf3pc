"""Builds the SH-2 interpreter's test programs (runtime/sh2): the difftest runner, the unit tests, the benchmark.

    python -I runtime/sh2/build.py [--out DIR] [--arch x86_64|i686] [--debug]

Output in DIR (default Work/sf3pc/sh2_build/ARCH): sh2_runner.exe, sh2_unit.exe, sh2_bench.exe. x86_64 is v1's
build (route M3); i686 is the 32-bit cross-check kept through P1. Uses the pinned llvm-mingw (SF3PC_LLVM, as p0/build.py).
"""
import os, sys, argparse, subprocess

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
PROJECT = os.path.normpath(os.path.join(REPO, '..'))
WORK = os.environ.get('SF3_WORK', os.path.join(PROJECT, 'Work'))
LLVM = os.path.normpath(os.environ.get('SF3PC_LLVM', os.path.join(
    PROJECT, 'Toolchain', 'llvm-mingw-20261117', 'llvm-mingw-20261117-ucrt-x86_64', 'bin')))
PROGRAMS = {'sh2_runner': ['tests/runner.cpp'], 'sh2_unit': ['tests/unit.cpp'], 'sh2_bench': ['tests/bench.cpp']}


def run(cmd, env):
    r = subprocess.run(cmd, capture_output=True, text=True, env=env)
    if r.returncode:
        sys.stderr.write(' '.join(cmd) + '\n' + r.stdout + r.stderr)
        raise SystemExit('build failed')
    if r.stderr.strip(): sys.stderr.write(r.stderr)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--arch', default='x86_64', choices=('x86_64', 'i686'))
    ap.add_argument('--out')
    ap.add_argument('--debug', action='store_true')
    a = ap.parse_args()
    out = a.out or os.path.join(WORK, 'sf3pc', 'sh2_build', a.arch)
    os.makedirs(out, exist_ok=True)
    env = dict(os.environ)
    tmp = os.path.join(WORK, 'tmp', 'sh2build')
    os.makedirs(tmp, exist_ok=True)
    env.update(TMP=tmp, TEMP=tmp, TMPDIR=tmp)
    cxx = os.path.join(LLVM, f'{a.arch}-w64-mingw32-clang++.exe')
    flags = ['-std=c++17', '-Wall', '-Wextra', '-Wno-unused-parameter'] + (['-O0', '-g'] if a.debug else ['-O2'])
    lib = os.path.join(out, 'sh2.o')
    run([cxx, *flags, '-c', os.path.join(HERE, 'sh2.cpp'), '-o', lib], env)
    for prog, srcs in PROGRAMS.items():
        objs = [lib]
        for s in srcs:
            o = os.path.join(out, os.path.basename(s)[:-4] + '.o')
            run([cxx, *flags, '-c', os.path.join(HERE, s), '-o', o], env)
            objs.append(o)
        run([cxx, '-o', os.path.join(out, prog + '.exe'), *objs, '-static'], env)
    print(out)


if __name__ == '__main__':
    main()
