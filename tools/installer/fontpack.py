"""The PC's smooth text fonts (FT1 / FT2, 10 Dec 2026: Text Font = Original, Smooth (style d, the default), Smooth pixel (style b)),
made at install from the player's own font: every X5 bank's base font (the word at +0 names it, 0x00200030 in S2/S3's layout: the
font at +0x30, 224 glyphs x 26 bytes) is read from the install folder, and SF3Sync's fontlib (tools/builder/fontlib.py: X003's glyph
routine and the tracing) draws each glyph larger.

    python -I tools/installer/fontpack.py FOLDER [--out DIR] [--scale 4]

Output (FOLDER/derived/fontpack, read by runtime/app/fontpack.cpp):
    index.txt     "sf3pc-fontpack 1", "scale S", "cell W H", "cols N", then one line per glyph texture: its key (16 hex digits) and
                  its cell; then "chr CODE WIDTH CELL" for codes 32-255 of the first font (its Message Shadow on; CELL -1: none),
                  for the PC's own menus (runtime/app/menu.cpp) to write in the game's font
    font_b.png    style b's cells (Smooth pixel), RGBA 8-bit: R the fill's coverage, G the faint edge's, B the shadow's, A the
    font_d.png    shadow's faint edge's (fontlib's four layers); style d's cells (Smooth)

The key is how the program finds a glyph in VDP1 memory, whatever its colours: X003's texture of the glyph (x003_glyph 0x06038CA8:
16 x 14 dots of 4 bits, the Message Shadow off (k 0) or on (k 2)), its 14 rows of four 16-bit words with the row's end code as X003
writes it (0xFFFF after the row's last dots when its last four are empty; a row's fourth word is then left from the glyph before,
so it counts as 0), FNV-1a 64 over those 112 bytes (big-endian words). A cell is the glyph's 16 x 14 texture area at S output pixels
a dot (fontlib's canvas starts 2 dots up and left of it). With an original Japanese disc (FT3, the owner's A of 11 Dec 2026) the pack also has
font_ja.png and font_jd.png: the same cells drawn with the Japanese discs' upright Latin letters (SF3Sync's jpfont.make_block: the missing
marks from the English font, the English widths exactly, so every line stays as it is laid out). The bold glyphs (k 1, 3) and the blocks have no cell: those draw as the
original. The textures are worked out from the disc's own bytes; the cells from fontlib's font (its '=' redrawn as two bars).
"""
import os, sys, struct, zlib, hashlib, argparse, importlib.util

FORMAT = 'sf3pc-fontpack 1'
STYLES = ('b', 'd')
JP_STYLES = {'ja': 'a', 'jd': 'd'}          # the Japanese English fonts (FT3 A): font_ja.png its own pixels, font_jd.png drawn smoothly
JP_BLOCK = 'jp_block.bin'                 # the Japanese disc's Latin font, kept in the pack: a later run without the disc still has it
FONT_BYTES = 224 * 26
OUT_DIR = os.path.join('derived', 'fontpack')
FNV_OFF, FNV_PRIME = 0xCBF29CE484222325, 0x100000001B3


def fontlib_mod(root=None):
    """SF3Sync's fontlib from the pipeline's tree (SF3SYNC_ROOT, discid.sf3sync_root)"""
    if root is None:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import discid
        root = discid.sf3sync_root()
    p = os.path.join(root, 'tools', 'builder', 'fontlib.py')
    sp = importlib.util.spec_from_file_location('sf3_fontlib', p)
    m = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(m)
    return m, p


def bank_font(head):
    """the base font of an X5 bank's first bytes, or None. Only Scenario 2 / 3's layout (word 0 = 0x00200030, 26-byte records), the one the
    game draws from (Scenario 1's text is converted to it). The original Scenario 1 disc's own banks (word 0 = 0x00200024) hold 28-byte
    records: read as 26-byte ones they gave a font of broken pieces, and the PC's own menu was written in it (R3, 12 Dec 2026)"""
    if len(head) < 4: return None
    w0 = struct.unpack_from('>I', head, 0)[0]
    if w0 != 0x00200030: return None
    o = w0 - 0x00200000
    f = head[o:o + FONT_BYTES]
    return bytes(f) if len(f) == FONT_BYTES else None


def jpfont_mod(root=None):
    """SF3Sync's jpfont (tools/builder/jpfont.py), or None in a tree without it"""
    if root is None:
        import discid
        root = discid.sf3sync_root()
    p = os.path.join(root, 'tools', 'builder', 'jpfont.py')
    if not os.path.isfile(p): return None
    sp = importlib.util.spec_from_file_location('sf3_jpfont', p)
    m = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(m)
    return m


def jp_block(jf, images, kept, say=print):
    """the Japanese Latin font: from the first of IMAGES (disc images) that is an original Japanese disc, else the one KEPT from an
    earlier run (a file), else None"""
    for p in images:
        try:
            import discid
            b = jf.jp_block_from_disc(discid.tracks_of(p)[0][2])       # (a .cue: its first track's file)
            say(f'  Japanese English font: from {os.path.basename(p)}')
            return b
        except Exception as ex:                    # (a translated disc, no disc, another release: the next one)
            say(f'  Japanese English font: not from {os.path.basename(p)}: {ex}')
    try:
        with open(kept, 'rb') as f: b = f.read()
        return b if len(b) == FONT_BYTES else None
    except OSError:
        return None


def find_fonts(folder):
    """every distinct base font of the X5 banks under FOLDER (its files' names X5*.BIN, the ports' _S1X5 / _S2X5 too), in a fixed
    order: [(sha1, bytes, first file)]"""
    seen = {}
    for d, dirs, files in os.walk(folder):
        dirs.sort()
        rel = os.path.relpath(d, folder)
        if rel.split(os.sep)[0] in ('logs', 'saves', 'derived') or rel.startswith('saves'): continue
        for f in sorted(files):
            u = f.upper()
            if not (u.endswith('.BIN') and (u.startswith('X5') or u[3:].startswith('X5'))): continue
            with open(os.path.join(d, f), 'rb') as fh: head = fh.read(0x400 + FONT_BYTES)
            fb = bank_font(head)
            if fb:
                h = hashlib.sha1(fb).hexdigest()
                if h not in seen: seen[h] = (h, fb, os.path.join(rel, f))
    return [seen[h] for h in sorted(seen)]


def canonical(rows):
    """X003's packed texture (14 rows of 16 dot values) as the key reads it: 112 bytes"""
    out = bytearray()
    for r in rows[:14]:
        w = [(r[4 * i] << 12) | (r[4 * i + 1] << 8) | (r[4 * i + 2] << 4) | r[4 * i + 3] for i in range(4)]
        if not w[3]:
            last = 0
            for i in range(3):
                if w[i]: last = i + 1
            w[last] = 0xFFFF               # (the end code; a row's fourth word after an earlier end code is left over: 0)
        out += struct.pack('>4H', *w)
    return bytes(out)


def key_of(canon):
    h = FNV_OFF
    for b in canon:
        h = ((h ^ b) * FNV_PRIME) & 0xFFFFFFFFFFFFFFFF
    return h


def png_rgba(w, h, px):
    """a PNG of w x h RGBA 8-bit pixels (bytes, rows top first)"""
    raw = b''.join(b'\0' + px[y * w * 4:(y + 1) * w * 4] for y in range(h))
    def chunk(t, d): return struct.pack('>I', len(d)) + t + d + struct.pack('>I', zlib.crc32(t + d) & 0xFFFFFFFF)
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, 6, 0, 0, 0))
            + chunk(b'IDAT', zlib.compress(raw, 9)) + chunk(b'IEND', b''))


def has_latin(f):
    """a font whose letters and marks are all drawn: no solid block (12 rows alike, not empty) for A-Z, a-z, $ or @"""
    for c in b'$@ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz':
        r = struct.unpack_from('>12H', f, (c - 32) * 26 + 2)
        if not any(r) or len(set(r)) == 1: return False
    return True


def build(fonts, fl, scale=4, cols=32, say=print, jp=None):
    """{key: cell}, {style: (w, h, rgba bytes)}: every glyph of every font, the Message Shadow off and on. JP: {a font's sha1: the
    font JP_STYLES draws its cells with}"""
    cw, ch = 16 * scale, 14 * scale
    ox, oy = -fl.X0 * scale, -fl.Y0 * scale          # (the texture's top left in fontlib's canvas)
    cells, keys, chars = [], {}, []
    menu_font = next((s for s, f, _ in fonts if has_latin(f)), fonts[0][0])       # the PC's own menus: an English font when there is one
    for sha, raw, src in fonts:
        fl.F = raw                                    # (the textures from the disc's own bytes: '=' as the disc has it)
        tex = {}
        for c in range(33, 256):
            for shadow in (False, True):
                tex[c, shadow] = key_of(canonical(fl._glyph(c, shadow=shadow)[1]))
        fl.load_font(raw)
        n0 = len(cells)
        for c in range(33, 256):
            if c in fl.BLOCK or not any(any(r) for r in fl.mask(c)): continue
            for shadow in (False, True):
                k = tex[c, shadow]
                if k in keys: continue
                keys[k] = len(cells)
                cells.append((c, shadow, sha))
        if sha == menu_font:
            chars = [(c, fl.width(c), keys.get(tex[c, True], -1) if c >= 33 else -1) for c in range(32, 256)]
        say(f'  font {sha[:10]} ({src}): {len(cells) - n0} glyph textures')
    rows = (len(cells) + cols - 1) // cols
    W, H = cols * cw, max(rows, 1) * ch
    atlases = {}
    for st in STYLES + (tuple(JP_STYLES) if jp else ()):
        img = bytearray(W * H * 4)
        cur = None
        for i, (c, shadow, sha) in enumerate(cells):
            if cur != sha:
                fl.load_font(jp[sha] if st in JP_STYLES else next(f for s, f, _ in fonts if s == sha)); cur = sha
            L = fl.layers(JP_STYLES.get(st, st), c, scale, shadow)
            x0, y0 = (i % cols) * cw, (i // cols) * ch
            for y in range(ch):
                lr = [L[n][oy + y] for n in ('fill', 'faint', 'shadow', 'sfaint')]
                p = ((y0 + y) * W + x0) * 4
                for x in range(cw):
                    xx = ox + x
                    img[p:p + 4] = bytes(min(255, max(0, round(l[xx] * 255))) for l in lr)
                    p += 4
        atlases[st] = (W, H, bytes(img))
        say(f'  style {st}: {len(cells)} cells, {W} x {H}')
    return keys, atlases, (cw, ch, cols, chars)


def write(out, keys, atlases, geom, scale, fonts, fontlib_sha):
    cw, ch, cols, chars = geom
    os.makedirs(out, exist_ok=True)
    for st, (w, h, px) in atlases.items():
        p = os.path.join(out, f'font_{st}.png')
        with open(p + '.part', 'wb') as f: f.write(png_rgba(w, h, px))
        os.replace(p + '.part', p)
    lines = [FORMAT, f'scale {scale}', f'cell {cw} {ch}', f'cols {cols}', 'fonts ' + ' '.join(s[:12] for s, _, _ in fonts),
             f'fontlib {fontlib_sha[:12]}']
    lines += [f'{k:016X} {i}' for k, i in sorted(keys.items(), key=lambda kv: kv[1])]
    lines += [f'chr {c} {w} {i}' for c, w, i in chars]
    p = os.path.join(out, 'index.txt')
    with open(p + '.part', 'w', encoding='ascii', newline='\n') as f: f.write('\n'.join(lines) + '\n')
    os.replace(p + '.part', p)


def make(folder, out=None, scale=4, root=None, say=print, images=()):
    """the pack for an install folder: {fonts, glyphs, out} (fonts 0: no X5 bank with a font, no pack written). IMAGES: the install's
    original disc images, for the Japanese English fonts"""
    fl, flp = fontlib_mod(root)
    fonts = find_fonts(folder)
    out = out or os.path.join(folder, OUT_DIR)
    if not fonts: return dict(fonts=0, glyphs=0, out=None)
    jf, kept, jp = jpfont_mod(root), os.path.join(out, JP_BLOCK), None
    blk = jp_block(jf, images, kept, say) if jf else None
    if blk:
        try:
            jp = {s: (jf.make_block(blk, f)[0] if jf.is_english_font(f) else f) for s, f, _ in fonts}
            if not any(jf.is_english_font(f) for _, f, _ in fonts): jp = None       # (no English text in this install: nothing to draw with it)
        except Exception as ex:
            say(f'  Japanese English font: {ex}')
    keys, atlases, geom = build(fonts, fl, scale, say=say, jp=jp)
    with open(flp, 'rb') as f: fsha = hashlib.sha1(f.read()).hexdigest()
    write(out, keys, atlases, geom, scale, fonts, fsha)
    if jp:
        with open(kept, 'wb') as f: f.write(blk)
    else:
        for n in [JP_BLOCK] + [f'font_{s}.png' for s in JP_STYLES]:
            if os.path.isfile(os.path.join(out, n)): os.remove(os.path.join(out, n))
    return dict(fonts=len(fonts), glyphs=len(keys), jp=bool(jp), out=out, font_sha1=[s for s, _, _ in fonts], fontlib_sha1=fsha)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('folder'); ap.add_argument('--out'); ap.add_argument('--scale', type=int, default=4)
    ap.add_argument('--image', action='append', default=[], help='an original Japanese disc image (the Japanese English fonts)')
    a = ap.parse_args()
    r = make(a.folder, a.out, a.scale, images=a.image)
    print(r if r['fonts'] else 'no X5 bank with a font: no pack')


if __name__ == '__main__':
    main()
