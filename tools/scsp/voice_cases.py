"""Cases built from the game's own effect voices (bank 0 of SOUND.DAT, in a scene state's sound RAM), as the sound driver
writes them, with variants that isolate one behaviour each: the stage-3 checks of feedback FM, the pitch LFO, the
second read point and the box sound's timbre against its layers' key-on spacing.

    python -I tools/scsp/voice_cases.py STATE [--only NAME,...]

STATE: a Beetle state of S3 with the effects bank loaded (Work/runs/scenes/sc4_end.state). Writes
Work/sf3pc/scsp/cases/v_<name>/ (scsp_case.py; SCSP_CASES moves them) with notes.json.
  fbvoice  effect 0: two slots fed back on themselves (MDL 8) with a pitch LFO; without the LFO; one slot alone; other
           feedback set-ups
  song2    effect 2: a carrier modulated by the next slot at MDL 11 (an odd X + Y moves the offset by 1/32)
  fmlag    the dialog's box sound (bank 0 effect 1's first note: two carriers, MDL 12, and their modulator) with the
           modulator keyed on 4-24 samples after the carriers: its timbre moves with the spacing (scsp3_report)
  fmplace  the box sound on different slots (the modulator after, before, around the carriers)
"""
import os, sys, json, argparse
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import scsp_case as K
import unit_cases as U

# effect 0's voice as the driver writes it (slot 3 and slot 4; their LFO registers lfo3/lfo4, MOD md3/md4)
def fb_voice(lfo3, lfo4, two=True, md3=0x8020, md4=0x8000):
    w = [(0x60, 1, 0x10), (0x60, 2, 0x2025), (0x62, 2, 0x198A), (0x6E, 2, 0x8000), (0x64, 2, 0x2AF), (0x66, 2, 0x3AA),
         (0x68, 2, 0x619A), (0x6A, 2, 0xF), (0x6C, 1, 0x0), (0x72, 2, 0x8000 | lfo3), (0x74, 2, 0x0), (0x76, 1, 0xE2),
         (0x6D, 1, 0x2B), (0x70, 2, 0x11A6), (0x72, 1, lfo3 >> 8), (0x6B, 1, 0x1F)]
    if two:
        w += [(0x80, 1, 0x10), (0x80, 2, 0x2025), (0x82, 2, 0x198A), (0x8E, 2, 0x8000), (0x84, 2, 0x2AF),
              (0x86, 2, 0x3AA), (0x88, 2, 0x619A), (0x8A, 2, 0xF), (0x8C, 1, 0x0), (0x92, 2, 0x8000 | lfo4),
              (0x94, 2, 0x0), (0x96, 1, 0xF1), (0x8D, 1, 0x2B), (0x90, 2, 0x11AF), (0x92, 1, lfo4 >> 8), (0x8B, 1, 0x1F)]
    w += [(0x6E, 2, md3), (0x60, 1, 0x18)]
    if two: w += [(0x8E, 2, md4), (0x80, 1, 0x18)]
    return w

# effect 2's voice (carrier slot 3, modulator slot 4)
SONG2 = [(0x60, 1, 0x10), (0x60, 2, 0x2025), (0x62, 2, 0x198A), (0x6E, 2, 0xB000), (0x64, 2, 0x2AF), (0x66, 2, 0x3AA),
         (0x68, 2, 0x1A), (0x6A, 2, 0x1F), (0x6C, 1, 0x0), (0x72, 2, 0x0), (0x74, 2, 0x0), (0x76, 1, 0xA0),
         (0x6D, 1, 0x28), (0x70, 2, 0x9A8), (0x72, 1, 0x0), (0x6B, 1, 0x1F), (0x80, 1, 0x10), (0x80, 2, 0x25),
         (0x82, 2, 0x198A), (0x8E, 2, 0x0), (0x84, 2, 0x2AF), (0x86, 2, 0x3AA), (0x88, 2, 0x1B), (0x8A, 2, 0x1F),
         (0x8C, 1, 0x0), (0x92, 2, 0xFE00), (0x94, 2, 0x0), (0x96, 1, 0x0), (0x8D, 1, 0x25), (0x90, 2, 0x79A8),
         (0x92, 1, 0x7E), (0x8B, 1, 0x1F), (0x6E, 2, 0xB061), (0x60, 1, 0x18), (0x8E, 2, 0xFFF), (0x80, 1, 0x18)]

# the box sound's four layers (registers 0x00-0x16 as the reference's state had them at its key-on)
BOX = [[0x0825, 0x198A, 0x02AF, 0x03AA, 0x429F, 0x003F, 0x0031, 0xC082, 0x19A4, 0x0000, 0x0000, 0xF100],
       [0x0825, 0x198A, 0x02AF, 0x03AA, 0x429F, 0x003F, 0x0031, 0xC041, 0x19AB, 0x0000, 0x0000, 0xE200],
       [0x0825, 0x198A, 0x02AF, 0x03AA, 0x661C, 0x003F, 0x005F, 0x0FBE, 0x21A8, 0x0000, 0x0000, 0x0000],
       [0x0825, 0x198A, 0x02AF, 0x03AA, 0x001F, 0x001F, 0x007F, 0x0F7D, 0x01A8, 0x0000, 0x0000, 0x0000]]


def play(b, writes, label, hold, slots=(3, 4), **info):
    """the writes 2 samples apart from b.t, the note's key-on the first KYONEX with KB, key-offs after hold"""
    t, on = b.t, None
    for a, n, v in writes:
        b.timed.append((t, a, n, v))
        if on is None and a & 0x1F == 0 and ((n == 1 and v == 0x18) or (n == 2 and v & 0x1800 == 0x1800)): on = t
        t += K.GAP
    t = on + hold
    for s in slots:
        b.timed.append((t, s * 0x20, 1, 0x10)); t += K.GAP
    b.notes.append(dict(label=label, on=on, off=on + hold, end=t + 2000, slot=slots[0], **info))
    b.t = t + 2007


CASES = {}


def case(f):
    CASES[f.__name__] = f
    return f


@case
def fbvoice(b):
    for label, kw in (('as the driver', dict(lfo3=0x4420, lfo4=0x4440)), ('no pitch LFO', dict(lfo3=0x4400, lfo4=0x4400)),
                      ('slot 3 alone', dict(lfo3=0x4420, lfo4=0x4440, two=False)),
                      ('slot 3 alone, no LFO', dict(lfo3=0x4400, lfo4=0x4400, two=False)),
                      ('X=Y=prev', dict(lfo3=0x4400, lfo4=0x4400, two=False, md3=0x8820)),
                      ('X=Y=2 ago', dict(lfo3=0x4400, lfo4=0x4400, two=False, md3=0x8000)),
                      ('MDL 6', dict(lfo3=0x4400, lfo4=0x4400, two=False, md3=0x6020)),
                      ('MDL 10', dict(lfo3=0x4400, lfo4=0x4400, two=False, md3=0xA020))):
        play(b, fb_voice(**kw), label, 6000)


@case
def song2(b):
    for k in range(3):
        play(b, SONG2, f'effect 2 #{k}', 4000)


def box_writes(place, lag=0):
    """the box sound's layers on slots place = (carrier A, carrier B, modulator, its partner); the carriers' MOD
    pointing at the modulator as the driver computes it; the modulators keyed on lag samples after the carriers (lag
    0: all with one KYONEX)"""
    def sel(src, dst):
        d = (src - dst) & 31
        return d + 32 if d >= 28 else d
    a, bb, m, n = place
    w = []
    for s, regs, src in ((a, BOX[0], m), (bb, BOX[1], m), (m, BOX[2], None), (n, BOX[3], None)):
        for i in range(1, 12):
            v = regs[i]
            if i == 7 and src is not None: v = 0xC000 | sel(src, s) << 6 | sel(src, s)
            w.append((s * 0x20 + 2 * i, 2, v))
        w.append((s * 0x20, 2, regs[0] & 0x07FF))
    return w


@case
def fmlag(b):
    place = (11, 12, 13, 14)
    for lag in (4, 6, 8, 10, 12, 16, 20, 24):
        w = box_writes(place)
        t = b.t
        for a, n, v in w:
            b.timed.append((t, a, n, v)); t += K.GAP
        on = t
        b.timed.append((on, 11 * 0x20, 2, (BOX[0][0] & 0x07FF) | 0x1800))
        b.timed.append((on + 2, 12 * 0x20, 2, (BOX[1][0] & 0x07FF) | 0x1800))
        b.timed.append((on + lag, 13 * 0x20, 2, (BOX[2][0] & 0x07FF) | 0x1800))
        b.timed.append((on + lag + 2, 14 * 0x20, 2, (BOX[3][0] & 0x07FF) | 0x1800))
        t = on + 4000
        for s in place:
            b.timed.append((t, s * 0x20, 2, BOX[0][0] & 0x07FF)); t += K.GAP
        b.timed.append((t, 11 * 0x20, 2, (BOX[0][0] & 0x07FF) | 0x1000))
        b.notes.append(dict(label=f'modulator {lag} samples after the carriers', on=on, off=on + 4000, end=t + 3000,
                            slot=11, lag=lag))
        b.t = t + 3000


@case
def fmplace(b):
    for place in ((11, 12, 13, 14), (2, 6, 9, 10), (2, 4, 10, 11), (20, 21, 22, 23), (12, 13, 11, 14), (13, 14, 10, 11),
                  (2, 3, 4, 5), (2, 3, 7, 8), (30, 31, 0, 1)):
        w = box_writes(place)
        # all four keyed by one KYONEX: KB set in each slot's word, KYONEX in the first's
        w += [(s * 0x20, 2, (BOX[0][0] & 0x07FF) | 0x0800) for s in place[1:]]
        w.append((place[0] * 0x20, 2, (BOX[0][0] & 0x07FF) | 0x1800))
        play(b, w, f'carriers {place[0]},{place[1]} modulator {place[2]} ({place[3]})', 4000, slots=place, place=list(place))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('state'); ap.add_argument('--only')
    a = ap.parse_args()
    blob = K.state_blob(a.state)
    ram, regs = K.state_sound(blob)
    for name in (a.only.split(',') if a.only else list(CASES)):
        b = U.Builder()
        CASES[name](b)
        timed = [(i + 1, ad, n, v) for i, (ad, n, v) in enumerate(K.init_writes(regs))] + sorted(b.timed, key=lambda x: x[0])
        recs = K.spread(timed, 1)
        d = K.write_case('v_' + name, os.path.abspath(a.state), ram, regs, recs, b.t,
                         {'kind': 'unit', 'counter': K.state_counter(blob), 'lfsr': K.state_lfsr(blob)})
        json.dump(b.notes, open(os.path.join(d, 'notes.json'), 'w'), indent=1)
        print(f'v_{name}: {len(b.notes)} notes, {b.t / K.RATE:.1f} s, {len(recs)} writes -> {d}')


if __name__ == '__main__':
    main()
