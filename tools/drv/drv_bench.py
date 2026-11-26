"""The native sound driver against the original on SF3Sync's tick bench (P3: "driver register writes equal the tick
bench's"). The original runs in SF3Sync's tools/m68kemu.py through its tools/drv68k/tickbench.py (read-only, from
SF3SYNC_ROOT), the native build in tools/drv/drvbench.exe (tools/drv/build.py); both start from the same sound RAM
and get the same host events before the same ticks, and every tick's chip writes (address, size, value, in order),
host interface (0x400-0xFFF) and work area (0x7000-0x9DFF) are compared.

    python -I tools/drv/drv_bench.py state STATE [--ticks N] [--cmd T:CODE:PARAMS ...]
        from a Beetle state's sound RAM (the original driver as the game left it running), as tickbench.py
    python -I tools/drv/drv_bench.py boot SOUND.ENV [--ticks N] [--cmd ...]
        from the driver's reset, sound RAM as tickbench.py --boot makes it (the image at 0, its area map at 0xA000)
    python -I tools/drv/drv_bench.py stream DIR [--ticks N] [--from-tick T]
        a recorded command stream (sf3pc --sound-record DIR: the sound RAM when the game started the sound CPU, then
        every command the game sent and every byte it wrote to sound RAM, with their sample times): the reset, then
        each host event before the first tick at or after its sample, with an extra main-loop pass (no timer event,
        logged as a "p" line) between a command and the host's writes after it
Common: --exe (default Work/sf3pc/m1/drvbench/drvbench.exe), --work DIR (logs; default Work/sf3pc/m1/bench/NAME),
--name NAME. Prints the verdict ("equal" or the first tick that differs and how) and writes DIR/result.json.
"""
import os, sys, json, zlib, struct, argparse, subprocess, time
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
ROOT = os.path.normpath(os.environ.get('SF3SYNC_ROOT', os.path.join(REPO, '..', 'SF3Sync', 'sf3sync')))
PROJECT = os.path.normpath(os.environ.get('SF3_PROJECT') or os.path.join(REPO, '..'))
WORK = os.environ.get('SF3_WORK', os.path.join(PROJECT, 'Work'))
sys.path.insert(0, os.path.join(ROOT, 'tools', 'drv68k'))
sys.path.insert(0, os.path.join(ROOT, 'tools'))
sys.path.insert(0, os.path.join(ROOT, 'emu'))
import tickbench as TB                                       # SF3Sync's bench (the original's side)


# the bits the C driver is known to set otherwise (SF3Sync decomp/drv68k/README.md "The whole driver": the song stop,
# 0x1C42, looks a song up with a leftover D2 as the bank; the C looks up bank 0): left out of the comparison and counted,
# as tickbench.py --mask does
MASKS = [(0x421, 0x04), (0x422, 0x01), (0x423, 0x40)]


def masked(h, w):
    h, w = bytearray(h), bytearray(w)
    for a, bits in MASKS:
        if 0x400 <= a < 0x1000: h[a - 0x400] &= ~bits & 0xFF
        if 0x7000 <= a < 0x9E00: w[a - 0x7000] &= ~bits & 0xFF
    return bytes(h), bytes(w)


def line(t, clock, host, work, writes):
    mh, mw = masked(host, work)
    return f'{t} {clock} {zlib.crc32(mh):08X} {zlib.crc32(mw):08X} {zlib.crc32(host) ^ zlib.crc32(work):08X}' + ''.join(
        f' {a:06X}/{n}={v:X}' for a, n, v in writes)


SYMS = {}                                    # an image's driver (the builder's C build): its SOUND.ENV.syms.json


def run_original(ram, ticks, events, boot, out):
    """the original in m68kemu: the log lines (and the boot line)"""
    B = TB.Bench(ram, bytes(0x1000), syms=SYMS or None)
    lines = []
    if boot:
        w, h, r, n = B.boot()
        lines.append(f'boot {len(w)} {zlib.crc32(h):08X} {zlib.crc32(r):08X} {zlib.crc32(bytes(B.cpu.scsp)):08X}'
                     + ''.join(f' {a:06X}/{k}={v:X}' for a, k, v in w))
    for t in range(ticks):
        for kind, a, b in events.get(t, ()):
            if kind == 'w':
                for i, x in enumerate(b): B.cpu.ram[(a + i) & 0x7FFFF] = x
            elif kind == 'pass':
                lines.append(extra_pass(B, t))
            else:
                B.command(a, b[:14])
        w, h, r = B.tick()
        lines.append(line(t, B.clock, h, r, w))
    open(out, 'w', newline='\n').write('\n'.join(lines) + '\n')
    return lines, B


def extra_pass(B, t):
    """a main-loop pass with no timer event (a stream's command taken before the host's next writes, as the runtime's
    driver takes it within a display line): its log line "p T ..." """
    c = B.cpu
    c.scsp_log = []
    if B.pass_fn is not None: B._run('pass', B.pass_fn)
    else: B._run('pass', B.top, until=B.top)
    if c.scsp[0x423] & 0x40: c.scsp[0x421] &= ~0x40
    h, r = bytes(c.ram[TB.HOST_AREA[0]:TB.HOST_AREA[1]]), bytes(c.ram[TB.WORK_AREA[0]:TB.WORK_AREA[1]])
    return 'p' + line(t, B.clock, h, r, c.scsp_log)


def write_sched(events, path):
    with open(path, 'w', newline='\n') as f:
        for t in sorted(events):
            for kind, a, b in events[t]:
                f.write(f'{t} {kind} {a:X} {b.hex() or "-"}\n')


def run_native(exe, ram_path, ticks, sched, boot, out):
    cmd = [exe, ram_path, '--ticks', str(ticks), '--out', out] + (['--sched', sched] if sched else []) + (['--boot'] if boot else [])
    for a, bits in MASKS: cmd += ['--mask', f'{a:X}:{bits:X}']
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode: raise SystemExit('drvbench failed:\n' + r.stdout + r.stderr)
    return open(out).read().split('\n')[:-1], r.stderr.strip()


def compare(orig, nat):
    """(the first differing line index or None, how, ticks that differ in the masked bits only)"""
    nmask = 0
    for i, (a, b) in enumerate(zip(orig, nat)):
        if a == b: continue
        pa, pb = a.split(' '), b.split(' ')
        if pa[0] == 'boot':
            return i, f'the reset: original {pa[1:5]}, native {pb[1:5]}; writes ' + first_write(pa[5:], pb[5:]), nmask
        if pa[:4] == pb[:4] and pa[5:] == pb[5:]:
            nmask += 1
            continue
        what = []
        if pa[1] != pb[1]: what.append(f'clock {pa[1]}/{pb[1]}')
        if pa[2] != pb[2]: what.append('host interface')
        if pa[3] != pb[3]: what.append('work area')
        if pa[5:] != pb[5:]: what.append('chip writes ' + first_write(pa[5:], pb[5:]))
        return i, f'tick {pa[0]}: ' + ', '.join(what), nmask
    if len(orig) != len(nat): return min(len(orig), len(nat)), f'lengths {len(orig)}/{len(nat)}', nmask
    return None, '', nmask


def first_write(wa, wb):
    k = next((j for j in range(min(len(wa), len(wb))) if wa[j] != wb[j]), min(len(wa), len(wb)))
    f = lambda w: w[k] if k < len(w) else 'none'
    return f'{k} of {len(wa)}/{len(wb)}: {f(wa)} / {f(wb)}'


def parse_cmds(cmds):
    ev = {}
    for s in cmds:
        t, code, *p = s.split(':')
        ev.setdefault(int(t), []).append(('cmd', int(code, 16), bytes.fromhex(p[0] if p else '')))
    return ev


def stream_events(d, from_tick=0):
    """a recording's host events as bench ticks: (sound RAM at the start, {tick: [events]}). The ticks follow the bench's
    clock (the original's timers from its own register writes), so they come from a first run of the original: an
    event at sample s goes before the first tick whose clock is at or past s. Returns the events by sample; the caller
    maps them"""
    ram = open(os.path.join(d, 'ram_start.bin'), 'rb').read()
    evs = []
    with open(os.path.join(d, 'host.log')) as f:
        for ln in f:
            p = ln.split()
            if len(p) < 3: continue
            s, kind, a = int(p[0]), p[1], int(p[2], 16)
            b = bytes.fromhex(p[3]) if len(p) > 3 and p[3] != '-' else b''
            evs.append((s, kind, a, b))
    return ram, evs


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('mode', choices=['state', 'boot', 'stream'])
    ap.add_argument('src')
    ap.add_argument('--ticks', type=int, default=600)
    ap.add_argument('--cmd', action='append', default=[])
    ap.add_argument('--exe', default=os.path.join(WORK, 'sf3pc', 'm1', 'drvbench', 'drvbench.exe'))
    ap.add_argument('--work')
    ap.add_argument('--name')
    ap.add_argument('--syms', help='the driver in the sound RAM is a C build the SF3Sync builder made (an image): its '
                    'SOUND.ENV.syms.json, for the bench main-loop pass; the C is the original then, with no known difference')
    a = ap.parse_args()
    if a.syms: SYMS.update(json.load(open(a.syms, encoding='utf-8')))
    name = a.name or (a.mode + '_' + os.path.splitext(os.path.basename(a.src.rstrip('/\\')))[0])
    work = a.work or os.path.join(WORK, 'sf3pc', 'm1', 'bench', name)
    os.makedirs(work, exist_ok=True)
    t0 = time.time()
    boot = a.mode != 'state'
    events = parse_cmds(a.cmd)
    if a.mode == 'state':
        ram, _ = TB.sound_state(a.src)
    elif a.mode == 'boot':
        img = open(a.src, 'rb').read()
        ram = bytearray(0x80000)
        ram[0:0x7E00] = img[0:0x7E00]
        if len(img) >= 0x8000: ram[0xA000:0xA200] = img[0x7E00:0x8000]
        ram = bytes(ram)
    else:
        ram, evs = stream_events(a.src)
        # the ticks' sample clocks: the timers follow the driver's own reloads, the same on both sides, so the
        # schedule is made from the bench's clock as the original runs with the events placed so far (one pass: an
        # event goes before the first tick whose clock is at or past its sample)
        B = TB.Bench(ram, bytes(0x1000), syms=SYMS or None)
        B.boot()
        k, waiting, deferred = 0, [], 0
        for t in range(a.ticks):
            nb, na = B.next_b, B.next_a
            clock = nb if nb <= na else na
            while k < len(evs) and evs[k][0] <= clock:
                waiting.append(evs[k]); k += 1
            # in order; a command finding the 8 blocks full waits for a later tick (the bench takes them once a tick,
            # the runtime's driver once a display line), and so does everything after it
            # in order; the host's writes after a command come after a pass that takes it (an extra pass with no timer
            # event, the same on both sides), as in the runtime, where the driver takes a command within a display
            # line: a command's effects (cmd 08's area map) must not overwrite what the host wrote after it
            cmd_open = False
            while waiting:
                s, kind, ad, b = waiting[0]
                if kind == 'cmd' and all(B.cpu.ram[0x700 + 16 * j] for j in range(8)):
                    if cmd_open:
                        events.setdefault(t, []).append(('pass', 0, b'')); extra_pass(B, t); cmd_open = False
                        continue
                    deferred += 1
                    break
                if kind == 'w' and cmd_open:
                    events.setdefault(t, []).append(('pass', 0, b'')); extra_pass(B, t); cmd_open = False
                waiting.pop(0)
                events.setdefault(t, []).append((kind, ad, b))
                if kind == 'w':
                    for i, x in enumerate(b): B.cpu.ram[(ad + i) & 0x7FFFF] = x
                else:
                    B.command(ad, b[:14]); cmd_open = True
            B.tick()
        if deferred: print(f'{deferred} times a command waited a tick for a free block')
        k -= len(waiting)
        print(f'{len(evs)} host events, {k} of them within {a.ticks} ticks (to sample {B.clock})')
    ram_path = os.path.join(work, 'ram.bin')
    open(ram_path, 'wb').write(bytes(ram[:0x80000]))
    sched = os.path.join(work, 'sched.txt') if events else None
    if sched: write_sched(events, sched)
    t1 = time.time()
    nat, info = run_native(a.exe, ram_path, a.ticks, sched, boot, os.path.join(work, 'native.log'))
    t2 = time.time()
    orig, B = run_original(ram, a.ticks, events, boot, os.path.join(work, 'original.log'))
    t3 = time.time()
    i, how, nmask = compare(orig, nat)
    writes = [w for l in orig for w in l.split(' ')[5:]]
    keyons = 0
    for w in writes:                 # key-ons as tickbench.py classify() counts them: KYONB in a slot's first register
        ad, rest = w.split('/'); n, v = rest.split('=')
        ad, v = int(ad, 16), int(v, 16)
        if ad < 0x100400 and (ad & 0x1F) == 0 and ((n == '2' and v & 0x0800) or (n == '1' and v & 0x08)):
            keyons += 1
    res = dict(name=name, mode=a.mode, src=a.src, ticks=a.ticks, events=sum(len(v) for v in events.values()),
               chip_writes=len(writes), key_ons=keyons, equal=i is None, first_difference=how or None,
               samples=B.clock, masked_only_ticks=nmask, masks=[f'{x:04X}:{y:02X}' for x, y in MASKS],
               seconds_native=round(t2 - t1, 2), seconds_original=round(t3 - t2, 1), native=info)
    json.dump(res, open(os.path.join(work, 'result.json'), 'w'), indent=1)
    print(f'{name}: {a.ticks} ticks ({B.clock} samples, {B.clock / 44100:.1f} s), {len(writes)} chip writes '
          f'({keyons} key-ons), {res["events"]} host events: ' + ('EQUAL' if i is None else 'DIFFER at ' + how)
          + (f' ({nmask} ticks differ only in the masked bits)' if nmask else '')
          + f'  (native {t2 - t1:.2f} s, original {t3 - t2:.0f} s)')
    sys.exit(0 if i is None else 1)


if __name__ == '__main__':
    main()
