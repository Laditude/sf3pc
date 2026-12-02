"""gfxtour: the game-state key of a moment (survey.py, run.py's window runs, compare.py, structcmp.py).

segment = SCENE#k/cN: SCENE = game state +0x10/+0x12 (scene and entry, "M.m"), k = the how-many-th visit of that scene in
          the run, N = the combat scenes begun so far in this visit. A combat scene begins when X014's task 0x06089210
          appears in 1ST's frame-job table (0x06024340; x014_scene adds it first thing; it stays about 12 frames, so it
          marks the start, not the length: c3 runs from the third combat's start through that combat and the map after it).
offset  = frames since the segment began (the program's frames; 1ST's game-frame counter is not in the control report
          of every program, so the frame clock is the one used).
Two programs do not stay frame-aligned (load times, the CPU budget, the AI's waits); the same segment and offset is the
same moment of the game on both, as long as the game's course is the same (the scene list's replays and AI runs)."""
import os, struct, csv

SCENE = 0x06030C60        # game state +0x10: scene, entry; +0x18 battle id, +0x1A map
ROUND = 0x06030D6C        # game state +0x11C..+0x11F (+0x11F the round)
JOBS = 0x06024340         # 1ST's frame jobs, 20 x 12 bytes
COMBAT_TASK = 0x06089210  # X014's combat scene task (x014_scene, X014 export 33)
VDP2R = 0x25F80000
ACTION = 0x0605DC00       # X007's battle action (+0 kind, +6 count, +8 the targets)
TURN = 0x06030C7A         # game state +0x2A: the turn list's index (whose turn)
RNG = 0x060FFF3C          # SGL's random state
WATCH = [(SCENE, 0x10), (ROUND, 4), (JOBS, 0x100), (VDP2R, 0x40), (ACTION, 0x10), (TURN, 2), (RNG, 4)]
WATCH_ARG = ','.join(f'{a:08X}:{n:X}' for a, n in WATCH)


def state(snap, ranges=None):
    """the watched ranges' bytes (in `ranges`' order, default WATCH) -> the moment's game state. course = the battle
    action and the turn index (a combat's who and what: two programs on the same course start the same combat), rng =
    SGL's random state (the same course need not have it equal: random calls per frame follow the timing)"""
    o, part = 0, {}
    for a, n in (ranges or WATCH):
        part[a] = snap[o:o + n]; o += n
    sc, rd, jobs, v2 = part[SCENE], part[ROUND], part[JOBS], part[VDP2R]
    scene, entry = struct.unpack_from('>hh', sc, 0)
    combat = any(struct.unpack_from('>I', jobs, i)[0] == COMBAT_TASK for i in range(0, 0x100, 4))
    tvmd, bgon = struct.unpack_from('>H', v2, 0)[0], struct.unpack_from('>H', v2, 0x20)[0]
    chcta, chctb = struct.unpack_from('>HH', v2, 0x28)
    act = part.get(ACTION, b'') + part.get(TURN, b'')
    return dict(scene=f'{scene}.{entry}', battle=struct.unpack_from('>h', sc, 8)[0], combat=int(combat),
                round=rd[3], v2=f'{tvmd:04X}/{bgon:04X}/{chcta:04X}/{chctb:04X}', course=act.hex(),
                rng=part.get(RNG, b'').hex())


class Segments:
    """a run's segments, fed frame by frame (or at every change of the watched state)"""
    def __init__(self):
        self.visits, self.cur, self.label, self.combat, self.kc = {}, None, None, 0, 0
        self.start = self.gstart = 0
        self.list = []

    def step(self, frame, gf, st):
        new = False
        if st['scene'] != self.label:
            self.label = st['scene']
            self.visits[self.label] = self.visits.get(self.label, 0) + 1
            self.combat = st['combat']
            self.kc = 1 if self.combat else 0
            new = True
        elif st['combat'] != self.combat:
            self.combat = st['combat']
            if self.combat:                                  # a combat scene begins: a new segment
                self.kc += 1
                new = True
        if new:
            self.cur = f'{self.label}#{self.visits[self.label]}/c{self.kc}'
            self.start, self.gstart = frame, gf
            self.list.append(dict(seg=self.cur, start=frame, gstart=gf, end=frame, battle=st['battle'],
                                  course=st.get('course', ''), rng=st.get('rng', '')))
        self.list[-1]['end'] = frame
        return self.cur, frame - self.start, gf - self.gstart


def merge_old(segs):
    """a segment list of the first survey rule (SCENE#k/Cn while the combat task stood, SCENE#k/Mn after it) in this
    rule's segments (SCENE#k/cn from the combat's start)"""
    out = []
    for s in segs:
        base, ph = s['seg'].rsplit('/', 1)
        if ph[0] == 'C' or ph == 'M0':
            out.append(dict(s, seg=f'{base}/c{ph[1:]}'))
        elif out and out[-1]['seg'] == f'{base}/c{ph[1:]}':
            out[-1]['end'] = s['end']
        else:
            out.append(dict(s, seg=f'{base}/c{ph[1:]}'))
    return out


class Timeline:
    """segment and offset of any frame of a run, from its segment list [{seg, start, end}]"""
    def __init__(self, segs):
        self.segs = sorted(segs, key=lambda s: s['start'])

    def at(self, frame):
        cur = None
        for s in self.segs:
            if s['start'] <= frame: cur = s
            else: break
        if cur is None: return None, None
        return cur['seg'], frame - cur['start']

    def frame_of(self, seg, off):
        for s in self.segs:
            if s['seg'] == seg:
                return s['start'] + off if s['start'] + off <= s['end'] + 1 else None
        return None


def read_logic(path):
    """a run's logic log (--logic-log with WATCH's ranges) -> its segment list"""
    d = open(path, 'rb').read()
    k = struct.unpack_from('<I', d, 8)[0]
    ranges = [struct.unpack_from('<II', d, 12 + 8 * i) for i in range(k)]
    if ranges[:4] != WATCH[:4]: raise ValueError(f'{path}: not gstate.WATCH\'s ranges')
    size, p = sum(n for _, n in ranges), 12 + 8 * k
    S = Segments()
    last = None
    while p + 8 + size <= len(d):
        fr, gf = struct.unpack_from('<II', d, p)
        S.step(fr, gf, state(d[p + 8:p + 8 + size], ranges))
        last = fr
        p += 8 + size
    return S.list


def timeline_of(run_dir, survey_dir=None):
    """a window run's timeline: its own logic.bin, else (a run made without one) the survey of the same program and
    settings (survey_dir\\segments.json), else None"""
    f = os.path.join(run_dir, 'logic.bin')
    if os.path.exists(f) and os.path.getsize(f) > 12:
        segs = read_logic(f)
        fl = os.path.join(run_dir, 'frames.csv')                 # the run's last frame closes the last segment
        if segs and os.path.exists(fl):
            with open(fl) as fh:
                rows = list(csv.reader(fh))
            if len(rows) > 1: segs[-1]['end'] = max(segs[-1]['end'], int(rows[-1][0]))
        return Timeline(segs)
    if survey_dir and os.path.exists(os.path.join(survey_dir, 'segments.json')):
        import json
        return Timeline(json.load(open(os.path.join(survey_dir, 'segments.json'))))
    return None
