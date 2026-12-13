"""The build's platform table: everything the build scripts hard-code per target in one place (m3/build.py, p0/build.py,
m3/tools/ir_m3.py, runtime/video/gpu/build.py, runtime/audio/drv/build_drv.py read it). The target is SF3PC_TARGET
('windows', the default, or 'linux'). 'windows' reproduces what the scripts used before the table, name for name.
'linux' is filled in as far as known and is UNTESTED until the Linux phase (docs/LINUX.md): no Linux was available to
build or run it, only the IR stage was proven by hand (Work/sf3pc/linux_spike_report.md).

Fields (paths with {tools} are under the project's Toolchain folder, {llvm} is the compiler folder):
  exe, dll_ext       program suffix, shared-library suffix
  llvm               compiler folder (SF3PC_LLVM overrides); '' = the compilers are found on PATH
  cc32, cxx32        the 32-bit front end for the game's C (P0, and the IR front end of every build). On Linux it stays on
                     the mingw triple: it only fixes the ILP32 struct layout and needs no system headers (spike 3.3)
  cc64, cxx64        the 64-bit compilers for the back end and the platform layer
  front_args         extra arguments of the 32-bit front end (prepended to GAME_CFLAGS); back_args: those of cc64/cxx64
  triple, datalayout the IR back end's target (m3/tools/ir_m3.py); only the mangling (m:w / m:e) differs
  sdl                SDL3 folder (SF3PC_SDL3 overrides); sdl_implib, sdl_runtime: link input and file copied next to the program
  link_flags         the final link line's extra flags (after -o, objects and libraries)
  gpu_libs           the GPU tools' libraries
  dxc                the shader compiler (build time only; the bytecode is embedded)
  runtime_dlls       compiler runtime libraries copied next to the GPU tools if present
"""
import os

DL_WIN = 'e-m:w-p270:32:32-p271:32:32-p272:64:64-i64:64-i128:128-f80:128-n8:16:32:64-S128'
DL_ELF = DL_WIN.replace('-m:w-', '-m:e-')

TARGETS = {
    'windows': dict(
        exe='.exe', dll_ext='.dll',
        llvm='{tools}/llvm-mingw-20261117/llvm-mingw-20261117-ucrt-x86_64/bin',
        cc32='i686-w64-mingw32-clang.exe', cxx32='i686-w64-mingw32-clang++.exe',
        cc64='x86_64-w64-mingw32-clang.exe', cxx64='x86_64-w64-mingw32-clang++.exe',
        windres='x86_64-w64-mingw32-windres.exe',      # (13 Dec 2026, review) the program's manifest: runtime/app/sf3pc64.rc
        front_args=[], back_args=[],
        triple='x86_64-w64-windows-gnu', datalayout=DL_WIN,
        sdl='{tools}/SDL3-3.4.20/SDL3-3.4.20/x86_64-w64-mingw32',
        sdl_implib='lib/libSDL3.dll.a', sdl_runtime='bin/SDL3.dll',
        link_flags=['-static', '-Wl,--disable-dynamicbase'],      # (13 Dec 2026, PC saves: p0/src/snapshot.cpp) the image at its own base in every run: a whole-game save holds return addresses into it
        p0_link_flags=['-static', '-Wl,--image-base,0x10000000', '-Wl,--disable-dynamicbase',
                       '-Wl,--large-address-aware', '-Wl,--stack,0x10000', '-Wl,--heap,0x10000'],
        gpu_libs=['-L', '{sdl}/lib', '-lSDL3', '-static-libstdc++', '-static-libgcc'],
        dxc='{tools}/dxc-1.9.2609/bin/x64/dxc.exe',
        runtime_dlls=['libc++.dll', 'libunwind.dll']),
    # UNTESTED until the Linux phase. Compilers from PATH (clang 18+), SDL3 built from source into a prefix.
    'linux': dict(
        exe='', dll_ext='.so',
        llvm='',
        cc32='clang', cxx32='clang++',
        cc64='clang', cxx64='clang++',
        front_args=['--target=i686-w64-mingw32'],           # the game C's front end (spike 3.3)
        back_args=['--target=x86_64-unknown-linux-gnu'],    # every x86-64 compile and the link
        triple='x86_64-unknown-linux-gnu', datalayout=DL_ELF,
        sdl='{tools}/SDL3-3.4.20/linux-x86_64',
        sdl_implib='lib/libSDL3.so', sdl_runtime='lib/libSDL3.so',
        link_flags=['-ldl', '-lpthread', '-lm', "-Wl,-rpath,$ORIGIN"],
        p0_link_flags=[],                                   # P0 (32-bit Windows spike) has no Linux form
        gpu_libs=['-L', '{sdl}/lib', '-lSDL3', '-lpthread', '-lm', "-Wl,-rpath,$ORIGIN"],
        dxc='dxc',                                          # or reuse a Windows build's gen/shaders_gen.h
        runtime_dlls=[]),
}


def name():
    n = os.environ.get('SF3PC_TARGET', 'windows')
    if n not in TARGETS: raise SystemExit(f'SF3PC_TARGET={n}: no such target ({", ".join(TARGETS)})')
    return n


def get(project, target=None):
    """the table's row for the target with {tools}, {llvm}, {sdl} filled in (project = the folder holding Toolchain/);
    llvm and sdl honour SF3PC_LLVM and SF3PC_SDL3, dxc SF3PC_DXC. Adds: name, tools"""
    n = target or name()
    t = dict(TARGETS[n])
    tools = os.path.join(project, 'Toolchain')
    fill = lambda s: s.replace('{tools}', tools)
    t['llvm'] = os.path.normpath(os.environ.get('SF3PC_LLVM', fill(t['llvm']))) if (t['llvm'] or 'SF3PC_LLVM' in os.environ) else ''
    t['sdl'] = os.path.normpath(os.environ.get('SF3PC_SDL3', fill(t['sdl'])))
    t['dxc'] = os.path.normpath(os.environ['SF3PC_DXC']) if 'SF3PC_DXC' in os.environ else (
        os.path.normpath(fill(t['dxc'])) if '{tools}' in t['dxc'] else t['dxc'])
    t['gpu_libs'] = [fill(x).replace('{sdl}', t['sdl']) for x in t['gpu_libs']]
    t['name'], t['tools'] = n, tools
    return t

