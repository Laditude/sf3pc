"""Builds the native sound driver's tick bench (tools/drv/drvbench.cpp) with the driver's C from SF3SYNC_ROOT
(runtime/audio/drv/build_drv.py). x86-64, the pinned llvm-mingw.

    python -I tools/drv/build.py [--out DIR] [-g]          (default Work/sf3pc/m1/drvbench)
                                    [--image UNITS | --build-info BUILD/build_info.json]

--image / --build-info: an image's driver (build_drv.py `sound`: its FIX_SND switches, its tables' places), from the image's
image.json (m3/tools/image_units.py) or its program's build_info.json.
"""
import os, sys, json, argparse, subprocess, importlib.util
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
spec = importlib.util.spec_from_file_location('build_drv', os.path.join(REPO, 'runtime', 'audio', 'drv', 'build_drv.py'))
bd = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bd)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--out', default=os.path.join(bd.p0.WORK, 'sf3pc', 'm1', 'drvbench'))
    ap.add_argument('-g', dest='debug', action='store_true')
    ap.add_argument('--image'); ap.add_argument('--build-info')
    a = ap.parse_args()
    sound = None
    if a.image: sound = json.load(open(os.path.join(a.image, 'image.json'), encoding='utf-8')).get('sound')
    if a.build_info: sound = json.load(open(a.build_info, encoding='utf-8')).get('sound')
    if (a.image or a.build_info) and not sound: raise SystemExit('no "sound" in the record')
    objs = bd.build(os.path.join(a.out, 'drv'), debug=a.debug, sound=sound)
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
