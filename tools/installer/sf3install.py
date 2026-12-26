"""The installer's prototype (P7, docs/INSTALL.md): the player's discs into an install folder the PC runs from.

    python -I tools/installer/sf3install.py install FOLDER --disc S3=IMAGE [--disc S1=IMAGE ...] [--translation PATCHES] [--linked SLOT=IMAGE ...]
                                            [--pipeline] [--no-banks] [--layouts DIR] [--build BUILD_DIR] [--per-user] [--program EXE]
                                            [--import-saves PATH ...] [--saves DIR] [--template ID]
    python -I tools/installer/sf3install.py verify FOLDER [--deep]

SF3SYNC_ROOT names the shared pipeline (SF3Sync's tree, a checkout or a read-only export; nothing is written there).

install, step by step; each step is recorded in FOLDER/sf3pc_install.json when it ends, and a step the record calls
done is checked by hash and kept, so an install stopped anywhere (closed, killed, a full disk) goes on where it stopped
when run again with the same arguments, and a damaged file is written again:
1. identify   every --disc image by its header (SF3Sync's builder identification) and its hashes (known_discs.json);
              each must be the slot it is given for. An original is the file source (--linked then names the translation's
              image, the pipeline's text input). A translation image given as --disc (no original for that slot) is a
              translated release: the file source and the pipeline's text input both (--linked implied). Every code unit
              runs the program's own C, never the image's bytes: a unit whose bytes the translation patcher changed gets
              a layout row (UNIT) with the translated file's own CRC and is recorded "C, translated release" (the unit
              table: units_table.json, or --build's, tools/installer/units.py); the translation's patch folder
              (--translation) by its items
              An original with its translation linked and no pipeline run for its scenario: the files step takes the
              translation's text (X5*.BIN) and art (*.CHR) from the linked image (with its disc layout), keeping the
              original's boot code (IP.BIN), audio track and code files; any other differing file stops the install
              (rec["take_linked"], scenarios.S3.linked_text; docs/INSTALL.md "An original with the translation linked")
              The original S3 with the translation's Patches folder (--translation) and no translated image, no pipeline
              run for it: the same, with the English files SF3Sync's patch_view.make_folder makes from the original and the
              folder (FOLDER/pipeline/english/S3, made once) in place of the linked image (rec["take_folder"],
              scenarios.S3.folder_text; rec["patch_text"]: the scenarios whose text comes from the folder)
2. files:<S>  the disc's files into FOLDER/<S> in their original layout (each file's bytes as the disc holds them,
              written to a .part file and renamed when whole; a file already there with the disc's SHA-1 is kept), the
              system sectors and the audio tracks into FOLDER/<S>/_disc, layout.txt (tools/installer/folderdisc.py)
2b. trv       (a translated image linked or given as the disc) the translation's engine values: per scenario with a translated image,
              the 19 menu constants read from that image's X003/X011/X017/X032 by the pipeline's own reader (SF3Sync
              tools/builder/transl_values.py) into FOLDER/translation/trv_<slot>.json; the program fills sf3_trv[] from them
              (docs/INSTALL.md "The translation's engine values"); a scenario whose text comes from the Patches folder
              (rec["patch_text"]) takes the pipeline's own English layout values (sites.json english: extract patch=True);
              none without either
3. pipeline:ports   (--pipeline; S3, S1 and S2 linked) the shared pipeline's preparation from the discs as SF3Sync's
              builder runs it (tools/builder/workdisc.prepare 'ALL': the S1 and S2 ports to Scenario 3's layout and the
              data tables, into FOLDER/pipeline/from_disc/<key>; the builder's data folder is FOLDER/pipeline)
   pipeline:pd      (--pipeline; S3 and PD linked) the PD's port (tools/port/port_pd.py, FOLDER/pipeline/pd)
   A step that fails is recorded as failed with the reason and the install goes on (exit code 2); run again to retry.
4. banks      (--pipeline; S3, S1 and S2 linked and pipeline:ports done; not with --no-banks) the scenario banks: SF3Sync's
              bank tools (the builder's all-in-one Definitive, from the install's discs and pipeline folder, into
              FOLDER/pipeline/banks; its data-only build, no SH-2 compiler, with the layout record the bundle carries in
              sf3sync_src/layouts or a --layouts DIR holds; with none the step stops (a normal build only with the developer's
              --normal-build / SF3PC_ALLOW_NORMAL_BUILD=1, where the compiler is)), laid out as FOLDER/banks: a directory per bank (the root S3's, S1, S2), each file
              once, the C the builder compiled for a Saturn layout replaced by the files the generic program's units
              stand for, layout.txt (SF3PC-DISC 2) with the units, ids and switches the program takes
              (tools/installer/banks.py, docs/INSTALL.md "The banks"); the program run on FOLDER starts there (the
              Campaign select), FOLDER/S3 stays S3's original disc
5. record     every file's size and SHA-1, the sources, the pipeline's commit and decomp SHA-1, per scenario its files'
              stage, layout and build (the builder record's seam) and, with --build, the program's units each file
              holds and whether its bytes are the ones the unit stands for (the check the program makes at its start)

Portable by default (docs/INSTALL.md "Portable installs"): the install writes FOLDER/portable.txt, copies the program (sf3pc64.exe
and SDL3.dll, from --program, SF3PC_PROGRAM or beside the installer) into FOLDER and imports --import-saves into FOLDER/saves;
the program then keeps its settings, saves, logs and screenshots in FOLDER and needs no pointer in %APPDATA%. --per-user gives the
other layout (a program of its own, the pointer in %APPDATA%, the saves in the user's folder). `upgrade` keeps the kind.

verify: every file of the record by size and SHA-1, files the record doesn't name; --deep also reads each disc folder
back as the program does (folderdisc.FolderDisc) and compares every sector with the source image (user data; a sample of
raw sectors with their EDC/ECC), when the image is still where the record says.
Test switches: --stop-after-files N (stop with exit code 3 after writing N files: an interrupted install).
"""
import os, re, sys, json, time, zlib, shutil, struct, hashlib, inspect, argparse, subprocess, platform, tempfile

# no bytecode anywhere: this process (the pipeline's modules it imports) and the child processes it starts, so a read-only
# install location (a bundle under Program Files) is never written to. (A child started with -I ignores the environment;
# the bundle's python has its own sitecustomize.py for those: bundle.py.)
sys.dont_write_bytecode = True
os.environ['PYTHONDONTWRITEBYTECODE'] = '1'

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, HERE)
import discid, folderdisc, shared, units as unit_table

RECORD = 'sf3pc_install.json'
FORMAT = 'sf3pc-install 1'
SLOTS = ('S3', 'S1', 'S2', 'PD')
PORTABLE = 'portable.txt'                      # the marker beside the program (p0/src/main.cpp portable_dir)
PROGRAM_FILES = ('sf3pc64.exe', 'SDL3.dll')    # what a portable install holds of the program
PLAYER_FILES = ('sf3pc.ini', 'input.ini', 'input.default.ini', PORTABLE) + PROGRAM_FILES    # (the player's or the program's, not the record's)
PLAYER_DIRS = ('saves/', 'screenshots/', 'logs/')
# the install's work folders: not in the record's files (the pipeline's temporary files; the English files made from the Patches
# folder, ENGLISH_DIR, and the pipeline's views of the original discs, VIEW_DIR: made again from their inputs when away)
WORK_DIRS = ('pipeline/tmp/', 'pipeline/english/', 'pipeline/views/')
PORTABLE_TEXT = (
    "This file makes this folder a portable SF3PC install: the program (sf3pc64.exe) beside it keeps everything in this\n"
    "folder: the game's files, its settings (sf3pc.ini, input.ini), the saves (saves\\), crash logs (logs\\) and\n"
    "screenshots (screenshots\\), and writes nothing to the user's %APPDATA%. Move or copy the whole folder anywhere; delete\n"
    "this file to make the program use the per-user folders again.\n")
UNITS = dict(rows=[], sha1=None, src=None)     # the program's units that stand for a disc's own files (units.py)
PROGRESS = False                  # --progress: '@progress STEP DONE TOTAL' lines, for a window that shows a bar (tools/installer/gui)


class Stop(Exception):
    pass


class StepFailed(Exception):
    """a step that failed: recorded as failed with the reason; the install goes on with the steps that don't need it"""


def now():
    return time.strftime('%Y-%m-%dT%H:%M:%S')


STEPS_RUN = []          # the steps install()'s run() ran this time, in order (the Update's closing line reads them)


def say(*a):
    print(*a, flush=True)


def say_json(**kv):
    """'@json {...}' (ASCII only): a value the window reads back exactly, whatever characters a path holds; the plain line
    beside it is for people"""
    say('@json ' + json.dumps(kv))


def os_error_text(ex, folder):
    """an OSError (a full disk, a drive taken away) as a sentence a player can act on"""
    import errno
    fn = ex.filename or ex.filename2
    drive = os.path.splitdrive(os.path.abspath(folder))[0] or folder
    if ex.errno in (errno.ENOSPC, getattr(errno, 'EDQUOT', -1)):
        return f'not enough space on {drive}: free some space and run the install again (it goes on where it stopped)'
    if isinstance(ex, PermissionError):
        return (f'{fn or "a file"}: Windows would not let the installer use it ({ex.strerror}): close any program that has it '
                f'open (SF3PC too), then try again')
    if fn and os.path.normcase(os.path.abspath(str(fn))).startswith(os.path.normcase(os.path.abspath(folder))):
        return f"can't write {fn}: {ex.strerror}; is the drive still there, and not full or read-only?"
    if fn: return f"can't read {fn}: {ex.strerror}; was the drive removed, or the file moved?"
    return f'{type(ex).__name__}: {ex}'


def progress(step, done, total, text=''):
    """'@progress STEP DONE TOTAL [text]' for the window's stages (only with --progress; the plain output is unchanged)"""
    if PROGRESS: say(f'@progress {step} {done} {total}' + (' ' + ' '.join(text.split())[:240] if text else ''))


def sha1_bytes(b):
    return hashlib.sha1(b).hexdigest()


_HASHED = {}


def sha1_file(p):
    """a file's SHA-1 (hashed once per run while its size and time stay the same)"""
    st = os.stat(p)
    k = (os.path.normcase(os.path.abspath(p)), st.st_size, st.st_mtime_ns)
    if k not in _HASHED: _HASHED[k] = discid.sha1_file(p)
    return _HASHED[k]


# ---- the record ---------------------------------------------------------------------------------------------------
def load_record(folder):
    p = os.path.join(folder, RECORD)
    if not os.path.isfile(p): return None
    r = shared.read_json(p)
    if r.get('format') != FORMAT: raise SystemExit(f'{p}: not an install record of this installer ({r.get("format")})')
    return r


def save_record(folder, rec):
    p = os.path.join(folder, RECORD)
    with open(p + '.part', 'w', encoding='utf-8', newline='\n') as f:
        json.dump(rec, f, indent=1)
        f.write('\n')
        f.flush()
        os.fsync(f.fileno())
    replace_retry(p + '.part', p)        # (23 Dec 2026: a reader or a virus scanner can hold the record for a moment: shared.replace_retry)


def write_file(path, data):
    """DATA to PATH by a .part file renamed when whole (an interrupted write never leaves a short file under the name)"""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + '.part', 'wb') as f:
        f.write(data)
    replace_retry(path + '.part', path)


def git_head(repo):
    try:
        r = subprocess.run(['git', '-C', repo, 'rev-parse', 'HEAD'], capture_output=True, text=True)
        return r.stdout.strip() or None if r.returncode == 0 else None
    except OSError:
        return None


def decomp_sha1(root, recipes):
    """decomp/'s SHA-1 as the builder records it (recipes._tree_sig). A bundle leaves decomp/ out (16 MB the pipeline never
    reads, only hashes: just include/options.h stays) and carries the whole export's value in sf3pc_bundle.json (bundle.py,
    worked out with this same function); a tree without that file (a checkout, an export) is hashed"""
    p = os.path.join(root, 'sf3pc_bundle.json')
    if os.path.isfile(p):
        with open(p, encoding='utf-8') as f:
            return json.load(f)['decomp_sha1']
    return recipes._tree_sig(root, ('decomp',))


def pipeline_identity():
    """the shared pipeline: SF3Sync's tree, its commit (a checkout's HEAD, else an export's folder name under
    sf3sync_src), decomp/'s SHA-1 as the builder records it (recipes._tree_sig) and the pipeline steps' own (workdisc's
    tools signature: what a from-disc folder is made from)"""
    root = discid.sf3sync_root()
    recipes, workdisc = discid.sf3sync_import('recipes', 'workdisc')
    commit = git_head(root) if os.path.isdir(os.path.join(root, '.git')) else None
    export = None
    if not commit and os.path.basename(os.path.dirname(root)) == 'sf3sync_src':
        export = os.path.basename(root)
    return dict(sf3sync_root=root, commit=commit, export=export, decomp_sha1=decomp_sha1(root, recipes),
                tools_sha1=workdisc._tools_sig())


# ---- step 1: the discs -------------------------------------------------------------------------------------------
def is_patched(r):
    """a recognised patched release: the translation's images (the header says translated) or a known_discs.json entry used as one"""
    return bool(r['header'].get('translated')) or r.get('use') == 'translation'


def step_identify(rec, discs, translation, linked=None, pre=None):
    cache = {s['path']: s for s in rec.get('sources', {}).values() if isinstance(s, dict) and s.get('path')}
    cache.update(pre or {})                  # (what this run identified a moment ago: not hashed twice)
    out = {}
    for slot, path in discs.items():
        r = discid.identify(path, cache=cache)
        h = r['header']
        say(f'  {slot}: {discid.describe(r)}')
        if h['state'] != 'ok' or h['slot'] != slot:
            raise SystemExit(f'{path}: not a {slot} disc the installer takes ({h.get("state")}: {h.get("message") or h.get("slot")})')
        if is_patched(r):
            say(f"  {slot}: a translated release: its files are the install's files and its text the pipeline's; every code unit "
                f"runs the program's own C, none of this image's code (the translation patcher's code never runs)")
        if not r.get('known'):
            say(f'  {slot}: not in known_discs.json: installed by its header and file system (docs/INSTALL.md, the owner\'s question)')
        out[slot] = {k: r[k] for k in ('path', 'stamp', 'header', 'tracks', 'audio', 'content_sha1', 'known', 'known_name', 'how', 'file_count') if k in r}
        if is_patched(r): out[slot]['translated_release'] = True
    for slot, path in (linked or {}).items():
        r = discid.identify(path, cache=cache)
        h = r['header']
        say(f'  linked {slot}: {discid.describe(r)}')
        if h['state'] != 'ok' or h['slot'] != slot or not is_patched(r):
            raise SystemExit(f"{path}: --linked takes the translation's image for {slot} (its text for the pipeline); this is not one "
                             f"({h.get('state')}: {h.get('message') or h.get('slot')}); an original disc goes with --disc")
        out['linked:' + slot] = {k: r[k] for k in ('path', 'stamp', 'header', 'tracks', 'audio', 'content_sha1', 'known', 'known_name', 'how', 'file_count') if k in r}
    if translation:
        (discs_mod,) = discid.sf3sync_import('discs')
        t = discs_mod.patch_folder(translation)
        items = {}
        for name in t['items']:
            d = os.path.join(t['path'], name)
            h = hashlib.sha1()
            for root, dirs, files in sorted(os.walk(d)):
                dirs.sort()
                for fn in sorted(files):
                    p = os.path.join(root, fn)
                    h.update(f'{os.path.relpath(p, d)} {os.path.getsize(p)} {sha1_file(p)}\n'.replace('\\', '/').encode())
            items[name] = h.hexdigest()
        out['translation'] = dict(path=t['path'], state=t['state'], message=t['message'], items=items)
        say(f'  translation: {t["path"]}: {t["state"]}, {len(items)} items')
    rec['sources'] = out


# ---- step 2: a disc's files ---------------------------------------------------------------------------------------
SYNC = b'\x00' + b'\xff' * 10 + b'\x00'
BIN_MORE = 300                    # a bare image with more sectors than its volume says, by this much, holds audio as well


def data_sector_size(path):
    """a data track file's sector size, as iso.Iso takes it: 2352 (a raw image starts with the sync pattern), else 2048"""
    with open(path, 'rb') as f:
        return 2352 if f.read(12) == SYNC else 2048


def cue_tracks(path):
    """the tracks of a .cue (a file per track, or several tracks in one file): [dict(n, mode, file, ss: the file's sector
    size, base: the file's first LBA, start: the track's first LBA in the image (INDEX 00, else INDEX 01), index1: INDEX 01's
    LBA, end: the next track's start in the same file, else the file's end)]; a plain image: one data track. The sector
    size is the file's (2,048 for a cooked .iso, 2,352 for a raw image), never assumed."""
    if not path.lower().endswith('.cue'):
        ss = data_sector_size(path)
        n = os.path.getsize(path) // ss
        if ss == 2352 and n > 17:
            with open(path, 'rb') as f:
                f.seek(16 * 2352 + 16)
                pvd = f.read(2048)
            if pvd[1:6] == b'CD001' and n > struct.unpack('<I', pvd[80:84])[0] + BIN_MORE:
                raise SystemExit(f'{path}: this file holds more than the data track (the audio tracks too): choose the .cue '
                                 f'that goes with it, not the .bin')
        return [dict(n=1, mode='MODE1/2352' if ss == 2352 else 'MODE1/2048', file=path, ss=ss, base=0, start=0, index1=0, end=n)]
    if why := discid.missing_in_cue(path): raise SystemExit(why)
    msf = lambda t: (lambda m, s_, f: (m * 60 + s_) * 75 + f)(*(int(x) for x in t.split(':')))
    base_dir, out, base, cur_file = os.path.dirname(path), [], 0, None
    fss = {}                                           # file -> sector size (from its first track; an audio file is 2352)

    def size_of(f): return os.path.getsize(f) // fss.get(f, 2352)
    for ln in discid.read_cue(path):
        w = ln.strip().split()
        if not w: continue
        if w[0] == 'FILE':
            if cur_file: base += size_of(cur_file)
            q = ln.split('"')
            cur_file = os.path.join(base_dir, q[1] if len(q) >= 3 else w[1])
        elif w[0] == 'TRACK':
            if cur_file not in fss: fss[cur_file] = 2352 if w[2] == 'AUDIO' else data_sector_size(cur_file)
            out.append(dict(n=int(w[1]), mode=w[2], file=cur_file, ss=fss[cur_file], base=base, start=None, index1=None, end=None))
        elif w[0] == 'INDEX' and out:
            if w[1] == '00': out[-1]['start'] = base + msf(w[2])
            elif w[1] == '01': out[-1]['index1'] = base + msf(w[2])
        elif w[0] in ('PREGAP', 'POSTGAP'):
            raise SystemExit(f'{path}: {w[0]} lines are not handled by this prototype')
    for k, t in enumerate(out):
        if t['start'] is None: t['start'] = t['index1']
        nxt = out[k + 1] if k + 1 < len(out) else None
        t['end'] = nxt['start'] if nxt and nxt['file'] == t['file'] else t['base'] + size_of(t['file'])
    return out


def check_cover(slot, img, data_ent, nsect, first, of=''):
    """sectors of the data track that no file covers must be empty (the layout keeps only the system sectors and files)"""
    cover = bytearray(nsect)
    for e in data_ent:
        cover[e['lba']:e['lba'] + (e['size'] + 2047) // 2048] = b'\x01' * ((e['size'] + 2047) // 2048)
    for k in range(first, nsect):
        if not cover[k] and any(img.sector(k)):
            raise SystemExit(f'{slot}: sector {k}{of} holds data no file names; this layout writer keeps only files')


def write_unless_same(p, b, sha=None):
    """B as the file P, unless it is there with these bytes (SHA: B's SHA-1 when known). -> True when written"""
    if os.path.isfile(p) and os.path.getsize(p) == len(b) and sha1_file(p) == (sha or sha1_bytes(b)): return False
    write_file(p, b)
    return True


def track_bytes(t):
    """an audio track's sectors from its file: its start to its end"""
    with open(t['file'], 'rb') as f:
        f.seek((t['start'] - t['base']) * 2352)
        return f.read((t['end'] - t['start']) * 2352)


def classify_diff(slot, name, unit_files):
    """what a file that differs between an original and its linked translation image is: 'code' (a file a unit of the
    program's C stands for, units_table.json; for S1 and S2, whose folders the program never runs, the engine modules
    X0nn.BIN), 'text' (X5*.BIN), 'art' (*.CHR); None for anything else (the install stops and says so)"""
    n = name.upper()
    if name in unit_files: return 'code'
    if n.endswith('.CHR'): return 'art'
    if n.startswith('X5') and n.endswith('.BIN'): return 'text'
    if slot != 'S3' and len(n) == 8 and n.startswith('X0') and n.endswith('.BIN') and n[1:4].isdigit(): return 'code'
    return None


# ---- an original's English files from the translation's Patches folder (9 Dec 2026) ---------------------------------
ENGLISH_DIR = 'pipeline/english'       # FOLDER/pipeline/english/<S>: the made folder, <S>.json what it was made from (a work
                                       # folder of the install: not in the record's files, as pipeline/tmp)
NO_MAKER = ("{slot}: the translation's Patches folder is linked to the original {slot} disc, but the shared pipeline ({root}) has no "
            "tools/disc/patch_view.py with make_folder (a pipeline from before 9 Dec 2026), so the English files cannot be made "
            "from the folder: use a newer pipeline, or link the translated {slot} image (--linked {slot}=IMAGE)")


def patch_view_mod():
    """SF3Sync's tools/disc/patch_view.py (SF3 Decomp phase tpf1, branch translation-from-patches, 9 Dec 2026): an original
    disc's English files made from the translation's Patches folder. None in a pipeline from before it"""
    root = discid.sf3sync_root()
    if not os.path.isfile(os.path.join(root, 'tools', 'disc', 'patch_view.py')): return None
    (pv,) = discid.sf3sync_import('patch_view')
    return pv if callable(getattr(pv, 'make_folder', None)) and callable(getattr(pv, 'sig_for', None)) else None


def maker_sha():
    """what the English files are made with: SF3Sync's patch_view.py and the disc reader it uses (their SHA-1s together)"""
    root = discid.sf3sync_root()
    h = hashlib.sha1()
    for rel in ('tools/disc/patch_view.py', 'tools/disc/iso.py'):
        p = os.path.join(root, *rel.split('/'))
        h.update(sha1_file(p).encode() if os.path.isfile(p) else b'-')
    return h.hexdigest()


def plan_patch_text(folder, rec, originals, piped, absent=()):
    """after identify: the scenarios whose text comes from the linked Patches folder, rec["patch_text"] {slot: the fingerprint
    of the patch files that apply to its disc, patch_view.sig_for}: an original disc (no translated image given or linked for
    it) the folder has patches for, the folder identified (state ok). Of these, S3 with no pipeline step for it (as take_linked) gets its
    files from the folder: rec["take_folder"] (the files step); the pipeline puts the text into the banks itself (it reads
    SF3_PATCH_FOLDER). A pipeline from before patch_view ignores the folder: no scenario's text comes from it, except that S3 with
    no pipeline step is still planned from the folder, so its files step stops with NO_MAKER instead of installing the
    Japanese text unasked. ORIGINALS: {slot: image}; PIPED(slot): a pipeline step runs for it; ABSENT: slots whose image is not
    here (an upgrade with a drive away: their recorded plan stands). A made folder no longer planned is removed"""
    old_text, old_take = dict(rec.get('patch_text') or {}), list(rec.get('take_folder') or [])
    t = (rec.get('sources') or {}).get('translation') or {}
    text, take = {}, []
    if t.get('state') == 'ok' and t.get('path') and originals:
        pv = patch_view_mod()
        for s in SLOTS:
            if s not in originals: continue
            if s in absent:
                if s in old_text: text[s] = old_text[s]
                if s in old_take: take.append(s)
                continue
            if pv is None:
                if s == 'S3' and not piped(s): take.append(s)
                continue
            sig = pv.sig_for(originals[s], t['path'])
            if not sig: continue                     # (no patches for this disc, or a disc the patcher made: its own text, as x5lib)
            text[s] = sig
            if s == 'S3' and not piped(s): take.append(s)
    rec['patch_text'], rec['take_folder'] = text, take
    if text: say(f"  the translation's Patches folder gives the text of {', '.join(text)}" + (f' (the files of {", ".join(take)})' if take else ''))
    base = os.path.join(folder, *ENGLISH_DIR.split('/'))
    for n in os.listdir(base) if os.path.isdir(base) else []:
        if n.split('.')[0] in take: continue
        p = os.path.join(base, n)
        if os.path.isdir(p): shutil.rmtree(p, ignore_errors=True)
        else:
            try: os.remove(p)
            except OSError: pass
    return text, take


def made_whole(out):
    """the made folder is there with every file of its directory at its size"""
    (iso,) = discid.sf3sync_import('iso')
    try:
        f = iso.FolderIso(out)
        return all(os.path.getsize(os.path.join(out, e['name'])) == e['size'] for e in f.walk() if e['lba'] < f.nsect)
    except (OSError, ValueError):
        return False


def english_folder(folder, rec, slot):
    """the folder of the original SLOT disc's English files made from the linked Patches folder by SF3Sync's
    patch_view.make_folder (an installed disc folder: the files, _disc/system.bin, layout.txt) in FOLDER/pipeline/english/<slot>.
    Made once: kept while what it is made from is the same (the original's content SHA-1, the patch files' fingerprint
    patch_view.sig_for, the maker's SHA-1: <slot>.json beside it) and its files are all there"""
    pv = patch_view_mod()
    if pv is None: raise SystemExit(NO_MAKER.format(slot=slot, root=discid.sf3sync_root()))
    o, t = rec['sources'][slot], rec['sources']['translation']
    base = os.path.join(folder, *ENGLISH_DIR.split('/'))
    out, meta = os.path.join(base, slot), os.path.join(base, slot + '.json')
    want = dict(format=1, slot=slot, original=o.get('content_sha1'), patches=pv.sig_for(o['path'], t['path']), maker=maker_sha())
    try:
        with open(meta, encoding='utf-8') as f: have = json.load(f)
    except (OSError, ValueError):
        have = None
    if have == want and made_whole(out):
        say(f'  {slot}: the English files made from the Patches folder before: kept ({ENGLISH_DIR}/{slot})')
        return out
    say(f"  {slot}: making the English files from the original disc and the translation's Patches folder (SF3Sync patch_view)")
    progress(f'files:{slot}', 0, 1, 'making the English files from the Patches folder')
    if os.path.isfile(meta): os.remove(meta)
    tmp = out + '.tmp'
    if os.path.isdir(tmp): shutil.rmtree(tmp)
    t0 = time.time()
    try:
        pv.make_folder(o['path'], t['path'], slot, tmp, log=lambda *a: say('   ', *a))
    except pv.PatchError as ex:
        shutil.rmtree(tmp, ignore_errors=True)
        raise SystemExit(f'{slot}: the English files cannot be made from the Patches folder: {ex}')
    if os.path.isdir(out): shutil.rmtree(out)
    replace_retry(tmp, out)
    with open(meta + '.part', 'w', encoding='utf-8', newline='\n') as f:
        json.dump(want, f, indent=1)
    replace_retry(meta + '.part', meta)
    say(f'  {slot}: made in {round(time.time() - t0)} s ({ENGLISH_DIR}/{slot})')
    return out


def step_files_linked(folder, rec, slot, stop_after, made=None):
    """an original disc with the translation's image linked and no pipeline: the scenario's files are the original's with
    the translation's text (X5*.BIN) and art (*.CHR) in place of the original's: the layout (the disc's directory, the
    files' places, the volume descriptor), the text and the art come from the linked image; the boot code (IP.BIN) and every
    file that is code (those a unit of the program's C stands for) stay the original's. Any other file that differs stops
    the install: it is neither text nor art nor code the program's C replaces.
    MADE: the folder of the original's English files made from the Patches folder (english_folder), read in place of the
    linked image (SF3Sync's iso.FolderIso: its files, directory and volume descriptor; it holds no audio track)."""
    o = rec['sources'][slot]
    lk = None if made else rec['sources']['linked:' + slot]
    other = 'the English files made from the Patches folder' if made else 'the linked image'
    (iso,) = discid.sf3sync_import('iso')
    to = cue_tracks(o['path'])
    tl = None if made else cue_tracks(lk['path'])
    for who, t in (('the original', to[0]),) + ((('the linked image', tl[0]),) if tl else ()):
        if t['n'] != 1 or t['mode'] not in ('MODE1/2352', 'MODE1/2048') or t['start'] != 0:
            raise SystemExit(f'{slot}: track 1 of {who} is not a mode-1 data track from the image\'s start')
    io = iso.Iso(to[0]['file'])
    il = iso.FolderIso(made) if made else iso.Iso(tl[0]['file'])
    nsect_o, nsect = to[0]['end'], (il.nsect if made else tl[0]['end'])
    eo = {e['name']: e for e in io.walk() if e['lba'] + (e['size'] + 2047) // 2048 <= nsect_o}
    entries = list(il.walk())
    # (a made folder's audio entry, CDDA2, is an empty file at its data track's end, as in the patcher's images: not a file of it)
    data_ent = [e for e in entries if e['lba'] + (e['size'] + 2047) // 2048 <= nsect and not (made and e['lba'] >= nsect)]
    first = min(e['lba'] for e in data_ent)
    first_o = min(e['lba'] for e in eo.values())
    names_l = {e['name'] for e in data_ent}
    if first != first_o or names_l != set(eo):
        raise SystemExit(f'{slot}: {other} {"are" if made else "is"} not this original\'s translation: the files and system sectors are not the same set '
                         f'(only in the original: {sorted(set(eo) - names_l)[:5]}; only in the translation: {sorted(names_l - set(eo))[:5]})')
    if not made: check_cover(slot, il, data_ent, nsect, first, ' of the linked image')     # (a folder holds only files)
    unit_files = {u['file'] for u in UNITS['rows'] if u['disc'] == slot}
    if slot == 'S3' and not unit_files:
        raise SystemExit(f'{slot}: no unit table (units_table.json): which files are code cannot be told')
    dest = os.path.join(folder, slot)
    files, taken, kept_code, written, kept = {}, {}, {}, 0, 0
    for e in sorted(data_ent, key=lambda e: e['lba']):
        if '/' in e['name']: raise SystemExit(f'{slot}: {e["name"]}: a subdirectory (the PC reads the root directory only)')
        bl = il.read(e['lba'], e['size'])
        oe = eo[e['name']]
        bo = io.read(oe['lba'], oe['size'])
        b = bl
        if bo != bl:
            kind = classify_diff(slot, e['name'], unit_files)
            if kind is None:
                raise SystemExit(f'{slot}: {e["name"]} differs between the original and the linked translation image and is neither text '
                                 f'(X5*.BIN), art (*.CHR) nor a file whose code the program\'s C stands for: not guessed; this is for the owner')
            if kind == 'code':
                if len(bo) != len(bl): raise SystemExit(f'{slot}: {e["name"]}: code whose size differs in the translation: not handled')
                b = bo
                kept_code[e['name']] = dict(sha1=sha1_bytes(bo), image_sha1=sha1_bytes(bl), orig_lba=oe['lba'])
            else:
                taken[e['name']] = dict(kind=kind, size=len(bl), sha1=sha1_bytes(bl), orig_size=len(bo))
        s = sha1_bytes(b)
        if write_unless_same(os.path.join(dest, e['name']), b, s):
            written += 1
            if stop_after and written >= stop_after:
                raise Stop(f'{slot}: stopped after writing {written} files (--stop-after-files)')
        else:
            kept += 1
        files[e['name']] = dict(size=e['size'], sha1=s, crc32=zlib.crc32(b), lba=e['lba'], id=e['dirindex'])
        if PROGRESS and len(files) % 20 == 0: say(f'@progress files:{slot} {len(files)} {len(data_ent)}')
    if PROGRESS: say(f'@progress files:{slot} {len(files)} {len(data_ent)}')
    ip_sectors = 16
    # (the boot code is the original's; the volume descriptor and the directory describe the files as the linked image places them)
    sysb = io.sector(0, ip_sectors) + il.sector(ip_sectors, first - ip_sectors)
    write_file(os.path.join(dest, '_disc', 'system.bin'), sysb)
    audio = []
    if tl and len(tl) != len(to): raise SystemExit(f'{slot}: the original has {len(to) - 1} audio tracks, the linked image {len(tl) - 1}: not guessed; this is for the owner')

    # the audio tracks are the original's (the translation's holds a 300-sector filler where the original's track 2 is audio;
    # a made folder holds none), placed after the data track the linked image's (the made folder's) layout ends
    at, pos = [], nsect
    for t0 in to[1:]:
        if t0['mode'] != 'AUDIO': raise SystemExit(f'{slot}: track {t0["n"]} is {t0["mode"]} (only audio tracks after the first)')
        b = track_bytes(t0)
        name = f'_disc/track{t0["n"]:02d}.bin'
        write_unless_same(os.path.join(dest, name), b)
        audio.append((t0['n'], pos, pos + t0['index1'] - t0['start'], name))
        at.append(dict(track=t0['n'], file_lba=pos, index1=pos + t0['index1'] - t0['start'], sha1=sha1_bytes(b)))
        pos += t0['end'] - t0['start']
    leadout = pos if audio else nsect
    folderdisc.write_layout(dest, 1, nsect, first, audio, leadout, extra=unit_table.layout_lines(files, []))
    outside = [e['name'] for e in entries if e not in data_ent]
    io.f.close(); il.f.close()
    n_text = sum(1 for v in taken.values() if v['kind'] == 'text')
    n_art = sum(1 for v in taken.values() if v['kind'] == 'art')
    say(f'  {slot}: {len(files)} files ({written} written, {kept} kept), {first} system sectors, {len(audio)} audio track(s)')
    if made: took = f"the text ({n_text} X5*.BIN files) and art ({n_art} *.CHR files) made from the Patches folder, with that folder's disc layout"
    else: took = f"the linked translation image's text ({n_text} X5*.BIN files) and art ({n_art} *.CHR files) and its disc layout"
    say(f"  {slot}: {took}; the original's boot code (IP.BIN, {ip_sectors} sectors) and {len(kept_code)} code files ({', '.join(sorted(kept_code)) or 'none'}: "
        f"the program's own C runs them; the translation patcher's code never runs); {len(files) - len(taken) - len(kept_code)} other files "
        f"are the same bytes in both")
    pipe = rec['pipeline']
    tr = rec['sources'].get('translation') or {}
    fl = {}
    for n, f in files.items():
        fe = dict(f, stage='orig', layout='orig', build=n)
        if n in taken and made: fe.update(source='patches', kind=taken[n]['kind'], patches=tr.get('path'))
        elif n in taken: fe.update(source='linked', kind=taken[n]['kind'], source_image=lk['path'], source_image_sha1=lk['content_sha1'])
        elif n in kept_code: fe.update(source='original', kind='code', units=sorted(u['name'] for u in UNITS['rows'] if u['file'] == n))
        fl[n] = fe
    common = dict(original=o['path'], original_sha1=o['content_sha1'],
                  files={n: dict(kind=v['kind'], sha1=v['sha1'], size=v['size']) for n, v in sorted(taken.items())},
                  original_code={n: dict(sha1=v['sha1'], image_sha1=v['image_sha1'], orig_lba=v['orig_lba']) for n, v in sorted(kept_code.items())},
                  ip_sectors=ip_sectors, audio_from_original=at, unit_table=UNITS['sha1'])
    rec.setdefault('scenarios', {})[slot] = dict(
        folder=slot, disc=slot, layout=f'{slot}/layout.txt', source=o.get('known') or o['tracks'][0]['sha1'],
        state='runs' if slot == 'S3' else "input: waits for the banks' layout",
        build=dict(commit=pipe.get('commit'), export=pipe.get('export'), decomp_sha1=pipe['decomp_sha1'], scenario=slot,
                   stages={'orig': {'flags': []}}, files=fl),
        switches=[], outside=outside)
    if made:        # (image_sha1 in original_code: the made folder's bytes of the file)
        rec['scenarios'][slot]['folder_text'] = dict(common, made=os.path.relpath(made, folder).replace('\\', '/'), patches=tr.get('path'),
                                                     patches_sig=(rec.get('patch_text') or {}).get(slot), maker=maker_sha())
    else:
        rec['scenarios'][slot]['linked_text'] = dict(common, image=lk['path'], image_sha1=lk['content_sha1'])


def step_files(folder, rec, slot, stop_after):
    if slot in rec.get('take_folder', []):             # (the original with the Patches folder: plan_patch_text)
        return step_files_linked(folder, rec, slot, stop_after, made=english_folder(folder, rec, slot))
    if slot in rec.get('take_linked', []) and ('linked:' + slot) in rec['sources']:
        return step_files_linked(folder, rec, slot, stop_after)
    src = rec['sources'][slot]
    if src.get('translated_release') and slot == 'S3' and not UNITS['rows']:          # (as step_files_linked: stop)
        raise SystemExit(f'{slot}: no unit table (units_table.json): which files of the translated release are code the program '
                         f'runs as its own C cannot be told, and the translation patcher\'s code would run')
    (iso,) = discid.sf3sync_import('iso')
    tracks = cue_tracks(src['path'])
    t1 = tracks[0]
    if t1['n'] != 1 or t1['mode'] not in ('MODE1/2352', 'MODE1/2048') or t1['start'] != 0:
        raise SystemExit(f'{slot}: track 1 is not a mode-1 data track from the image\'s start')
    i = iso.Iso(t1['file'])
    nsect = t1['end']                                  # (the data track's sectors: up to track 2 when one file holds both)
    entries = list(i.walk())
    dest = os.path.join(folder, slot)
    data_ent = [e for e in entries if e['lba'] + (e['size'] + 2047) // 2048 <= nsect]
    first = min(e['lba'] for e in data_ent)
    check_cover(slot, i, data_ent, nsect, first)
    files, written, kept = {}, 0, 0
    for e in sorted(data_ent, key=lambda e: e['lba']):
        if '/' in e['name']: raise SystemExit(f'{slot}: {e["name"]}: a subdirectory (the PC reads the root directory only)')
        b = i.read(e['lba'], e['size'])
        s = sha1_bytes(b)
        if write_unless_same(os.path.join(dest, e['name']), b, s):
            written += 1
            if stop_after and written >= stop_after:
                raise Stop(f'{slot}: stopped after writing {written} files (--stop-after-files)')
        else:
            kept += 1
        files[e['name']] = dict(size=e['size'], sha1=s, crc32=zlib.crc32(b), lba=e['lba'], id=e['dirindex'])
        if PROGRESS and len(files) % 20 == 0: say(f'@progress files:{slot} {len(files)} {len(data_ent)}')
    if PROGRESS: say(f'@progress files:{slot} {len(files)} {len(data_ent)}')
    sysb = i.sector(0, first)
    write_file(os.path.join(dest, '_disc', 'system.bin'), sysb)
    audio = []
    for t in tracks[1:]:
        if t['mode'] != 'AUDIO': raise SystemExit(f'{slot}: track {t["n"]} is {t["mode"]} (only audio tracks after the first)')
        name = f'_disc/track{t["n"]:02d}.bin'
        write_unless_same(os.path.join(dest, name), track_bytes(t))
        audio.append((t['n'], t['start'], t['index1'], name))
    leadout = tracks[-1]['end']
    # a translated release: the units whose bytes the patcher changed run the program's C all the same (a UNIT row with the
    # file's own CRC; the layout is then version 2, which lists every file's extent)
    prow, short = [], []
    if src.get('translated_release'):
        prow, short = unit_table.patched(slot, dest, files, UNITS['rows'])
    folderdisc.write_layout(dest, 1, nsect, first, audio, leadout,
                            extra=unit_table.layout_lines(files, prow) if prow else None)
    outside = [e['name'] for e in entries if e not in data_ent]
    i.f.close()
    say(f'  {slot}: {len(files)} files ({written} written, {kept} kept), {first} system sectors, {len(audio)} audio '
        f'track(s); directory entries outside the data track: {", ".join(outside) or "none"}')
    if src.get('translated_release'):
        n_units = sum(1 for u in UNITS['rows'] if u['disc'] == slot and u['file'] in files)
        if not n_units and slot != 'S3':
            say(f"  {slot}: translated release: the program runs none of this disc's files as code (its scenario's units stand for the "
                f"pipeline's port outputs, the banks); the disc's own text is the pipeline's text input")
        else:
            say(f"  {slot}: translated release: {len(prow)} of the program's {n_units} units hold other bytes than the ones its C "
                f"stands for ({', '.join(r['unit'] for r in prow) or 'none'}): they run as C (C, translated release), the layout "
                f"names the translated file's own CRC" + (f"; {len(short)} units its files hold too little of" if short else ''))
    stages = {'orig': {'flags': []}}
    pipe = rec['pipeline']
    rec.setdefault('scenarios', {})[slot] = dict(
        folder=slot, disc=slot, layout=f'{slot}/layout.txt', source=src.get('known') or src['tracks'][0]['sha1'],
        state='runs' if slot == 'S3' else 'input: waits for the banks\' layout',
        build=dict(commit=pipe.get('commit'), export=pipe.get('export'), decomp_sha1=pipe['decomp_sha1'], scenario=slot,
                   stages=stages, files={n: dict(f, stage='orig', layout='orig', build=n) for n, f in files.items()}),
        switches=[], outside=outside)
    if src.get('translated_release'):
        rec['scenarios'][slot]['translated_release'] = dict(
            image=src['path'], how='C, translated release', unit_table=UNITS['sha1'], layout=2 if prow else 1,
            units=[dict(r, how='C, translated release') for r in prow], units_short=[list(x) for x in short])
        for r in prow:
            fe = rec['scenarios'][slot]['build']['files'][r['file']]
            fe.setdefault('units', []).append(r['unit'])
            fe['unit_source'] = 'C, translated release'


# ---- step 3: the shared pipeline ----------------------------------------------------------------------------------
class EchoJob:
    """SF3Sync's builder job (tools/builder/jobs.py), its lines printed as they come"""
    def __init__(self, jobs, title, log, step=None, total=0):
        self.j = jobs.Job(title)
        self.log = log
        orig = self.j._add
        n = [0]

        def add(kind, text):
            orig(kind, text)
            line = f'[{kind}] {text}'
            log.write(line + '\n'); log.flush()
            if kind != 'out': say('   ', text)
            if kind == 'step' and step:                  # (each plain-English step the builder's job says is one stage)
                n[0] += 1
                progress(step, min(n[0], total), total, text)
        self.j._add = add

    def say(self, *a, **k): return self.j.say(*a, **k)
    def run(self, *a, **k): return self.j.run(*a, **k)


def pipeline_env(folder):
    """the pipeline's folders: SF3Sync's builder data folder (app_paths.DATA_DIR, read when app_paths is first imported,
    so set before any SF3Sync import) is FOLDER/pipeline; its temporary files in FOLDER/pipeline/tmp"""
    pdir = os.path.join(folder, 'pipeline')
    os.environ['SF3SYNC_BUILDER_DATA'] = pdir
    return pdir


VIEW_DIR = 'pipeline/views'           # FOLDER/pipeline/views: the pipeline's English views of the original discs (SF3_VIEW_DIR)
_VIEWS_CLEARED = set()


def clear_stale_views(folder):
    """(10 Dec 2026, code review rev3 P5) a stopped run's view work in FOLDER/pipeline/views: patch_view.view_for's <key>.lock
    folders (no process id in them: a later maker waits up to 3 hours for a dead one's, printing nothing) and <key>.tmp folders.
    Only this install's runs use the folder and one runs at a time (the install lock), so at a run's first step every lock there
    is a dead run's. Once a process"""
    d = os.path.join(folder, *VIEW_DIR.split('/'))
    key = os.path.normcase(os.path.abspath(d))
    if key in _VIEWS_CLEARED: return []
    _VIEWS_CLEARED.add(key)
    gone = []
    for n in os.listdir(d) if os.path.isdir(d) else []:
        if n.endswith(('.lock', '.tmp')) and os.path.isdir(os.path.join(d, n)):
            shutil.rmtree(os.path.join(d, n), ignore_errors=True); gone.append(n)
    if gone: say(f'  a stopped run\'s view work removed ({VIEW_DIR}: {", ".join(sorted(gone))})')
    return gone


replace_retry = shared.replace_retry    # (os.replace tried again while Windows refuses it; in shared.py since 23 Dec 2026: the window's writes use it too)


def patch_folder_env(rec, folder=None):
    """the translation's Patches folder for the shared pipeline (9 Dec 2026, SF3Sync phase tpf1, branch
    translation-from-patches, on SF3 Decomp main since 57a91905): SF3Sync's SF3_PATCH_FOLDER, which its app_paths takes before
    the builder's settings: the pipeline makes an original disc's English files from the folder (x5lib maps the disc given in
    SF3_DISCS to them), so an install of the original discs with --translation is English; an export from before that
    ignores the variable. Set from this install's own translation
    only (identified, state ok); a variable already in the environment is dropped otherwise, as SF3_NO_DEV_DISCS drops a
    developer's disc list. In os.environ: the ports step runs in this process, the builder's runs copy it (banks.builder_env).
    With FOLDER, SF3_VIEW_DIR is FOLDER/pipeline/views: where the pipeline keeps the English files it makes of each original disc
    (patch_view.view_for, 0.2-0.5 GB each; a work folder, not in the record's files), never the pipeline's own default.
    SF3_NO_DEV_DISCS=1 in this process too (the builder's runs have it: banks.builder_env): with no folder linked the pipeline
    then takes none (not the settings' or a developer's default Patches folder it would find beside a checkout)"""
    t = (rec.get('sources') or {}).get('translation') or {}
    os.environ['SF3_NO_DEV_DISCS'] = '1'
    if t.get('state') == 'ok' and t.get('path'):
        os.environ['SF3_PATCH_FOLDER'] = t['path']
        if folder:
            os.environ['SF3_VIEW_DIR'] = os.path.join(folder, *VIEW_DIR.split('/'))
            clear_stale_views(folder)
    else:
        os.environ.pop('SF3_PATCH_FOLDER', None)
        os.environ.pop('SF3_VIEW_DIR', None)
    return os.environ.get('SF3_PATCH_FOLDER')


def translation_changed(old_sources, rec):
    """the linked Patches folder's files changed since the record (their contents: step_identify's items), or another folder
    took its place: a newer translation (the owner's IA4, 10 Dec 2026). A folder that is not there now is not a change here
    (its steps go by translation_sig as before)"""
    o = (old_sources or {}).get('translation') or {}
    n = (rec.get('sources') or {}).get('translation') or {}
    return bool(o.get('items')) and n.get('state') == 'ok' and o.get('items') != n.get('items')


def drop_translation_work(folder):
    """the work folders made from the Patches folder (the pipeline's views, VIEW_DIR, and the made English files, ENGLISH_DIR)
    removed after a newer translation: their own keys are the patch files' names, sizes and times (SF3Sync patch_view), so a
    translation whose files changed in place could find them current. The steps that read the folder make them again"""
    gone = []
    for rel in (VIEW_DIR, ENGLISH_DIR):
        d = os.path.join(folder, *rel.split('/'))
        if os.path.isdir(d):
            shutil.rmtree(d, ignore_errors=True)
            gone.append(rel)
    say("  the translation's Patches folder changed: what was made from it is made again" + (f' ({", ".join(gone)} removed)' if gone else ''))
    return gone


def translation_sig(rec):
    """the linked Patches folder's items and their hashes (step_identify), for the pipeline steps that read it; None when
    no folder is linked (the steps' inputs are then as before: an install without one redoes nothing)"""
    t = (rec.get('sources') or {}).get('translation') or {}
    if t.get('state') != 'ok': return None
    return hashlib.sha1(json.dumps(t.get('items') or {}, sort_keys=True).encode()).hexdigest()


def pipeline_log(folder):
    os.makedirs(os.path.join(folder, 'logs'), exist_ok=True)
    return open(os.path.join(folder, 'logs', 'pipeline.log'), 'a', encoding='utf-8')


def banks_mod():
    import banks
    return banks


def step_ports(folder, rec, discs):
    """the builder's own preparation from the discs (workdisc.prepare 'ALL': the S1 and S2 ports, the tables), into
    FOLDER/pipeline/from_disc/<key>"""
    pdir = pipeline_env(folder)
    if patch_folder_env(rec, folder): say(f'  the translation\'s Patches folder for the pipeline: {os.environ["SF3_PATCH_FOLDER"]}')
    tmp = os.path.join(pdir, 'tmp')
    os.makedirs(tmp, exist_ok=True)
    if banks_mod().test_hook('ports') == 'stub':          # (the test hook: SF3PC_TEST_STEPS, never set in real use)
        os.makedirs(os.path.join(pdir, 'from_disc', 'stub'), exist_ok=True)
        with open(os.path.join(pdir, 'from_disc', 'stub', 'ports.txt'), 'w') as f: f.write('test stub' + chr(10))
        rec.setdefault('pipeline_outputs', {})['from_disc'] = dict(folder='pipeline/from_disc/stub', key='stub', scenario='ALL', seconds=0)
        say('  from the discs: test stub (SF3PC_TEST_STEPS)')
        return
    workdisc, jobs, app_paths = discid.sf3sync_import('workdisc', 'jobs', 'app_paths')
    if os.path.normcase(os.path.abspath(app_paths.DATA_DIR)) != os.path.normcase(pdir):
        raise SystemExit(f'SF3Sync\'s builder data folder is {app_paths.DATA_DIR}, not {pdir}')
    given = {s: discs[s] for s in ('S3', 'S1', 'S2', 'PD') if s in discs}
    for n in os.listdir(os.path.join(pdir, 'from_disc')) if os.path.isdir(os.path.join(pdir, 'from_disc')) else []:
        if '.tmp' in n: shutil.rmtree(os.path.join(pdir, 'from_disc', n), ignore_errors=True)   # (a stopped run's)
    t = time.time()
    with pipeline_log(folder) as log:
        try:
            d, k = workdisc.prepare(EchoJob(jobs, 'install', log, 'pipeline:ports', 4), 'ALL', given, tmp)
        except jobs.Failed as ex:
            raise StepFailed(f'{ex} (logs/pipeline.log)')
    rec.setdefault('pipeline_outputs', {})['from_disc'] = dict(
        folder=os.path.relpath(d, folder).replace('\\', '/'), key=k, scenario='ALL', seconds=round(time.time() - t),
        banks_layout_dependent=['port/S1bank', 'port/S2bank'])
    say(f'  from the discs: {d} ({round(time.time() - t)} s)')


def step_pd(folder, rec, discs):
    """the PD's port (SF3Sync tools/port/port_pd.py) into FOLDER/pipeline/pd"""
    pdir = pipeline_env(folder)
    patch_folder_env(rec, folder)                      # (its job's run takes the folder from os.environ, as the ports step's)
    tmp = os.path.join(pdir, 'tmp')
    os.makedirs(tmp, exist_ok=True)
    (jobs,) = discid.sf3sync_import('jobs')
    w = os.path.join(pdir, 'pd')
    if os.path.isdir(w): shutil.rmtree(w)                # (a stopped port's: its steps skip work a folder already holds)
    t = time.time()
    env = dict(SF3_DISCS=json.dumps({s: discs[s] for s in ('S3', 'PD')}), PYTHONDONTWRITEBYTECODE='1', TMP=tmp, TEMP=tmp)
    with pipeline_log(folder) as log:
        rc = EchoJob(jobs, 'install', log).run(
            [sys.executable, '-I', '-B', '-X', 'utf8', os.path.join(discid.sf3sync_root(), 'tools', 'port', 'port_pd.py'), w],
            cwd=discid.sf3sync_root(), env=env)
    if rc: raise StepFailed(f'the PD\'s port stopped (exit {rc}; logs/pipeline.log)')
    rec.setdefault('pipeline_outputs', {})['pd'] = dict(folder='pipeline/pd', seconds=round(time.time() - t),
                                                        banks_layout_dependent=['port/PDbank'])
    say(f'  the PD\'s port: pipeline/pd ({round(time.time() - t)} s)')


TRV_DIR = 'translation'                 # FOLDER/translation/trv_<slot>.json (the program's p0/src/transl_values.cpp reads them from here)


def trv_sources(rec):
    """{slot: (image path, content SHA-1)}: the translation's image each scenario's engine values are read from: the linked
    translation image (an original's text input) or the translated image given as the disc itself (linked implied)"""
    src = rec.get('sources', {})
    out = {}
    for s in SLOTS:
        e = src.get('linked:' + s)
        if e and e.get('path'): out[s] = (e['path'], e.get('content_sha1'))
    return out


def trv_patch(rec):
    """{slot: the fingerprint of its patch files}: the scenarios whose text comes from the linked Patches folder
    (rec["patch_text"], plan_patch_text) and that have no translated image: their engine values are the pipeline's own
    English layout values (a translated image's own values win: trv_sources)"""
    srcs = trv_sources(rec)
    return {s: v for s, v in (rec.get('patch_text') or {}).items() if s not in srcs}


TRV_RULE = 'english-table-1'             # (9 Dec 2026) every English-text scenario gets the engine's English table: in the trv
                                        # step's inputs, so installs made with the per-disc rule before it make their files again


def trv_release(rec):
    """{slot: content SHA-1}: the scenarios whose disc is itself an English release (the header's region USA: S1's US disc)
    with no translated image: their text is English, so they take the English layout values too (step_trv)"""
    src, srcs, out = rec.get('sources', {}), trv_sources(rec), {}
    for s in SLOTS:
        e = src.get(s) or {}
        h = e.get('header') or {}
        if s not in srcs and e.get('path') and h.get('region') == 'USA' and not h.get('translated'):
            out[s] = e.get('content_sha1')
    return out


def trv_english(rec):
    """the scenarios whose text is English: a translated image, the Patches folder or an English release (step_trv)"""
    return [s for s in SLOTS if s in trv_sources(rec) or s in trv_patch(rec) or s in trv_release(rec)]


def trv_file(folder, slot):
    return os.path.join(folder, TRV_DIR, f'trv_{slot}.json')


def write_trv(tv, values, p, doc):
    """VALUES as the trv file P (the pipeline's write_json, by a .part file renamed when whole)"""
    tv.write_json(values, p + '.part', doc)
    replace_retry(p + '.part', p)


def trv_tools_sha():
    """what the values are read with: the pipeline's reader and site list (their SHA-1s together)"""
    root = discid.sf3sync_root()
    h = hashlib.sha1()
    for rel in ('tools/builder/transl_values.py', 'data/translation/sites.json'):
        p = os.path.join(root, *rel.split('/'))
        h.update(sha1_file(p).encode() if os.path.isfile(p) else b'-')
    return h.hexdigest()


def step_trv(folder, rec):
    """the translation's engine values (the 19 menu constants the translation patcher changes: docs/INSTALL.md "The
    translation's engine values") as FOLDER/translation/trv_<slot>.json ({"format": 1, "values": {site id: value}}, every
    site), read with the pipeline's reader (SF3Sync tools/builder/transl_values.py, sites in data/translation/sites.json).
    The values are the S3 engine's layout for the text it draws (sites in X003, X011, X017 and X032: modules every scenario
    runs on the PC), so (9 Dec 2026, SF3 Decomp's answer) every scenario whose text is English gets the English table: a
    translated image (trv_sources), its text from the Patches folder (trv_patch) or an English release (trv_release: S1
    USA). The table: the scenario's own translated image's values first, then the other translated images' in the
    pipeline's source order (S3, PD, S2, S1), then sites.json `english` for every site no image gave (transl_values.extract
    patch=True, as SF3Sync's builder with the folder linked). A scenario whose text is Japanese gets no file: the program
    keeps the originals' values for it (p0/src/transl_values.cpp picks the active scenario's file)."""
    (tv,) = discid.sf3sync_import('transl_values')
    srcs, pt, rel = trv_sources(rec), trv_patch(rec), trv_release(rec)
    eng = [s for s in SLOTS if s in srcs or s in pt or s in rel]
    out_dir = os.path.join(folder, TRV_DIR)
    os.makedirs(out_dir, exist_ok=True)
    doc = tv.sites()
    dflt = tv.defaults(doc)
    if eng and 'patch' not in inspect.signature(tv.extract).parameters:
        raise StepFailed("the pipeline's values reader (transl_values.extract) has no English layout values (patch=True)")
    own = {}
    for s, (path, _sha) in srcs.items():
        try:
            own[s] = tv.extract({s: path}, {s: True}, doc)
        except tv.Mismatch as ex:
            raise StepFailed(f'{s}: {ex}')
        except (OSError, KeyError, ValueError) as ex:
            raise StepFailed(f'{s}: the translated image cannot be read for its engine values ({type(ex).__name__}: {ex})')
    table, came = {}, {}
    if eng:
        try:
            table, came = tv.extract({s: p for s, (p, _) in srcs.items()}, {s: True for s in srcs}, doc, patch=True)
        except tv.Mismatch as ex:
            raise StepFailed(f'the translated images: {ex}')
        except (OSError, KeyError, ValueError) as ex:
            raise StepFailed(f"the English layout values cannot be made ({type(ex).__name__}: {ex})")
    info = {}
    for s in SLOTS:
        p = trv_file(folder, s)
        if s not in eng:
            if os.path.isfile(p): os.remove(p)
            continue
        values, src = dict(table), dict(came)
        if s in own:
            ov, og = own[s]
            for k in og: values[k], src[k] = ov[k], s
        write_trv(tv, values, p, doc)
        diff = {k: v for k, v in values.items() if v != dflt[k]}
        text = 'translated image' if s in srcs else 'Patches folder' if s in pt else 'English release'
        n_own = sum(1 for k in values if src.get(k) == s)
        n_other = sum(1 for k in values if src.get(k) in SLOTS and src.get(k) != s)
        n_eng = sum(1 for k in values if k in src and src[k] not in SLOTS)
        e = dict(file=f'{TRV_DIR}/trv_{s}.json', text=text, sites=len(values), from_image=n_own, from_other_images=n_other,
                 english=n_eng, differ=len(diff), values={k: diff[k] for k in sorted(diff)})
        if s in srcs: e.update(source=srcs[s][0], source_sha1=srcs[s][1])
        elif s in pt: e.update(source='patch folder', patches=((rec['sources'].get('translation') or {}).get('path')), patches_sig=pt[s])
        else: e.update(source='english release', source_sha1=rel[s])
        info[s] = e
        say(f"  {s}: English text ({text}): {n_own} of {len(values)} sites from its translated image, {n_other} from the other "
            f"translated images, {n_eng} the pipeline's English layout values; {len(diff)} differ from the originals"
            + (': ' + ', '.join(f'{k}={v}' for k, v in sorted(diff.items())) if diff else ''))
    for n in os.listdir(out_dir):                      # (a file of a scenario whose text is no longer English)
        if n.startswith('trv_') and n.endswith('.json') and n[4:-5] in SLOTS and n[4:-5] not in eng:
            os.remove(os.path.join(out_dir, n))
    rec['translation_values'] = dict(reader='tools/builder/transl_values.py', reader_sha1=trv_tools_sha(), rule=TRV_RULE,
                                     scenarios=info)

WC_DIR = 'derived'                      # FOLDER/derived/weapon_colours.bin (p0/src/wcdata.cpp reads it; tools/installer/wcdata.py)


def wc_file(folder):
    return os.path.join(folder, WC_DIR, 'weapon_colours.bin')


def wc_images(rec):
    """the images the weapon colours' tables are read from: the S3 disc the translation's text was linked to (its names find the
    Turk anchor's body parts), else the S3 disc, with the Premium Disc when the install has it"""
    src = rec.get('sources', {})
    out = []
    for slot in ('S3', 'PD'):
        e = src.get('linked:' + slot) or src.get(slot)
        if e and e.get('path'): out.append((slot, e['path'], e.get('content_sha1')))
    return out


def wc_tools_sha():
    """what the tables are made with: the decomp's generator and its item data, and the packer"""
    root = discid.sf3sync_root()
    h = hashlib.sha1()
    for rel in ('tools/builder/weapon_colours.py', 'data/weapon_models/item_colours.json', 'data/weapon_models/weapon_roles.json'):
        p = os.path.join(root, *rel.split('/'))
        h.update(sha1_file(p).encode() if os.path.isfile(p) else b'-')
    h.update(sha1_file(os.path.join(HERE, 'wcdata.py')).encode())
    return h.hexdigest()


def step_wcdata(folder, rec):
    """weapon colours' tables (OPT_WEAPON_COLOURS, docs/PC_NATIVE.md section 32): the decomp's generator
    (tools/builder/weapon_colours.py --disc ... --out) reads the player's S3 image (and the Premium Disc) and writes its header; the
    header's tables are packed at the program's capacities into FOLDER/derived/weapon_colours.bin. The tables are the player's disc data:
    only this file, never the program. An image the generator cannot read, or tables that do not fit the program's capacities, leave
    the feature without a table (the step is done, no file, the reason in the record): the option then changes nothing, the install
    is not failed for it"""
    import wcdata
    images = wc_images(rec)
    p = wc_file(folder)
    rec.pop('weapon_colours', None)
    if not any(s == 'S3' for s, _, _ in images):
        if os.path.isfile(p): os.remove(p)
        rec['weapon_colours'] = dict(state='none', why='no S3 image')
        say('  weapon colours: no S3 image: no table')
        return
    tool = os.path.join(discid.sf3sync_root(), 'tools', 'builder', 'weapon_colours.py')
    with tempfile.TemporaryDirectory(prefix='sf3pc_wc_') as td:
        out = os.path.join(td, 'weapon_colours_gen.h')
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE='1')
        r = subprocess.run([sys.executable, '-I', '-B', tool, '--out', out, '--disc', *[i for _, i, _ in images]], capture_output=True,
                           text=True, errors='replace', env=env, cwd=td)
        if r.returncode != 0 or not os.path.isfile(out):
            why = ((r.stderr or r.stdout).strip().splitlines() or ['no output'])[-1][:300]
            if os.path.isfile(p): os.remove(p)
            rec['weapon_colours'] = dict(state='unavailable', why=f'the generator failed: {why}')
            say(f'  weapon colours: unavailable ({why})')
            return
        text = open(out, encoding='utf-8').read()
    try:
        d = wcdata.parse_header(text)
        blob = wcdata.pack(d)
    except (ValueError, wcdata.TooBig) as ex:
        if os.path.isfile(p): os.remove(p)
        rec['weapon_colours'] = dict(state='unavailable', why=str(ex))
        say(f'  weapon colours: unavailable ({ex})')
        return
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p + '.part', 'wb') as f: f.write(blob)
    replace_retry(p + '.part', p)
    rec['weapon_colours'] = dict(state='done', file=f'{WC_DIR}/weapon_colours.bin', images=[s for s, _, _ in images],
                                 models=d['models'], textured=d['texn'], items_bytes=len(d['wc_items']), roles_bytes=len(d['wc_roles']),
                                 body_models=[x for x in d['wc_body'] if x >= 0], tools_sha1=wc_tools_sha())
    say(f'  weapon colours: {d["models"]} models, {len(d["wc_items"])} item bytes, {len(d["wc_roles"])} role bytes -> {WC_DIR}/weapon_colours.bin')


FONT_DIR = 'derived/fontpack'          # FT2: the smooth text fonts (runtime/app/fontpack.cpp reads it; tools/installer/fontpack.py)


def font_tools_sha():
    """what the smooth fonts are made with: SF3Sync's fontlib (the pipeline's tree) and the packer"""
    h = hashlib.sha1()
    p = os.path.join(discid.sf3sync_root(), 'tools', 'builder', 'fontlib.py')
    h.update(sha1_file(p).encode() if os.path.isfile(p) else b'-')
    h.update(sha1_file(os.path.join(HERE, 'fontpack.py')).encode())
    p = os.path.join(discid.sf3sync_root(), 'tools', 'builder', 'jpfont.py')      # (FT3: the Japanese English fonts)
    if os.path.isfile(p): h.update(sha1_file(p).encode())
    return h.hexdigest()


def step_fontpack(folder, rec):
    """the smooth text fonts (FT1 / FT2, sf3pc.ini [text] font): the install's own X5 font (its bank files' font, the translation's
    when it has one) traced by SF3Sync's fontlib into FOLDER/derived/fontpack (index.txt, font_d.png, font_b.png). Made from the
    player's files, so only into the install, never the program. A font that cannot be made leaves the original font (the step is
    done, no pack, the reason in the record): the install is not failed for it"""
    import fontpack
    out = os.path.join(folder, *FONT_DIR.split('/'))
    rec.pop('fontpack', None)
    try:
        src = rec.get('sources') or {}
        r = fontpack.make(folder, out=out, say=lambda m: say('  ' + m),
                          images=[src[s]['path'] for s in ('S3', 'S2', 'PD') if (src.get(s) or {}).get('path')])     # (FT3: the originals)
    except Exception as ex:                  # (an option: never the install's failure)
        shutil.rmtree(out, ignore_errors=True)
        rec['fontpack'] = dict(state='unavailable', why=f'{type(ex).__name__}: {ex}'[:300])
        say(f'  smooth fonts: unavailable ({ex})')
        return
    if not r.get('glyphs'):
        shutil.rmtree(out, ignore_errors=True)
        rec['fontpack'] = dict(state='none', why='no X5 font found in the install')
        say('  smooth fonts: no X5 font in the install: none')
        return
    rec['fontpack'] = dict(state='done', dir=FONT_DIR, fonts=r['fonts'], glyphs=r['glyphs'], japanese_english=r['jp'], font_sha1=r['font_sha1'],
                           fontlib_sha1=r['fontlib_sha1'], tools_sha1=font_tools_sha())
    say(f'  smooth fonts: {r["glyphs"]} glyph textures from {r["fonts"]} font(s) -> {FONT_DIR}')


def step_banks(folder, rec, discs):
    """the scenario banks (tools/installer/banks.py): the bank tools' all-in-one from the install's discs, laid out as
    FOLDER/banks"""
    import banks
    pipeline_env(folder)
    os.makedirs(os.path.join(folder, 'logs'), exist_ok=True)
    if banks.test_hook('banks') == 'stub':                # (the test hook: SF3PC_TEST_STEPS, never set in real use)
        os.makedirs(os.path.join(folder, 'banks'), exist_ok=True)
        with open(os.path.join(folder, 'banks', 'layout.txt'), 'w') as f: f.write('test stub' + chr(10))
        rec['banks'] = dict(stub=True)
        say('  banks: test stub (SF3PC_TEST_STEPS)')
        return
    root = discid.sf3sync_root()
    patch_folder_env(rec, folder)                      # (the builder's runs copy os.environ: banks.builder_env)
    with open(os.path.join(folder, 'logs', 'banks.log'), 'a', encoding='utf-8') as log:
        try:
            if banks.kept_audio_stale(folder, cue_tracks):      # (26 Dec 2026: the image from before S3's .cue was linked)
                say("  the builder's kept image has no audio track, S3's folder has one: the builder runs again")
            cue, recp, how = banks.run_builder(folder, discs, root, say, log, step_sig(rec, 'banks'), progress,
                                               rec.get('pipeline', {}).get('decomp_sha1'), LAYOUT_DIRS, edition(rec))
            rec['banks'] = banks.compose(folder, rec, cue, recp, root, cue_tracks, write_file, say, progress)
            rec['banks']['build'] = {k: v for k, v in how.items() if k not in ('switches', 'looked_in')}
            rec['banks']['text_also'] = list(banks.TEXT_ALSO)          # (the lines of the mods that start off: in these text banks)
            banks_translated(folder, rec)
        except (RuntimeError, OSError, KeyError, ValueError) as ex:
            raise StepFailed(f'{type(ex).__name__}: {ex} (logs/banks.log)')
    for s in ('S1', 'S2'):
        if s in rec.get('scenarios', {}): rec['scenarios'][s]['state'] = 'runs: its bank (banks/, the Campaign select)'


def banks_translated(folder, rec):
    """a translated Scenario 3: the units whose bytes the patcher changed must have a UNIT row in the banks' layout (the
    CRC of the file as installed: the compose writes one for every engine module, whichever S3 file it is made from), else
    their C would not run: the step stops and says which"""
    tr = rec['scenarios'].get('S3', {}).get('translated_release')
    if not tr: return
    rows = {}
    with open(os.path.join(folder, 'banks', 'layout.txt'), encoding='ascii') as f:
        for ln in f:
            w = ln.split()
            if w and w[0] == 'UNIT': rows.setdefault(w[1], []).append(w[5])
    miss = [u['unit'] for u in tr['units'] if u['unit'] not in rows]
    if miss:
        raise RuntimeError(f'the translated Scenario 3 changes units that have no row in the banks layout ({", ".join(miss)}): '
                           f"their C would not run; this needs the owner's decision")
    rec['banks']['translated_release'] = dict(how='C, translated release', units={u['unit']: len(rows[u['unit']]) for u in tr['units']})
    say(f"  translated release: {len(tr['units'])} units with the patcher's bytes ({', '.join(u['unit'] for u in tr['units'])}) "
        f'have layout rows ({sum(len(rows[u["unit"]]) for u in tr["units"])}): their C runs')


def edition(rec):
    """the builder template the install's banks are built from (install --template; ED1): the record's, else the Definitive's"""
    import banks
    return rec.get('template') or banks.TEMPLATE


BANKS_NOT = 'the scenario banks need the S3, S1 and S2 discs, --pipeline and pipeline:ports done'
LAYOUT_DIRS = []                   # --layouts: more folders of layout records (banks.py; the bundle's sf3sync_src/layouts/ always)


# ---- step 5: the record -------------------------------------------------------------------------------------------
def players(rel):
    """(13 Dec 2026, review) a path of the launcher's or the profiles', not the install's: the launcher's own folder (launcher/), the
    profiles' banks (banks-<id>/, profdata.py) and saves folders (saves-<id>/, pcapp core.new_saves), and temporary files (*.tmp,
    a profile written while a job runs). Check files counted them as changed after normal play"""
    top = rel.split('/', 1)[0]
    return (rel.startswith('launcher/') or (('/' in rel) and (top.startswith('banks-') or top.startswith('saves-')))
            or rel.endswith('.tmp'))


def hash_tree(folder):
    files = {}
    for root, dirs, names in os.walk(folder):
        dirs.sort()
        for n in sorted(names):
            p = os.path.join(root, n)
            rel = os.path.relpath(p, folder).replace('\\', '/')
            if rel in (RECORD, shared.LOCK) or rel.endswith('.part') or rel.startswith(PLAYER_DIRS + WORK_DIRS) or rel in PLAYER_FILES or players(rel): continue
            if rel.startswith('pipeline/from_disc/') and '.tmp' in rel.split('/')[2]: continue    # (a running prepare's)
            files[rel] = dict(size=os.path.getsize(p), sha1=sha1_file(p))
    return files


def units_check(folder, rec, build):
    """the program's units each scenario file holds (the build's units.json, m3/build.py) and whether the file's bytes
    are the unit's (size and CRC-32 at its offset: the check p0/src/dispatch.cpp makes at the start)"""
    info = json.load(open(os.path.join(build, 'build_info.json'), encoding='utf-8'))
    units = json.load(open(os.path.join(info['units_dir'], 'units.json'), encoding='utf-8'))['units']
    for slot, sc in rec.get('scenarios', {}).items():
        files = sc['build']['files']
        ok, other = [], []
        for u in units:
            if u.get('disc') != slot or u.get('file') not in files or not u.get('size'): continue
            b = open(os.path.join(folder, sc['folder'], u['file']), 'rb').read()
            blk = b[u['offset']:u['offset'] + u['size']]
            (ok if len(blk) == u['size'] and zlib.crc32(blk) == u['crc'] else other).append(u['name'])
            files[u['file']].setdefault('units', []).append(u['name'])
        sc['units'] = dict(build=os.path.abspath(build), units_dir=info['units_dir'], eligible=len(ok), other=sorted(other))
        say(f'  {slot}: {len(ok)} of the program\'s units hold the folder\'s bytes' + (f'; other bytes: {", ".join(sorted(other)[:6])}' if other else ''))


# ---- install / verify ---------------------------------------------------------------------------------------------
def outputs_ok(folder, rec, prefix):
    """every recorded file under PREFIX is there with its size and SHA-1"""
    fs = {k: v for k, v in rec.get('files', {}).items() if k.startswith(prefix)}
    if not fs: return False
    for rel, f in fs.items():
        p = os.path.join(folder, rel)
        if not os.path.isfile(p) or os.path.getsize(p) != f['size'] or sha1_file(p) != f['sha1']: return False
    return True


def step_sig(rec, name):
    """what a step's output is made from: the discs' content hashes it reads and, for the pipeline's steps, the tools' and
    decomp's SHA-1s (not the commit: a commit that changed neither makes the same output). Recorded with each step as it
    ends; for a step an earlier record has no inputs for, worked out from the record's sources and pipeline."""
    src = rec.get('sources', {})
    def disc(*slots): return {s: (src.get('linked:' + s) or src.get(s) or {}).get('content_sha1') for s in slots}
    pipe = rec.get('pipeline', {})
    tools = dict(tools_sha1=pipe.get('tools_sha1'), decomp_sha1=pipe.get('decomp_sha1'))
    if name == 'identify': return dict(disc(*[s for s in SLOTS if s in src]), **{'linked:' + s: (src['linked:' + s] or {}).get('content_sha1') for s in SLOTS if 'linked:' + s in src}, translation=(src.get('translation') or {}).get('items'))
    if name.startswith('files:'):
        if name[6:] in rec.get('take_folder', []):       # (the original's boot code and code; the text, art and layout made from the Patches folder)
            s = name[6:]
            # ('patches content': the owner's IA4, 10 Dec 2026: a newer translation is noticed by its files' contents too;
            # patch_text is patch_view's fingerprint, the files' names, sizes and times)
            return {s: (src.get(s) or {}).get('content_sha1'), 'patches ' + s: (rec.get('patch_text') or {}).get(s),
                    'patches content': translation_sig(rec), 'english maker': maker_sha(), 'units_table': unit_table_sha()}
        if name[6:] in rec.get('take_linked', []):       # (the original's boot code and code; the linked image's text, art and layout)
            return {name[6:]: (src.get(name[6:]) or {}).get('content_sha1'), 'linked ' + name[6:]: (src.get('linked:' + name[6:]) or {}).get('content_sha1'),
                    'units_table': unit_table_sha()}
        d = disc(name[6:])
        if (src.get(name[6:]) or {}).get('translated_release'): d['units_table'] = unit_table_sha()
        return d
    tr = translation_sig(rec)                  # (only with a Patches folder linked: without one the inputs are as before)
    if tr: tools = dict(tools, translation=tr)
    if name == 'pipeline:ports': return dict(disc('S3', 'S1', 'S2'), **tools)
    if name == 'pipeline:pd': return dict(disc('S3', 'PD'), **tools)
    if name == 'banks':
        # (the edition: only when it is not the Definitive, so the banks of an install made before ED1 keep their inputs)
        import banks
        ed = {} if edition(rec) == banks.TEMPLATE else {'template': edition(rec)}
        return dict(disc('S3', 'S1', 'S2', 'PD'), **tools, **ed)
    if name == 'wcdata':
        return dict({s: sha for s, _, sha in wc_images(rec)}, wc_tools=wc_tools_sha())
    if name == 'fontpack':      # (the X5 fonts the install's files hold: the discs' and the translation's)
        return dict(disc('S1', 'S2', 'S3'), **({'translation': tr} if tr else {}), font_tools=font_tools_sha(),
                    **({'PD': (src.get('PD') or {}).get('content_sha1')} if (src.get('PD') or {}).get('content_sha1') else {}))
    if name == 'trv':           # (a scenario whose text comes from the Patches folder: its key only with one, so nothing else redoes it)
        return dict({'translation image ' + s: sha for s, (_, sha) in trv_sources(rec).items()},
                    **{'patch folder ' + s: sig for s, sig in trv_patch(rec).items()},
                    **({'patch folder content': translation_sig(rec)} if trv_patch(rec) else {}),      # (IA4, as files:<S>)
                    **{'english release ' + s: sha for s, sha in trv_release(rec).items()}, translation_reader=trv_tools_sha(),
                    rule=TRV_RULE)
    return None


def unit_table_sha():
    if UNITS['sha1'] is None and not UNITS['rows']: UNITS['rows'], UNITS['sha1'], UNITS['src'] = unit_table.load()
    return UNITS['sha1']


def pointer_path(arg=None):
    """where the install pointer goes: ARG (--pointer), else SF3PC_INSTALL_POINTER, else %APPDATA%\\SF3Sync\\SF3PC\\install.json
    (SDL's per-user folder the program also keeps its saves in; p0/src/main.cpp reads the same three)"""
    if arg: return os.path.abspath(arg)
    if os.environ.get('SF3PC_INSTALL_POINTER'): return os.path.abspath(os.environ['SF3PC_INSTALL_POINTER'])
    return os.path.join(os.environ.get('APPDATA') or os.path.expanduser('~'), 'SF3Sync', 'SF3PC', 'install.json')


def write_pointer(folder, rec, arg=None, again=False):
    """the pointer the program starts from when it is given no disc (S3 for now: the campaign select comes later). Written
    when this install has not written it yet, or when it still names this install or nothing; an install the player chose as the
    default since (the pointer names another folder) stays the default when this one is run again (a Try again), unless AGAIN
    (--set-default) asks for this one"""
    folder = shared.plain_path(folder)          # (the program reads the pointer: no extended-length prefix)
    p = pointer_path(arg)
    if not again and rec.get('pointer_written') == p and os.path.isfile(p):
        try:
            with open(p, encoding='utf-8') as f: now_at = json.load(f).get('install')
        except (OSError, ValueError, AttributeError):
            now_at = None
        if now_at and os.path.normcase(os.path.abspath(now_at)) != os.path.normcase(os.path.abspath(folder)):
            say(f'pointer: {p} names {now_at} now (chosen after this install): left as it is; --set-default makes this install the default again')
            return
    rec['pointer_written'] = p
    os.makedirs(os.path.dirname(p), exist_ok=True)
    d = dict(format=1, install=folder, record=RECORD, scenarios=sorted(rec.get('scenarios', {})), written=now(),
             installer_commit=rec.get('installer', {}).get('sf3pc_commit'))
    with open(p + '.part', 'w', encoding='utf-8', newline='\n') as f:
        json.dump(d, f, indent=1, ensure_ascii=False)
        f.write('\n')
    replace_retry(p + '.part', p)
    say(f'pointer: {p} -> {folder}')
    say_json(pointer=p, install=folder)


def install_kind(a, rec):
    """'portable' (the default) or 'per-user': --per-user / --portable, else the record's kind, else (a record from before
    portable installs) per-user; a new install is portable"""
    if getattr(a, 'per_user', False): return 'per-user'
    if getattr(a, 'portable', False): return 'portable'
    if rec: return shared.record_kind(rec)
    return 'portable'


def copy_atomic(src, dst):
    if os.path.isfile(dst) and sha1_file(src) == sha1_file(dst): return False
    shutil.copy2(src, dst + '.part')
    try:
        os.replace(dst + '.part', dst)
    except PermissionError:                      # (the program is running from this folder: Windows will not replace it)
        try: os.remove(dst + '.part')
        except OSError: pass
        raise StepFailed(f'{os.path.basename(dst)} in {os.path.dirname(dst)} is in use: close SF3PC and try again')
    return True


def place_program(folder, kind, exe_arg):
    """a portable install: the marker and, when the program is found (--program, SF3PC_PROGRAM, beside the installer), the
    program with its DLLs beside it; a per-user install: no marker (one left by an earlier portable install is removed).
    Returns the program's path in the folder, or None"""
    mark = os.path.join(folder, PORTABLE)
    if kind != 'portable':
        if os.path.isfile(mark):
            os.remove(mark)
            say(f'portable.txt removed: the program keeps its data in the per-user folders')
        return None
    with open(mark + '.part', 'w', encoding='utf-8', newline='\r\n') as f:
        f.write(PORTABLE_TEXT)
    replace_retry(mark + '.part', mark)
    exe = find_program(exe_arg)
    if not exe:
        say(f'program: sf3pc64.exe is not beside the installer: copy it and SDL3.dll into {folder} (it then runs this install by itself)')
        return None
    n = 0
    for name in PROGRAM_FILES:
        src = os.path.join(os.path.dirname(exe), name)
        if name == PROGRAM_FILES[0]: src = exe
        if os.path.isfile(src): n += copy_atomic(src, os.path.join(folder, name))
        elif name != PROGRAM_FILES[0]: say(f'program: {name} is not beside {exe}')
    say(f'program: {exe} -> {folder} ({n} file(s) written; portable.txt beside it)')
    return os.path.join(folder, PROGRAM_FILES[0])


def program_check(folder, rec, exe):
    """(2 Dec 2026, bankguard) the program that will run the install opens its banks as a start does (`sf3pc64 --check-install
    FOLDER/banks`: the layout, the files' sizes, the scenario bank files' head and directory tables against the program's,
    p0/src/cdfile.cpp bank_guard): a program and scenario files of different SF3Sync versions are said here, at the install,
    and not first at the player's start. Says what it found; never fails the install. -> the record's `program_check`"""
    banks = os.path.join(folder, 'banks')
    if not exe or not os.path.isfile(exe) or not os.path.isfile(os.path.join(banks, 'layout.txt')): return None
    try:
        r = subprocess.run([exe, '--check-install', banks], capture_output=True, text=True, timeout=300,
                           creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    except (OSError, subprocess.TimeoutExpired) as ex:
        say(f'program check: not made ({type(ex).__name__}: {ex})')
        return dict(state='not made', why=str(ex))
    text = (r.stdout or '') + (r.stderr or '')
    m = re.search(r'check-install: refused: (.*)', text)
    try:                                         # (pmove: the install's own program by its name in the folder, which can move)
        rel = os.path.relpath(os.path.abspath(exe), os.path.abspath(folder))
        shown = exe if os.path.isabs(rel) or rel == os.pardir or rel.startswith(os.pardir + os.sep) else rel
    except ValueError:
        shown = exe
    if r.returncode == 0:
        say('program check: the program opens this install\'s scenario banks')
        return dict(state='ok', program=shown)
    if m:
        say(f'warning: the program and this install\'s scenario files do not go together: {m.group(1).strip()}')
        return dict(state='refused', program=shown, why=m.group(1).strip())
    if 'unknown option --check-install' in text:
        say('program check: not made (the program is older than the check, 2 Dec 2026)')
        return dict(state='not made', program=shown, why='the program has no --check-install')
    say(f'program check: not made (exit {r.returncode}: {text.strip()[-200:]})')
    return dict(state='not made', program=shown, why=text.strip()[-200:])


def need_images(discs, slots):
    """a pipeline step reads these images: each must be there (an `upgrade` with one away keeps its recorded steps, but a step
    that has to run again cannot)"""
    for s in slots:
        p = discs.get(s)
        if not p or not all(os.path.isfile(f) for _, _, f in discid.tracks_of(p)):
            raise StepFailed(f'the {s} image is not there ({p}): put it back (or name the new place) and run again')


# what each step makes, under the folder (for the steps a changed disc set no longer plans)
STEP_OUTPUTS = {'pipeline:ports': ('pipeline/from_disc',), 'pipeline:pd': ('pipeline/pd',), 'banks': ('banks', 'pipeline/banks')}


def drop_step(folder, rec, name, dirs, why):
    """the outputs and record entries of a step that is no longer planned: its directories (the install's own: a slot's
    folder, banks, the pipeline's from_disc, pd and banks), its files in the record, its step and scenario entries"""
    gone = False
    for d in dirs:
        p = os.path.join(folder, *d.split('/'))
        if os.path.isdir(p):
            shutil.rmtree(p)
            gone = True
    for k in [k for k in rec.get('files', {}) if any(k.startswith(d + '/') for d in dirs)]: del rec['files'][k]
    (rec.get('steps') or {}).pop(name, None)
    if name.startswith('files:'): (rec.get('scenarios') or {}).pop(name[6:], None)
    if name == 'banks': rec.pop('banks', None)
    if name == 'pipeline:ports': (rec.get('pipeline_outputs') or {}).pop('from_disc', None)
    if name == 'pipeline:pd': (rec.get('pipeline_outputs') or {}).pop('pd', None)
    if gone: say(f'{name}: removed ({why})')


def drop_unplanned(folder, rec, discs_all, pdiscs_all, pipeline):
    """the disc set changed: what an earlier, bigger install made for steps this run no longer plans is removed, so the program
    does not start from the old banks or a dropped scenario's folder"""
    why = 'no longer in the disc set'
    for s in SLOTS:
        if s not in discs_all: drop_step(folder, rec, f'files:{s}', (s,), why)
    ports = pipeline and all(s in pdiscs_all for s in ('S3', 'S1', 'S2'))
    pd = pipeline and all(s in pdiscs_all for s in ('S3', 'PD'))
    banks = pipeline and all(s in discs_all for s in ('S3', 'S1', 'S2'))
    for name, planned in (('pipeline:ports', ports), ('pipeline:pd', pd), ('banks', banks)):
        if not planned: drop_step(folder, rec, name, STEP_OUTPUTS[name], why)


def locked(folder, fn, *args):
    """FN under the folder's run lock (one install at a time in a folder: two would share the record's .part file and run the
    builder into the same folder); another run's lock is a plain refusal"""
    try:
        with shared.install_lock(folder):
            return fn(*args)
    except shared.Busy as ex:
        raise SystemExit(shared.PROBLEM_TEXT['msg.running_here'].format(folder=folder, pid=ex.pid or '?'))


def audio_of(e):
    """(26 Dec 2026, a player's R9 install) an identified image's audio tracks: [[track, SHA-1 of its file]] (discid.cue_audio);
    for a source a record holds from before (no `audio`): a plain image has none, a .cue those of its files whose track is
    AUDIO (the tracks identify hashed: one per file)"""
    if not e: return []
    if 'audio' in e: return [list(x) for x in e['audio'] or []]
    if not str(e.get('path') or '').lower().endswith('.cue'): return []
    return [[t.get('n'), t.get('sha1')] for t in e.get('tracks') or [] if str(t.get('mode') or '').upper() == 'AUDIO']


def folder_audio(folder, rec, slot):
    """(26 Dec 2026) the audio tracks a slot's folder has as its files step wrote them: the AUDIO lines of its layout.txt
    (folderdisc); None when the folder has no disc layout (not known)"""
    sub = ((rec.get('scenarios') or {}).get(slot) or {}).get('folder') or slot
    try:
        with open(os.path.join(folder, sub, 'layout.txt'), encoding='ascii') as f: lines = f.read().split('\n')
    except (OSError, UnicodeDecodeError): return None
    if not lines or not lines[0].startswith('SF3PC-DISC'): return None
    return sum(1 for l in lines if l.startswith('AUDIO '))


def audio_changed(rec, discs, ident, folder, say):
    """(26 Dec 2026, a player's R9 install) the audio tracks an original has count too: the content SHA-1 is the data track's
    alone, so Scenario 3 linked as its Track 1 .bin and then as its .cue was the same disc and nothing was redone (files:S3 and
    the builder's image stayed without the audio track). An original of this run whose audio tracks are not the record's runs
    its files step again and, for S3, the banks with a new builder's image (compose takes S3's audio track and the image's
    track 2). A slot's folder whose audio tracks (its layout's AUDIO lines) are not the image's counts as well: R9 run again
    with the .cue after the .bin redid nothing but recorded the .cue as S3's source, so the record's tracks were the .cue's while
    S3's folder was still the .bin's. -> the slots"""
    import banks
    out, src, steps = [], rec.get('sources') or {}, rec.get('steps') or {}
    for s, p in discs.items():
        was, now_ = src.get(s), ident.get(p)
        if not (was and now_ and was.get('content_sha1') and was.get('content_sha1') == now_.get('content_sha1')): continue
        a0, a1 = audio_of(was), audio_of(now_)
        n_dir = folder_audio(folder, rec, s)
        if a0 == a1 and (n_dir is None or n_dir == len(a1)): continue
        out.append(s)
        more = ", and the banks with the builder's image" if s == 'S3' else ''
        if a0 != a1:
            say(f"note: {s}: the image's audio tracks are not the record's ({len(a0)} before, {len(a1)} now): its files step runs again"
                + more)
        else:
            say(f"note: {s}: the image has {len(a1)} audio track(s), the install's {s} folder has {n_dir} (made from another image of "
                f"the disc): its files step runs again" + more)
        steps.pop(f'files:{s}', None)
        if s == 'S3':
            steps.pop('banks', None)
            banks.drop_kept(folder)
    return out


def same_discs(rec, discs_all, linked_all, ident):
    """the run's images are the record's: the same slots, and each image's content as recorded (the same disc at another place,
    another drive letter, is the same disc; an image that is not here keeps its recorded path and hashes). A record with no
    hashes for an image compares by path"""
    if set(rec.get('discs') or {}) != set(discs_all) or set(rec.get('linked') or {}) != set(linked_all): return False
    src = rec.get('sources') or {}
    for key, old_paths, new_paths in (('', rec.get('discs') or {}, discs_all), ('linked:', rec.get('linked') or {}, linked_all)):
        for s_, p_ in new_paths.items():
            was, now_ = (src.get(key + s_) or {}).get('content_sha1'), (ident.get(p_) or {}).get('content_sha1')
            if was and now_: same = was == now_
            else: same = os.path.normcase(old_paths.get(s_) or '') == os.path.normcase(p_)
            if not same: return False
    return True


SHORTCUT_NAME = 'Shining Force III (SF3PC).lnk'
SHORTCUT_PS = r"""
$ErrorActionPreference = 'Stop'
$w = New-Object -ComObject WScript.Shell
$l = $w.CreateShortcut($env:SF3_LNK)
$l.TargetPath = $env:SF3_TARGET
$l.WorkingDirectory = $env:SF3_WORKDIR
$l.Description = 'Shining Force III (SF3PC)'
$l.IconLocation = $env:SF3_TARGET + ',0'
$l.Save()
"""
SHORTCUT_PLACES = ('desktop', 'startmenu')


def shortcut_dir(place, override=None):
    """where a shortcut goes: OVERRIDE (--shortcut-desktop-dir / --shortcut-startmenu-dir), else SF3PC_SHORTCUT_DESKTOP /
    SF3PC_SHORTCUT_STARTMENU (tests), else the user's own Desktop or Start menu Programs folder (asked of the shell)"""
    env = os.environ.get('SF3PC_SHORTCUT_' + place.upper())
    if override or env: return os.path.abspath(override or env)
    folder = {'desktop': 'Desktop', 'startmenu': 'Programs'}[place]
    r = subprocess.run(['powershell', '-NoProfile', '-NonInteractive', '-Command', f"[Environment]::GetFolderPath('{folder}')"],
                       capture_output=True, text=True, timeout=60)
    path = r.stdout.strip()
    if r.returncode or not path: raise RuntimeError(f'the shell gave no {folder} folder')
    return path


def make_shortcuts(folder, places, desktop_dir=None, startmenu_dir=None):
    """a .lnk to FOLDER/sf3pc64.exe (working directory: FOLDER) in each of PLACES ('desktop', 'startmenu', or a list of them),
    made through the Windows shell (WScript.Shell). Returns the .lnk paths made; a problem is said, not raised (the install is
    done: a shortcut is a convenience)"""
    if isinstance(places, str): places = [x.strip() for x in places.split(',') if x.strip()]
    folder = shared.plain_path(folder)          # (13 Dec 2026, review) never the \\?\ form (work_folder's above 100 characters)
    bad = [x for x in places if x not in SHORTCUT_PLACES]
    if bad: raise SystemExit(f'--shortcut: {", ".join(bad)} is not one of {", ".join(SHORTCUT_PLACES)}')
    exe = os.path.join(os.path.abspath(folder), PROGRAM_FILES[0])
    if not os.path.isfile(exe):
        say(f'shortcut: there is no {PROGRAM_FILES[0]} in {folder}: copy it there with SDL3.dll, then run "shortcut" again')
        return []
    made = []
    for place in places:
        try:
            d = shortcut_dir(place, {'desktop': desktop_dir, 'startmenu': startmenu_dir}[place])
            os.makedirs(d, exist_ok=True)
            lnk = os.path.join(d, SHORTCUT_NAME)
            env = dict(os.environ, SF3_LNK=lnk, SF3_TARGET=exe, SF3_WORKDIR=os.path.dirname(exe))
            r = subprocess.run(['powershell', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-Command', SHORTCUT_PS],
                               capture_output=True, text=True, env=env, timeout=120)
            if r.returncode or not os.path.isfile(lnk): raise RuntimeError((r.stderr or r.stdout).strip()[:200] or f'exit {r.returncode}')
            say(f'shortcut: {lnk} -> {exe}')
            made.append(lnk)
        except (OSError, RuntimeError, subprocess.SubprocessError) as ex:
            say(f'shortcut: not made in the {place} folder: {ex}')
    return made


def shortcut_cmd(a):
    made = make_shortcuts(a.folder, a.shortcut, a.shortcut_desktop_dir, a.shortcut_startmenu_dir)
    return 0 if made else 2


def install(a):
    folder = shared.work_folder(a.folder)
    problem = shared.folder_problem(folder, os.path.isfile(os.path.join(folder, RECORD)))
    if problem: raise SystemExit(problem)
    os.makedirs(folder, exist_ok=True)
    return locked(folder, install_run, a)


def install_run(a):
    global PROGRESS
    PROGRESS = bool(getattr(a, 'progress', False))
    LAYOUT_DIRS[:] = [os.path.abspath(d) for d in (getattr(a, 'layouts', None) or [])]
    if getattr(a, 'normal_build', False):
        import banks
        banks.ALLOW_NORMAL_BUILD = True
    folder = shared.work_folder(a.folder)
    discs = dict(x.split('=', 1) for x in a.disc)
    for s in discs:
        if s not in SLOTS: raise SystemExit(f'--disc {s}=...: the slots are {", ".join(SLOTS)}')
    discs = {s: os.path.abspath(p) for s, p in discs.items()}
    linked = dict(x.split('=', 1) for x in (getattr(a, 'linked', None) or []))
    for s in linked:
        if s not in SLOTS: raise SystemExit(f'--linked {s}=...: the slots are {", ".join(SLOTS)}')
    linked = {s: os.path.abspath(p) for s, p in linked.items()}
    # images the record names that are not here (an `upgrade` with a drive away): their recorded hashes and steps stand
    absent = dict(getattr(a, 'absent_discs', None) or {})
    absent_linked = dict(getattr(a, 'absent_linked', None) or {})
    pipeline_env(folder)
    old_rec = load_record(folder)
    FRESH['before'] = fresh_before(folder, old_rec)     # (a new install's folder as it was: what a refused try made, A)
    rec = old_rec or dict(format=FORMAT, created=now(), steps={}, files={})
    kind = install_kind(a, old_rec)
    rec['kind'] = kind
    rec['no_banks'] = bool(getattr(a, 'no_banks', False))
    # the edition the banks are built from (ED1, 10 Dec 2026): --template, else the record's (a run again, an upgrade), else the
    # Definitive's; another one than the record's makes the banks again (step_sig)
    import banks
    rec['template'] = getattr(a, 'template', None) or rec.get('template') or banks.TEMPLATE
    say(f'install kind: {kind}' + (' (everything stays in the folder; no pointer in the user data)' if kind == 'portable' else ''))
    if rec['template'] != banks.TEMPLATE: say(f"edition: the scenario banks are built from the builder's {rec['template']} template")
    # a translation image given as the disc (no original for the slot) is the pipeline's text input as well: --linked implied
    # (an explicit --linked for that slot, another translation image, stays the pipeline's)
    cache = {s['path']: s for s in rec.get('sources', {}).values() if isinstance(s, dict) and s.get('path')}
    translated, ident = [], {}
    try:
        for s, p in discs.items():
            r = ident[p] = discid.identify(p, cache=cache)
            if r['header'].get('state') == 'ok' and r['header'].get('slot') == s and is_patched(r): translated.append(s)
    except OSError as ex:
        say(f'  failed: {os_error_text(ex, folder)}')
        return 2
    for s in translated: linked.setdefault(s, discs[s])
    try:
        for p in linked.values():
            if p not in ident: ident[p] = discid.identify(p, cache=cache)
    except OSError as ex:
        say(f'  failed: {os_error_text(ex, folder)}')
        return 2
    all_translated = sorted(set(translated) | (set(rec.get('translated_release') or []) & set(absent)))
    rec['translated_release'] = all_translated
    discs_all, linked_all = {**discs, **absent}, {**linked, **absent_linked}
    pdiscs_all = {**discs_all, **linked_all}    # (the pipeline's input: the linked translation image for its text, else the original)

    def piped(s_):                              # (the pipeline's steps run for this scenario)
        return bool(a.pipeline) and ((s_ in ('S3', 'S1', 'S2') and all(x in pdiscs_all for x in ('S3', 'S1', 'S2')))
                                     or (s_ in ('S3', 'PD') and all(x in pdiscs_all for x in ('S3', 'PD'))))
    # an original with the translation linked and no pipeline run for its scenario: the files step takes the translation's
    # text and art from the linked image (a pipeline run is what puts them into a banks install)
    take = sorted(s_ for s_ in discs_all if s_ in linked_all and s_ not in all_translated and not piped(s_))
    for s_ in set(rec.get('take_linked', [])) ^ set(take): (rec.get('steps') or {}).pop(f'files:{s_}', None)    # (installed the other way before)
    rec['take_linked'] = take
    UNITS['rows'], UNITS['sha1'], UNITS['src'] = unit_table.load(getattr(a, 'units', None), getattr(a, 'build', None))
    redo_audio = audio_changed(rec, discs, ident, folder, say) if rec.get('discs') else []
    if rec.get('discs') and not same_discs(rec, discs_all, linked_all, ident):
        say(f'note: other discs than the record\'s ({rec["discs"]}): the steps run again for them')
        drop_unplanned(folder, rec, discs_all, pdiscs_all, a.pipeline)
        rec['steps'] = {}
    elif rec.get('discs') and (rec['discs'] != discs_all or (rec.get('linked') or {}) != linked_all):
        say('note: the same discs at other places than the record\'s: nothing ' + ('else ' if redo_audio else '') + 'is redone for that')
    rec['discs'] = discs_all
    rec['linked'] = linked_all
    rec['installer'] = dict(sf3pc_commit=git_head(REPO), python=platform.python_version(), executable=sys.executable)
    rec['pipeline'] = pipeline_identity()
    steps = rec.setdefault('steps', {})
    known = set(shared.KNOWN_STEPS)
    for k in [k for k in steps if k not in known]: del steps[k]          # (an earlier installer's step names)

    def run(name, fn, check_prefix=None, always=False):
        """one step: kept when the record calls it done, its inputs are the same and its files check; else run. A step that
        fails (its own reason, a full disk, a drive taken away, anything unexpected) is recorded as failed with the reason in
        words: False. SystemExit (a disc that is not what it must be) is recorded as failed too, then goes on up."""
        st = steps.get(name, {})
        if not always and st.get('state') == 'done' and st.get('inputs') is not None:
            changed = sig_diff(st['inputs'], step_sig(rec, name))      # (as upgrade: a setup with newer tools or decomp redoes
            if changed:                                                 #  what they make, e.g. "Carry on" with a newer bundle)
                say(f'{name}: done before, but its inputs changed: again (' + '; '.join(changed) + ')')
                st = steps[name] = {}
        if not always and st.get('state') == 'done' and (check_prefix is None or outputs_ok(folder, rec, check_prefix)):
            say(f'{name}: done before' + (', its files checked by hash' if check_prefix else '') + ': kept')
            return True
        if st.get('state') == 'done' and not always: say(f'{name}: done before, but its files are not the record\'s: again')
        say(f'{name}:')
        STEPS_RUN.append(name)
        steps[name] = dict(state='running', started=now())
        save_record(folder, rec)
        t = time.time()
        why = None
        try:
            fn()
        except Stop:
            raise
        except StepFailed as ex:
            why = str(ex)
        except OSError as ex:
            why = os_error_text(ex, folder)
        except SystemExit as ex:
            steps[name] = dict(state='failed', ended=now(), why=str(ex.code))
            save_record(folder, rec)
            raise
        except Exception as ex:
            why = f'{type(ex).__name__}: {ex}'
        if why is not None:
            steps[name] = dict(state='failed', ended=now(), why=why)
            save_record(folder, rec)
            say(f'  failed: {why}')
            lg = re.search(r'\(logs/([\w.]+)\)', why)          # (where to look: the window shows the log file's full path)
            if lg:
                say(f'  log file: {os.path.join(folder, "logs", lg.group(1))}')
                say_json(log_file=os.path.join(folder, 'logs', lg.group(1)))
            return False
        steps[name] = dict(state='done', ended=now(), seconds=round(time.time() - t, 1), inputs=step_sig(rec, name))
        if check_prefix:                   # (the step's files into the record now: a later stop keeps them checked)
            for rel, f in hash_tree(os.path.join(folder, check_prefix)).items():
                rec['files'][check_prefix + rel] = f
        save_record(folder, rec)
        return True

    def identify_all():
        old = dict(rec.get('sources') or {})
        step_identify(rec, discs, a.translation, linked, pre=ident)
        if translation_changed(old, rec): drop_translation_work(folder)       # (IA4: a newer translation)
        for s in absent:                                  # (an image that is not here keeps what the record knew of it)
            for k in (s, 'linked:' + s):
                if k in old: rec['sources'][k] = old[k]
        for s in absent_linked:
            if 'linked:' + s in old: rec['sources']['linked:' + s] = old['linked:' + s]
        # the scenarios whose text comes from the Patches folder (the original discs with no translated image) and S3's files
        # from it when no pipeline step runs for S3 (rec["patch_text"], rec["take_folder"])
        plan_patch_text(folder, rec, {s_: p_ for s_, p_ in discs_all.items() if s_ not in all_translated and s_ not in linked_all},
                        piped, set(absent))

    def ports_step():
        need_images(pdiscs_all, ('S3', 'S1', 'S2'))
        step_ports(folder, rec, pdiscs_all)

    def pd_step():
        need_images(pdiscs_all, ('S3', 'PD'))
        step_pd(folder, rec, pdiscs_all)

    def banks_step():
        need_images(pdiscs_all, ('S3', 'S1', 'S2'))
        step_banks(folder, rec, pdiscs_all)

    try:
        # the images are identified every run (the stamp cache keeps it cheap): a translation image patched again in place is
        # then another input to every step that reads it, and the steps below are compared with what the images are now
        if not run('identify', identify_all, always=True): return 2
        if not preflight(folder, rec, steps, pdiscs_all, a):
            if PREFLIGHT.get('refused'): refused_note(folder, rec)
            return 2
        if rec.pop('refused_new', None) is not None: save_record(folder, rec)     # (the check passed: an install from here on)
        try:
            own_exe = place_program(folder, kind, getattr(a, 'program', None))     # (after identify: nothing is placed for a disc that is refused)
        except StepFailed as ex:
            say(f'  failed: {ex}')
            return 2
        except OSError as ex:
            say(f'  failed: {os_error_text(ex, folder)}')
            return 2
        for s in SLOTS:
            if s in discs: run(f'files:{s}', lambda s=s: step_files(folder, rec, s, a.stop_after_files), f'{s}/')
        if trv_english(rec):                      # (the translation's engine values: a small file per scenario whose text is English:
            run('trv', lambda: step_trv(folder, rec), TRV_DIR + '/')       #  a translated image, the Patches folder, an English release)
        else:
            gone = [k for k in rec.get('files', {}) if k.startswith(TRV_DIR + '/trv_') and k.endswith('.json')]
            if steps.pop('trv', None) or gone:       # (only the files the record lists: the folder may hold the player's own)
                for k in gone:
                    try: os.remove(os.path.join(folder, *k.split('/')))
                    except OSError: pass
                    del rec['files'][k]
                try: os.rmdir(os.path.join(folder, TRV_DIR))
                except OSError: pass
            rec.pop('translation_values', None)
            say("trv: no scenario's text is English (no translated image, no text from the Patches folder, no English release): "
                "the originals' engine values")
        if 'S3' in discs_all or 'S3' in linked_all:      # (weapon colours' tables: one small file made from the S3 image, optional)
            run('wcdata', lambda: step_wcdata(folder, rec), WC_DIR + '/')
        if a.pipeline:
            if all(s in pdiscs_all for s in ('S3', 'S1', 'S2')):
                run('pipeline:ports', ports_step, 'pipeline/from_disc/')
            if all(s in pdiscs_all for s in ('S3', 'PD')):
                run('pipeline:pd', pd_step, 'pipeline/pd/')
        if a.pipeline and not getattr(a, 'no_banks', False) and steps.get('pipeline:ports', {}).get('state') == 'done' \
                and all(s in discs_all for s in ('S3', 'S1', 'S2')):
            run('banks', banks_step, 'banks/')
        elif steps.get('banks', {}).get('state') != 'done':
            steps['banks'] = dict(state='waiting', why=BANKS_NOT + (' (--no-banks)' if getattr(a, 'no_banks', False) else ''))
            say(f'banks: not run: {steps["banks"]["why"]}')
        if any(s in discs_all or s in linked_all for s in ('S1', 'S2', 'S3')):     # (FT2: the smooth fonts, after the files they read)
            run('fontpack', lambda: step_fontpack(folder, rec), FONT_DIR + '/')
        say('record:')
        pipe = rec['pipeline']
        for sc in rec.get('scenarios', {}).values():       # (the pipeline's identity the scenario's build names: metadata)
            sc['build'].update(commit=pipe.get('commit'), export=pipe.get('export'), decomp_sha1=pipe['decomp_sha1'])
        rec['files'] = hash_tree(folder)
        if a.build: units_check(folder, rec, a.build)
        if steps.get('banks', {}).get('state') == 'done':        # (the program that will run it, against the scenario banks)
            pc_ = program_check(folder, rec, own_exe if own_exe and os.path.isfile(own_exe) else find_program(getattr(a, 'program', None)))
            if pc_: rec['program_check'] = pc_
        rec['updated'] = now()
        steps['record'] = dict(state='done', ended=now())
        save_record(folder, rec)
        say(f'  {len(rec["files"])} files, {sum(f["size"] for f in rec["files"].values()) / 2**20:.0f} MB -> {RECORD}')
        failed = [k for k, v in steps.items() if v.get('state') == 'failed']
        if failed:
            say(f'failed: {", ".join(failed)} (run again to retry)')
            return 2
        if kind == 'portable':
            say('pointer: none (a portable install is found beside its program)')
        elif 'S3' in discs and steps.get('files:S3', {}).get('state') == 'done' and getattr(a, 'pointer', None) != 'none':
            write_pointer(folder, rec, getattr(a, 'pointer', None), getattr(a, 'set_default', False))
            save_record(folder, rec)
        if getattr(a, 'shortcut', None):                  # (--shortcut desktop,startmenu: off unless asked)
            make_shortcuts(folder, a.shortcut, getattr(a, 'shortcut_desktop_dir', None), getattr(a, 'shortcut_startmenu_dir', None))
        imp = getattr(a, 'import_saves', None) or []
        if imp:
            exe = own_exe if own_exe and os.path.isfile(own_exe) else find_program(getattr(a, 'program', None))
            if not exe:
                say('saves import: the program is not found: the saves were not imported')
            else:
                dest = getattr(a, 'saves', None) or (os.path.join(folder, 'saves') if kind == 'portable' else None)
                ns = argparse.Namespace(paths=imp, saves=dest, program=exe, to=None, replace=False, plan=False, replace_names=[])
                if saves_import(ns): say('saves import: some saves were not imported (see above)')
    except Stop as ex:
        save_record(folder, rec)
        say(f'stopped: {ex}')
        return 3
    return 0


FRESH = {}         # before: a new install's folder before its first try (fresh_before), None for one that held an install
PREFLIGHT = {}     # refused: the builder's check refused the discs (not a disk error)


def fresh_before(folder, old_rec):
    """(26 Dec 2026, the lead: A) the names in FOLDER before the first try of a new install: no record yet, or one that only
    tries the check refused left (refused_new, no step but identify, no files); None for a folder that holds an install"""
    try: names = set(os.listdir(folder)) - {shared.LOCK}
    except OSError: return None
    if old_rec is None: return sorted(names)
    ref = old_rec.get('refused_new')
    if isinstance(ref, dict) and not set(old_rec.get('steps') or {}) - {'identify'} and not old_rec.get('files'):
        return sorted(names - set(ref.get('made') or []))
    return None


def refused_note(folder, rec):
    """(26 Dec 2026, the lead: A) the check refused the discs, nothing was built: a new install's record keeps what its tries
    made in FOLDER (refused_new.made, for setup's "Change the discs": pcapp.setup_core.forget_refused); the window is told"""
    before = FRESH.get('before')
    if before is None:
        say_json(preflight_refused=True, new_install=False)
        return
    try: made = sorted(set(os.listdir(folder)) - set(before) - {shared.LOCK, RECORD + '.part'} | {RECORD})
    except OSError: made = [RECORD]
    rec['refused_new'] = dict(made=made, at=now())
    save_record(folder, rec)
    say_json(preflight_refused=True, new_install=True)


def preflight(folder, rec, steps, pdiscs, a):
    """the builder's check-only run (`build.py <the edition> --check`) right after identify, with the discs the banks step's build
    will use: False (after the problems in the log: "failed:" and "builder said:" lines the window shows) when the discs or
    choices cannot build, so nothing is built. Skipped, with one line, when the banks step will not run, is kept, the pipeline
    has no --check (an older one), or --no-preflight is given. Not a recorded step: it makes nothing."""
    PREFLIGHT.clear()
    if getattr(a, 'no_preflight', False): return True
    if not (a.pipeline and not getattr(a, 'no_banks', False) and all(s in pdiscs for s in ('S3', 'S1', 'S2'))):
        return True                                              # (no banks build: nothing for the check to guard)
    st = steps.get('banks', {})
    if st.get('state') == 'done' and st.get('inputs') is not None and not sig_diff(st['inputs'], step_sig(rec, 'banks')):
        say('preflight: the banks were built from these discs before: not needed')
        return True
    import banks
    root = discid.sf3sync_root()
    patch_folder_env(rec, folder)                      # (the builder's runs copy os.environ: banks.builder_env)
    if banks.test_hook('preflight') != 'fail' and not banks.preflight_available(root):
        say("preflight: this pipeline has no check-only run (build.py --check): skipped")
        return True
    say('preflight:')
    say('  checking that the discs and choices can be built (about 10 seconds; the first time these discs are read, about 2 minutes)')
    os.makedirs(os.path.join(folder, 'logs'), exist_ok=True)
    t = time.time()
    with open(os.path.join(folder, 'logs', 'preflight.log'), 'a', encoding='utf-8') as log:
        progress('preflight', 0, 1, 'checking')
        try:
            ok, problems = banks.run_preflight(folder, dict(pdiscs), root, say, log, template=edition(rec))
        except OSError as ex:
            say(f'  failed: {os_error_text(ex, folder)}')
            return False
        progress('preflight', 1, 1, 'done')
    if ok:
        say(f'  preflight: no problems ({round(time.time() - t)} s)')
        return True
    PREFLIGHT['refused'] = True
    say(f'  failed: the builder cannot build this from these discs, so nothing was built ({len(problems)} problem(s); logs/preflight.log)')
    for pr in problems: say('    builder said:', pr)
    say_json(log_file=os.path.join(folder, 'logs', 'preflight.log'))
    return False


def sig_diff(old, new):
    """what changed between two step signatures, in words"""
    out = []
    for k in sorted(set(old or {}) | set(new or {})):
        o, n = (old or {}).get(k), (new or {}).get(k)
        if o != n:
            what = {'tools_sha1': 'the pipeline\'s tools', 'decomp_sha1': 'the decomp',
                    'translation_reader': 'the values reader and site list'}.get(k, f'the {k} disc' if k in SLOTS else k)
            out.append(f'{what} {"changed" if o and n else "was added" if n else "was left out"}'
                       f' ({str(o)[:8] or "none"} -> {str(n)[:8] or "none"})')
    return out


def upgrade(a):
    """re-run only the steps whose inputs changed (the discs' content hashes; the pipeline's tools and decomp SHA-1s) and
    keep the rest (their files are still checked by hash, as an install run again does), then the record again"""
    folder = shared.work_folder(a.folder)
    if not os.path.isfile(os.path.join(folder, RECORD)): raise SystemExit(f'{folder}: no {RECORD}')
    return locked(folder, upgrade_run, a, folder)


def upgrade_run(a, folder):
    rec = load_record(folder)
    pipeline_env(folder)
    discs = dict(rec.get('discs', {}))
    for x in a.disc:
        s, p = x.split('=', 1)
        if s not in SLOTS: raise SystemExit(f'--disc {s}=...: the slots are {", ".join(SLOTS)}')
        discs[s] = os.path.abspath(p)
    steps = rec.setdefault('steps', {})
    old = {n: st.get('inputs') or step_sig(rec, n) for n, st in steps.items() if st.get('state') == 'done' and step_sig(rec, n) is not None}
    old_pipe = dict(rec.get('pipeline', {}))
    here = {s: p for s, p in discs.items() if os.path.isfile(p) and all(os.path.isfile(f) for _, _, f in discid.tracks_of(p))}
    for s in discs:
        if s not in here: say(f'{s}: the image is not there ({discs[s]}): its recorded hashes stand')
    kept_sources = dict(rec.get('sources', {}))
    tpath = a.translation or (kept_sources.get('translation') or {}).get('path')
    linked = dict(rec.get('linked') or {})
    for x in a.linked:
        s, p = x.split('=', 1)
        linked[s] = os.path.abspath(p)
    absent_linked = {s: p for s, p in linked.items() if not (os.path.isfile(p) and all(os.path.isfile(f) for _, _, f in discid.tracks_of(p)))}
    linked = {s: p for s, p in linked.items() if s not in absent_linked}
    step_identify(rec, here, tpath, linked)
    if translation_changed(kept_sources, rec): drop_translation_work(folder)  # (IA4: a newer translation, by its files' contents)
    for k, v in kept_sources.items():
        if k not in rec['sources'] and k != 'translation': rec['sources'][k] = v
    rec['pipeline'] = pipeline_identity()
    rec['discs'] = discs
    say(f'pipeline: {old_pipe.get("export") or old_pipe.get("commit")} -> {rec["pipeline"].get("export") or rec["pipeline"].get("commit")} '
        f'(tools {str(old_pipe.get("tools_sha1"))[:8]} -> {rec["pipeline"]["tools_sha1"][:8]}, decomp '
        f'{str(old_pipe.get("decomp_sha1"))[:8]} -> {rec["pipeline"]["decomp_sha1"][:8]})')
    redo, same = {}, []
    for n, o in old.items():
        d = sig_diff(o, step_sig(rec, n))
        if n == 'identify': continue
        (redo.__setitem__(n, d) if d else same.append(n))
    for n, why in redo.items(): say(f'{n}: again: ' + '; '.join(why))
    for n in same: say(f'{n}: inputs unchanged: kept (its files checked by hash)')
    if not redo and rec['pipeline'] == old_pipe: say('nothing changed: only the record is checked again')
    # the banks are left out only as asked: by this run, or by the install being upgraded (its record says so; a record from before
    # that says "--no-banks" in the waiting step's reason). A banks step that failed is tried again, its reason is not turned into "waiting"
    no_banks = bool(getattr(a, 'no_banks', False)) or bool(rec['no_banks'] if 'no_banks' in rec else '--no-banks' in (steps.get('banks') or {}).get('why', ''))
    had_pipeline = any(k.startswith('pipeline:') for k in steps)       # (before the redone steps go: an install with the pipeline keeps it)
    # (13 Dec 2026, review) and an install that now has Scenarios 1 and 2 takes it, as a new install with them does (setup_core.install_args:
    # S1 or S2 ticked runs the pipeline and the banks step): without it their banks were never made and the record said up to date
    if any(s in here for s in ('S1', 'S2')): had_pipeline = True
    for n in redo: del steps[n]
    steps['identify'] = dict(state='done', ended=now(), inputs=step_sig(rec, 'identify'))
    # (17 Dec 2026, R8's Update check) the record is made again at the end (install below): until then it is not done. The steps to
    # redo are gone from it from here on, so an Update stopped between here and its first redone step (the program already copied)
    # read as a complete install with its old data, and the Install tab said it was up to date
    steps['record'] = dict(state='running', started=now())
    save_record(folder, rec)
    build = ((rec.get('scenarios', {}).get('S3') or {}).get('units') or {}).get('build')
    import argparse as ap
    kind = shared.record_kind(rec)
    ns = ap.Namespace(kind=None, per_user=kind == 'per-user', portable=kind == 'portable',
                      absent_discs={s: p for s, p in discs.items() if s not in here}, absent_linked=absent_linked,
                      program=getattr(a, 'program', None), folder=folder, disc=[f'{s}={p}' for s, p in here.items()], translation=tpath,
                      pipeline=had_pipeline, build=build if build and os.path.isdir(build) else None,
                      stop_after_files=0, pointer='none', linked=[f'{s}={p}' for s, p in linked.items()],
                      no_banks=no_banks, set_default=False,
                      layouts=getattr(a, 'layouts', None) or [])
    # (18 Dec 2026, R9 PSN1's Update check) a step kept for its inputs can still run again in install(): its files are not the
    # record's (run(): "done before, but its files are not the record's: again"). The closing line said "kept" for it: a step
    # install() ran (STEPS_RUN, run()) is named with the redone ones (not by its end time: the record's times are to the second)
    STEPS_RUN.clear()
    rc = install(ns)
    if rc == 0:
        again = [n for n in same if n in STEPS_RUN]
        done = list(redo) + [f'{n} (its files)' for n in again]
        kept = [n for n in same if n not in again]
        say(f'upgrade: redone {", ".join(done) or "nothing"}; kept {", ".join(kept) or "nothing"}; record again')
    return rc


def identify_cmd(a):
    """what each image is, one '@disc {json}' line per image (the window's list; discid.py's own text is for people):
    the header's verdict, the known entry, the size of its tracks"""
    for p in a.images:
        try:
            r = discid.identify(p)
        except (SystemExit, Exception) as ex:
            say('@disc ' + json.dumps(dict(path=os.path.abspath(p), error=str(ex))))
            continue
        h = r['header']
        say('@disc ' + json.dumps(dict(
            path=r['path'], state=h.get('state'), message=h.get('message'), slot=h.get('slot'), product=h.get('product'),
            version=h.get('version'), title=h.get('title'), translated=h.get('translated'),
            translation_version=h.get('translation_version'), known=r.get('known'), name=r.get('known_name'), how=r.get('how'),
            use=r.get('use'), bytes=sum(t['size'] for t in r['tracks']), files=r.get('file_count'))))
    return 0


def find_program(arg=None):
    """the PC program: --program, SF3PC_PROGRAM, sf3pc64.exe beside the installer (a bundle's folder or the one above it),
    else on PATH; None when not found"""
    for c in shared.program_candidates(arg, HERE):
        if c and os.path.isfile(c): return os.path.abspath(c)
    return shutil.which('sf3pc64')


def saves_program(arg):
    """the PC program the saves go through (find_program); a portable install's own program first (saves import --program)"""
    w = find_program(arg)
    if w: return w
    raise SystemExit('saves import: the program (sf3pc64.exe) is not found: name it with --program or SF3PC_PROGRAM')


SCRATCH_PREFIX = '.sf3pc_import_'


def backup_name(path):
    """NAME.sf3sav -> NAME.<date>.sf3sav.bak, a name nothing has yet (a backup is never overwritten)"""
    stem = path[:-len('.sf3sav')] if path.endswith('.sf3sav') else path
    stamp = time.strftime('%Y%m%d-%H%M%S')
    cand, k = f'{stem}.{stamp}.sf3sav.bak', 1
    while os.path.exists(cand):
        k += 1
        cand = f'{stem}.{stamp}-{k}.sf3sav.bak'
    return cand


def merge_saves(scratch, dest, names):
    """what an import brought into SCRATCH goes into DEST: a save the folder lacks is moved in; one it has with other bytes
    is replaced only when its device/name is in NAMES, the old one kept as NAME.<date>.sf3sav.bak (never over an earlier
    backup); every other save of the folder stays. Done only when the import has ended, so a failed or killed import changes
    nothing. -> (new, replaced, kept)"""
    new = replaced = kept = 0
    for dev in sorted(os.listdir(scratch)):
        sd = os.path.join(scratch, dev)
        if not os.path.isdir(sd): continue
        for fn in sorted(os.listdir(sd)):
            src, dst = os.path.join(sd, fn), os.path.join(dest, dev, fn)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            if not os.path.exists(dst):
                os.replace(src, dst)
                new += 1
            elif fn.endswith('.sf3sav') and f'{dev}/{fn[:-7]}' in names and sha1_file(src) != sha1_file(dst):
                bak = backup_name(dst)
                os.replace(dst, bak)
                os.replace(src, dst)
                replaced += 1
                say(f'  replacing {dev}/{fn[:-7]}: the old one is kept as {os.path.basename(bak)}')
            else:
                kept += 1
    return new, replaced, kept


def saves_import(a):
    """the player's emulator or Saturn saves into the PC's save folder, by the program's own import (p0/src/bkimage.cpp:
    the kind of an image is read from its content, not its name; docs/SAVES.md): per file, what it holds and what was
    imported; a folder in PATH is searched for files. Nothing in PATH is written. With --replace-names the import goes into
    a scratch folder inside --saves first and only a finished import is merged in (merge_saves): the saves named are replaced
    with their old ones kept under a name of their own."""
    exe = saves_program(a.program)
    if getattr(a, 'plan', False): return saves_plan(a, exe)
    names = list(getattr(a, 'replace_names', None) or [])
    if names and not a.saves: raise SystemExit('saves import --replace-names: needs --saves DIR')
    files = saves_sources(a.paths)
    scratch = None
    if names:
        os.makedirs(a.saves, exist_ok=True)
        for n in shared.clean_stale_scratch(a.saves, SCRATCH_PREFIX): say(f'  removed what a stopped import left in the save folder: {n}')
        scratch = tempfile.mkdtemp(prefix=SCRATCH_PREFIX, dir=a.saves)       # (the same drive as the folder: a move, not a copy)
        held = shared.FileLock(os.path.join(scratch, shared.LOCK)).acquire()  # (held while this import lives: a later run knows the folder is stale)
    target = scratch or a.saves
    base = [exe] + (['--saves', target] if target else []) + (['--replace'] if a.replace and not names else [])
    say(f'saves import: {len(files)} file(s) through {exe}' + (f' into {a.saves}' if a.saves else ' into the program\'s own save folder'))
    ok, bad, imported, seen = 0, [], 0, {}
    try:
        for f in files:
            h = sha1_file(f)
            if h in seen:                                  # (the same file twice, a copy of a backup: read once)
                say(f'{os.path.basename(f)}: the same bytes as {seen[h]}: skipped')
                continue
            seen[h] = os.path.basename(f)
            r = subprocess.run(base + ['--import-saves', f] + (['--to', a.to] if a.to else []), capture_output=True, text=True,
                               encoding='utf-8', errors='replace')
            out = (r.stdout + r.stderr).strip().splitlines()
            say(f'{os.path.basename(f)}:')
            for line in out: say('  ' + (line.split(': ', 1)[1] if line.startswith(f + ': ') else line))
            if r.returncode == 0:
                ok += 1
                m = [l for l in out if l.startswith('sf3pc: ') and ' save(s) imported' in l]
                if m: imported += int(m[0].split()[1])
            else:
                bad.append(f)
        if scratch:
            n_new, n_rep, n_kept = merge_saves(scratch, a.saves, names)
            say(f'saves import: {n_new} new, {n_rep} replaced (the old ones kept), {n_kept} left as they were')
    finally:
        if scratch:
            held.release()
            shutil.rmtree(scratch, ignore_errors=True)
    say(f'saves import: {len(seen)} distinct file(s) of {len(files)}, {ok} read without a problem, {imported} save(s) imported'
        + (f'; with a problem (named above: no room, unreadable): {", ".join(os.path.basename(b) for b in bad)}' if bad else ''))
    return 2 if bad else 0


def saves_sources(paths):
    files = []
    for p in paths:
        if os.path.isdir(p):
            for root, dirs, names in os.walk(p):
                dirs.sort()
                files += [os.path.join(root, n) for n in sorted(names) if not n.lower().endswith(('.txt', '.md', '.json'))]
        elif os.path.isfile(p): files.append(p)
        else: raise SystemExit(f'saves import: {p}: not found')
    return files


def saves_plan(a, exe):
    """what an import of PATH... would do, without touching --saves: each file is imported into a scratch folder by the
    program's own import and the result compared with --saves. One '@save {json}' line per save: source file, device,
    name, size, date, comment, and `state`: new, same (the folder's save has the same bytes), differs (a save of that name
    is in the folder: the import keeps it unless it is named in --replace-names), also (an earlier file of this import
    already brings that name: the first one is kept)"""
    if not a.saves: raise SystemExit('saves import --plan: needs --saves DIR')
    files = saves_sources(a.paths)
    seen, taken, n = {}, set(), 0
    for f in files:
        h = sha1_file(f)
        if h in seen: continue
        seen[h] = f
        with tempfile.TemporaryDirectory(prefix='sf3pc_plan_') as tmp:
            r = subprocess.run([exe, '--saves', tmp, '--import-saves', f] + (['--to', a.to] if a.to else []),
                               capture_output=True, text=True, encoding='utf-8', errors='replace')
            info = {}
            for line in (r.stdout + r.stderr).splitlines():
                m = re.match(r'\s+(\S+)\s+(\d+) bytes\s+(\d+) blocks\s+(\S+ \S+)\s+"(.*)"', line)
                if m: info[m.group(1)] = dict(date=m.group(4), comment=m.group(5).strip())
            got = 0
            for dev in sorted(os.listdir(tmp)) if os.path.isdir(tmp) else []:
                for fn in sorted(os.listdir(os.path.join(tmp, dev))):
                    if not fn.endswith('.sf3sav'): continue
                    name, new = fn[:-7], os.path.join(tmp, dev, fn)
                    old = os.path.join(a.saves, dev, fn)
                    if f'{dev}/{name}' in taken: st = 'also'
                    elif not os.path.isfile(old): st = 'new'
                    elif sha1_file(old) == sha1_file(new): st = 'same'
                    else: st = 'differs'
                    taken.add(f'{dev}/{name}')
                    got += 1
                    say('@save ' + json.dumps(dict(source=f, file=os.path.basename(f), device=dev, name=name, id=f'{dev}/{name}',
                                                  size=os.path.getsize(new), state=st, **info.get(name, {}))))
            if r.returncode != 0 or not got:
                say('@saveproblem ' + json.dumps(dict(source=f, file=os.path.basename(f), why=(r.stdout + r.stderr).strip()[-300:] or 'nothing found')))
    say(f'saves plan: {len(seen)} distinct file(s)')
    return 0


def verify(a):
    folder = shared.work_folder(a.folder)
    rec = load_record(folder)
    if not rec: raise SystemExit(f'{folder}: no {RECORD}')
    have = hash_tree(folder)
    rec['files'] = {k: v for k, v in rec['files'].items() if not players(k)}     # (a record made before players(): not the install's)
    missing = sorted(set(rec['files']) - set(have))
    changed = sorted(k for k in rec['files'] if k in have and have[k] != rec['files'][k])
    extra = sorted(set(have) - set(rec['files']))
    bad = bool(missing or changed)
    say(f'{len(rec["files"])} files in the record: {len(rec["files"]) - len(missing) - len(changed)} as recorded, '
        f'{len(missing)} missing, {len(changed)} changed; {len(extra)} not in the record')
    for k in missing[:10]: say(f'  missing: {k}')
    for k in changed[:10]: say(f'  changed: {k}')
    for k in extra[:10]: say(f'  not in the record: {k}')
    waiting = {k: v for k, v in rec['steps'].items() if v.get('state') != 'done'}
    for k, v in waiting.items(): say(f'  step {k}: {v.get("state")}' + (f' ({v["why"][:100]}...)' if v.get('why') else ''))
    if a.deep:
        for slot, sc in rec.get('scenarios', {}).items():
            src = rec['sources'].get(slot, {})
            img = src.get('path')
            if sc.get('folder_text'):                  # (text and art made from the Patches folder: no image holds those sectors)
                say(f'  {slot}: its text and art were made from the original disc and the Patches folder: no image to read it back '
                    f'against (each file is checked by hash above)')
                continue
            lt = sc.get('linked_text')                 # (text and art from the linked image: the image to read back against is that one, with the original's boot code and code)
            if lt: img = lt['image']
            if not img or not all(os.path.isfile(f) for _, _, f in discid.tracks_of(img)):
                say(f'  {slot}: the source image is not there: no deep check'); continue
            if lt and not all(os.path.isfile(f) for _, _, f in discid.tracks_of(lt['original'])):
                say(f'  {slot}: the original image is not there: no deep check'); continue
            bad |= not deep_check(os.path.join(folder, sc['folder']), img, slot, lt)
    say('verify: ' + ('FAILED' if bad else 'OK'))
    return 1 if bad else 0


def deep_check(dfolder, cue, slot, lt=None):
    """the disc folder read back as the program reads it, against the image: every sector's user data, and every 64th
    sector raw (sync, header, data, EDC/ECC made up as the program makes them); each audio track's bytes"""
    disc = folderdisc.FolderDisc(dfolder)
    (iso,) = discid.sf3sync_import('iso')
    tracks = cue_tracks(cue)
    i = iso.Iso(tracks[0]['file'])
    # (text and art from the linked image: a sector of the boot code or of a file the original's code stands in for is read
    # from the original image, at the file's place there)
    alt = {}
    if lt:
        io = iso.Iso(cue_tracks(lt['original'])[0]['file'])
        oent = {e['name']: e for e in io.walk()}
        lent = {e['name']: e for e in i.walk()}
        for k in range(lt['ip_sectors']): alt[k] = (io, k)
        for nm in lt['original_code']:
            for k in range((lent[nm]['size'] + 2047) // 2048): alt[lent[nm]['lba'] + k] = (io, oent[nm]['lba'] + k)
    n, diff, raw_n, raw_diff = 0, [], 0, []
    for lba, data in disc.track():
        for k in range(len(data) // 2048):
            s = lba + k
            mine = data[k * 2048:(k + 1) * 2048]
            im, sn = alt.get(s, (i, s))
            if mine != im.sector(sn): diff.append(s)
            if im.ss == 2352 and s % 64 == 0:
                im.f.seek(sn * 2352)
                raw_n += 1
                if folderdisc.raw_sector(s, mine) != im.f.read(2352): raw_diff.append(s)
            n += 1
    audio_bad = []
    atracks = cue_tracks(lt['original'])[1:] if lt else tracks[1:]       # (text and art linked: the audio is the original's, after the linked layout's data)
    for k, ((tn, l0, l1, rel), t) in enumerate(zip(disc.lay['audio'], atracks)):
        want = (t['n'], lt['audio_from_original'][k]['file_lba'], lt['audio_from_original'][k]['index1']) if lt else (t['n'], t['start'], t['index1'])
        with open(t['file'], 'rb') as f:
            f.seek((t['start'] - t['base']) * 2352)
            if (tn, l0, l1) != want or f.read((t['end'] - t['start']) * 2352) != open(os.path.join(dfolder, rel), 'rb').read():
                audio_bad.append(tn)
    ok = not diff and not raw_diff and n == tracks[0]['end'] and not audio_bad and len(disc.lay['audio']) == len(tracks) - 1
    say(f'  {slot}: {n} sectors read back from the folder against {tracks[0]["end"]} in the image\'s data track: '
        f'{len(diff)} differ; {raw_n} raw sectors (EDC/ECC made up): {len(raw_diff)} differ; {len(tracks) - 1} audio '
        f'track(s): {len(audio_bad)} differ' + (f'; first {diff[:5] or raw_diff[:5]}' if not ok else ''))
    i.f.close()
    return ok


def main():
    for stream in (sys.stdout, sys.stderr):       # (a pipe's code page is the system's: a path with a character outside it must not crash a print)
        try: stream.reconfigure(encoding='utf-8', errors='backslashreplace')
        except (AttributeError, ValueError): pass
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    sub = ap.add_subparsers(dest='cmd', required=True)
    p = sub.add_parser('install')
    p.add_argument('folder')
    p.add_argument('--disc', action='append', default=[], help='SLOT=IMAGE (S3, S1, S2, PD), a .cue or a track image')
    p.add_argument('--translation', help='the SF3 Translation Project\'s patch folder (its Patches folder)')
    p.add_argument('--linked', action='append', default=[], help="SLOT=IMAGE: the translation's image for that scenario, linked as the pipeline's text input (never installed)")
    p.add_argument('--pipeline', action='store_true', help='run the shared pipeline\'s preparation (S1, S2, PD ports, tables) '
                   'and the scenario banks')
    p.add_argument('--no-banks', action='store_true', help='with --pipeline: leave the scenario banks out (the bank tools take '
                   'about an hour the first time)')
    p.add_argument('--no-preflight', action='store_true', help="don't run the builder's check-only run before the banks build (tests)")
    p.add_argument('--layouts', action='append', default=[], metavar='DIR', help="a folder of layout records for the banks "
                   "step's data-only build (besides the bundle's sf3sync_src/layouts; docs/INSTALL.md 'The banks')")
    p.add_argument('--normal-build', action='store_true', help="DEVELOPERS ONLY: with no layout record, compile the banks the long way with the SH-2 compiler "
                   "(known to drop bank bytes); else SF3PC_ALLOW_NORMAL_BUILD=1. Without it a missing record stops the step")
    p.add_argument('--template', metavar='ID', help="the builder template the scenario banks are built from (an edition: definitive, the "
                   "default, or base-edition, the Base); kept in the record, so a run again or an upgrade builds the same. Another "
                   "template than the record's makes the banks again (its layout record must be at hand, as for the Definitive's)")
    p.add_argument('--build', help='a program build folder (m3/build.py): record the units each file holds (and take its unit table)')
    p.add_argument('--units', help="the unit table (units.py export; default tools/installer/units_table.json): the units a translated release's files change")
    p.add_argument('--stop-after-files', type=int, default=0, help=argparse.SUPPRESS)
    p.add_argument('--progress', action='store_true', help="'@progress STEP DONE TOTAL' lines (for the window's bar)")
    p.add_argument('--pointer', help="where the install pointer goes (per-user S3 installs only; a portable install has none): a file, or none; else SF3PC_INSTALL_POINTER, else the user's APPDATA SF3Sync/SF3PC/install.json")
    p.add_argument('--set-default', action='store_true', help="write the install pointer even when it names another install since (a plain run again leaves it)")
    p.add_argument('--per-user', action='store_true', help="the per-user layout (the program's own folder, the pointer and the saves in the user's APPDATA) instead of the default portable one")
    p.add_argument('--portable', action='store_true', help="a portable install (the default for a new install; also turns a per-user folder into one)")
    p.add_argument('--program', help='sf3pc64.exe, copied with its SDL3.dll into a portable install (else SF3PC_PROGRAM, else beside the installer)')
    p.add_argument('--import-saves', action='append', default=[], metavar='PATH', help="emulator or Saturn saves (files or folders) imported at the end into --saves, else a portable install's own saves folder")
    p.add_argument('--saves', help="the save folder --import-saves goes to (default: a portable install's FOLDER/saves; per-user: the program's own)")
    p.add_argument('--shortcut', metavar='PLACES', help="make a shortcut (.lnk) to the install's sf3pc64.exe, its working directory the install folder: "
                   "desktop, startmenu or desktop,startmenu (off by default; for a portable install, which holds its own program)")
    p.add_argument('--shortcut-desktop-dir', help='where the desktop shortcut goes (default: your Desktop; else SF3PC_SHORTCUT_DESKTOP)')
    p.add_argument('--shortcut-startmenu-dir', help='where the Start menu shortcut goes (default: your Start menu Programs folder; else SF3PC_SHORTCUT_STARTMENU)')
    p.set_defaults(fn=install)
    p = sub.add_parser('upgrade', help='re-run only the steps whose inputs changed (the install keeps its kind: portable or per-user)')
    p.add_argument('folder')
    p.add_argument('--program', help='sf3pc64.exe: the portable install\'s program is replaced by it (else SF3PC_PROGRAM, else beside the installer)')
    p.add_argument('--disc', action='append', default=[], help="SLOT=IMAGE: another image than the record's")
    p.add_argument('--translation')
    p.add_argument('--linked', action='append', default=[], help="SLOT=IMAGE: another linked translation image than the record's")
    p.add_argument('--layouts', action='append', default=[], metavar='DIR', help='a folder of layout records (as install)')
    p.add_argument('--no-banks', action='store_true', help='leave the scenario banks out (an install made with --no-banks keeps them out)')
    p.set_defaults(fn=upgrade)
    p = sub.add_parser('shortcut', help="make shortcuts to an existing install's program (as install --shortcut)")
    p.add_argument('folder')
    p.add_argument('shortcut', metavar='PLACES', help='desktop, startmenu or desktop,startmenu')
    p.add_argument('--shortcut-desktop-dir'); p.add_argument('--shortcut-startmenu-dir')
    p.set_defaults(fn=shortcut_cmd)
    p = sub.add_parser('saves')
    ss = p.add_subparsers(dest='saves_cmd', required=True)
    p = ss.add_parser('import', help="emulator or Saturn saves into the PC's save folder")
    p.add_argument('paths', nargs='+')
    p.add_argument('--saves', help="the save folder (default: the program's own, from its ini, else the user's APPDATA SF3Sync/SF3PC/saves)")
    p.add_argument('--program', help='sf3pc64.exe')
    p.add_argument('--to', choices=('internal', 'cartridge'))
    p.add_argument('--replace', action='store_true')
    p.add_argument('--plan', action='store_true', help="say what would be imported and which saves of the folder it meets (@save lines), import nothing")
    p.add_argument('--replace-names', nargs='*', default=[], metavar='DEVICE/NAME', help="replace these saves of the folder (the old ones kept as .bak), keep the others")
    p.set_defaults(fn=saves_import)
    p = sub.add_parser('identify', help="what each image is: one '@disc {json}' line each")
    p.add_argument('images', nargs='+')
    p.set_defaults(fn=identify_cmd)
    p = sub.add_parser('verify')
    p.add_argument('folder')
    p.add_argument('--deep', action='store_true')
    p.set_defaults(fn=verify)
    a = ap.parse_args()
    sys.exit(a.fn(a))


if __name__ == '__main__':
    main()
