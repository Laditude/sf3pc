"""Checks for tools/installer/wcdata.py (weapon colours' tables on the PC, docs/PC_NATIVE.md section 32).

    python -I tools/installer/tests/test_wcdata.py

No disc data: a made-up header in the decomp tool's format (weapon_colours.py header_text: the INIT macros, WC_MODELS, WC_TEXN, the body ids).
Exit code: the number of FAILs."""
import os, sys, struct

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import wcdata

FAILS = []


def check(what, ok):
    print(f'  {"PASS" if ok else "FAIL"}  {what}')
    if not ok: FAILS.append(what)


def header(models, texn, body=(-2, -2), items=7, roles=40, pal=5, blobs=4):
    L = [f'#define WC_MODELS {models}', '#define WC_PAL_INIT ' + ', '.join(f'0x{0x8000 + i:04X}' for i in range(pal)),
         '#define WC_ITEMS_INIT ' + ', '.join(str((i * 7) % 256) for i in range(items)),
         '#define WC_HASH_INIT ' + ', '.join(f'0x{0x1000 + 3 * i:04X}' for i in range(models)),
         '#define WC_IDX_INIT ' + ', '.join(str(i % blobs) for i in range(models)),
         '#define WC_OFF_INIT ' + ', '.join(str(5 * i) for i in range(blobs)),
         f'#define WC_TEXN {texn}', '#define WC_T0_INIT ' + ', '.join(str(i) for i in range(texn)),
         f'#define WC_BODY_ID_A {body[0]}', f'#define WC_BODY_ID_B {body[1]}',
         '#define WC_ROLES_INIT ' + ', '.join(str(i % 200) for i in range(roles)), '']
    return '\n'.join(L)


d = wcdata.parse_header(header(12, 5, (916, 920)))
check('the header parses: sizes and body ids', d['models'] == 12 and d['texn'] == 5 and d['wc_body'] == [916, 920] and len(d['wc_roles']) == 40)
b = wcdata.pack(d)
u = wcdata.unpack(b)
check('pack/unpack round trip: every array equals its source at its length', all(u[k][:len(d[k])] == d[k] for k in wcdata.CAPS))
check('the file has the capacities\' size', len(b) == 12 + 4 * 8 + sum(w * c for _, w, c in wcdata.ARRAYS) + 4)
check('the hash padding is a halfword no model has', len(set(u['wc_hash'][12:])) == 1 and u['wc_hash'][12] not in d['wc_hash'])
check('big-endian halfwords (the data region\'s order)', b[12 + 32:12 + 32 + 2] == struct.pack('>H', d['wc_hash'][0]))
check('every other array is zero padded', all(x == 0 for x in u['wc_roles'][40:]) and all(x == 0 for x in u['wc_items'][7:]))
check('the padded models name an empty blob (idx -> off -> a zero polygon count past the real roles)',
      set(u['wc_idx'][12:]) == {4} and u['wc_off'][4] == 40 and u['wc_roles'][40] == 0 and all(x == 0 for x in u['wc_off'][5:]))
check('the real models keep their blobs', u['wc_idx'][:12] == d['wc_idx'] and u['wc_off'][:4] == d['wc_off'])
n = wcdata.CAPS['wc_hash']
check('wc_head members (second layout): hash +16, idx +16+2N, t0 +16+3N',
      wcdata.HEAD_AT == {'wc_hash': 16, 'wc_idx': 16 + 2 * n, 'wc_t0': 16 + 3 * n} and wcdata.HEAD_SIZE == 16 + 3 * n + wcdata.CAPS['wc_t0'])
first = {k for k, _, _ in wcdata.ARRAYS}
second = (first - set(wcdata.HEAD_AT)) | {'wc_head'}
check('either layout\'s symbols are complete; one missing array is not', wcdata.symbols_complete(first) and wcdata.symbols_complete(second)
      and not wcdata.symbols_complete(second - {'wc_head'}) and not wcdata.symbols_complete(first - {'wc_pal'}))
try:
    wcdata.pack(wcdata.parse_header(header(wcdata.CAPS['wc_hash'] + 1, 3)))
    check('too many models are refused (TooBig)', False)
except wcdata.TooBig:
    check('too many models are refused (TooBig)', True)
bad = bytearray(b); bad[100] ^= 1
try:
    wcdata.unpack(bytes(bad)); check('a damaged file is refused (CRC)', False)
except ValueError:
    check('a damaged file is refused (CRC)', True)
s = wcdata.stub_header()
check('the stub is sizes only: no number but 0 in the INIT lists, -2 body ids', all(set(l.split(' ', 2)[2].split(', ')) == {'0'} for l in s.splitlines() if '_INIT ' in l)
      and 'wc_body[2] = { -2, -2 }' in s)
check('the stub parses as a header of the caps\' sizes', wcdata.parse_header(s.replace('#define WC_BODY_ID_A ((int)wc_body[0])', '#define WC_BODY_ID_A -2')
                                                                          .replace('#define WC_BODY_ID_B ((int)wc_body[1])', '#define WC_BODY_ID_B -2'))['models'] == wcdata.CAPS['wc_hash'])
print(f'{len(FAILS)} FAIL(s)')
sys.exit(len(FAILS))
