"""The SCU DSP in Beetle Saturn's save states (the reference emulator's states, read and patched as data; no emulator
code): the DSP's variables in the SCU section, the memory the DSP reaches (work RAM-H/L, the RAM cartridge, VDP1
VRAM), and the edits that start a test program in a state (runtime/scu_dsp/tests/README.md).

The state layout is Mednafen's ("MDFNSVST", sections of named variables, little-endian values). RetroArch's wrappers
(RASTATE, RZIP) are taken off. Work RAM is stored as little-endian 16-bit words (SF3Sync's emu/state_patch.py says
the same; that module is the project's state reader and is used read-only for the full-blob helpers here).
"""
import os, struct, zlib

SCU_VARS = [  # (name in the state, struct format) in the state's order; sizes checked against the state
    ('DSP.LastTS', '<i'), ('DSP.CycleCounter', '<i'), ('DSP.T0_Until', '<i'), ('DSP.State', '<I'),
    ('DSP_NextInstr', '<I'), ('DSP_NextInstrLooped', '<B'), ('DSP.PC', '<B'), ('DSP.RA', '<B'),
    ('DSP.FlagZ', '<B'), ('DSP.FlagS', '<B'), ('DSP.FlagV', '<B'), ('DSP.FlagC', '<B'), ('DSP.FlagEnd', '<B'),
    ('DSP.TOP', '<B'), ('DSP.LOP', '<H'), ('DSP.AC.T', '<Q'), ('DSP.P.T', '<Q'), ('DSP.CT', '<4B'),
    ('DSP.RX', '<I'), ('DSP.RY', '<I'), ('DSP.RAO', '<I'), ('DSP.WAO', '<I'),
    ('&DSP.DataRAM[0][0]', '<256I'), ('DSP_ProgRAM', '<256I'), ('DSP.PRAMDMABuf', '<256I'),
    ('DSP.PRAMDMABufCount', '<I')]

MEM_REGIONS = [  # (section, variable, Saturn base, size): stored as little-endian 16-bit words
    ('MAIN', 'WorkRAMH', 0x06000000, 0x100000), ('MAIN', 'WorkRAML', 0x00200000, 0x100000),
    ('CART_EXTRAM', 'LO', 0x02400000, 0x200000), ('CART_EXTRAM', 'HI', 0x02600000, 0x200000)]
VDP1_VRAM = ('VDP1', 'VRAM', 0x05C00000, 0x80000)        # stored as little-endian 16-bit words too


def unwrap(d, limit=None):
    """a state file's bytes -> the Mednafen state (or its first `limit` bytes, at least, when compressed)"""
    if d[:8] == b'#RZIPv\x01#':
        chunk, total = struct.unpack_from('<IQ', d, 8)
        p, out, got = 20, [], 0
        while p + 4 <= len(d) and got < total:
            n = struct.unpack_from('<I', d, p)[0]; p += 4
            if p + n > len(d): break
            out.append(zlib.decompress(d[p:p + n])); p += n; got += len(out[-1])
            if limit and got >= limit: break
        d = b''.join(out)
    if d[:7] == b'RASTATE':
        p = 8
        while p + 8 <= len(d):
            tag, ln = d[p:p + 4], struct.unpack_from('<I', d, p + 4)[0]
            if tag == b'MEM ': return d[p + 8:p + 8 + ln]
            p += 8 + ((ln + 7) & ~7)
    return d


def read_state(path, limit=None):
    with open(path, 'rb') as f:
        head = f.read(64)
        if limit and head[:8] == b'MDFNSVST':
            return head + f.read(limit - 64)
        if limit and head[:8] == b'#RZIPv#':
            return unwrap(head + f.read(0x30000), limit)
        return unwrap(head + f.read(), limit)


def sections(blob):
    """section name -> {variable: (offset, size)} (as far as the blob goes)"""
    assert blob[:8] == b'MDFNSVST', 'not a Mednafen state'
    p, out = 32, {}
    while p + 36 <= len(blob):
        name = blob[p:p + 32].rstrip(b'\0').decode('latin1'); ln = struct.unpack_from('<I', blob, p + 32)[0]
        q, end = p + 36, p + 36 + ln
        vs = out.setdefault(name, {})
        while q < min(end, len(blob)):
            nl = blob[q]; vn = blob[q + 1:q + 1 + nl].decode('latin1')
            if q + 5 + nl > len(blob): break
            sz = struct.unpack_from('<I', blob, q + 1 + nl)[0]
            vs[vn] = (q + 5 + nl, sz); q += 5 + nl + sz
        p = end
    return out


def dsp_vars(blob, secs=None):
    """the DSP's variables as a dict (lists for the RAMs)"""
    secs = secs or sections(blob)
    scu = secs['SCU']
    out = {}
    for name, fmt in SCU_VARS:
        o, sz = scu[name]
        assert struct.calcsize(fmt) == sz, (name, sz)
        v = struct.unpack_from(fmt, blob, o)
        out[name] = v[0] if len(v) == 1 else list(v)
    return out


def set_dsp_vars(blob, values, secs=None):
    """values: {variable: value} written into the SCU section (blob: a bytearray)"""
    secs = secs or sections(blob)
    scu = secs['SCU']
    fmts = dict(SCU_VARS)
    for name, v in values.items():
        o, sz = scu[name]
        fmt = fmts[name]
        if isinstance(v, (list, tuple)): struct.pack_into(fmt, blob, o, *v)
        else: struct.pack_into(fmt, blob, o, v)


def _region(secs, addr, n, vdp1=True):
    a = addr & 0x07FFFFFF
    regs = MEM_REGIONS + ([VDP1_VRAM] if vdp1 else [])
    for sec, var, base, size in regs:
        if base <= a and a + n <= base + size:
            o, sz = secs[sec][var]
            return o, a - base
    raise ValueError(f'{addr:08X}+{n} is not in a region the tests read')


def mem_read(blob, addr, n, secs=None):
    """n bytes of Saturn memory at addr (Saturn byte order) from the state"""
    secs = secs or sections(blob)
    o, rel = _region(secs, addr, n)
    s, e = rel & ~1, (rel + n + 1) & ~1
    raw = bytearray(blob[o + s:o + e]); raw[0::2], raw[1::2] = raw[1::2], raw[0::2]
    return bytes(raw[rel - s:rel - s + n])


def mem_write(blob, addr, data, secs=None):
    """data (Saturn byte order) written at addr in the state (blob: a bytearray)"""
    secs = secs or sections(blob)
    o, rel = _region(secs, addr, len(data))
    s, e = rel & ~1, (rel + len(data) + 1) & ~1
    raw = bytearray(blob[o + s:o + e]); raw[0::2], raw[1::2] = raw[1::2], raw[0::2]
    raw[rel - s:rel - s + len(data)] = data
    raw[0::2], raw[1::2] = raw[1::2], raw[0::2]
    blob[o + s:o + e] = raw


def region_bytes(blob, which, secs=None):
    """a whole region (Saturn byte order): 'wramh', 'wraml', 'cart', 'vdp1'"""
    secs = secs or sections(blob)
    if which == 'cart':
        return region_bytes(blob, 'cartlo', secs) + region_bytes(blob, 'carthi', secs)
    sec, var = {'wramh': ('MAIN', 'WorkRAMH'), 'wraml': ('MAIN', 'WorkRAML'), 'cartlo': ('CART_EXTRAM', 'LO'),
                'carthi': ('CART_EXTRAM', 'HI'), 'vdp1': ('VDP1', 'VRAM')}[which]
    o, sz = secs[sec][var]
    raw = bytearray(blob[o:o + sz]); raw[0::2], raw[1::2] = raw[1::2], raw[0::2]
    return bytes(raw)
