"""Builds the native sound driver's tick bench (tools/drv/drvbench.cpp) with the driver's C from SF3SYNC_ROOT
(runtime/audio/drv/build_drv.py). x86-64, the pinned llvm-mingw.

    python -I tools/drv/build.py [--out DIR] [-g]          (default Work/sf3pc/m1/drvbench)
"""
import os, sys, argparse, subprocess, importlib.util
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
spec = importlib.util.spec_from_file_location('build_drv', os.path.join(REPO, 'runtime', 'audio', 'drv', 'build_drv.py'))
bd = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bd)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--out', default=os.path.join(bd.p0.WORK, 'sf3pc', 'm1', 'drvbench'))
    ap.add_argument('-g', dest='debug', action='store_true')
    a = ap.parse_args()
    objs = bd.build(os.path.join(a.out, 'drv'), debug=a.debug)
    cxx = os.path.join(bd.p0.LLVM, 'x86_64-w64-mingw32-clang++.exe')
    exe = os.path.join(a.out, 'drvbench.exe')
    drv = os.path.join(REPO, 'runtime', 'audio', 'drv')
    cmd = [cxx, '-O2', '-std=c++17', '-Wall', '-I', drv, '-I', os.path.join(REPO, 'p0', 'src'),
           os.path.join(HERE, 'drvbench.cpp'), os.path.join(drv, 'drv_native.cpp'), *objs, '-static', '-o', exe]
    if a.debug: cmd.insert(1, '-g')
    r = subprocess.run(cmd, capture_output=True, text=True)
    sys.stdout.write(r.stdout + r.stderr)
    if r.returncode: raise SystemExit('build failed')
    print(exe)


if __name__ == '__main__':
    main()
