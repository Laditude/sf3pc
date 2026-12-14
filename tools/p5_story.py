"""S3's story on the PC (P5, docs/PLAN.md "the story run"): the game driven as a player would drive it, headless,
from power-on through one of the player's saves (or a new game) to a chosen scene, checked for stops, crashes,
unmapped accesses and hangs on the way.

    python -I tools/p5_story.py OUT_DIR --exe BUILD\\sf3pc64.exe [--save IMAGE --record SFORCE33_NN | --new-game]
                                [--until SCENE[.ENTRY][,...] [--until-after SCENE]] [--frames N] [--ai N] [--no-visit] [--shots]
                                [--pc-arg=ARG ...]

The PC program runs under tools/pc_host.py (sf3pc64 --control: a stop at every frame's end, the pad and test-only
writes from here). The rules (SF3Sync's story runner's method, emu/story_run.py, written again for the PC host;
the room visits are SF3Sync's emu/npc_visit.py, imported read-only from SF3SYNC_ROOT):
- boot: Start at the title; in Gabriel's room A (his lines, the file menu: Continue is first when a save is there,
  Begin when none), Start for the name entry's Done, B to the two questions a confirm would answer wrongly (0x96E,
  0x99E); the save's own scene follows Gabriel's farewell;
- cutscenes, dialogue and battle menus: A for 4 frames in every 40;
- battles (a scene whose row in X002's table has a battle id): the force AI-controlled (sf3pc64 --ai-vs-ai 1, test
  only); after --ai frames without an end, every enemy on the field drops to 0 HP (a forced win, logged), so the
  battle's aftermath plays; a battle lost (its scene left with enemies standing, no forced win) is fought again: the
  run moves back to it (below) when the field gives no way on, with the forced win at half the time;
- a field where the player has control (A opened the field menu and no new message came for 600 frames): first
  every talk target of the room is visited once (npc_visit: the player placed beside each person, counter, altar and
  chest as the game's own set-position does, the talk button, the text read, menus backed out of: talk-triggered
  story steps, shops' and churches' menus), then the room's exits are taken as a player walking onto them (the exit
  id in the field's region word 4, so the game's own warp rules and story guards apply), unvisited destinations
  first, never one that leads past a story battle still to play; when no exit moves the game on, the run moves to the
  next story battle (one of the scene's own warp words rewritten to lead there, as the debug scene select does;
  logged as a forced move).
Stops at the first scene of --until (after 600 frames there), at --frames, or when the program ends.

--disc INSTALL --campsel s1|s2|s3|sync (P6): the Definitive's start (an install's banks, docs/INSTALL.md "The banks"; on
Beetle the builder's all-in-one image made from the same export): Start at the title until the Campaign select is up in
S3's Gabriel's room, the cursor to the scenario's entry and A, then A through the room (the bank's own for S1 and S2), Begin
and the name entry to the scenario's new game (S3 0x2B, S1 38, S2 46: on the bank's scene table for S1 and S2); the
story battles are the active scene table's rows with a battle (S1 and S2), S3's as before. `sync` (the Synchronology,
SF3Sync's BANK_SYNC; the entry above Scenario 1, one UP): S3's room left and entered again, Begin and the name entry, and
the cut's new game, S2's 46 on bank 2's table (S3's portal 0x1F4); with the switch off the same choice is S3's 0x2B.

The one Gabriel's room (the game C since SF3Sync 16c2678b, DECISIONS round 52): S1's wake-up lines (0x9CE-0x9D2) play
first and the Begin / Load / Erase / Copy menu follows (0x9D3), Begin opening the Campaign select; the chosen campaign's own
lines and farewell, then the fade into its first scene. The boot knows it from the game's message word (a wake-up id in scene
1.1): then A is tapped through the lines and the menu (not Start), the list as above, A through the campaign's lines with
the yes / no prompt (0x99E for S3, 0x9F3 for S2) answered No; S3's own room is scene 43.4, so S3's boot ends when the room's
code is gone after its farewell. A save (--save) is Load in the menu, the cursor one to the left (LEFT): the room's Load lists
every scenario's games (x032's n 4 under OPT_SAVE_UNIFIED && BANK_ALL; the PC's -DBANK_ALL=1 reaches the switch transform
since storyboot, m3/build.py runtime_transform). An older build
(no wake-up id in the room) keeps the start above, unchanged.

--disc CUE --standalone (P6): an image made by SF3Sync's builder (a Definitive Standalone S1 or S2; the PC program built
for it, m3/build.py --image): the boot is Start at the scenario's own title (scene 2) and A through the file menu and
the new game; the story battles are the scene table's rows with a battle, in scene order. On Beetle the same image.

OUT_DIR: story.md (the steps: frame, scene, file, battle, how reached, result), story.json, pc_stdout.txt /
pc_stderr.txt (the program's own output), saves/ (the run's save folder: the game's own saves on the way), shots/
(with --shots: a VDP snapshot 240 frames into each scene, rendered by runtime/video's vdpreplay). Exit 0 when the run
reached --until (or its frames) with no fault and no hang, 1 otherwise.
"""
import os, re, sys, json, time, struct, shutil, argparse, subprocess
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
PROJECT = os.path.normpath(os.environ.get('SF3_PROJECT') or os.path.join(REPO, '..'))
WORK = os.environ.get('SF3_WORK', os.path.join(PROJECT, 'Work'))
SF3SYNC = os.environ.get('SF3SYNC_ROOT', os.path.join(PROJECT, 'SF3Sync', 'sf3sync'))
DISC = os.path.join(PROJECT, 'SF3Sync', 'Shining Force III - Scenario 3 - Hyouheki no Jashinguu (Japan).cue')
sys.path.insert(0, HERE)
from pc_host import PcHost
import m2_runs as M2

GS_PTR, GS = 0x0602A054, 0x06030C50
MSG = 0x06023B04
WINDOWS = 0x0603BEC0                      # X003's window table (12 x 56)
FIELD = 0x060304B0                        # the field's state: +0x0B the field menu open
REGIONS_PTR = 0x0602A06C                  # X002's region words: +4 an exit request
SCENE_HDR = 0x0605E000                    # the scene file: +0x18 its warp table
FLAGS = 0x06030FA0
CHARS, MONS, REC = 0x06033BE0, 0x060312A0, 0xB0
SCENE_TABLE = 0x0602F7D0                  # X002's scene table in RAM (16-byte rows: +2 the X1 file id, +4 the battle)
DREAM = (1, 2, 163)                       # Gabriel's room (X1DREAM)
ENDING = (3, 124, 164)                    # X1ENDING (the staff roll), X1FEDEND, X1EPILOG
CHURCHES = ('X1FNKA01', 'X1FNKA6', 'X1BEERCH', 'X1LECHA')   # where a lost battle wakes the force, besides *_C rooms
# (2 Dec 2026, bankguard) the game's CD error screen: 1ST's s1st_cd_error (0x06011AF0) sets this byte when a queued read did
# not end within 300 frames, a part read failed 999 times or a file would not open, and shows "CD READ ERROR! PLEASE CHECK
# CD AND PICKUP LENS."; the next read that ends clears it (1ST's load step). On the PC a read ends at once, so the byte
# set at any frame is a fault (cd_error): p6b_s2_save "reached" scene 54 on the 28 Nov install sitting on that screen
CD_ERROR = 0x06021550
WATCH = [(GS, 0x350), (FLAGS, 0x200), (MSG, 4), (WINDOWS, 12 * 56), (FIELD, 0x20), (0x0602A050, 0x20),
         (0x06023AB0, 4), (0x06023AD0, 12), (SCENE_HDR, 0x20), (0x0603C160, 96), (0x0606A5D4, 4), (0x06029A18, 4),
         (0x060FFC10, 8), (0x060FFF3C, 4), (CD_ERROR, 1)]


class Retro:
    """npc_visit's host: its RetroPad buttons (SF3Sync's libretro_host.PAD) as the Saturn's (the project's map)"""
    MAP = {4: 'UP', 5: 'DOWN', 6: 'LEFT', 7: 'RIGHT', 3: 'START', 0: 'A', 8: 'B', 11: 'C', 1: 'X', 9: 'Y', 10: 'Z',
           12: 'L', 13: 'R'}

    def __init__(self, h): self.h = h
    def read(self, a, n): return self.h.read(a, n)
    def write(self, a, d): return self.h.write(a, d)
    def r16(self, a): return self.h.r16(a)
    def r32(self, a): return self.h.r32(a)
    @property
    def buttons(self): return set()
    @buttons.setter
    def buttons(self, ids): self.h.buttons = {self.MAP[i] for i in ids if i in self.MAP}


def folder_names(disc, bank=0):
    """{file id: name} of an installed folder's directory: a disc folder's root, or (an install's banks, layout 2) the
    bank's directory (0 the root, 1 S1, 2 S2), from its system sectors"""
    d = disc
    if not os.path.isfile(os.path.join(d, 'layout.txt')):
        d = os.path.join(disc, 'banks') if os.path.isfile(os.path.join(disc, 'banks', 'layout.txt')) else os.path.join(disc, 'S3')
    sysf = os.path.join(d, '_disc', 'system.bin')
    try:      # (a layout's SYSTEM line names the file: a profile's own data names the install's, ../banks/_disc/system.bin)
        for ln in open(os.path.join(d, 'layout.txt'), encoding='ascii'):
            w = ln.split(None, 2)
            if len(w) == 3 and w[0] == 'SYSTEM': sysf = os.path.join(d, *w[2].strip().split('/')); break
    except OSError: pass
    sysb = open(sysf, 'rb').read()
    def recs(lba, size):
        out, o, b = [], 0, sysb[lba * 2048:lba * 2048 + size]
        while o < len(b):
            n = b[o]
            if not n: o = (o // 2048 + 1) * 2048; continue
            out.append((b[o + 33:o + 33 + b[o + 32]].decode('ascii', 'replace').split(';')[0],
                        struct.unpack_from('<I', b, o + 2)[0], struct.unpack_from('<I', b, o + 10)[0], b[o + 25]))
            o += n
        return out
    root = recs(struct.unpack_from('<I', sysb, 16 * 2048 + 158)[0], struct.unpack_from('<I', sysb, 16 * 2048 + 166)[0])
    ents = root
    if bank:
        sub = next((r for r in root if r[0] == f'S{bank}' and r[3] & 2), None)
        if sub: ents = recs(sub[1], sub[2])
    return {k: e[0] for k, e in enumerate(ents)}


def scene_rows(h, disc=DISC, bank=0):
    """{scene: (X1 file name, battle id)} from X002's table in RAM (the active bank's: the pointer 0x06030260) and the
    disc's directory (an installed folder's: the bank's, P6)"""
    if os.path.isdir(disc):
        by = folder_names(disc, bank)
    else:
        sys.path.insert(0, os.path.join(SF3SYNC, 'tools', 'disc'))
        from iso import Iso
        track = disc[:-4] + ' (Track 1).bin'
        it = Iso(track)
        by = {e['dirindex']: e['name'] for e in it.walk() if '/' not in e['name']}
        if bank:                                            # (a built image's bank directory, P6)
            by = {e['dirindex']: e['name'].split('/', 1)[1] for e in it.walk() if e['name'].startswith(f'S{bank}/')} or by
    t = h.r32(0x06030260)
    # (a bank's rows: the layer's buffer, in work RAM on a Saturn image, in the PC data region in the generic program)
    if not (0x06000000 <= t < 0x06100000 or 0x18000000 <= t < 0x20000000): t = SCENE_TABLE
    n = {0: 169, 1: 173, 2: 206, 3: 30}.get(bank, 169)
    d = h.read(t, 16 * n)
    out = {}
    for k in range(n):
        r = struct.unpack_from('>8H', d, 16 * k)
        out[k] = (by.get(r[1], '?')[:-4], r[2])
    return out


STORY_BATTLES = range(4, 33)              # scenes 4-32 (X1BTL301-329): battles 1-27, 28-30 (the three parties', one
                                          # scene, 31), 31; 33-42 are the ruins' battles (the hero's tests)


def story_battles(rows, standalone=False):
    """S3's story battles in order: (scene, file, battle id); a standalone image's (P6): every row with a battle, in
    scene order"""
    if standalone: return [(k, rows[k][0], rows[k][1]) for k in sorted(rows) if rows[k][1]]
    return [(k, rows[k][0], rows[k][1]) for k in STORY_BATTLES if rows.get(k, ('', 0))[1]]


LOGIC_FULL = [(CHARS, 60 * REC), (MONS, 60 * REC), (GS, 0x350), (FLAGS, 0x200), (0x060FFF3C, 4)]   # lockstep's
NL = sum(n for _, n in LOGIC_FULL[:4])    # LOGIC ranges (SF3Sync emu/lockstep.py), then SGL's random state


def write_header(f, ranges):
    f.write(b'SF3LOGIC' + struct.pack('<I', len(ranges)) + b''.join(struct.pack('<II', a, n) for a, n in ranges))


def cut_logic(full, out):
    """a full log (LOGIC + the random state) cut to LOGIC, a record when LOGIC changed (lockstep_pc.py compare's)"""
    ranges, recs = M2.read_log(full)
    with open(out, 'wb') as f:
        write_header(f, ranges[:4])
        last = None
        for fr, gf, b in recs:
            if b[:NL] != last: f.write(struct.pack('<II', fr, gf) + b[:NL]); last = b[:NL]


class Story:
    def __init__(self, a):
        self.a = a
        self.out = os.path.abspath(a.out)
        os.makedirs(self.out, exist_ok=True)
        self.f0 = time.time()
        self.steps, self.events = [], []
        self.cd_error, self.cd_error_frames = None, 0         # (the CD error screen: the first frame it was up, how many)
        self.side = 'pc' if a.host == 'pc' else 'emu'
        self.saves = os.path.join(self.out, 'saves' if a.host == 'pc' else 'bram')
        shutil.rmtree(self.saves, ignore_errors=True); os.makedirs(self.saves)
        self.logf = None
        dev = None
        if a.save:
            img, dev = M2.one_record(a.exe, a.save, a.record, os.path.join(self.out, 'save'))
        if a.host == 'pc':
            args = ['--saves', self.saves, '--hang-frames', str(a.hang_frames), '--ai-vs-ai', '1', '--low-log']
            if a.save:
                r = subprocess.run([a.exe, '--saves', self.saves, '--import-saves', img], capture_output=True, text=True)
                if r.returncode: raise SystemExit(f'import {img}: {r.stdout}{r.stderr}')
            args += ['--cartridge', '1' if dev == 'cartridge' else '0']
            if a.seed: args += ['--rng-seed', a.seed]
            if a.low_read: args += ['--low-read', a.low_read]
            if a.logic:
                args += ['--logic-log', os.path.join(self.out, 'pc_full.logic'), '--logic',
                         ','.join(f'{x:08X}:{n:X}' for x, n in LOGIC_FULL)]
            args += a.pc_arg or []
            self.h = PcHost(a.exe, a.disc, self.out, args=args, watch=WATCH)
        else:
            from pc_host import BeetleHost
            if a.save:                                       # the save under the disc's name: Beetle's backup memory
                base = os.path.splitext(os.path.basename(a.disc))[0]
                shutil.copyfile(img, os.path.join(self.saves, base + ('.bcr' if dev == 'cartridge' else '.bkr')))
            self.h = BeetleHost(a.disc, SF3SYNC, saves=self.saves, cart='backup' if dev == 'cartridge' else None,
                                wav=a.wav)
            self.h.frame_hook = self.emu_frame
            if a.probe is not None: self.h.watch_fn(0x06060B98)
            # SGL's random state at the end of each frame entering X002's new-game data (the boot's start-up rolls and a
            # new game's): the PC's --rng-seed S1,S2@0602BBB4 for a comparison from power-on (at the image's own
            # address on a built image: lockstep_pc.emu_fn, SF3PC_IMAGE)
            import lockstep_pc as LP
            self.seed_fn, self.seeds = LP.emu_fn(LP.SEED_FN, 's3_x002'), []
            self.h.watch_fn(self.seed_fn)
            if a.logic:
                self.logf = open(os.path.join(self.out, 'emu_full.logic'), 'wb')
                write_header(self.logf, LOGIC_FULL)
                self.last_logic = None
        self.rv = Retro(self.h)
        self.say_f = open(os.path.join(self.out, f'story_{self.side}.log'), 'w', encoding='utf-8')

    def probe_words(self):
        """--probe SCENE --probe-words ADDR[:LEN],...: those bytes logged whenever they change in that scene"""
        cur = []
        for w in self.a.probe_words.split(','):
            ad, _, n = w.partition(':')
            ad, n = int(ad, 16), int(n or '4', 16)
            cur.append(f'{ad:08X}={self.h.read(ad, n).hex()}')
        if cur != getattr(self, '_probe_last', None):
            self._probe_last = cur
            self.say('  words: ' + ' '.join(cur))

    def probe_pool(self):
        """--probe SCENE: X005's object pool (80 objects of 0x74 bytes) in that scene, every 10 frames, by script; on Beetle
        also whether X1SINKO's 31-object spawner (0x06060B98) was entered. The pool is where X005's export word 0x0603CA44
        says: the Saturn's 0x060FA000, or a PC build's PC_SZ_OBJECTS since export 431d4a4f (PC_NATIVE.md 24.6: the old place
        then holds other data)"""
        h = self.h
        hit = getattr(h, 'hits', set())
        b98 = 0x06060B98 in hit
        if h.frame % (1 if self.a.probe_script else 10) and not b98: return
        base = h.r32(0x0603CA44)
        pool = h.read(base if base in (0x060FA000, PC_POOL) else 0x060FA000, 80 * 0x74)
        by = {}
        for i in range(80):
            sc = struct.unpack_from('>I', pool, 0x74 * i)[0]
            if sc: by[sc] = by.get(sc, 0) + 1
        self.say(f'  pool: {sum(by.values())} used ' + ' '.join(f'{k:08X}:{v}' for k, v in sorted(by.items()))
                 + (' ENTERED 0x06060B98' if b98 else ''))
        if self.a.probe_script:                              # the first object running that script, whole
            for i in range(80):
                o = pool[0x74 * i:0x74 * i + 0x74]
                if struct.unpack_from('>I', o, 0)[0] == self.a.probe_script:
                    self.say(f'    obj {i}: {o.hex()}'); break

    def emu_frame(self):
        """Beetle after each frame: the PC's --ai-vs-ai rule (the force's units on a field AI-controlled), the logic log"""
        h = self.h
        if self.seed_fn in getattr(h, 'frame_hits', ()):
            self.seeds.append((h.frame, f'{h.r32(0x060FFF3C):08X}'))
        recs = h.read(CHARS, 60 * REC)
        for i in range(60):
            o = REC * i
            if recs[o + 0x99] and recs[o + 0x97] == 0 and (recs[o + 0x82] or recs[o + 0x83]) and recs[o + 0x96] != 1:
                h.write(CHARS + o + 0x96, b'\x01')
        if self.logf:
            b = b''.join(h.read(x, n) for x, n in LOGIC_FULL)
            if b != self.last_logic:
                self.logf.write(struct.pack('<II', h.frame, h.gf) + b); self.last_logic = b

    def say(self, t):
        line = f'[{self.h.frame} {time.time() - self.f0:.0f}s] {t}'
        print(line, flush=True)
        self.say_f.write(line + '\n'); self.say_f.flush()

    # the game's state
    def scene(self):
        g = self.h.r32(GS_PTR)
        return (self.h.r16(g + 0x10), self.h.r16(g + 0x12)) if 0x06000000 <= g < 0x06100000 else (None, None)

    def tick(self, buttons=()):
        self.h.buttons = set(buttons)
        r = self.h.run(1)
        self.after_frame()
        return r

    def after_frame(self):
        """--dump-frames: work RAM and the VDP snapshot at those frames (the PC); the CD error screen (CD_ERROR) counted"""
        a, h = self.a, self.h
        if h.alive and h.read(CD_ERROR, 1)[0]:
            if self.cd_error is None:
                self.cd_error = h.frame
                self.say(f'  the game\'s CD error screen is up (0x{CD_ERROR:08X} set: "CD READ ERROR!")')
            self.cd_error_frames += 1
        if a.dump_frames and h.frame in a.dump_frames and a.host == 'pc':
            os.makedirs(os.path.join(self.out, 'shots'), exist_ok=True)
            h._cmd(f'd {os.path.join(self.out, "shots", f"dump_{h.frame}")}')

    def windows_open(self):
        t = self.h.read(WINDOWS, 12 * 56)
        return any(t[56 * i:56 * i + 4] != bytes(4) for i in range(12))

    def enemies(self):
        out = []
        recs = self.h.read(MONS, 60 * REC)
        for i in range(60):
            o = REC * i
            if recs[o + 0x99] and recs[o + 0x97] != 0 and (recs[o + 0x82] or recs[o + 0x83]): out.append(MONS + o)
        return out

    def force_standing(self):
        recs = self.h.read(CHARS, 60 * REC)
        return sum(1 for i in range(60) if recs[REC * i + 0x99] and recs[REC * i + 0x97] == 0 and
                   (recs[REC * i + 0x82] or recs[REC * i + 0x83]))

    def flag(self, n): return self.h.read(FLAGS + (n >> 3), 1)[0] >> (n & 7) & 1

    def shot(self, name):
        if self.a.shots:
            os.makedirs(os.path.join(self.out, 'shots'), exist_ok=True)
            self.h._cmd(f'v {os.path.join(self.out, "shots", name)}.vdps')

    # boot: power-on to the save's scene (or the new game's first)
    def boot(self):
        h = self.h
        if self.a.campsel: return self.boot_campsel()
        if self.a.pd: return self.boot_pd()
        if self.a.standalone: return self.boot_standalone()
        title_seen, dream_seen, left = False, False, None
        while h.alive and h.frame < 40000:
            sc, en = self.scene()
            if (sc, en) == (0, 1): title_seen = True                    # the title (X1OPMOV), after the attract
            if title_seen and sc in DREAM: dream_seen = True
            m = h.r32(MSG)
            f = h.frame
            if dream_seen and sc in DREAM:
                b = {'A'} if f % 40 in range(20, 24) else {'START'} if f % 120 in range(80, 84) else set()
                if b == {'A'} and m in (0x96F, 0x99F): b = {'B'}         # "remind me...?", "name the rest?": No
            else:
                b = {'START'} if f > 900 and f % 120 in range(60, 64) else set()
            self.tick(b)
            sc2 = self.scene()[0]
            if dream_seen and sc2 is not None and sc2 not in DREAM + (0,):
                if left is None: left = h.frame; self.say(f'left Gabriel\'s room for scene {sc2}.{self.scene()[1]}')
            if left is not None and h.frame - left > 120: return True
        return False

    # DOWN presses from the first open bank entry (Scenario 1), where the cursor starts (campsel.c); negative: UP presses
    # (the Synchronology's entry is the list's first, above Scenario 1)
    CAMPSEL_DOWNS = {'s1': 0, 's2': 1, 's3': 2, 'sync': -1}
    CAMPSEL_NEW = {'s1': 38, 's2': 46, 's3': 0x2B, 'sync': 46}   # the new game's first scene (the cut's: S2's, bank 2)
    CAMPSEL_BANK = {'s1': 1, 's2': 2, 's3': 0, 'sync': 2}        # the bank whose scene table the new game is on

    # the room's own message ids before the menu: S1's five wake-up lines (0x9CE-0x9D2) and the menu's prompt (0x9D3)
    ONE_ROOM_WAKE = range(0x9CE, 0x9D4)
    ONE_ROOM_MENU = 0x9D3
    ONE_ROOM_PROMPT = {'s2': 0x9F3, 's3': 0x99E, 'sync': 0x9F3}      # (S2's and S3's yes / no prompt, seen as these ids)
    ONE_ROOM_FAREWELL = {'s3': (0x9A9,), 's2': (0x9F4,), 's1': (0x9E1,), 'sync': (0x9F4,)}

    def campsel_open(self):
        """the Campaign select's list is up (SF3Sync emu/campsel_nav.py list_open: S3's Gabriel's room, the overlay's
        entry stub at 0x06078000, X003's windows of the list's three sizes open). An install whose banks come from the
        builder's data-only build (docs/INSTALL.md "Without the SH-2 compiler") has zeros for the overlay's code (the
        program runs its own C of it), so its first word is 0 there"""
        h = self.h
        if self.scene() not in ((1, 1), (0, 1)) or h.r32(0x06078000) not in (0xD001402B, 0): return False
        pool = h.r32(0x0603AF7C)
        ok = lambda w, v: v == w or pool <= v < pool + 255 * 48
        sizes = {(h.r16(WINDOWS + 56 * k + 8), h.r16(WINDOWS + 56 * k + 10)) for k in range(12)
                 if ok(WINDOWS + 56 * k, h.r32(WINDOWS + 56 * k + 4))}
        return {(158, 48), (158, 104), (296, 24)} <= sizes

    def boot_campsel(self):
        """(P6) the Definitive's start (SF3Sync emu/campsel_routes.py's route, on the PC host or Beetle): Start at the title
        every 120 frames from 900 until the list is up in S3's Gabriel's room; 40 frames, the DOWN taps (4 frames pressed,
        12 released) to the route's entry, A; then A (4 frames in 40) and, in the rooms (scene 1, the bank's 4), Start every
        240 (the name entry's Done) until the new game's first scene (S1 and S2 on the bank's table).
        The one Gabriel's room (SF3Sync 16c2678b on, DECISIONS round 52; emu/one_room_play.py), told by the game's message
        word (MSG): once S1's wake-up lines (0x9CE-0x9D2, then 0x9D3 with the menu) show in scene 1.1, A is tapped (4 frames
        in 40) through them and the Begin / Load / Erase / Copy menu (its cursor on Begin), which opens the list; the list's
        first press waits as above; after the choice A goes on through the campaign's lines (the three 'is this name okay?'
        lines answered Yes, so no name entry), S2's and S3's yes / no prompt (message ONE_ROOM_PROMPT) answered No (RIGHT,
        then A: no questionnaire), the farewell and the fade. A save is Load in the menu (LEFT once from Begin, as
        one_room_play's load cases; the Campaign select is not used): the file list, A to the file, the fade into its scene.
        A build without those lines keeps the old start above (nothing is pressed in the room until the list is up)"""
        h, route = self.h, self.a.campsel
        last, f_list, chosen, k_tap, one_room = None, None, None, 0, False
        room_sig, f_menu, farewell = None, None, False
        while h.alive and h.frame < 40000:
            sc, en = self.scene()
            f = h.frame
            t = h.r32(0x06030260)
            if (sc, en, t) != last: self.say(f'boot: scene {sc}.{en} (table {t:08X})'); last = (sc, en, t)
            mm = h.r32(MSG)
            if one_room and mm != getattr(self, '_lm', None): self._lm = mm; self.say(f'  message {mm:#x}')
            if (sc, en) == (1, 1) and chosen is None and not one_room and mm in self.ONE_ROOM_WAKE:
                one_room, room_sig = True, h.read(0x0605E5D0, 64)           # (the room's code: gone when its scene file is)
                self.say("the one Gabriel's room (S1's wake-up lines, then the menu)")
            if one_room and mm == self.ONE_ROOM_MENU and f_menu is None and chosen is None:
                f_menu = f
                self.say(f"the room's menu (Begin / Load / Erase / Copy), version word {h.r32(GS):#x}, files counted for digit {(h.r32(GS) & 0xf0) >> 4}")
                if self.a.save: chosen = f; self.say("Load: the menu's cursor one to the left, then A")
            if self.a.shots and f_menu is not None and (f - f_menu) in (64, 160): self.shot(f'menu{f - f_menu}')
            if chosen is None:
                if f_list is None and self.campsel_open():
                    f_list = f
                    self.say('the Campaign select is up' + (f' (a VDP snapshot: shots)' if self.a.shots else ''))
                    if self.a.shots: self.shot('campsel')
                if f_list is None and one_room:
                    # (taps stop the moment the list is seen: its first press chooses). (13 Dec 2026) UP between them: in the
                    # all-in-one the menu's cursor starts on Load when any save exists (SF3Sync x1dream.c), UP picks Begin
                    b = {'A'} if f % 40 in range(20, 24) else {'UP'} if f_menu is not None and f % 40 in range(4, 8) else set()
                elif f_list is None:
                    b = {'START'} if f > 900 and f % 120 in range(60, 64) and (sc, en) != (1, 1) else set()
                else:
                    k, r = divmod(f - f_list - 40, 16) if f - f_list >= 40 else (-1, 0)
                    b = set()
                    d = self.CAMPSEL_DOWNS[route]
                    if 0 <= k < abs(d): b = {'DOWN' if d > 0 else 'UP'} if r < 4 else set()
                    elif k == abs(d):
                        if r < 4: b = {'A'}
                        else: chosen = f; self.say(f'chose {route} (choice byte {h.read(0x060FC440, 1)[0]:#x})')
            else:
                g = f - chosen
                b = {'A'} if g > 120 and g % 40 in range(20, 24) else set()
                if one_room and self.a.save and g < 120: b = {'LEFT'} if g in range(40, 44) and route != 's3' else {'A'} if g in range(80, 84) else set()
                if one_room and mm == self.ONE_ROOM_PROMPT.get(route) and not self.a.save:
                    b = {'RIGHT'} if g % 40 in range(10, 14) else {'A'} if g % 40 in range(20, 24) else set()
                elif g > 120 and sc in (1, 4) and g % 240 in range(160, 164): b = {'START'}
                if one_room and mm in self.ONE_ROOM_FAREWELL.get(route, ()): farewell = True
            self.tick(b)
            sc2, en2 = self.scene()
            ok_t = route == 's3' or h.r32(0x06030260) != SCENE_TABLE
            # (S3's room runs under S3's own first scene's number, 43: its end is the room's code gone, after the farewell)
            if one_room and route == 's3' and not self.a.save:
                ok_t = ok_t and farewell and h.read(0x0605E5D0, 64) != room_sig
            if chosen is not None and ok_t and (sc2 == self.CAMPSEL_NEW[route] or (self.a.save and sc2 not in (None, 0, 1, 2, 3, 4))):
                self.say(f'the {"save" if self.a.save else "new game"}, its first scene: {sc2}.{en2} (table '
                         f'{h.r32(0x06030260):08X}; choice byte {h.read(0x060FC440, 1)[0]:#x})')
                return True
        return False

    def boot_standalone(self):
        """(P6) a Definitive Standalone image's boot: Start at its own title (scene 2: the film, then the title) every 120
        frames from 900 until the scene changes; then A (4 frames in 40) through the file menu (4: Begin with no save)
        and the new game (X002's 43), to its first scene"""
        h = self.h
        title_seen = left_title = False
        last = None
        while h.alive and h.frame < 40000:
            sc, en = self.scene()
            f = h.frame
            if (sc, en) != last: self.say(f'boot: scene {sc}.{en}'); last = (sc, en)
            if sc == 2: title_seen = True
            if title_seen and sc not in (0, 2, None): left_title = True      # (43 runs before the title as well)
            if not left_title:
                b = {'START'} if sc == 2 and f > 900 and f % 120 in range(60, 64) else set()
            else:
                b = {'A'} if f % 40 in range(20, 24) else set()
            self.tick(b)
            sc2 = self.scene()[0]
            if left_title and sc2 not in (0, 2, 4, 43, None):
                self.say(f'the {"save" if self.a.save else "new game"}, its first scene: {sc2}.{self.scene()[1]}')
                return True
        return False

    def boot_pd(self):
        """(P6) the Definitive Standalone PD (the PD's own boot: no title scene, no file menu; docs/PC_NATIVE.md 18):
        Mode Select (scene 27, X1OPPREM): Start on its title page every 240 frames from 900 frames in, five times (the
        Saturn session's proof, Work/pdstand/proof_2026-11-17), then the Special Battles' panel (top right: Right, Right,
        A); the hub (X1BTLPRE, 23): A every 62 frames through its lines, the file list (the save: an S3 file in the
        backup memory, which the hub imports) and X033's new game (14, X1HNSNOP), to 'Select the members of your force'
        (message 0x9AF) and PD_AFTER_9AF A more (the selection as the save's party has it); then B (out of the member
        selection) and, at the hub's 'Are you prepared...?' (0x9B0), A (yes): Special Battle 1 (scene 4). Every step
        waits on the game's own state (scene, message), so the PC and Beetle take it at the same game moments"""
        h = self.h
        last, at27, step, t = None, None, 'title', 0
        taps, seen_9af = 0, None
        while h.alive and h.frame < 40000:
            sc, en = self.scene()
            f = h.frame
            m = h.r32(MSG)
            if (sc, en) != last: self.say(f'boot: scene {sc}.{en} (message {m:#x})'); last = (sc, en)
            b = set()
            if step == 'title':
                if sc == 27 and at27 is None: at27 = f
                if at27 is not None:
                    k = f - at27 - 900
                    if 0 <= k < 5 * 240 and k % 240 < 4: b = {'START'}
                    if k == 5 * 240 + 360: step, t = 'panel', f
            elif step == 'panel':                      # Right, Right, A, 20 frames apart
                k = f - t
                b = {'RIGHT'} if k in range(0, 4) or k in range(24, 28) else {'A'} if k in range(48, 52) else set()
                if sc == 23: step, t = 'hub', f; self.say('the Special Battles\' hub')
                elif k > 1200: self.say('Mode Select did not lead to the Special Battles'); return False
            elif step == 'hub':                        # A every 62 frames to 0x9AF, PD_AFTER_9AF more
                if m == 0x9AF and seen_9af is None: seen_9af = taps; self.say(f'"Select the members" after {taps} taps')
                if (f - t) % 62 == 50:
                    if seen_9af is not None and taps - seen_9af >= self.PD_AFTER_9AF: step, t = 'cancel', f
                    else: taps += 1
                if step == 'hub' and (f - t) % 62 in range(50, 54): b = {'A'}
                if taps > 60: self.say('the hub never asked for the members'); return False
            elif step == 'cancel':                     # B, then A at "Are you prepared...?"
                k = f - t
                if k in range(120, 124): b = {'B'}
                if m == 0x9B0 and k > 124: step, t = 'yes', f
                elif k > 1500: self.say('no "Are you prepared...?" after B'); return False
            elif step == 'yes':
                if f - t in range(200, 204): b = {'A'}
                if sc == 4:
                    self.say(f'Special Battle 1: scene {sc}.{en}')
                    return True
                if f - t > 2400: self.say('the hub did not start Special Battle 1'); return False
            self.tick(b)
        return False

    PD_AFTER_9AF = 4

    def next_exit(self, sc, tried, later, next_b, visited, rows):
        """(exit id, destination) of the scene's next untried open exit (the warp table: sections headed by the scene
        number, bits 14..9 zero; entries {entry 31..27, guard flag 26..15 (set = closed; 0x7FF/0xFFF none), exit id
        14..9, scene 8..0}), unvisited destinations first, none that can lead past a story battle still to play and
        none into a battle's scene other than the next story battle's (an exit into a battle already fought, or a
        ruin's, starts that battle again)"""
        h = self.h
        p = h.r32(SCENE_HDR + 0x18)
        if not SCENE_HDR <= p < 0x06068000: return None
        words = h.read(p, 4000)
        cands, cur, ahead = [], None, set()
        for k in range(1000):
            w = struct.unpack_from('>I', words, 4 * k)[0]
            if w == 0xFFFFFFFF: break
            if (w >> 9) & 0x3F == 0:
                cur = w & 0x1FF
                if cur == 0x1FF: break
                continue
            g, ex, dst = (w >> 15) & 0xFFF, (w >> 9) & 0x3F, w & 0x1FF
            if cur != sc: continue
            if later.get(dst, -1) > next_b: ahead.add(ex)
            if rows.get(dst, ('', 0))[1] and later.get(dst) != next_b: ahead.add(ex)
            if ex not in tried.get(sc, set()) and (g in (0x7FF, 0xFFF) or not self.flag(g)):
                cands.append((ex, dst))
        cands = [c for c in cands if c[0] not in ahead]
        cands.sort(key=lambda e: (e[1] in visited, e[0]))
        return cands[0] if cands else None

    def goto(self, s, e):
        """to scene s, entry e: the first warp word of the current scene's section rewritten to lead there and its
        exit requested (a field); elsewhere X002's mode 999 (the debug scene select's way)"""
        h = self.h
        g = h.r32(GS_PTR); cur = h.r16(g + 0x10)
        p = h.r32(SCENE_HDR + 0x18)
        r = h.r32(REGIONS_PTR)
        if SCENE_HDR <= p < 0x06068000 and not h.r16(g + 0x18):
            words = h.read(p, 4000)
            sec = None
            for k in range(1000):
                w = struct.unpack_from('>I', words, 4 * k)[0]
                if w in (0x1FF, 0xFFFFFFFF): break
                if (w >> 9) & 0x3F == 0: sec = w & 0x1FF; continue
                if sec == cur:
                    ex = (w >> 9) & 0x3F
                    h.write(p + 4 * k, struct.pack('>I', e << 27 | 0xFFF << 15 | ex << 9 | s))
                    h.write(r + 4, struct.pack('>I', ex))
                    return 'warp'
        h.write(g + 0x10, struct.pack('>HH', s, e)); h.write(r + 4, struct.pack('>I', 999))
        return '999'

    def visit_room(self):
        """npc_visit over the room once: every talk target, then back to the story rules"""
        import npc_visit as V
        st = V.Visit()
        start, key = self.h.frame, self.scene()
        while self.h.alive and self.h.frame - start < self.a.visit_frames:
            V.step(self.rv, self.h.frame, st)
            self.h.run(1)
            self.after_frame()
            if self.scene() != key: break
            if st.phase == 'auto' or st.passes >= 2: break
            if st.phase == 'wait' and not st.log and self.h.frame - start > 1500: break   # the field never idles
        self.h.buttons = set()
        return st

    def run(self):
        a, h = self.a, self.h
        if not self.boot():
            self.say('the boot did not reach the game'); return self.finish('boot')
        bank = self.CAMPSEL_BANK.get(a.campsel or '', 0)
        rows = scene_rows(h, a.disc, bank)
        battles = story_battles(rows, a.standalone or a.pd or bool(bank))
        later = {k: i for i, (k, fn, b) in enumerate(battles)}
        until = [tuple(int(x) for x in u.split('.')) for u in a.until.split(',')] if a.until else []
        sc0 = self.scene()[0]
        next_b = later[sc0] if sc0 in later else (a.next_battle or 0)
        self.say(f'{len(battles)} story battles; the next {battles[next_b][1] if next_b < len(battles) else "-"}')
        last, since, msgs, menu_at = None, 0, set(), None
        in_battle, b_start, forced, ai_frames = False, 0, False, a.ai
        tried, visited, rooms_visited = {}, set(), set()
        reached = None
        while h.alive and h.frame < a.frames:
            sc, en = self.scene()
            cur = (sc, en)
            if cur != last and sc is not None:
                name, bid = rows.get(sc, ('?', 0))
                how = self.steps[-1].get('next', 'moved on by itself') if self.steps else 'start'
                if self.steps:
                    prev = self.steps[-1]
                    prev.setdefault('result', 'moved on by itself')
                    if prev.get('battle') and not prev.get('forced_win') and sc != prev['scene']:
                        # the battle's scene left: won (no enemy standing) or lost / ended by the story
                        e = prev.get('enemies_left')
                        prev['outcome'] = 'won' if e == 0 else 'left with enemies standing' if e else '?'
                        if e and sc not in later and prev['scene'] in later and later[prev['scene']] < next_b and \
                                (name.endswith('_C') or name in CHURCHES):
                            next_b = later[prev['scene']]; ai_frames = a.ai // 2
                            self.say(f'  battle {prev["file"]} lost: to be fought again')
                self.steps.append(dict(frame=h.frame, scene=sc, entry=en, file=name, battle=bid, how=how,
                                       leader=h.read(h.r32(GS_PTR) + 0x100, 1)[0]))
                self.say(f'scene {sc}.{en} {name}' + (f' BATTLE {bid}' if bid else '') + f' ({how})')
                visited.add(sc); msgs = {h.r32(MSG)}; menu_at = None
                last, since = cur, 0
                in_battle, b_start, forced = bool(bid), h.frame, False
                if bid:
                    tried.clear()
                    if sc in later: next_b = max(next_b, later[sc] + 1)
                if not reached and (cur in until or (sc,) in until) and (a.until_after is None or a.until_after in visited):
                    reached = h.frame; self.say(f'reached {sc}.{en}')
                self.shot_at = h.frame + 240
            if reached and h.frame - reached >= 600: break
            if getattr(self, 'shot_at', None) == h.frame: self.shot(f'{len(self.steps):03d}_{sc}_{en}')
            elif a.shot_every and h.frame % a.shot_every == 0: self.shot(f'f{h.frame:06d}_{sc}_{en}')
            b = {'A'} if h.frame % 40 in range(20, 24) else set()
            if sc in DREAM and h.r32(MSG) in (0x96F, 0x99F) and b: b = {'B'}
            self.tick(b)
            if a.probe is not None and self.scene()[0] == a.probe:
                if a.probe_words: self.probe_words()
                else: self.probe_pool()
            m = h.r32(MSG)
            moved = m not in msgs or self.scene() != last
            if m not in msgs: msgs.add(m)
            since = 0 if moved else since + 1
            if since == 3000:                                  # a stall: the screen and memory kept for a look
                os.makedirs(os.path.join(self.out, 'shots'), exist_ok=True)
                self.h._cmd(f'd {os.path.join(self.out, "shots", f"stall_{h.frame}")}') if a.host == 'pc' else None
                self.say(f'  no new message or scene for 3000 frames (message {m:#x}): screen and RAM kept')
            if moved: menu_at = None
            elif not in_battle and menu_at is None and h.read(FIELD + 0x0B, 1)[0]: menu_at = h.frame
            if in_battle and h.frame % 60 == 0:
                e = self.enemies()
                self.steps[-1]['enemies_left'] = len(e)
                self.steps[-1]['force_left'] = self.force_standing()
                if not forced and h.frame - b_start > ai_frames and e and h.frame % 300 == 0:
                    for r in e: h.write(r + 0x82, b'\x00\x00')
                    forced = True; since = 0
                    self.steps[-1]['forced_win'] = len(e)
                    self.say(f'  forced win ({len(e)} enemies to 0 HP after {h.frame - b_start} frames)')
            control = menu_at is not None and h.frame - menu_at > 600
            if since <= a.stuck and not control: continue
            # (P6) --force-battle-after N: a field the rules wander in (exits that always lead somewhere) for N frames
            # since the last battle: the next story battle by the forced move below (logged as one)
            # --force-battle-at SCENE: the same as soon as the player has control in that scene (a game moment both
            # machines reach alike, for a comparison with Beetle)
            wander = not in_battle and control and (
                (a.force_battle_at is not None and sc == a.force_battle_at and not any(s.get('battle') for s in self.steps)) or
                (a.force_battle_after and
                 h.frame - max([s['frame'] for s in self.steps if s.get('battle')] or [0]) > a.force_battle_after))
            if not in_battle and not wander:
                key = (sc, h.r32(0x06023AB0))
                if a.visit and control and key not in rooms_visited:
                    rooms_visited.add(key)
                    for k in range(90): self.tick({'B'} if k % 30 in range(10, 14) else set())
                    for k in range(30): self.tick()
                    st = self.visit_room()
                    self.say(f'  visited the room: {st.summary()}')
                    self.events.append(dict(frame=h.frame, scene=sc, visit=st.summary(),
                                            log=[list(map(str, x)) for x in st.log][:200]))
                    menu_at, since = None, 0
                    continue
                took = False
                while not took and (ex := self.next_exit(sc, tried, later, next_b, visited, rows)) is not None:
                    tried.setdefault(sc, set()).add(ex[0])
                    for k in range(90): self.tick({'B'} if k % 30 in range(10, 14) else set())
                    for k in range(60): self.tick()
                    r = h.r32(REGIONS_PTR)
                    h.write(r + 4, struct.pack('>I', ex[0]))
                    for k in range(600):
                        self.tick()
                        if self.scene() != cur or h.r32(MSG) not in msgs: took = True; break
                    if not took: h.write(h.r32(REGIONS_PTR) + 4, bytes(4))
                    if took:
                        self.steps[-1]['result'] = 'player control'
                        self.steps[-1]['next'] = f'exit {ex[0]} (to scene {ex[1]})'
                        self.say(f'  took exit {ex[0]} toward scene {ex[1]}')
                menu_at = None
                if took: since = 0; continue
                if control and since <= a.stuck: continue
            if next_b >= len(battles):
                # no story battle left: the ending and its staff roll take minutes without a message (the run goes on
                # to --until or --frames; a field with no way on ends after three --stuck periods)
                if until and not reached and not (in_battle or sc in ENDING) and since > 3 * a.stuck:
                    self.say('  stuck, no story battle left'); self.steps[-1]['result'] = 'stuck'; break
                continue
            k, fn, bid = battles[next_b]
            self.steps[-1]['result'] = ('battle did not end' if in_battle else 'wandered (--force-battle-after)' if wander
                                        else 'stuck, no exit moved the game on')
            self.steps[-1]['next'] = f'forced move to story battle {fn} (scene {k})'
            self.say(f'  {self.steps[-1]["result"]}: forced move to {fn} (scene {k})')
            if not in_battle:
                for j in range(90): self.tick({'B'} if j % 30 in range(10, 14) else set())
                for j in range(60): self.tick()
            next_b += 1
            if self.goto(k, 0) == 'warp':
                for j in range(600):
                    if self.scene() != cur: break
                    self.tick()
                else:
                    g = h.r32(GS_PTR); h.write(g + 0x10, struct.pack('>HH', k, 0))
                    h.write(h.r32(REGIONS_PTR) + 4, struct.pack('>I', 999))
            since = 0
        return self.finish('until' if reached else 'frames' if h.alive else 'ended')

    # --plan: a walk a player would make, steered by the leader's place on either machine (held routes with feedback:
    # the walk keeps to its route whatever frame the presses land on, so PC and Beetle stay comparable past each talk)
    DIRMAP = {'UP': 0x6000, 'DOWN': 0xE000, 'RIGHT': 0xA000, 'LEFT': 0x2000}   # the field camera's diagonal (M2's
                                                                               # measure in the Destonia church)

    def lead(self):
        import npc_visit as V
        u, o = V.leader(self.h)
        if u is None or not o: return None
        b = self.h.read(o, V.OBJ)
        return dict(x=V._s32(V._w(b, 12)) / 65536, z=V._s32(V._w(b, 20)) / 65536, a=V._h(b, 8))

    def heading(self, ang):
        import npc_visit as V
        names, best = list(self.DIRMAP), None
        cands = [(n,) for n in names] + [(x, y) for i, x in enumerate(names) for y in names[i + 1:]
                                          if {x, y} not in ({'UP', 'DOWN'}, {'LEFT', 'RIGHT'})]
        for c in cands:
            if len(c) == 1: hd = self.DIRMAP[c[0]]
            else:
                a1, a2 = self.DIRMAP[c[0]], self.DIRMAP[c[1]]
                hd = (a1 + V._s16(a2 - a1) // 2) & 0xFFFF
            d = abs(V._s16(hd - ang))
            if best is None or d < best[0]: best = (d, c)
        return set(best[1])

    def idle_wait(self, n=8, limit=900):
        import npc_visit as V
        k = 0
        for _ in range(limit):
            k = k + 1 if V.is_idle(self.rv) else 0
            if k >= n: return True
            self.tick()
        return False

    def path(self, goal, open_goal=False):
        """an 8-unit grid walk (npc_visit's reach raster: walls, blocking objects, triggers) from the leader to goal"""
        import npc_visit as V
        from collections import deque
        r = V.Room(self.rv); r.reach(); g = bytearray(r._blk)
        L = self.lead()
        si, sj = int(L['x'] // V.GRID), int(L['z'] // V.GRID)
        for x in range(si - 3, si + 4):                      # the party around the leader blocks its own start
            for y in range(sj - 3, sj + 4):                  # (not a trigger cell: an exit beside the door)
                if 0 <= x < V.N and 0 <= y < V.N and \
                        r.emap[(y * V.GRID // 32) * 64 + x * V.GRID // 32] >> 4 not in V.TRIGGERS:
                    g[y * V.N + x] = 0
        gi, gj = int(goal[0] // V.GRID), int(goal[1] // V.GRID)
        if open_goal:                                        # an exit: every trigger cell open (a door's step-on
            walls = self.wall_nodes(r)                       # cells can run far before it), walls and objects kept
            for c in range(64 * 64):
                if r.emap[c] >> 4 in V.TRIGGERS:
                    cx, cz = (c % 64) * 32 // V.GRID, (c // 64) * 32 // V.GRID
                    for y in range(cz, cz + 32 // V.GRID):
                        for x in range(cx, cx + 32 // V.GRID):
                            if not walls[y * V.N + x]: g[y * V.N + x] = 0
        prev, q = {(si, sj): None}, deque([(si, sj)])
        while q:
            i, j = q.popleft()
            if (i, j) == (gi, gj): break
            for x, y in ((i + 1, j), (i - 1, j), (i, j + 1), (i, j - 1), (i + 1, j + 1), (i - 1, j - 1), (i + 1, j - 1),
                         (i - 1, j + 1)):
                if not (0 <= x < V.N and 0 <= y < V.N) or (x, y) in prev or g[y * V.N + x]: continue
                if x != i and y != j and (g[j * V.N + x] or g[y * V.N + i]): continue
                prev[(x, y)] = (i, j); q.append((x, y))
        if (gi, gj) not in prev: return None
        pts, c = [], (gi, gj)
        while c: pts.append(c); c = prev[c]
        pts.reverse()
        return [(i * V.GRID + V.GRID / 2, j * V.GRID + V.GRID / 2) for i, j in pts[1:]] + [goal]

    def wall_nodes(self, r):
        """the nodes the walls block (npc_visit's rule, WALL_GAP around each wall), without the trigger cells"""
        import math, npc_visit as V
        g = bytearray(V.N * V.N)
        for ax, az, bx, bz in r.walls():
            lo_i, hi_i = max(0, int((min(ax, bx) - V.WALL_GAP) // V.GRID)), min(V.N - 1, int((max(ax, bx) + V.WALL_GAP) // V.GRID) + 1)
            lo_j, hi_j = max(0, int((min(az, bz) - V.WALL_GAP) // V.GRID)), min(V.N - 1, int((max(az, bz) + V.WALL_GAP) // V.GRID) + 1)
            dx, dz = bx - ax, bz - az
            ll = dx * dx + dz * dz
            for j in range(lo_j, hi_j + 1):
                pz = j * V.GRID + V.GRID / 2
                for i in range(lo_i, hi_i + 1):
                    px = i * V.GRID + V.GRID / 2
                    t = 0 if not ll else max(0.0, min(1.0, ((px - ax) * dx + (pz - az) * dz) / ll))
                    if math.hypot(px - ax - t * dx, pz - az - t * dz) <= V.WALL_GAP: g[j * V.N + i] = 1
        return g

    def walk_to(self, goal, tol=4.0, limit=1500, open_goal=False):
        import math, npc_visit as V
        pts = self.path(goal, open_goal)
        if pts is None: self.say(f'  walk: no path to {goal}'); return False
        sc = self.scene()
        k, stuck, last = 0, 0, None
        for _ in range(limit):
            L = self.lead()
            if self.scene() != sc or L is None: return True
            near = min(range(k, len(pts)), key=lambda i: math.hypot(pts[i][0] - L['x'], pts[i][1] - L['z']))
            k = max(k, near)
            while k < len(pts) - 1 and math.hypot(pts[k][0] - L['x'], pts[k][1] - L['z']) < 10: k += 1
            tx, tz = pts[k]
            if k == len(pts) - 1 and math.hypot(tx - L['x'], tz - L['z']) < tol:
                for _ in range(6): self.tick()
                return True
            self.tick(self.heading(V.angle_to(int((tx - L['x']) * 65536), int((tz - L['z']) * 65536))))
            pos = (round(L['x'], 1), round(L['z'], 1))
            stuck = stuck + 1 if pos == last else 0
            last = pos
            if stuck > 40: self.say(f'  walk: stuck at {pos} for {goal}'); return False
        self.say(f'  walk: frame limit for {goal}'); return False

    def face(self, ang):
        for _ in range(2): self.tick(self.heading(ang))
        for _ in range(4): self.tick()

    def talk(self, back='B', limit=2400, press=True):
        """C; then C while text waits, `back` out of icon menus, until the field idles"""
        import npc_visit as V
        if press:
            for _ in range(3): self.tick({'C'})
            for _ in range(5): self.tick()
        spins, menu, last_spin, spin_at = set(), not press, None, -999
        for i in range(limit):
            idle = V.is_idle(self.rv)
            if idle and i > 30 and self.idle_wait(): return menu
            spin = self.h.read(V.SPIN_T, 4)[3]
            if spin != last_spin: spin_at = i
            last_spin = spin
            spins.add(spin)
            if len(spins) > 3: menu = True
            if i % 20 == 10 and not idle:
                ts = V.text_state(self.rv)
                if ts: b = 'C'                                  # text typing or waiting: on
                elif i - spin_at < 3: b = back                  # an icon menu waits: out
                else:
                    # nothing known waits: A opens the field menu when the player has control (the field state
                    # +0x0B), and B closes it again: the walk can go on (is_idle may not see it: a room's own words)
                    for _ in range(3): self.tick({'A'})
                    for _ in range(12): self.tick()
                    if self.h.read(FIELD + 0x0B, 1)[0]:
                        for _ in range(3): self.tick({'B'})
                        for _ in range(20): self.tick()
                        return menu
                    continue
                for _ in range(3): self.tick({b})
            else: self.tick()
        return menu

    def ready(self, gap=30, limit=600):
        """before a menu press: no text typing, and `gap` frames since the last press"""
        import npc_visit as V
        for _ in range(limit):
            if V.text_state(self.rv) != 'typing': break
            self.tick()
        for _ in range(gap): self.tick()

    def target(self, kind, ident):
        import npc_visit as V
        r = V.Room(self.rv)
        t = next((t for t in V.targets(self.rv, r) if t['kind'] == kind and t['id'] == ident), None)
        return (t, V.spot(self.rv, t, r)) if t else (None, None)

    def run_plan(self, plan):
        """the plan's steps (';'): actor N (walk there, talk), cell XX (walk there, C: a counter's or an altar's menu
        stays open), exit [N] (walk onto exit cell N, else the nearest, and into the next room), goto X Z [ANGLE], press BUTTONS [GAP]
        (a menu press once the text is typed: hold 3 frames), hold BUTTONS N (held together for N frames at once, no wait
        first: the soft reset is "hold A+B+C 10; hold A+B+C+START 4", Start kept down with "... START 600"), wait N, idle,
        shot NAME, note TEXT"""
        import math, npc_visit as V
        for n, step in enumerate(x.strip() for x in plan.split(';')):
            if not step or not self.h.alive: continue
            kind, _, arg = step.partition(' ')
            sc = self.scene()
            if kind == 'idle': self.idle_wait()
            elif kind == 'wait':
                for _ in range(int(arg)): self.tick()
            elif kind == 'shot': self.shot(f'p{n:02d}_{arg}'); self.tick()
            elif kind == 'press':
                b, _, gap = arg.partition(' ')
                self.ready(int(gap or 30))
                for _ in range(3): self.tick(set(b.split('+')))
            elif kind == 'hold':
                b, _, n_ = arg.partition(' ')
                for _ in range(int(n_ or 1)): self.tick(set(b.split('+')))
            elif kind in ('actor', 'cell'):
                t, sp = self.target(kind, int(arg) if kind == 'actor' else int(arg, 16))
                if sp is None: self.say(f'  {step}: no spot'); self.events.append(dict(step=step, result='no spot')); continue
                ok = self.walk_to((sp[0], sp[1]))
                self.face(sp[2])
                L = self.lead()
                if kind == 'actor':
                    menu = self.talk()
                    res = f'reached {ok}, at {round(L["x"], 1)},{round(L["z"], 1)}; talked' + (', a menu' if menu else '')
                else:
                    for _ in range(3): self.tick({'C'})
                    for _ in range(60): self.tick()
                    res = f'reached {ok}, at {round(L["x"], 1)},{round(L["z"], 1)}; C on the cell'
                self.say(f'  {step}: {res}')
                self.events.append(dict(step=step, frame=self.h.frame, result=res))
            elif kind == 'exit':
                r = V.Room(self.rv)
                L = self.lead()
                want = int(arg) if arg else None
                cells = [(c % 64, c // 64) for c in range(64 * 64) if r.emap[c] >> 4 == 1 and
                         (want is None or r.emap[c] & 15 == want)]
                cells.sort(key=lambda c: math.hypot(c[0] * 32 + 16 - L['x'], c[1] * 32 + 16 - L['z']))
                for c in cells[:8]:
                    if self.walk_to((c[0] * 32 + 16, c[1] * 32 + 16), limit=900, open_goal=True) and self.scene() != sc:
                        break
                for _ in range(900):
                    if self.scene() != sc and V.is_idle(self.rv): break
                    self.tick()
                self.idle_wait()
                self.say(f'  {step}: now scene {self.scene()}')
                self.events.append(dict(step=step, frame=self.h.frame, result=f'scene {self.scene()}'))
            elif kind == 'goto':                               # goto X Z [ANGLE]: walk to the point (the reach grid), then face
                g = arg.split()                                # ANGLE (hex, the leader's +8 angle) if given
                ok = self.walk_to((float(g[0]), float(g[1])))
                if len(g) > 2: self.face(int(g[2], 16))
                L = self.lead() or {}
                res = f'reached {ok}, at {round(L.get("x", 0), 1)},{round(L.get("z", 0), 1)} facing {L.get("a", 0):#06x}'
                self.say(f'  {step}: {res}')
                self.events.append(dict(step=step, frame=self.h.frame, result=res))
            elif kind == 'note': self.say(f'  note: {arg}')
            elif kind == 'poke':                               # TEST: poke ADDR HEXBYTES: the bytes written at once, in the
                a_, _, hx = arg.partition(' ')                 # Saturn's byte order (a test's own write, the log says so; wide ids:
                self.h.write(int(a_, 16), bytes.fromhex(hx.replace(' ', '')))   # the sidecar planes, SYNTHETIC runs only)
                self.say(f'  POKE (test write) {a_} <- {hx}')
                self.events.append(dict(step=step, frame=self.h.frame, result='poked'))
            elif kind == 'peekp':                              # TEST: peekp NAME ADDR OFF LEN: the word at ADDR is a pointer; LEN bytes at pointer + OFF
                nm, a_, off, ln = arg.split()
                p_ = self.h.r32(int(a_, 16)) + int(off, 0)
                v = self.h.read(p_, int(ln, 0)).hex()
                self.say(f'  PEEK {nm} {p_:08X}+{ln} = {v}')
                self.events.append(dict(step=step, frame=self.h.frame, peek=nm, addr=f'{p_:08X}', hex=v))
            elif kind == 'peek':                               # TEST: peek NAME ADDR LEN: the bytes read now, logged and in the events
                nm, a_, ln = arg.split()
                v = self.h.read(int(a_, 16), int(ln, 0)).hex()
                self.say(f'  PEEK {nm} {a_}+{ln} = {v}')
                self.events.append(dict(step=step, frame=self.h.frame, peek=nm, addr=a_, hex=v))
            elif kind == 'place':                              # put beside a target as the game's set-position does
                k2, _, ident = arg.partition(' ')                # (npc_visit.place: test only), then C on it
                r = V.Room(self.rv)
                want = int(ident) if k2 == 'actor' else int(ident, 16)
                t = next((t for t in V.targets(self.rv, r) if t['kind'] == k2 and t['id'] == want), None)
                sp = V.place(self.rv, t, r) if t else None
                for _ in range(4): self.tick()
                for _ in range(3): self.tick({'C'})
                for _ in range(30): self.tick()
                self.say(f'  {step}: placed at {sp and sp[:3]}')
            elif kind == 'warp':                               # an exit taken as the story runs take them: its id in
                r = self.h.r32(REGIONS_PTR)                    # the region word (the game's own warp rules apply)
                self.h.write(r + 4, struct.pack('>I', int(arg)))
                for _ in range(900):
                    if self.scene() != sc and V.is_idle(self.rv): break
                    self.tick()
                self.idle_wait()
                L = self.lead() or {}
                self.say(f'  {step}: now scene {self.scene()}, the leader at {round(L.get("x", 0))},{round(L.get("z", 0))}')
            elif kind == 'scene':                              # TEST: scene S [E]: scene S entry E asked for (Story.goto: the
                s_, _, e_ = arg.partition(' ')                 # scene's warp word rewritten, or X002's mode 999): SYNTHETIC
                how = self.goto(int(s_), int(e_ or 1))
                for _ in range(900):
                    if self.scene() != sc and V.is_idle(self.rv): break
                    self.tick()
                self.idle_wait()
                L = self.lead() or {}
                self.say(f'  {step}: SYNTHETIC scene request ({how}): now scene {self.scene()}, the leader at '
                         f'{round(L.get("x", 0))},{round(L.get("z", 0))}')
                self.events.append(dict(step=step, frame=self.h.frame, result=f'synthetic request ({how}): scene {self.scene()}'))
            elif kind == 'back':                               # out of the menus and the text, to the idle field
                self.talk(press=False)
                self.say(f'  back: idle in scene {self.scene()}')
            elif kind == 'targets':                            # the room's talk targets (to write a plan)
                r = V.Room(self.rv)
                for t in V.targets(self.rv, r):
                    self.say(f'  target {V.name(t)}: kind {t["kind"]} id {t["id"]:#x} at {round(t["x"])},{round(t["z"])} '
                             f'action {t["action"]:#x} spot {V.spot(self.rv, t, r)}')
                L = self.lead()
                cells = sorted({r.emap[c] for c in range(64 * 64) if r.emap[c] >> 4 == 1})
                self.say(f'  leader at {L}, scene {self.scene()}, exit cells {[hex(c) for c in cells]}')
            else: self.say(f'  unknown step {step}')
            self.steps.append(dict(frame=self.h.frame, scene=self.scene()[0], entry=self.scene()[1], file='', battle=0,
                                   how=step, result=''))

    def run_walk(self):
        if not self.boot():
            self.say('the boot did not reach the game'); return self.finish('boot')
        for _ in range(60): self.tick({'B'} if _ % 30 in range(10, 14) else set())   # the field menu closed
        self.idle_wait()
        self.run_plan(self.a.plan)
        for _ in range(self.a.tail): self.tick()
        return self.finish('plan' if self.h.alive else 'ended')

    def finish(self, why):
        h = self.h
        h.close()
        pc = self.a.host == 'pc'
        text = h.text() if pc else ''
        code = h.exit if pc else 0
        m = re.search(r'frames done \(frame (\d+)', text)
        faults = M2.faults(text, 0 if m and code == 0 else (code if code is not None else 0)) if pc else []
        if self.cd_error is not None:
            faults.append(dict(kind='cd_error', what=f"the game's CD error screen (1ST s1st_cd_error: 0x{CD_ERROR:08X} set) from "
                                                     f"frame {self.cd_error}, {self.cd_error_frames} frame(s) up"))
        if self.steps: self.steps[-1].setdefault('result', 'run ended')
        if self.logf: self.logf.close()
        full = os.path.join(self.out, f'{self.side}_full.logic')
        if os.path.exists(full): cut_logic(full, os.path.join(self.out, f'{self.side}.logic'))
        saves = sorted(os.path.relpath(os.path.join(d, f), self.saves) for d, _, fs in os.walk(self.saves) for f in fs)
        if not pc and getattr(self, 'seeds', None):          # (the PC's --seed for the same run from power-on)
            open(os.path.join(self.out, 'emu_seeds.txt'), 'w').write(
                ','.join(x for _, x in self.seeds) + '@0602BBB4  # frames ' + ' '.join(str(f) for f, _ in self.seeds) + chr(10))
        res = dict(host=self.a.host, why=why, frames=h.frame, seconds=round(time.time() - self.f0), exit=code,
                   faults=faults, bios=M2.bios_reads(text), steps=self.steps, rooms=self.events, saves=saves,
                   battles=[s for s in self.steps if s.get('battle')])
        tag = '' if pc else '_emu'
        json.dump(res, open(os.path.join(self.out, f'story{tag}.json'), 'w', encoding='utf-8'), indent=1, default=str)
        L = [f'# Story run on {"the PC" if pc else "Beetle"}: {os.path.basename(self.out)} ({h.frame} frames, '
             f'{res["seconds"]} s, ended: {why})', '',
             f'Faults: ' + ('; '.join(f'{x["kind"]}: {x["what"]}' for x in faults) if faults else 'none'), '',
             '| # | Frame | Scene | File | Battle | Reached by | Result |', '|---|---|---|---|---|---|---|']
        for i, s in enumerate(self.steps):
            r = s.get('result', '')
            if s.get('battle'):
                r += f"; {s.get('outcome', '')}" + (f"; forced win ({s['forced_win']})" if s.get('forced_win') else '')
            L.append(f"| {i + 1} | {s['frame']} | {s['scene']}.{s['entry']} | {s['file']} | {s['battle'] or ''} | "
                     f"{s['how']} | {r} |")
        L += ['', 'Rooms visited / plan steps:'] + [f"- {json.dumps({k: v for k, v in e.items() if k != 'log'}, ensure_ascii=False)}"
                                                    for e in self.events]
        L += ['', 'Saves written by the game: ' + (', '.join(saves) or 'none')]
        L += ['', 'Reads of the BIOS area (--low-log): ' + ('; '.join(f"{x['kind']} 0x{x['addr']}/{x['size']} at frame "
              f"{x['frame']} (calls {' '.join(x['calls'])})" for x in res['bios']) or 'none')]
        open(os.path.join(self.out, f'story{tag}.md'), 'w', encoding='utf-8').write('\n'.join(L) + '\n')
        ok = not any(x['kind'] in ('stop', 'crash', 'hang', 'cd_error') for x in faults) and why in ('until', 'frames', 'plan')
        self.say(f'{"PASS" if ok else "FAIL"}: {why}, {len(self.steps)} steps, faults: '
                 + ('; '.join(f'{x["kind"]}: {x["what"]}' for x in faults) or 'none'))
        if self.a.shots: self.render_shots()
        return 0 if ok else 1

    def render_shots(self):
        exe = self.a.vdpreplay
        d = os.path.join(self.out, 'shots')
        if not exe or not os.path.exists(exe) or not os.path.isdir(d): return
        for f in sorted(os.listdir(d)):
            if f.endswith('.vdps') and not os.path.exists(os.path.join(d, f[:-5] + '.png')):
                subprocess.run([exe, os.path.join(d, f), '--out', d], capture_output=True)


PC_POOL, PC_POOL_N = 0x24000000, 256     # X005's object pool in a PC build from an export with pc_sizes.h (PC_SZ_OBJECTS, _N)


def pc_pool(V):
    """npc_visit's object pool is the Saturn's (0x060FA000, 80 objects). A PC build from the decomp's main since 431d4a4f
    keeps X005's objects in the platform region (pc_sizes.h PC_SZ_OBJECTS), so the idle check never saw the leader and
    every idle wait ran to its limit (shop_destonia's plan 2,552 frames later, same game). Which pool the exe uses is
    read from the game itself: the first leader() whose object lies in the PC's pool moves npc_visit's POOL / POOL_N
    there (is_idle, the room's objects and the walk read them at call time; Room reads leader() before the pool)."""
    base = V.leader

    def leader(h):
        u, o = base(h)
        if V.POOL != PC_POOL and PC_POOL <= o < PC_POOL + PC_POOL_N * V.OBJ:
            V.POOL, V.POOL_N = PC_POOL, PC_POOL_N
        return u, o
    V.leader = leader


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('out')
    ap.add_argument('--exe', default=os.path.join(WORK, 'pc_tests', 'nightly', 'build', 'sf3pc64.exe'))
    ap.add_argument('--save'); ap.add_argument('--record')
    ap.add_argument('--new-game', action='store_true')
    ap.add_argument('--disc', default=DISC, help='the disc image (P6: an image made by the SF3Sync builder)')
    ap.add_argument('--standalone', action='store_true', help='a Definitive Standalone image: its own title and new game')
    ap.add_argument('--campsel', choices=('s1', 's2', 's3', 'sync'), help='(P6) the Definitive\'s start: the Campaign '
                    'select\'s scenario, or sync (the Synchronology: the cut\'s new game, S2\'s 46 on bank 2\'s table) (an '
                    'install\'s banks on the PC; the builder\'s all-in-one image on Beetle)')
    ap.add_argument('--pd', action='store_true', help='the Definitive Standalone PD: Mode Select, the Special Battles with '
                    'the save (--save, an S3 file) as the party, Special Battle 1 (Story.boot_pd)')
    ap.add_argument('--seed', help='--rng-seed for the PC (lockstep from power-on with Beetle)')
    ap.add_argument('--until', help='SCENE[.ENTRY][,...]: the run ends 600 frames after reaching one')
    ap.add_argument('--until-after', type=int, help='--until counts only once this scene was entered (a battle)')
    ap.add_argument('--frames', type=int, default=300000)
    ap.add_argument('--ai', type=int, default=4000, help='frames of AI vs AI before a forced win')
    ap.add_argument('--stuck', type=int, default=9000)
    ap.add_argument('--hang-frames', type=int, default=3600)
    ap.add_argument('--next-battle', type=int, help='the index of the next story battle from a field save')
    ap.add_argument('--force-battle-at', type=int, help='SCENE: the first story battle by a forced move (logged) once the '
                    'player has control there (a game moment, alike on both machines)')
    ap.add_argument('--force-battle-after', type=int, default=0, help='frames in the field since the last battle after '
                    'which the next story battle is reached by a forced move (logged), where the rules only wander')
    ap.add_argument('--no-visit', dest='visit', action='store_false')
    ap.add_argument('--visit-frames', type=int, default=20000, help='frames at most for one room\'s visit')
    ap.add_argument('--shots', action='store_true')
    ap.add_argument('--shot-every', type=int, default=0, help='with --shots: a snapshot every N frames too')
    ap.add_argument('--vdpreplay', default=os.path.join(WORK, 'sf3pc', 'm2', 'vref', 'vdpreplay.exe'))
    ap.add_argument('--pc-arg', action='append')
    ap.add_argument('--host', choices=['pc', 'beetle'], default='pc', help='beetle: the same rules on Beetle (the oracle)')
    ap.add_argument('--logic', action='store_true', help="the logic log (lockstep's ranges and the random state) for a "
                    'comparison: OUT/pc.logic or OUT/emu.logic')
    ap.add_argument('--low-read', help='sf3pc64 --low-read (test only)')
    ap.add_argument('--plan', help='a walk instead of the story rules (Story.run_plan)')
    ap.add_argument('--tail', type=int, default=300, help='frames after the plan')
    ap.add_argument('--dump-frames', type=lambda v: {int(x) for x in v.split(',')}, default=set(),
                    help='F,...: work RAM and the VDP snapshot at those frames (OUT/shots/dump_F.*; the PC)')
    ap.add_argument('--probe-words', help='with --probe: ADDR[:LEN],... logged when they change (hex)')
    ap.add_argument('--probe-script', type=lambda v: int(v, 16), help='with --probe: an object script to show whole')
    ap.add_argument('--probe', type=int, help='SCENE: the object pool logged in that scene (a look at a stall)')
    ap.add_argument('--wav', help='--host beetle: a WAV of its sound from the entry of 1ST (the PC: --pc-arg --wav FILE)')
    ap.add_argument('--compare', action='store_true', help="no run: OUT's pc.logic against emu.logic (m2_runs.classify)")
    a = ap.parse_args()
    if a.compare:
        r = M2.classify(os.path.abspath(a.out))
        json.dump(r, open(os.path.join(a.out, 'parity.json'), 'w'), indent=1)
        print(json.dumps(r, indent=1))
        return 0 if r.get('class') != 'split' else 1
    a.exe = os.path.abspath(a.exe)
    if a.save and not a.record: ap.error('--save needs --record')
    sys.path.insert(0, os.path.join(SF3SYNC, 'emu'))
    import npc_visit
    pc_pool(npc_visit)
    st = Story(a)
    return st.run_walk() if a.plan else st.run()


if __name__ == '__main__':
    sys.exit(main())
