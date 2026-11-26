"""A song case's notes one at a time: each key-on of a song case (bench_record.py) replayed alone on slot 1 with the
registers its slot had at that moment, the writes the song made to that slot while it sounded (moved to slot 1, at
the same distances), its key-off, and silence after, so the comparison can tell whether the songs' residual is in
the notes themselves (their samples, levels, pitches, envelopes) or in how they add up.

    python tools/scsp/song_notes.py SONG_CASE NAME [--first 0] [--count 80] [--max-hold 22050] [--tail 8820]

Writes Work/sf3pc/scsp/cases/NAME/ (scsp_case.py) with notes.json (the song's slot, key-on sample, label).
"""
import os, sys, json, struct, argparse
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import scsp_case as K
import unit_cases as U


def key_events(regs, recs):
    """[(t, slot, on, the slot's 16 register words at that moment)] from a case's timeline"""
    r = [[K.reg16(regs, s * 0x20 + 2 * k) for k in range(16)] for s in range(32)]
    keyed = [False] * 32
    out = []
    for t, a, n, v in recs:
        if a >= 0x400: continue
        s, w = a >> 5, (a & 0x1F) >> 1
        if n == 2: r[s][w] = v
        elif a & 1: r[s][w] = (r[s][w] & 0xFF00) | (v & 0xFF)
        else: r[s][w] = (r[s][w] & 0x00FF) | (v & 0xFF) << 8
        kyonex = (a & 0x1F) == 0 and ((n == 2 and v & 0x1000) or (n == 1 and v & 0x10))
        if kyonex:
            for c in range(32):
                kb = bool(r[c][0] & 0x0800)
                if kb != keyed[c]:
                    keyed[c] = kb
                    out.append((t, c, kb, list(r[c])))
            r[s][0] &= ~0x1000
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('song'); ap.add_argument('name')
    ap.add_argument('--first', type=int, default=0); ap.add_argument('--count', type=int, default=80)
    ap.add_argument('--max-hold', type=int, default=22050); ap.add_argument('--tail', type=int, default=8820)
    a = ap.parse_args()
    meta, recs = K.read_case(a.song)
    ram = open(os.path.join(a.song, 'ram.bin'), 'rb').read()
    regs = open(os.path.join(a.song, 'regs.bin'), 'rb').read()
    t_init = recs[K.init_count(meta) - 1][0]
    ev = [e for e in key_events(regs, recs) if e[0] > t_init]
    ons = [e for e in ev if e[2]][a.first:a.first + a.count]
    b = U.Builder()
    notes = []
    for t0, s, _, snap in ons:
        offs = [e[0] for e in ev if e[1] == s and e[0] > t0]
        t_off = next((e[0] for e in ev if e[1] == s and e[0] > t0 and not e[2]), None)
        t_next = next((e[0] for e in ev if e[1] == s and e[0] > t0 and e[2]), None)
        hold = min((t_off if t_off else t0 + a.max_hold) - t0, a.max_hold)
        end = min(t0 + hold + a.tail, t_next) if t_next else t0 + hold + a.tail
        # the slot's registers at the key-on, on slot 1 (word 0 last, with KYONB; KYONEX on its own)
        for k in range(1, 16):
            b.timed.append((b.t, 0x20 + 2 * k, 2, snap[k])); b.t += K.GAP
        b.timed.append((b.t, 0x20, 2, snap[0] & ~0x1000 | 0x0800)); b.t += K.GAP
        on = b.t
        b.timed.append((on, 0x20, 2, snap[0] & ~0x1000 | 0x1800))
        # the song's writes to that slot while the note sounds, moved to slot 1 (key bits: KYONEX only at the key-off)
        last = on
        for t, ad, n, v in recs:
            if not (t0 < t < end) or ad >= 0x400 or ad >> 5 != s: continue
            if (ad & 0x1F) in (0, 1) and t >= t0 + hold: continue
            last = max(last + K.GAP, on + (t - t0))
            b.timed.append((last, 0x20 | (ad & 0x1F), n, v & ~0x1000 if n == 2 and (ad & 0x1F) == 0 else v))
        koff = max(last + K.GAP, on + hold)
        b.timed.append((koff, 0x20, 2, (snap[0] & ~0x1800) | 0x1000))
        b.t = koff + a.tail
        notes.append(dict(label=f'slot {s} @{t0}', on=on, off=koff, end=b.t, slot=1, song_slot=s, song_t=t0))
    timed = [(i + 1, ad, n, v) for i, (ad, n, v) in enumerate(K.init_writes(regs))] + sorted(b.timed, key=lambda x: x[0])
    recs2 = K.spread(timed, 1)
    d = K.write_case(a.name, meta['state'], ram, regs, recs2, b.t,
                     {'kind': 'unit', 'doc': f'notes of {os.path.basename(a.song)} one at a time',
                      'counter': meta['counter'], 'counter_delta': meta.get('counter_delta', 709)})
    json.dump(notes, open(os.path.join(d, 'notes.json'), 'w'), indent=1)
    print(f'{a.name}: {len(notes)} notes, {b.t / K.RATE:.1f} s, {len(recs2)} writes -> {d}')


if __name__ == '__main__':
    main()
