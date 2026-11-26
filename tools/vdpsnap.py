"""VDP snapshots: the video hardware state a frame is made from, in a neutral file the reference renderer
(runtime/video/ref) reads. Read from Beetle save states with SF3Sync's own state reader (emu/beetle.py, used
read-only through SF3SYNC_ROOT); nothing here knows the emulator's internals beyond the names of the saved variables.

    python tools/vdpsnap.py dump STATE OUT.vdps                  # the state as it is (no reference frame)
    python tools/vdpsnap.py dump STATE OUT.vdps --ref CUE [--png OUT.png]
        # runs Beetle headless from the state until VDP1's buffers change, and stores the pair the renderer needs:
        # VDP1 (VRAM, registers) from the state before the change, VDP2 (VRAM, colour RAM, registers) from the one
        # after, Beetle's next frame as the reference, and Beetle's framebuffers for the isolated VDP1/VDP2 checks
    python tools/vdpsnap.py info OUT.vdps

File: "SF3VDPS1", u32 block count, then blocks {char tag[4], u32 size, bytes, zero pad to 4}. Little-endian sizes;
the memories are in the Saturn's byte order (big-endian 16-bit words).
    V1RM  VDP1 VRAM (512 KB)              V1FB  VDP1 framebuffers 0 and 1 (2 x 256 KB, 512 x 256 x 16 bit)
    V2RM  VDP2 VRAM (512 KB)              V2CR  VDP2 colour RAM (4 KB)
    V2RG  VDP2 registers (512 bytes, as at 0x25F80000)
    META  text, one "key=value" per line: VDP1 registers (tvmr fbcr ptmr ewdr ewlr ewrr), the buffer being drawn
          (fb_draw: the other one is displayed), the latched clip and local values, the source and frame indexes
    REF0  optional: u32 width, u32 height, RGB 8-bit rows (Beetle's frame)
    V1Rm, V1Rp  optional: VDP1 VRAM one frame before / after V1RM (the replay may pick the one that drew the buffer)

The files hold the game's graphics: they stay under Work/sf3pc, never in the repository.
VDPSNAP_CORE (environment): the libretro core that runs the state (default libretro_host's); a state from another
build of the core (the SF3Sync session's tracing core, P:/sf3-toolchain/beetle-saturn) needs that build.
"""
import os, sys, struct, argparse, tempfile, zlib

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
ROOT = os.path.normpath(os.environ.get('SF3SYNC_ROOT', os.path.join(REPO, '..', 'SF3Sync', 'sf3sync')))
PROJECT = os.path.normpath(os.path.join(ROOT, '..', '..'))
WORK = os.environ.get('SF3_WORK', os.path.join(PROJECT, 'Work'))
sys.path.insert(0, os.path.join(ROOT, 'emu'))
import beetle                                    # SF3Sync's state reader (read-only use)

MAGIC = b'SF3VDPS1'
# the reference frames show every line (the project's default options crop 8 at each end)
REF_OPTIONS = {'beetle_saturn_initial_scanline': '0', 'beetle_saturn_last_scanline': '239',
               'beetle_saturn_horizontal_overscan': '0'}


def _u32(b): return struct.unpack('<I', b[:4])[0] if len(b) >= 4 else b[0]
def _s32(b): return struct.unpack('<i', b[:4])[0]


def from_sections(s):
    """the VDP parts of a state's sections -> dict of blocks (bytes) and meta (dict)"""
    v1, v2 = s['VDP1'], s['VDP2']
    # older cores saved the VDP1 variables without the "VDP1_" prefix
    v1 = dict(v1, **{('VDP1_' + k): x for k, x in v1.items() if not k.startswith('VDP1_')})
    regs = struct.unpack('<256H', v2['RawRegs'])
    meta = {
        'tvmr': v1['VDP1_TVMR'][0], 'fbcr': v1['VDP1_FBCR'][0], 'ptmr': v1['PTMR'][0],
        'ewdr': struct.unpack('<H', v1['EWDR'])[0], 'ewlr': struct.unpack('<H', v1['EWLR'])[0],
        'ewrr': struct.unpack('<H', v1['EWRR'])[0], 'edsr': v1['EDSR'][0],
        'fb_draw': v1['FBDrawWhich'][0], 'drawing': v1['DrawingActive'][0],
        'sysclip_x': _s32(v1['VDP1_SysClipX']), 'sysclip_y': _s32(v1['VDP1_SysClipY']),
        'userclip_x0': _s32(v1['VDP1_UserClipX0']), 'userclip_y0': _s32(v1['VDP1_UserClipY0']),
        'userclip_x1': _s32(v1['VDP1_UserClipX1']), 'userclip_y1': _s32(v1['VDP1_UserClipY1']),
        'local_x': _s32(v1['VDP1_LocalX']), 'local_y': _s32(v1['VDP1_LocalY']),
        'v2_vcounter': _s32(v2['VCounter']), 'cram_mode': v2['CRAM_Mode'][0],
    }
    blocks = {
        'V1RM': beetle.be16_words(v1['VRAM']),
        'V1FB': beetle.be16_words(v1['&FB[0][0]']),
        'V2RM': beetle.be16_words(v2['VRAM']),
        'V2CR': beetle.be16_words(v2['CRAM']),
        'V2RG': struct.pack('>256H', *regs),
    }
    return blocks, meta


def write(path, blocks, meta, ref=None):
    out = [MAGIC]
    items = list(blocks.items())
    items.append(('META', ''.join(f'{k}={v}\n' for k, v in meta.items()).encode()))
    if ref is not None:
        w, h, rgb = ref
        items.append(('REF0', struct.pack('<II', w, h) + rgb))
    out.append(struct.pack('<I', len(items)))
    for tag, data in items:
        out.append(tag.encode() + struct.pack('<I', len(data)) + data + b'\0' * ((4 - len(data) % 4) % 4))
    with open(path, 'wb') as f: f.write(b''.join(out))


def read(path):
    d = open(path, 'rb').read()
    assert d[:8] == MAGIC, 'not a VDP snapshot'
    n = struct.unpack_from('<I', d, 8)[0]; p = 12; blocks = {}
    for _ in range(n):
        tag = d[p:p + 4].decode(); ln = struct.unpack_from('<I', d, p + 4)[0]
        blocks[tag] = d[p + 8:p + 8 + ln]; p += 8 + ln + ((4 - ln % 4) % 4)
    meta = {}
    for line in blocks.pop('META', b'').decode().splitlines():
        k, _, v = line.partition('='); meta[k] = v
    return blocks, meta


# ---- VDP1 command list walk (the survey and the info command) ----------------------------------------------------
def vdp1_commands(vram, limit=4096):
    """yield (address, 32-byte command) in VDP1's order: jumps, calls and returns followed, skipped ones left out"""
    a, ret, seen = 0, None, 0
    while seen < limit:
        seen += 1
        c = vram[a:a + 32]
        ctrl = struct.unpack_from('>H', c)[0]
        if ctrl & 0x8000: return
        jp = (ctrl >> 12) & 7
        if not jp & 4: yield a, c
        link = struct.unpack_from('>H', c, 2)[0] * 8 & 0x7FFFF
        j = jp & 3
        if j == 0: a = (a + 32) & 0x7FFFF
        elif j == 1: a = link
        elif j == 2:
            if ret is None: ret = (a + 32) & 0x7FFFF
            a = link
        else:
            if ret is not None: a, ret = ret, None
            else: a = (a + 32) & 0x7FFFF


# ---- reference frames from Beetle -------------------------------------------------------------------------------
def _sections_of(raw):
    fd, p = tempfile.mkstemp(suffix='.mdfn', dir=os.path.join(WORK, 'sf3pc', 'vdp_ref'))
    os.close(fd)
    try:
        with open(p, 'wb') as f: f.write(raw)
        return beetle.sections(p)
    finally:
        os.remove(p)


def _frame_rgb(host):
    data, w, h, pitch = host.frame
    rgb = bytearray(w * h * 3)
    for y in range(h):
        row = data[y * pitch:y * pitch + w * (4 if host.pixfmt == 1 else 2)]
        o = y * w * 3
        if host.pixfmt == 1:
            rgb[o:o + w * 3:3] = row[2::4]; rgb[o + 1:o + w * 3:3] = row[1::4]; rgb[o + 2:o + w * 3:3] = row[0::4]
        else:
            px = struct.unpack('<%dH' % w, row)
            for x, v in enumerate(px):
                rgb[o + 3 * x:o + 3 * x + 3] = bytes(((v >> 11) << 3, ((v >> 5) & 63) << 2, (v & 31) << 3))
    return w, h, bytes(rgb)


def write_png(path, w, h, rgb):
    raw = b''.join(b'\0' + rgb[y * w * 3:(y + 1) * w * 3] for y in range(h))
    ch = lambda t, d: struct.pack('>I', len(d)) + t + d + struct.pack('>I', zlib.crc32(t + d) & 0xffffffff)
    with open(path, 'wb') as f:
        f.write(b'\x89PNG\r\n\x1a\n' + ch(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, 2, 0, 0, 0))
                + ch(b'IDAT', zlib.compress(raw, 6)) + ch(b'IEND', b''))


def state_raw(path):
    d = open(path, 'rb').read()
    if d[:8] == b'#RZIPv\x01#': d = beetle.rzip(d)
    return d


_hosts = {}
def host_for(cue, cart):
    import libretro_host
    key = (cue, cart)
    if key not in _hosts:
        for k in list(_hosts):
            _hosts.pop(k).close()
        kw = {'core': os.environ['VDPSNAP_CORE']} if os.environ.get('VDPSNAP_CORE') else {}
        h = libretro_host.Host(options=dict(REF_OPTIONS, beetle_saturn_cart=cart), **kw)
        h.load_game(cue)
        _hosts[key] = h
    return _hosts[key]


def reference_pair(state, cue, max_frames=10, vdp1_lag=0):
    """run Beetle from the state; return (blocks, meta, (w, h, rgb)).

    VDP1 draws into one buffer from a frame change (a swap of its two buffers) to the next, and the buffer is shown
    after that. So: the first swap k1 (the draw buffer flips between states k1 - 1 and k1) starts a drawing from the
    list in VRAM; VDP1 VRAM is taken from state k1 + vdp1_lag (0, measured: the state at the end of the swap's frame
    holds the list that VDP1 draws; -1 is a frame early, the game rewrites lists and textures in VBlank). The next swap k2 puts
    that buffer on screen: VDP2 and the emulator's buffers come from state k2, the reference frame is the frame after
    it (k2 + 1)."""
    raw = state_raw(state)
    last = None
    for cart in ('Extended RAM (4MB)', 'Backup Memory', 'None'):
        try:
            h = host_for(cue, cart); h.load_state(raw); break
        except Exception as e:
            last = e
    else:
        raise RuntimeError(f'Beetle refused the state: {last}')
    S = [_sections_of(h.state_bytes())]
    swaps = []
    for k in range(1, max_frames + 1):
        h.run(1)
        S.append(_sections_of(h.state_bytes()))
        if S[k]['VDP1']['FBDrawWhich'] != S[k - 1]['VDP1']['FBDrawWhich']:
            swaps.append(k)
            if len(swaps) == 2: break
    if len(swaps) == 2:
        k1, k2 = swaps
        h.run(1)
        ref = _frame_rgb(h)
        b1, m1 = from_sections(S[k1 + vdp1_lag])
        b2, m2 = from_sections(S[k2])
        blocks = {'V1RM': b1['V1RM'], 'V1FB': b2['V1FB'], 'V2RM': b2['V2RM'], 'V2CR': b2['V2CR'], 'V2RG': b2['V2RG']}
        # the neighbouring states' VDP1 VRAM as well: the game can rewrite lists and textures while VDP1 draws, so
        # the replay can pick the one that drew the buffer (V1Rm: one frame earlier, V1Rp: one later)
        if k1 + vdp1_lag - 1 >= 0: blocks['V1Rm'] = from_sections(S[k1 + vdp1_lag - 1])[0]['V1RM']
        if k1 + vdp1_lag + 1 <= k2: blocks['V1Rp'] = from_sections(S[k1 + vdp1_lag + 1])[0]['V1RM']
        meta = {k: v for k, v in m1.items() if k not in ('fb_draw', 'v2_vcounter', 'cram_mode')}
        meta.update(fb_draw=m2['fb_draw'], v2_vcounter=m2['v2_vcounter'], cram_mode=m2['cram_mode'],
                    vdp1_from_frame=k1 + vdp1_lag, vdp2_from_frame=k2, ref_frame=k2 + 1,
                    cart=h.options['beetle_saturn_cart'])
        return blocks, meta, ref
    # fewer than two buffer changes (a still screen, VDP1 idle): the last state and the next frame
    h.run(1)
    ref = _frame_rgb(h)
    blocks, meta = from_sections(S[-1])
    meta.update(vdp1_from_frame=len(S) - 1, vdp2_from_frame=len(S) - 1, ref_frame=len(S), swaps=len(swaps),
                cart=h.options['beetle_saturn_cart'])
    return blocks, meta, ref


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest='cmd', required=True)
    d = sub.add_parser('dump'); d.add_argument('state'); d.add_argument('out')
    d.add_argument('--ref', help='a .cue: run Beetle for the reference pair'); d.add_argument('--png')
    d.add_argument('--lag', type=int, default=0, help='VDP1 VRAM from this state relative to the first swap (measured: 0)')
    i = sub.add_parser('info'); i.add_argument('snap')
    a = ap.parse_args()
    if a.cmd == 'dump':
        if a.ref:
            blocks, meta, ref = reference_pair(a.state, a.ref, vdp1_lag=a.lag)
        else:
            blocks, meta = from_sections(beetle.sections(a.state)); ref = None
        meta['source'] = os.path.basename(a.state)
        write(a.out, blocks, meta, ref)
        if ref and a.png: write_png(a.png, *ref)
    else:
        blocks, meta = read(a.snap)
        print({k: len(v) for k, v in blocks.items()}); print(meta)
        n = sum(1 for _ in vdp1_commands(blocks['V1RM']))
        print('vdp1 commands', n)


if __name__ == '__main__':
    main()
