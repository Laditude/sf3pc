"""Builds the SCU DSP interpreter's test programs (runtime/scu_dsp): the state-level runner, the unit tests, the
benchmark, and a compile check of the platform glue against a stub platform.

    python -I runtime/scu_dsp/build.py [--out DIR] [--arch x86_64|i686] [--debug]

Output in DIR (default Work/sf3pc/scu_dsp/build/ARCH): scu_dsp_runner.exe, scu_dsp_unit.exe, scu_dsp_bench.exe.
Uses the pinned llvm-mingw (SF3PC_LLVM, as runtime/sh2/build.py).
"""
import os, sys, argparse, subprocess

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
PROJECT = os.path.normpath(os.path.join(REPO, '..'))
WORK = os.environ.get('SF3_WORK', os.path.join(PROJECT, 'Work'))
LLVM = os.path.normpath(os.environ.get('SF3PC_LLVM', os.path.join(
    PROJECT, 'Toolchain', 'llvm-mingw-20261117', 'llvm-mingw-20261117-ucrt-x86_64', 'bin')))
PROGRAMS = {'scu_dsp_runner': ['tests/runner.cpp'], 'scu_dsp_unit': ['tests/unit.cpp'],
            'scu_dsp_bench': ['tests/bench.cpp'], 'scu_dsp_glue_check': ['tests/glue_check.cpp', 'scu_dsp_platform.cpp']}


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
    out = a.out or os.path.join(WORK, 'sf3pc', 'scu_dsp', 'build', a.arch)
    os.makedirs(out, exist_ok=True)
    env = dict(os.environ)
    tmp = os.path.join(WORK, 'tmp', 'scudspbuild')
    os.makedirs(tmp, exist_ok=True)
    env.update(TMP=tmp, TEMP=tmp, TMPDIR=tmp)
    cxx = os.path.join(LLVM, f'{a.arch}-w64-mingw32-clang++.exe')
    flags = ['-std=c++17', '-Wall', '-Wextra', '-Wno-unused-parameter'] + (['-O0', '-g'] if a.debug else ['-O2'])
    lib = os.path.join(out, 'scu_dsp.o')
    run([cxx, *flags, '-c', os.path.join(HERE, 'scu_dsp.cpp'), '-o', lib], env)
    for prog, srcs in PROGRAMS.items():
        objs = [lib]
        for s in srcs:
            o = os.path.join(out, prog + '_' + os.path.basename(s)[:-4] + '.o')
            run([cxx, *flags, '-I', os.path.join(REPO, 'p0', 'src'), '-c', os.path.join(HERE, s), '-o', o], env)
            objs.append(o)
        run([cxx, '-o', os.path.join(out, prog + '.exe'), *objs, '-static'], env)
    print(out)


if __name__ == '__main__':
    main()
