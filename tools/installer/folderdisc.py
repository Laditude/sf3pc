"""A disc as files (P7, docs/INSTALL.md "A disc folder"): the layout file the installer writes beside a disc's files, and
the same disc read back from the folder, sector for sector, as the program's disc layer reads it (p0/src/cdfile.cpp,
folder mode).

A disc folder holds the files of the disc's root directory under their own names, `_disc/system.bin` (the data
track's sectors before its first file: the system area with IP.BIN, the volume descriptors, the path tables and the
directory), `_disc/trackNN.bin` (each audio track as the image has it, 2,352 bytes a sector) and `layout.txt`:

    SF3PC-DISC 1
    DATA 1 MODE1/2352 0 216239          the data track: number, mode, first sector (LBA), sectors
    SYSTEM 47 _disc/system.bin          its first 47 sectors (2,048 bytes each) from this file
    AUDIO 2 216239 216389 _disc/track02.bin    an audio track: number, its file's first LBA, INDEX 01's LBA, the file
    LEADOUT 217012

Every other sector of the data track is the file whose directory entry (read from SYSTEM's sectors) covers it, read
from that file at (LBA - its LBA) x 2,048 and padded with zeros past its end, else zeros. Entries outside the data
track (CDDA2, the audio track's own entry) are only directory entries. A raw sector (the CD block's drive reads them)
is made up: sync, header (the sector's MSF, mode 1), the user data, EDC and ECC (ECMA-130 annex A and B).
"""
import os, struct

MAGIC = 'SF3PC-DISC 1'
MAGIC2 = 'SF3PC-DISC 2'            # the same lines plus FILE extents and UNIT rows (a translated release's patched units)
SYNC = b'\x00' + b'\xff' * 10 + b'\x00'


def write_layout(folder, data_track, data_sectors, system_sectors, audio, leadout, mode='MODE1/2352', extra=None):
    """AUDIO: [(track, file's first LBA, INDEX 01's LBA, path relative to FOLDER)]. EXTRA: more layout lines (FILE and
    UNIT rows, units.layout_lines): the layout is then version 2 (p0/src/cdfile.cpp takes those lines from version 2 only)"""
    lines = [MAGIC2 if extra else MAGIC,
             '# A disc as files (SF3PC docs/INSTALL.md): written by tools/installer; the program reads it (p0/src/cdfile.cpp)',
             f'DATA {data_track} {mode} 0 {data_sectors}',
             f'SYSTEM {system_sectors} _disc/system.bin']
    lines += [f'AUDIO {t} {l0} {l1} {p}' for t, l0, l1, p in audio]
    lines.append(f'LEADOUT {leadout}')
    lines += extra or []
    p = os.path.join(folder, 'layout.txt')
    with open(p + '.part', 'w', encoding='ascii', newline='\n') as f: f.write('\n'.join(lines) + '\n')
    os.replace(p + '.part', p)


def read_layout(folder):
    lay = {'audio': []}
    with open(os.path.join(folder, 'layout.txt'), encoding='ascii') as f:
        if f.readline().strip() not in (MAGIC, MAGIC2): raise ValueError(f'{folder}/layout.txt: not a disc layout ({MAGIC})')
        for ln in f:
            w = ln.split()
            if not w or w[0].startswith('#'): continue
            if w[0] == 'DATA': lay.update(track=int(w[1]), mode=w[2], lba=int(w[3]), sectors=int(w[4]))
            elif w[0] == 'SYSTEM': lay.update(system_sectors=int(w[1]), system=w[2])
            elif w[0] == 'AUDIO': lay['audio'].append((int(w[1]), int(w[2]), int(w[3]), w[4]))
            elif w[0] == 'LEADOUT': lay['leadout'] = int(w[1])
    return lay


def directory(system, root_lba=None):
    """[(id, name, lba, size, flags)] of the root directory held in SYSTEM's sectors (ids as GFS counts them: "." 0,
    ".." 1)"""
    pvd = system[16 * 2048:17 * 2048]
    if pvd[1:6] != b'CD001': raise ValueError('no ISO 9660 volume at sector 16')
    rl, rs = struct.unpack_from('<I', pvd, 156 + 2)[0], struct.unpack_from('<I', pvd, 156 + 10)[0]
    d = system[rl * 2048:rl * 2048 + rs]
    if len(d) < rs: raise ValueError('the directory lies past the system sectors')
    out, o = [], 0
    while o < len(d):
        n = d[o]
        if not n:
            o = (o // 2048 + 1) * 2048; continue
        lba, size = struct.unpack_from('<I', d, o + 2)[0], struct.unpack_from('<I', d, o + 10)[0]
        name = d[o + 33:o + 33 + d[o + 32]].decode('ascii', 'replace').split(';')[0]
        out.append((len(out), name, lba, size, d[o + 25]))
        o += n
    return out


class FolderDisc:
    """the data track of a disc folder, as the program reads it"""
    def __init__(self, folder):
        self.folder = folder
        self.lay = read_layout(folder)
        self.system = open(os.path.join(folder, self.lay['system']), 'rb').read()
        if len(self.system) != self.lay['system_sectors'] * 2048: raise ValueError('system.bin: not SYSTEM sectors long')
        self.entries = directory(self.system)
        self.extents = []                                   # (lba, sectors, path, size)
        for i, name, lba, size, fl in self.entries:
            if i < 2 or fl & 2 or lba >= self.lay['sectors']: continue
            self.extents.append((lba, (size + 2047) // 2048, os.path.join(folder, name), size))
        self.extents.sort()

    def files(self):
        return [(lba, path, size) for lba, n, path, size in self.extents]

    def track(self):
        """every sector's user data in LBA order, as (lba, 2,048 bytes) runs: (first LBA, bytes)"""
        lay, pos = self.lay, 0
        yield 0, self.system
        pos = lay['system_sectors']
        for lba, n, path, size in self.extents:
            if lba < pos: raise ValueError(f'{os.path.basename(path)} overlaps the sectors before it')
            if lba > pos: yield pos, bytes((lba - pos) * 2048)
            b = open(path, 'rb').read()
            if len(b) != size: raise ValueError(f'{os.path.basename(path)}: {len(b)} bytes, the directory says {size}')
            yield lba, b + bytes(n * 2048 - size)
            pos = lba + n
        if pos < lay['sectors']: yield pos, bytes((lay['sectors'] - pos) * 2048)


# ---- raw sectors (ECMA-130): what the program makes up for a sector it holds only the user data of ---------------
def _tables():
    edc = []
    for i in range(256):
        e = i
        for _ in range(8): e = (e >> 1) ^ (0xD8018001 if e & 1 else 0)
        edc.append(e)
    f, b = [0] * 256, [0] * 256
    for i in range(256):
        j = (i << 1) ^ (0x11D if i & 0x80 else 0)
        f[i] = j
        b[i ^ j] = i
    return edc, f, b


EDC_T, ECC_F, ECC_B = _tables()


def _ecc_block(s, major_count, minor_count, major_mult, minor_inc, dest):
    size = major_count * minor_count
    for major in range(major_count):
        index = (major >> 1) * major_mult + (major & 1)
        a = b = 0
        for _ in range(minor_count):
            t = s[0xC + index]
            index += minor_inc
            if index >= size: index -= size
            a ^= t; b ^= t
            a = ECC_F[a]
        a = ECC_B[ECC_F[a] ^ b]
        s[dest + major] = a
        s[dest + major + major_count] = a ^ b


def raw_sector(lba, data):
    """the 2,352 bytes of mode-1 sector LBA holding DATA"""
    s = bytearray(2352)
    s[0:12] = SYNC
    fad = lba + 150
    bcd = lambda v: (v // 10) << 4 | v % 10
    s[12:16] = bytes([bcd(fad // 4500), bcd(fad // 75 % 60), bcd(fad % 75), 1])
    s[16:2064] = data
    e = 0
    for x in s[0:2064]: e = EDC_T[(e ^ x) & 0xFF] ^ (e >> 8)
    struct.pack_into('<I', s, 2064, e)
    _ecc_block(s, 86, 24, 2, 86, 0x81C)
    _ecc_block(s, 52, 43, 86, 88, 0x8C8)
    return bytes(s)
