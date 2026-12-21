"""The Synchronology's campaign block between the PC's layout and the Saturn's (21 Dec 2026; docs/SAVES.md "The campaign block").

    python -I -B tools/saves/campconv_check.py OUT_DIR --exe BUILD/sf3pc64.exe [--image BKR --record NAME]

SYNTHETIC saves only (no game data): for each of the PC block's versions (1: the old fields, 2 and 3: the slots' levels 1 and 2),
a unified save of made-up bytes (the head, the mark "SF3D", a continuation block, the campaign block with the fields that layout
has filled and the others 0) in a .sf3sav container in OUT_DIR/v<N>/saves/internal; then the program's
  --export-saves (bkr): the image's block must be the Saturn layout of that version (2,648, 2,312 or 2,696 bytes, the fields
     moved as banks.h BankCampaign lays them out, counted here on their own), the save's size word and byte sum right;
  --import-saves of that image into a fresh folder: the container's save must be the synthetic one byte for byte.
Each also without win[] (12 bytes fewer). --image: a real Saturn image (a player's or a test driver's .bkr): its record imported,
the PC block's fields must be the Saturn block's (the same field list), and its export must give the image's save back.
Writes OUT_DIR/campconv.json; exit 0 when every check holds."""
import os, sys, json, struct, random, shutil, argparse, subprocess

MARK_AT, BLOCKS_AT = 0x494C, 0x49BC
COUNT, SLOTS, STORY, STORE, WIN = 4, 3, 1536, 1040, 12
# field: (bytes, PC offset); the Saturn layouts list the fields they have, in order, with their alignment bytes as None
PC = dict(head=(4, 0), game=(16, 4), mid=(38, 20), owner=(3, 58), slot=(3 * 532, 61), cut=(1, 1657), pad=(1, 1658),
          story=(STORY, 1659), store=(STORE, 3196), win=(WIN, 4236))
SAT = {1: ['head', 'game', 'mid', 'cut', 'pad', 'story', 'store', 'win'],
       2: ['head', 'mid', 'owner', ('slot', 404), 'cut', (None, 2), 'store', 'win'],
       3: ['head', 'mid', 'owner', ('slot', 532), 'cut', (None, 2), 'store', 'win']}
SAT_BYTES = {1: 2648, 2: 2312, 3: 2696}


def saturn_block(pc, v, win=True):
    """the Saturn layout of a PC block (version v's), built field by field"""
    out = b''
    for f in SAT[v]:
        if isinstance(f, tuple) and f[0] is None: out += bytes(f[1]); continue
        if isinstance(f, tuple):
            n, o = f[1], PC['slot'][1]
            out += b''.join(pc[o + 532 * s:o + 532 * s + n] for s in range(SLOTS))
            continue
        if f == 'win' and not win: continue
        n, o = PC[f]
        out += pc[o:o + n]
    if v == 3: out = bytes([2]) + out[1:]
    return out


def pc_block(rnd, v, win=True):
    """a synthetic PC block of version v: the fields its Saturn layout has, random; the others 0"""
    b = bytearray(4248 if win else 4236)
    for f in SAT[v]:
        if isinstance(f, tuple) and f[0] is None: continue
        if isinstance(f, tuple):
            for s in range(SLOTS): b[61 + 532 * s:61 + 532 * s + f[1]] = rnd.randbytes(f[1])
            continue
        if f == 'win' and not win: continue
        n, o = PC[f]
        b[o:o + n] = rnd.randbytes(n)
    b[0], b[1], b[2], b[3] = v, rnd.randrange(4), 1, rnd.randrange(16)
    return bytes(b)


def save_with(block, rnd, word=0xF310):
    s = bytearray(rnd.randbytes(BLOCKS_AT))
    s[MARK_AT:MARK_AT + 8] = b'SF3D' + bytes([2, 1, 1, 0])
    s[8:12] = struct.pack('>I', word)
    s += bytes([3, 1, 1600 >> 8, 1600 & 0xFF]) + rnd.randbytes(1600)
    s += bytes([2, 1, len(block) >> 8, len(block) & 0xFF]) + block
    struct.pack_into('>I', s, 0, len(s) - 8)
    struct.pack_into('>I', s, 4, (sum(s[8:]) + (0x53463344 if word == 0xF332 else 0)) & 0xFFFFFFFF)
    return bytes(s)


def camp_of(s):
    q = BLOCKS_AT
    while q + 4 <= len(s):
        n = s[q + 2] << 8 | s[q + 3]
        if s[q] == 2: return s[q + 4:q + 4 + n]
        q += 4 + n


def head_ok(s, word):
    size8, total = struct.unpack_from('>II', s, 0)
    return size8 + 8 == len(s) and total == (sum(s[8:]) + (0x53463344 if word == 0xF332 else 0)) & 0xFFFFFFFF


def container(name, data, dev=0):
    rec = json.dumps({'format': 1, 'runtime': 'campconv_check', 'sf3sync': 'unknown', 'profile': 'Base', 'mods': []}).encode()
    h = (64 + len(rec) + 15) & ~15
    b = bytearray(h + len(data))
    b[0:8] = b'SF3PCSAV'
    struct.pack_into('<HHII', b, 8, 1, h, len(data), __import__('zlib').crc32(data))
    b[20], b[21] = dev, 0
    b[24:24 + len(name)] = name.encode()
    b[36:46] = b'Synthetic '
    struct.pack_into('<II', b, 48, 0, len(rec))
    b[64:64 + len(rec)] = rec
    b[h:] = data
    return bytes(b)


def data_of(path):
    b = open(path, 'rb').read()
    h, n = struct.unpack_from('<HI', b, 10)
    return b[h:h + n]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('out'); ap.add_argument('--exe', required=True)
    ap.add_argument('--image'); ap.add_argument('--record', default='SF3SYNC_01')
    a = ap.parse_args()
    shutil.rmtree(a.out, ignore_errors=True); os.makedirs(a.out)
    rnd, res, ok = random.Random(20261221), [], True

    def check(t, c, info=''):
        nonlocal ok
        ok &= bool(c); res.append(dict(check=t, ok=bool(c), info=str(info)[:300]))
        print(('PASS ' if c else 'FAIL ') + t + (f'  ({info})' if info and not c else ''), flush=True)

    def run(*args):
        r = subprocess.run([a.exe] + list(args), capture_output=True, text=True, cwd=os.path.dirname(a.exe))
        return r.returncode, r.stdout + r.stderr

    for v in (1, 2, 3):
        for win in (True, False):
            for word in ((0xF310, 0xF332) if v == 1 and win else (0xF310,)):
                tag = f'v{v}{"" if win else "_nowin"}{"_pd" if word == 0xF332 else ""}'
                d = os.path.join(a.out, tag)
                pcb = pc_block(rnd, v, win)
                save = save_with(pcb, rnd, word)
                os.makedirs(os.path.join(d, 'saves', 'internal'))
                open(os.path.join(d, 'saves', 'internal', 'SF3SYNC_01.sf3sav'), 'wb').write(container('SF3SYNC_01', save))
                img = os.path.join(d, 'out.bkr')
                rc, out = run('--saves', os.path.join(d, 'saves'), '--export-saves', img, '--format', 'bkr')
                rc2, out2 = run('--saves', os.path.join(d, 'sat'), '--import-saves', img, '--to', 'internal')
                rc3, out3 = run('--saves', os.path.join(d, 'raw'), '--list-saves', img)
                back = os.path.join(d, 'sat', 'internal', 'SF3SYNC_01.sf3sav')
                want = saturn_block(pcb, v, win)
                check(f'{tag}: the export says it converted the block, the import says it converted it back',
                      rc == 0 and 'into the Saturn' in out and rc2 == 0 and 'into the PC' in out2, out + out2)
                if not os.path.isfile(back): check(f'{tag}: the import wrote the save', False); continue
                # the image's own save: what the program's import takes before converting is the image's; read it by exporting
                # nothing else: the converted-back container's data must be the synthetic save exactly
                check(f'{tag}: export then import gives the synthetic save byte for byte', data_of(back) == save,
                      f'{len(data_of(back))} vs {len(save)}')
                # the Saturn block itself: the exported image's save, read with this script from the image's file list
                n_sat = SAT_BYTES[v] - (0 if win else WIN)
                check(f'{tag}: the image holds a save {len(save) - len(pcb) + n_sat} bytes long (the Saturn block {n_sat})',
                      f'SF3SYNC_01    {len(save) - len(pcb) + n_sat} bytes' in out3, out3)
                sat_save = save_from_image(img)
                if sat_save is not None:
                    check(f'{tag}: the image\'s block is the Saturn layout, field by field', camp_of(sat_save) == want,
                          f'{len(camp_of(sat_save) or b"")} vs {len(want)}')
                    check(f'{tag}: the image\'s save has its size word and sum right', head_ok(sat_save, word))
    if a.image:
        d = os.path.join(a.out, 'image')
        rc, out = run('--saves', os.path.join(d, 'saves'), '--import-saves', a.image, '--to', 'cartridge')
        p = os.path.join(d, 'saves', 'cartridge', a.record + '.sf3sav')
        check('the image: imported, its campaign block converted', rc == 0 and 'into the PC' in out and os.path.isfile(p), out)
        if os.path.isfile(p):
            s = data_of(p); P = camp_of(s); S = camp_of(save_from_image(a.image) or b'')
            if S and P:
                v = P[0] if P[0] in (1, 2, 3) else 1
                check(f'the image: the PC block (version {P[0]}, bank {P[1]}, mode {P[2]}) holds the Saturn block\'s fields',
                      saturn_block(P, v, len(S) == SAT_BYTES[v]) == S)
            rc, out = run('--saves', os.path.join(d, 'saves'), '--export-saves', os.path.join(d, 'back.bcr'), '--format', 'bcr')
            check('the image: its export gives the image\'s save back', save_from_image(os.path.join(d, 'back.bcr')) == save_from_image(a.image))
    json.dump(res, open(os.path.join(a.out, 'campconv.json'), 'w'), indent=1)
    print(f'{sum(r["ok"] for r in res)} PASS, {sum(not r["ok"] for r in res)} FAIL')
    return 0 if ok else 1


def save_from_image(path, name=b'SF3SYNC_01'):
    """a file's bytes from a raw backup image (64- or 512-byte blocks): its first block {0x80000000, name 11, language,
    comment 10, date 4, size 4}, then its list of further blocks (u16 each, 0 after the last) and its data, running on through
    the listed blocks after their 4-byte head (the list's own later blocks are its first entries)"""
    m = open(path, 'rb').read()
    B = 64 if len(m) == 32768 else 512
    for k in range(2, len(m) // B):
        first = m[k * B:(k + 1) * B]
        if first[0:4] != b'\x80\x00\x00\x00' or first[4:15].rstrip(b'\0') != name: continue
        size = struct.unpack_from('>I', first, 30)[0]
        stream, lst, used, i = bytearray(first[34:]), [], 0, 0
        while True:
            while i + 2 > len(stream):
                if used >= len(lst): return None
                stream += m[lst[used] * B + 4:(lst[used] + 1) * B]; used += 1
            w = stream[i] << 8 | stream[i + 1]
            i += 2
            if w == 0: break
            lst.append(w)
        while used < len(lst):
            stream += m[lst[used] * B + 4:(lst[used] + 1) * B]; used += 1
        return bytes(stream[i:i + size])
    return None


if __name__ == '__main__':
    sys.exit(main())
