"""Unit check of the runtime-switch transform's two start-up guarantees (rtgate, 4 Dec 2026). No game C: a tiny made-up
decomp tree (macro names DEMO_*) is written to a temporary folder and put through rt_switch.transform_build.

    python -I m3/tools/rt_gate_check.py [--clang PATH-TO-clang]

1. A header included inside a switch arm has its ORIG()/DATA_AT() gated by the arm's condition (also what it includes in
   turn); one that cannot be gated stops the transform (SystemExit): a literal section string, a header with a gate of its
   own, a guarded header another file includes too. With --clang (or SF3PC_LLVM), the preprocessor's output shows the
   gated section names.
2. A dropped `#error` check (a value range, a conflict) comes out as a C condition and a message
   (m3/build.py's start_checks -> opts.cpp sf3_opt_conflict): evaluated here for the switch values that hold and that don't.
Exit 0 when every case behaves, 1 otherwise.
"""
import os, sys, re, json, shutil, tempfile, subprocess, argparse
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import rt_switch as rts

SF3_H = """#ifndef DEMO_SF3_H
#define DEMO_SF3_H
#define ORIG(addr) __attribute__((section(".orig." #addr), noinline, used))
#define ORIG_KEPT(addr) __attribute__((section(".orig." #addr), noipa, used))
#define DATA_AT(addr) __attribute__((section(".data_at." #addr), used))
#endif
"""
OPTIONS_H = """#ifndef DEMO_OPTIONS_H
#define DEMO_OPTIONS_H
#ifndef OPT_DEMO_A
#define OPT_DEMO_A 0
#endif
#ifndef OPT_DEMO_B
#define OPT_DEMO_B 0
#endif
#ifndef OPT_DEMO_V
#define OPT_DEMO_V 0
#endif
#if OPT_DEMO_A && OPT_DEMO_B
#error "DEMO_A and DEMO_B conflict"
#endif
#if OPT_DEMO_V != 0 && (OPT_DEMO_V < 2 || OPT_DEMO_V > 4)
#error "OPT_DEMO_V is 0 or 2 to 4"
#endif
#ifndef PLATFORM_PC
#if OPT_DEMO_B
#error "DEMO_B is PC-only"
#endif
#endif
#endif
"""
A_C = """#include "sf3.h"
#include "options.h"
#if OPT_DEMO_A
#include "a_data.h"
#endif
#include "plain.h"
#if OPT_DEMO_B
#include "plain.h"
#endif
ORIG(0x06000100) int a_main(void) { return 1; }
"""
FILES = {
    'include/sf3.h': SF3_H, 'include/options.h': OPTIONS_H,
    's3/a.c': A_C,
    's3/a_data.h': '#include "a_data2.h"\nDATA_AT(0x06000010) const unsigned char a_d1[1] = { 1 };\n',
    's3/a_data2.h': 'ORIG(0x06000020) int a_f2(void) { return 2; }\nORIG_KEPT(0x06000030) int a_f3(void) { return 3; }\n',
    's3/plain.h': 'extern int plain_x;\n',
}
BAD = {
    'literal': {'s3/b.c': '#include "sf3.h"\n#include "options.h"\n#if OPT_DEMO_A\n#include "b_lit.h"\n#endif\n',
                's3/b_lit.h': 'const unsigned char b_d[1] __attribute__((section(".data_at.0x06000010"))) = { 1 };\n'},
    'own gate': {'s3/c.c': '#include "sf3.h"\n#include "options.h"\n#if OPT_DEMO_A\n#include "c_own.h"\n#endif\n',
                 's3/c_own.h': '#if OPT_DEMO_B\nDATA_AT(0x06000010) const unsigned char c_d[1] = { 1 };\n#endif\n'},
    'guarded twice': {'s3/d.c': '#include "sf3.h"\n#include "options.h"\n#include "d_g.h"\n#if OPT_DEMO_A\n#include "d_g.h"\n#endif\n',
                      's3/d_g.h': '#ifndef D_G_H\n#define D_G_H\nDATA_AT(0x06000010) const unsigned char d_d[1] = { 1 };\n#endif\n'},
}


def write(root, files):
    for rel, t in files.items():
        p = os.path.join(root, 'decomp', rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        open(p, 'w', encoding='utf-8', newline='\n').write(t)


def cexpr(e, v):
    """a start-up check's C condition evaluated on {name: value}"""
    e = re.sub(r'sf3_opt_(\w+)', lambda m: str(v[m.group(1)]), e).replace('&&', ' and ').replace('||', ' or ')
    return bool(eval(re.sub(r'!(?!=)', ' not ', e)))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--clang', default=None)
    a = ap.parse_args()
    clang = a.clang
    if not clang and os.environ.get('SF3PC_LLVM'):
        clang = os.path.join(os.environ['SF3PC_LLVM'], 'clang.exe')
    tmp = tempfile.mkdtemp(prefix='rtgate_')
    fails = []

    def check(name, ok, why=''):
        print(('ok   ' if ok else 'FAIL ') + name + ('' if ok else ': ' + why))
        if not ok: fails.append(name)
    try:
        root = os.path.join(tmp, 'root')
        write(root, FILES)
        out = os.path.join(tmp, 'out')
        paths, gates, sites = rts.transform_build(root, [], out, log=lambda *x: None)
        text = open(paths[os.path.normpath(os.path.join(root, 'decomp', 's3', 'a.c'))], encoding='utf-8').read()
        ga = gates.index('(sf3_opt_DEMO_A)') + 1 if '(sf3_opt_DEMO_A)' in gates else None
        check('the include under DEMO_A has a gate', ga is not None, str(gates))
        i = text.find('#include "a_data.h"')
        before, after = text[:i], text[i:i + 400]
        check('DATA_AT, ORIG and ORIG_KEPT are redefined to the gated forms before the include',
              ga is not None and f'#define DATA_AT(a) DATA_AT_G(a, {ga})' in before and f'#define ORIG(a) ORIG_G(a, {ga})' in before
              and f'#define ORIG_KEPT(a) ORIG_KEPT_G(a, {ga})' in before)
        check('the macros are restored after it', '#pragma pop_macro("DATA_AT")' in after and '#pragma pop_macro("ORIG")' in after)
        check('an include that holds none is left alone (plain.h, under DEMO_B)', text.count('push_macro("DATA_AT")') == 1)
        inc = {(s['file'], s['line']): s for s in sites if s.get('kind') == 'include'}
        check('the site report lists the gated include and the others', len(inc) == 2 and any('gated' in s['reason'] for s in inc.values()),
              str(sorted(inc)))
        check('a function outside the arm keeps its own ORIG', 'ORIG(0x06000100) int a_main' in text)
        if clang and os.path.exists(clang):
            hdr = os.path.join(tmp, 'sf3_opts.h')
            open(hdr, 'w').write('#define DATA_AT_G(addr, g) __attribute__((section(".data_at." #addr ".g" #g), used))\n'
                                 '#define ORIG_G(addr, g) __attribute__((section(".orig." #addr ".g" #g), noinline, used))\n'
                                 '#define ORIG_KEPT_G(addr, g) __attribute__((section(".orig." #addr ".g" #g), noipa, used))\n'
                                 + ''.join(f'extern int sf3_opt_{n};\n' for n in ('DEMO_A', 'DEMO_B', 'DEMO_V')))
            r = subprocess.run([clang, '-E', '-P', '-include', hdr, '-DPLATFORM_PC=1', '-I', os.path.join(out, 'decomp', 'include'),
                                os.path.join(out, 'decomp', 's3', 'a.c')], capture_output=True, text=True)
            pp = re.sub(r'" +"', '', r.stdout)            # (the preprocessor writes a pasted name as adjacent strings)
            check('clang -E: the header\'s data is in section .data_at.0x06000010.g%s' % ga, r.returncode == 0 and
                  f'section(".data_at.0x06000010.g{ga}")' in pp, (r.stderr or pp)[:300])
            check('clang -E: the nested header\'s ORIG functions too, the file\'s own stays plain',
                  f'section(".orig.0x06000020.g{ga}")' in pp and f'section(".orig.0x06000030.g{ga}")' in pp
                  and 'section(".orig.0x06000100")' in pp, pp[:300])
        else:
            print('skip clang -E (no --clang / SF3PC_LLVM)')
        for name, fs in BAD.items():
            r2 = os.path.join(tmp, 'bad_' + name.replace(' ', '_'))
            write(r2, {k: v for k, v in FILES.items() if k.startswith('include/')})
            write(r2, fs)
            try:
                rts.transform_build(r2, [], os.path.join(r2, 'out'), log=lambda *x: None)
                check(f'refused: {name}', False, 'the transform went through')
            except SystemExit as e:
                check(f'refused: {name}', 'cannot gate' in str(e), str(e))
        # the #error checks
        checks = [c for s in sites for c in (s.get('checks') or [])]
        by = {c['msg']: c for c in checks}
        check('two checks (the PC-only one holds on no PC build)', sorted(by) == ['DEMO_A and DEMO_B conflict', 'OPT_DEMO_V is 0 or 2 to 4'],
              str(sorted(by)))
        z = dict(DEMO_A=0, DEMO_B=0, DEMO_V=0)
        cf, vr = by.get('DEMO_A and DEMO_B conflict'), by.get('OPT_DEMO_V is 0 or 2 to 4')
        if cf and vr:
            check('conflict: both on holds, one on or none does not',
                  cexpr(cf['expr'], dict(z, DEMO_A=1, DEMO_B=1)) and not cexpr(cf['expr'], dict(z, DEMO_A=1)) and not cexpr(cf['expr'], z))
            check('value range: 0, 2..4 pass; 1, 5, -3 are refused',
                  all(not cexpr(vr['expr'], dict(z, DEMO_V=v)) for v in (0, 2, 3, 4)) and all(cexpr(vr['expr'], dict(z, DEMO_V=v)) for v in (1, 5, -3)))
            check('the names are listed', cf['switches'] == ['DEMO_A', 'DEMO_B'], str(cf['switches']))
        # (wcpc, 4 Dec 2026) `defined(__has_include)` / `__has_include("x_gen.h")`: the compiler's names are not "names no file defines"
        hr = os.path.join(tmp, 'hasinc')
        write(hr, {k: v for k, v in FILES.items() if k.startswith('include/')})
        NL = chr(10)
        G_H = NL.join(['#if OPT_DEMO_A && defined(__has_include)', '#if __has_include("demo_gen.h")', '#include "demo_gen.h"',
                       '#define DEMO_ON 1', '#endif', '#endif', ''])
        H_C = NL.join(['#include "sf3.h"', '#include "options.h"', '#include "g.h"', 'void hh(void)', '{', '#ifdef DEMO_ON', '    demo_call();',
                       '#endif', '}', ''])
        # (and data under a generated header that is not there, as x013's friendship rates: no gate of its own)
        K_C = NL.join(['#include "sf3.h"', '#include "options.h"', '#if OPT_DEMO_B && defined(__has_include)', '#if __has_include("absent_gen.h")',
                       'DATA_AT(0x06001000) const unsigned char k_tab[4] = {', '#include "absent_gen.h"', '};', '#endif', '#endif', ''])
        write(hr, {'s3/g.h': G_H, 's3/h.c': H_C, 's3/k.c': K_C})
        gd = os.path.join(tmp, 'gen')
        os.makedirs(gd)
        open(os.path.join(gd, 'demo_gen.h'), 'w').write('void demo_call(void);' + NL)
        hp = os.path.normpath(os.path.join(hr, 'decomp', 's3', 'h.c'))
        for label, gens in (('without', []), ('with', [gd])):
            pth, _g, _s = rts.transform_build(hr, [], os.path.join(hr, 'out_' + label), log=lambda *x: None, gen_dirs=gens)
            ht = open(pth[hp], encoding='utf-8').read()
            gt = open(os.path.join(hr, 'out_' + label, 'decomp', 's3', 'g.h'), encoding='utf-8').read()
            kt = open(pth[os.path.normpath(os.path.join(hr, 'decomp', 's3', 'k.c'))], encoding='utf-8').read()
            check(f'__has_include, {label} a --gen-include folder: data under an absent generated header takes no gate',
                  'DATA_AT(0x06001000)' in kt and 'DATA_AT_G' not in kt, kt)
            if label == 'without':
                check('__has_include, no generated header: the group is off, the call is not under a switch',
                      '#if 0' in gt and 'OPT_DEMO_A' not in ht.split('hh(void)')[1])
            else:
                check('__has_include, header in a --gen-include folder: the call is under the runtime switch',
                      'OPT_DEMO_A' in ht.split('hh(void)')[1] and 'demo_call();' in ht)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print('PASS' if not fails else 'FAIL: ' + ', '.join(fails))
    return 1 if fails else 0


if __name__ == '__main__':
    sys.exit(main())
