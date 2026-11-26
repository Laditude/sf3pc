"""The save store (p0/src/saves.cpp, bkimage.cpp) against the Saturn BIOS's backup library.

    python -I p0/tests/bup_check.py MEASURED_DIR [--images FILE ...] [--out DIR]

MEASURED_DIR holds what the BIOS's own library answered (tools/saves/bios_measure.py and bios_measure_cart.py: the library
run from a Beetle state in SF3Sync's SH-2 interpreter over images of our own; nothing of the BIOS is kept): every
write of a set of sizes into an empty internal memory and cartridge, a sequence of writes, deletes, overwrites in both
modes, reads, verifies and directory reads, Stat over sizes, and GetDate / SetDate over 8,300 dates. The same
operations run here through bup_check.cpp (built with the project's x86-64 clang) and every answer is compared: the
results, the directory entries byte for byte, Stat's six words, and each file's blocks as the device's image holds
them. --images: backup images (the players' own: not in the repository) read, listed and rendered again; a file the
BIOS wrote must come out byte for byte as it is in the image.
"""
import os, sys, json, random, struct, argparse, subprocess, tempfile, importlib.util
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
_spec = importlib.util.spec_from_file_location('p0build', os.path.join(REPO, 'p0', 'build.py'))
p0 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(p0)
CXX64 = os.path.join(p0.LLVM, 'x86_64-w64-mingw32-clang++.exe')


def pattern(n, seed):                     # the measurement's data (tools/saves/bios_measure.py)
    r = random.Random(seed)
    return bytes(r.randrange(256) for _ in range(n))


def build(out):
    exe = os.path.join(out, 'bup_check.exe')
    src = [os.path.join(HERE, 'bup_check.cpp'), os.path.join(REPO, 'p0', 'src', 'saves.cpp'),
           os.path.join(REPO, 'p0', 'src', 'bkimage.cpp')]
    r = subprocess.run([CXX64, '-O2', '-std=c++17', '-Wall', '-I', os.path.join(REPO, 'p0', 'src'), *src, '-o', exe, '-static'],
                       capture_output=True, text=True)
    if r.returncode: raise SystemExit(r.stdout + r.stderr)
    return exe


def live_blocks(img, B):
    """the blocks of the files in an image (heads 0x80000000 and their lists)"""
    out = {}
    for k in range(2, len(img) // B):
        p = img[k * B:(k + 1) * B]
        if p[:4] != b'\x80\0\0\0': continue
        size = struct.unpack('>I', p[30:34])[0]
        s = bytearray(p[34:]); blocks = [k]; pos = 0; lst = []
        while True:
            while pos + 2 > len(s):
                s += img[lst[len(blocks) - 1] * B + 4:(lst[len(blocks) - 1] + 1) * B]; blocks.append(lst[len(blocks) - 1])
            v = struct.unpack('>H', s[pos:pos + 2])[0]; pos += 2
            if not v: break
            lst.append(v)
        for b in [k] + lst: out[b] = bytes(img[b * B:(b + 1) * B])
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('measured'); ap.add_argument('--images', nargs='*', default=[]); ap.add_argument('--out')
    a = ap.parse_args()
    out = a.out or tempfile.mkdtemp(prefix='bup_check_')
    os.makedirs(out, exist_ok=True)
    exe = build(out)
    folder = os.path.join(out, 'saves').replace('\\', '/')
    lines, expect = [f'folder {folder}'], [None]
    def op(text, exp):
        lines.append(text); expect.append(exp)
    H = lambda b: b.hex() if b else '-'
    J = json.load(open(os.path.join(a.measured, 'measure_internal.json')))
    B, N = J['block'], J['blocks']
    # Stat on an empty device
    op('reset', None)
    for c in J['cases']:
        if c['op'] == 'stat': op(f"stat 0 {c['size']}", ('stat', c['ret'], c['st']))
    # one file of each size
    for c in J['cases']:
        if c['op'] != 'write1': continue
        s = c['size']
        op('reset', None)
        op(f"write 0 {H(b'TEST_FILE01')} {H(b'COMMENT_XYZ'[:10])} 0 {0x0113C60C} 0 {H(pattern(s, s))}", ('ret', c['ret']))
        op("dir 0 - 8", ('dir', c['dir_ret'], c['dir']))
        op("stat 0 100", ('stat', c['stat_ret'], c['stat']))
        op("image 0", ('image', live_blocks(b''.join(bytes.fromhex(c['image'].get(str(k), '00' * B)) for k in range(N)), B)))
    # the sequence
    S = {x['step']: x for x in J['seq']}
    seq = [('write A 1000', f"write 0 {H(b'FILE_A')} {H(b'cA')} 0 100 0 {H(pattern(1000, 1))}"),
           ('write B 2000', f"write 0 {H(b'FILE_B')} {H(b'cB')} 1 200 0 {H(pattern(2000, 2))}"),
           ('write C 500', f"write 0 {H(b'FILE_C')} {H(b'cC')} 2 300 0 {H(pattern(500, 3))}"),
           ('delete B', f"delete 0 {H(b'FILE_B')}"),
           ('write D 1500', f"write 0 {H(b'FILE_D')} {H(b'cD')} 0 400 0 {H(pattern(1500, 4))}"),
           ('write E 3000', f"write 0 {H(b'FILE_E')} {H(b'cE')} 0 500 0 {H(pattern(3000, 5))}"),
           ('write A again mode 0 (1200)', f"write 0 {H(b'FILE_A')} {H(b'cA2')} 0 600 0 {H(pattern(1200, 6))}"),
           ('write A again mode 1 (900)', f"write 0 {H(b'FILE_A')} {H(b'cA3')} 0 700 1 {H(pattern(900, 7))}"),
           ('write C again mode 1 (5000)', f"write 0 {H(b'FILE_C')} {H(b'cC2')} 0 800 1 {H(pattern(5000, 8))}"),
           ('read D', f"read 0 {H(b'FILE_D')}"), ('read missing', f"read 0 {H(b'FILE_Z')}"),
           ('read prefix FILE_', f"read 0 {H(b'FILE_')}"),
           ('verify D same', f"verify 0 {H(b'FILE_D')} {H(pattern(1500, 4))}"),
           ('verify D other', f"verify 0 {H(b'FILE_D')} {H(pattern(1500, 99))}"),
           ('verify missing', f"verify 0 {H(b'FILE_Z')} {H(pattern(1500, 4))}"),
           ('delete missing', f"delete 0 {H(b'FILE_Z')}"), ('delete prefix FILE_', f"delete 0 {H(b'FILE_')}"),
           ('write big no room', f"write 0 {H(b'BIG')} {H(b'cBig')} 0 900 0 {H(pattern(29000, 9))}"),
           ('dir n=0', "dir 0 - 0"), ('dir n=1', f"dir 0 {H(b'FILE')} 1"),
           ('dir FILE_D exact', f"dir 0 {H(b'FILE_D')} 4"), ('dir FILE_D0 longer', f"dir 0 {H(b'FILE_D0')} 4"),
           ('write long name 12', f"write 0 {H(b'ABCDEFGHIJKL')} {H(b'cL')} 0 950 0 {H(pattern(10, 10))}"),
           ('dir ABCDEFGHIJK', f"dir 0 {H(b'ABCDEFGHIJK')} 4"), ('format', "format 0")]
    op('reset', None)
    for step, cmd in seq:
        m = S[step]
        r = m['ret']
        if isinstance(r, list): r = r[0]
        if cmd.startswith('read') and r == 0:
            op(cmd, ('read', 0, pattern(1500, 4).hex()))
        elif cmd.startswith('dir'):
            op(cmd, ('ret', r))
        else:
            op(cmd, ('ret', r))
        op("dir 0 - 16", ('dir', m['dir_ret'], m['dir']))
        op("stat 0 0", ('stat', 0, m['stat']))
        op("image 0", ('image', live_blocks(b''.join(bytes.fromhex(m['image'].get(str(k), '00' * B)) for k in range(N)), B)))
    # no cartridge (the measured state had none): its calls answer 1, its directory 0
    lines.append('folder ' + folder); expect.append(None)
    # dates
    for v, g, tail, s in J['dates']:
        op(f'unpack {v}', ('hex', g))
        t = bytes.fromhex(g)
        op('pack ' + ' '.join(str(x) for x in t), ('num', s))
    for t, s in J['sets']:
        op('pack ' + ' '.join(str(x) for x in t), ('num', s))
    # the cartridge (bios_measure_cart.py: the BIOS with a Power Memory)
    cart = os.path.join(a.measured, 'measure_cart.json')
    if os.path.exists(cart):
        for c in json.load(open(cart)):
            s = c['size']
            op('reset', None)
            op(f"write 1 {H(b'CART_T')} {H(b'cmt')} 0 1234 0 {H(bytes((i * 7) & 255 for i in range(s)))}", ('ret', c['ret']))
            op("dir 1 - 4", ('dir', len(c['dir']), c['dir']))
            op("stat 1 0", ('stat', 0, list(c['stat'])))
            op("image 1", ('image', live_blocks(b''.join(bytes.fromhex(c['image'].get(str(k), '00' * 512)) for k in range(1024)), 512)))
    for p in a.images:
        op(f'imgread {p}', None)
        op(f'imgrender {p}', ('same',))
    script = os.path.join(out, 'script.txt')
    open(script, 'w', newline='\n').write('\n'.join(lines) + '\n')
    r = subprocess.run([exe, script], capture_output=True, text=True)
    if r.returncode: raise SystemExit(r.stderr)
    res = r.stdout.splitlines()
    got = {}
    for ln in res:
        n, _, rest = ln.partition(' ')
        got[int(n)] = rest
    stats = {}
    fails = []
    for i, exp in enumerate(expect):
        if exp is None: continue
        g = got.get(i + 1, '').split(' ')
        kind = exp[0]
        ok = True
        if kind == 'ret': ok = g[1] == str(exp[1])
        elif kind == 'stat': ok = g[1] == str(exp[1]) and (exp[1] != 0 or [int(x) for x in g[2:8]] == list(exp[2]))
        elif kind == 'dir':
            ents = [bytes.fromhex(e)[:34].hex() for e in exp[2]]
            ok = g[1] == str(exp[1]) and g[2:] == ents
        elif kind == 'read': ok = g[1] == '0' and g[2] == exp[2]
        elif kind == 'hex': ok = g[1] == exp[1]
        elif kind == 'num': ok = g[1] == str(exp[1])
        elif kind == 'image':
            mine = {int(g[j + 1]): bytes.fromhex(g[j + 2]) for j in range(1, len(g) - 2, 3) if g[j] == 'blk'}
            ok = mine == exp[1]
        elif kind == 'same': ok = g[1] == 'same'
        stats.setdefault(kind, [0, 0])
        stats[kind][0 if ok else 1] += 1
        if not ok and len(fails) < 30: fails.append(dict(line=i + 1, op=lines[i][:120], expect=str(exp)[:300], got=got.get(i + 1, '')[:300]))
    images = [got.get(i + 1, '') for i, l in enumerate(lines) if l.startswith('imgread')]
    rep = dict(checks={k: dict(equal=v[0], differ=v[1]) for k, v in stats.items()}, fails=fails, images=images)
    json.dump(rep, open(os.path.join(out, 'bup_check.json'), 'w'), indent=1)
    for k, v in rep['checks'].items(): print(f'{k:6s} equal {v["equal"]:6d}  differ {v["differ"]}')
    for f in fails[:10]: print('DIFFERS', f)
    for im in images: print('image', im[:600])
    print('report', os.path.join(out, 'bup_check.json'))
    return 1 if fails else 0


if __name__ == '__main__':
    sys.exit(main())
