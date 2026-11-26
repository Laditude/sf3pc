"""1ST's runtime helpers on the PC (p0/src/rt_helpers.h) against the original bytes of the player's 1ST.BIN, run in
runtime/sh2's interpreter: builds p0/tests/rt_check.cpp (x86-64) and runs it on a disc image.

    python -I p0/tests/rt_check.py DISC.cue [--out DIR]

Passes (exit 0) when every case gives the original's result and memory: the shifts 0x06020C6C / 0x06020D3C (counts
0-63 and far past), the divisions 0x06020E14 / 0x06021024 (edge pairs incl. zero divisors and 0x80000000 / -1, and
20,000 random pairs), memset 0x06020EB4 and memcpy 0x06020F08 (sizes -5 to 4097, every alignment).
"""
import os, sys, argparse, subprocess, importlib.util

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
_spec = importlib.util.spec_from_file_location('p0build', os.path.join(REPO, 'p0', 'build.py'))
p0 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(p0)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('disc')
    ap.add_argument('--out', default=os.path.join(p0.WORK, 'sf3pc', 'rt_check'))
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    env = dict(os.environ)
    tmp = os.path.join(p0.WORK, 'tmp', 'rtcheck')
    os.makedirs(tmp, exist_ok=True)
    env.update(TMP=tmp, TEMP=tmp, TMPDIR=tmp)
    cxx = os.path.join(p0.LLVM, 'x86_64-w64-mingw32-clang++.exe')
    exe = os.path.join(a.out, 'rt_check.exe')
    p0.run([cxx, '-O2', '-std=c++17', '-Wall', '-Wno-unused-function', '-I', os.path.join(REPO, 'p0', 'src'),
            '-I', os.path.join(REPO, 'runtime', 'sh2'), os.path.join(HERE, 'rt_check.cpp'),
            os.path.join(REPO, 'p0', 'src', 'cdfile.cpp'), os.path.join(REPO, 'runtime', 'sh2', 'sh2.cpp'),
            '-o', exe, '-static'], env=env)
    r = subprocess.run([exe, a.disc])
    sys.exit(r.returncode)


if __name__ == '__main__':
    main()
