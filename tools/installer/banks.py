"""The installer's banks step (P6, docs/INSTALL.md "The banks"): S1's and S2's scenario banks beside S3's, as files the
generic program runs, from SF3Sync's bank tools (the export SF3SYNC_ROOT names; read only).

The settled layout (SF3Sync docs/SCENARIO_BANKS.md 0, 4, 17; Work/sf3pc/reply_from_saturn_session.md, 27 Nov): bank 0 is
S3 (the root directory), 1 S1, 2 S2, 3 the PD, a directory per bank; the root holds S3's files, the layer _BANKL, the bank
files _BANK0-2, the Campaign select _CAMPSEL and the bank directories; each bank's directory lists S3's files again
(the same extents), the scenario's own files in the places of S3's own-row files and after S3's, by the ids its bank file
names. The bank tools make that layout as the builder's all-in-one Definitive (`definitive`, banks_build.py with
BANKS_ALL), so this step runs that recipe once, from the install's discs and pipeline folder, and lays the image's
directories out again as the install's files:

- every directory, name and id as the image has them (the bank files' rows, maps and swaps name those ids);
- each file once, under FOLDER/banks/files/<dir>/, or the S3 folder's own file where the bytes are S3's;
- the C the builder compiled for a Saturn layout (1ST and the engine modules relinked, the scenario's scene files
  relinked or packed, S3's scene files, EFFECT.BIN's blocks, the sound driver) is the program's own: those files are
  the ones the generic program's units stand for, in their original layout (the PC has no room limits). S3's engine
  modules and scene files, EFFECT.BIN and SOUND.ENV are the S3 folder's; S1's and S2's scene files are the pipeline's
  scene originals (the port's files the units were made from) with the data the bank tools change in them (the
  treasure rows' item ids, S1's ending clip table); a scenario's own build of a module (_S1X033.BIN ...) and the modules
  the bank step changes data in (X002's item rows ...) are the S3 module with the same bytes changed (the difference
  between the builder's build and its bank step's copy, at the same offsets: tables the C reads by address);
- the record names the unit each such file holds (`UNIT` lines: the program's rows, dispatch.cpp), the install's ids
  (`ID`: the bank files', the Campaign select's, the specials block's, the films'; the generic program's variables,
  m3/tools/pc_layer.py) and switches (`OPTS`: the template's), and the Campaign select's data block (`BLOCK`).

The directories' records are the image's with each extent's place and size written again; the system sectors hold
every directory and the path tables; the audio track is the S3 folder's.
"""
import os, re, sys, json, zlib, struct, hashlib, subprocess, time

CODE_NAME = re.compile(r'^(?:_S[12]|_PD)?(1ST|X\d{3})\.BIN$')     # an engine module, or a scenario's own build of one
ITEM_REMAP = {**{0x1D0 + k: 0x12C + k for k in range(12)}, **{0x1E0 + k: 0x138 + k for k in range(6)}}   # banks_build.py
SCENE_BASE = 0x0605E000
MODULE_BASE = {'X007': 0x06054500, 'X013': 0x06080000}            # (the modules the bank step puts code in)
PC_FIXED = {'CONFIG_PAGE', 'BANK_BATTLES', 'SPLIT_BATTLE'}       # compile-time in the generic program (rt_hand.json)
ID_FLAGS = ('BANK_FILE_S3', 'BANK_FILE_S1', 'BANK_FILE_S2', 'BANK_FILE_PD', 'CAMPSEL_FILE', 'SPEC_BLOCK_FILE',
            'MON_BANK_FILE', 'FILM_OPEN_N', 'FILM_OPEN_ID0', 'FILM_OPEN_ID1', 'FILM_OPEN_ID2', 'FILM_LOGO_N',
            'FILM_LOGO_ID0', 'FILM_LOGO_ID1', 'FILM_LOGO_ID2')


def sha1(b): return hashlib.sha1(b).hexdigest()


# ---- the builder's run ----
BUILD_STAGES = 16                  # the stages the builder's Definitive run says (measured 27 Nov: 16 lines); about, for the window's bar
NOT_STAGES = ('Disk space', 'Building SF3Sync', 'This compiles')      # (its opening lines: what it does, not a stage)-----------------------------------------------------------------------------------------
STAMP = 'sf3pc_banks_stamp.json'

def test_hook(step):
    """the install's test hook (never set in real use): SF3PC_TEST_STEPS is "step=what,..." (ports=stub, banks=fail or stub), or the
    path of a file holding that text, read each time (so a retry can change it). -> what, or None"""
    v = os.environ.get('SF3PC_TEST_STEPS', '')
    if v and os.path.isfile(v): v = open(v, encoding='utf-8').read()
    for part in re.split(r'[,\s]+', v.strip()):
        if part.startswith(step + '='): return part.split('=', 1)[1]
    return None


FAKE_BUILDER_FAIL = "\n".join([
    "import sys",
    "print('[ 1766.3]     1 files not built')",
    "print('[ 1840.0] STE Writing Scenario 1 bank file and its own builds of the battle engine parts.')",
    "print(\"[ 1847.2]     the items' text is 1600 bytes, X003's room 1568\")",
    "print('[ 1847.2] BAD The build stopped while writing Scenario 1 bank files. The lines above say where.')",
    "print('failed after 1847 s: ')",
    "sys.exit(1)"])



def built_image(out):
    cue = next((os.path.join(out, f) for f in os.listdir(out) if f.endswith('.cue')), None) if os.path.isdir(out) else None
    recp = cue and cue[:-4] + '.sf3sync.json'
    return (cue, recp) if cue and os.path.isfile(recp) else (None, None)


def run_builder(folder, discs, root, say, log, stamp=None, progress=None):
    """SF3Sync's builder, template `definitive` (the all-in-one: S3, S1, S2 and the layer), from the pipeline's discs (the
    linked translation images where given), its data folder FOLDER/pipeline (the from-disc preparation pipeline:ports
    made), into FOLDER/pipeline/banks. An image there built from the same inputs (STAMP: the discs' content hashes, the
    pipeline's tools and decomp) is kept. PROGRESS(step, done, total, text) (the window's stages) is told each of the builder's
    stages as it starts: its own plain-English line, counted against BUILD_STAGES (about; it grows past it, never shows more
    done than total). -> (the image's .cue, its record)"""
    progress = progress or (lambda *a: None)
    out = os.path.join(folder, 'pipeline', 'banks')
    os.makedirs(out, exist_ok=True)
    cue, recp = built_image(out)
    sp = os.path.join(out, STAMP)
    if stamp and cue and os.path.isfile(sp) and json.load(open(sp, encoding='utf-8')) == stamp:
        say(f'  the builder: {os.path.basename(cue)} from the same discs and pipeline: kept')
        progress('banks:build', BUILD_STAGES, BUILD_STAGES, 'kept from the same discs')
        return cue, recp
    if os.path.isfile(sp): os.remove(sp)
    tmp = os.path.join(folder, 'pipeline', 'tmp')
    os.makedirs(tmp, exist_ok=True)
    env = dict(os.environ, SF3SYNC_BUILDER_DATA=os.path.join(folder, 'pipeline'), PYTHONDONTWRITEBYTECODE='1',
               TMP=tmp, TEMP=tmp, TMPDIR=tmp)
    cmd = [sys.executable, '-I', '-B', os.path.join(root, 'tools', 'builder', 'build.py'), 'definitive', '--out', out,
           '--replace', '--force'] + [f'--disc={s}={discs[s]}' for s in ('S3', 'S1', 'S2', 'PD') if s in discs]
    say('  the builder: ' + ' '.join(os.path.basename(c) if k < 3 else c for k, c in enumerate(cmd)))
    t = time.time()
    stages = 0
    progress('banks:build', 0, BUILD_STAGES, 'starting')
    if test_hook('banks') == 'fail':          # (the test hook: the builder's real failure lines at once)
        cmd = [sys.executable, '-I', '-B', '-c', FAKE_BUILDER_FAIL]
    prev = ['']                               # (the last non-empty line before the one being read)
    with subprocess.Popen(cmd, cwd=root, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                          encoding='utf-8', errors='replace') as p:
        for ln in p.stdout:
            log.write(ln); log.flush()
            if ' STE ' in ln or ' ERR ' in ln or ln.startswith(('done', 'failed', 'template')): say('   ', ln.rstrip())
            if ' BAD ' in ln:                 # (the builder's cause, for the window: its BAD line and the line before it)
                if prev[0]: say('    builder said:', prev[0])
                say('    builder said:', ln.rstrip())
            if ln.strip(): prev[0] = ln.rstrip()
            m = re.match(r'\s*\[\s*[\d.]+\]\s+STE (.*)', ln)
            if m and not m.group(1).startswith(NOT_STAGES):
                stages += 1
                progress('banks:build', stages, max(BUILD_STAGES, stages + 1), m.group(1))
    if p.returncode: raise RuntimeError(f'the builder stopped (exit {p.returncode}; logs/banks.log)')
    cue, recp = built_image(out)
    if not cue: raise RuntimeError('the builder ended without an image and its record')
    if stamp: json.dump(stamp, open(sp, 'w', encoding='utf-8'), indent=1)
    say(f'  the builder: {os.path.basename(cue)} ({round(time.time() - t)} s)')
    return cue, recp


# ---- the image's directories -------------------------------------------------------------------------------------
class Image:
    """the data track of a MODE1/2352 (or 2048) image, sector by sector"""
    def __init__(self, path):
        self.f = open(path, 'rb')
        self.ss, self.off = (2352, 16) if self.f.read(12) == b'\x00' + b'\xff' * 10 + b'\x00' else (2048, 0)

    def read(self, lba, size):
        out = bytearray()
        for k in range((size + 2047) // 2048):
            self.f.seek((lba + k) * self.ss + self.off)
            out += self.f.read(2048)
        return bytes(out[:size])


def records(data):
    """[dict(off, len, name, lba, size, flags)] of a directory's bytes (ids as GFS counts them: "." 0, ".." 1)"""
    out, o = [], 0
    while o < len(data):
        n = data[o]
        if not n:
            o = (o // 2048 + 1) * 2048; continue
        nm = data[o + 33:o + 33 + data[o + 32]]
        name = '.' if nm == b'\x00' else '..' if nm == b'\x01' else nm.decode('ascii', 'replace').split(';')[0]
        out.append(dict(off=o, len=n, name=name, lba=struct.unpack_from('<I', data, o + 2)[0],
                        size=struct.unpack_from('<I', data, o + 10)[0], flags=data[o + 25]))
        o += n
    return out


def directories(img):
    """{path ('' the root, 'S1', ...): dict(lba, size, data, recs, parent)} by the directory records"""
    pvd = img.read(16, 2048)
    if pvd[1:6] != b'CD001': raise RuntimeError('the image has no ISO 9660 volume')
    rl, rs = struct.unpack_from('<I', pvd, 158)[0], struct.unpack_from('<I', pvd, 166)[0]
    out, todo = {}, [('', rl, rs, None)]
    while todo:
        path, lba, size, parent = todo.pop(0)
        data = img.read(lba, size)
        recs = records(data)
        out[path] = dict(lba=lba, size=size, data=bytearray(data), recs=recs, parent=parent)
        for r in recs[2:]:
            if r['flags'] & 2: todo.append(((path + '/' if path else '') + r['name'], r['lba'], r['size'], path))
    return out, pvd


# ---- the files' sources --------------------------------------------------------------------------------------------
GAP = 64                                                       # differing runs this close are one block of the bank's


def overlay(base, built, changed, whole=(), back=None, mbase=0):
    """BASE with what the bank step wrote (CHANGED against BUILT: the same layout) at the same offsets: each block of
    differing bytes whole (runs closer than GAP are one block: a table's equal bytes go with it), and the ranges WHOLE
    [(lo, hi)] whole (the S1 code the bank step transplanted, the battle block). In S1's transplanted code, a word naming
    a function of the relinked engine names it at its original address (BACK {relinked: original}): the install's engine
    is the original layout. MBASE: the module's load address"""
    out = bytearray(base)
    if len(changed) > len(out): out += changed[len(out):]
    runs, i, n = [], 0, len(changed)
    while i < n:
        if i < len(built) and built[i] == changed[i]: i += 1; continue
        j = i
        while j < n and (j >= len(built) or built[j] != changed[j] or
                         any(k >= len(built) or built[k] != changed[k] for k in range(j, min(n, j + GAP)))): j += 1
        runs.append((i, j)); i = j
    for lo, hi in runs: out[lo:hi] = changed[lo:hi]
    for lo, hi in whole:
        a, b = max(0, lo - mbase), min(n, hi - mbase)
        if a >= b: continue
        out[a:b] = changed[a:b]
        for o in range(a & ~3, b - 3, 4):
            v = struct.unpack_from('>I', out, o)[0]
            if back and v in back: struct.pack_into('>I', out, o, back[v])
    return bytes(out)


def relink_back(work):
    """{relinked address: original} of every function the Saturn build moved (relink_modules.py maps: `OLD -> NEW`)"""
    out = {}
    for d in ('new_opt/relinked', 'new_opt/modules_high'):
        p = os.path.join(work, *d.split('/'))
        for f in sorted(os.listdir(p)) if os.path.isdir(p) else []:
            if not f.endswith('.BIN.map'): continue
            for ln in open(os.path.join(p, f), encoding='utf-8', errors='replace'):
                m = re.match(r'^([0-9A-F]{8}) -> ([0-9A-F]{8})\s', ln)
                if m and m.group(1) != m.group(2): out[int(m.group(2), 16)] = int(m.group(1), 16)
    return out


def bank_code(work):
    """{(scenario, module): [(lo, hi)]} the bank step's own code and blocks in its module builds (bankfiles*/banks.txt:
    S1's battle functions and battle block in X007, its AI search in X013)"""
    out = {}
    for d in sorted(os.listdir(work)):
        p = os.path.join(work, d, 'banks.txt')
        if not d.startswith('bankfiles') or not os.path.isfile(p): continue
        t = open(p, encoding='utf-8', errors='replace').read()
        m = re.match(r'Complete (S\d|PD):', t)
        if not m: continue
        d = m.group(1)
        m = re.search(r'X007 .*?battle functions ([0-9A-F]{8})-([0-9A-F]{8})', t)
        if m: out.setdefault((d, 'X007'), []).append((int(m.group(1), 16), int(m.group(2), 16)))
        m = re.search(r'the battle block ([0-9A-F]{8}) \((\d+) bytes', t)
        if m: out.setdefault((d, 'X007'), []).append((int(m.group(1), 16), int(m.group(1), 16) + int(m.group(2))))
        m = re.search(r"X013 S\d's AI search at ([0-9A-F]{8}) \((\d+) bytes", t)
        if m: out.setdefault((d, 'X013'), []).append((int(m.group(1), 16), int(m.group(1), 16) + int(m.group(2))))
    return out


def scene_link(d, scen, root, film_end_on):
    """the data banks_build.py's link step changes in a scenario's scene file (link_scenes, end_table_link), on the
    file's original layout: the treasure rows' scenario items to the registry's ids; S1's ending clip table (without
    FILM_END_S1 its first pair -1). SF3X's cartridge words stay: the program names the layer by them (pc_layer aliases)"""
    for p in (os.path.join(root, 'tools', 'port'), os.path.join(root, 'tools', 'disc'), os.path.join(root, 'tools', 'text')):
        if p not in sys.path: sys.path.insert(0, p)
    import items as port_items
    d = bytearray(d)
    port_items.remap_treasure(d, SCENE_BASE, dict(ITEM_REMAP))
    return d


def end_table_off(d, root):
    if os.path.join(root, 'tools', 'disc') not in sys.path: sys.path.insert(0, os.path.join(root, 'tools', 'disc'))
    import films
    return films.end_table(bytes(d))


def stage_ids(r):
    """the install's ids from the builder record's stages' flags"""
    out = {}
    for st in r['build']['stages'].values():
        for f in st.get('flags', []):
            m = re.match(r'-D(\w+)=(\S+)$', f)
            if m and m.group(1) in ID_FLAGS:
                v = int(m.group(2), 0)
                if out.get(m.group(1), v) != v: raise RuntimeError(f'{m.group(1)}: the builder\'s stages give it {out[m.group(1)]} and {v}')
                out[m.group(1)] = v
    return out


# ---- the install's banks -------------------------------------------------------------------------------------------
def compose(folder, rec, cue, recp, root, cue_tracks, write_file, say, progress=None):
    """FOLDER/banks: layout.txt (SF3PC-DISC 2), _disc/system.bin, files/<dir>/... -> the record's `banks` entry"""
    progress = progress or (lambda *a: None)
    r = json.load(open(recp, encoding='utf-8'))
    b = r['build']
    work = os.path.join(os.path.dirname(recp), b['banks_rel']) if b.get('banks_rel') else b['banks']   # (beside the image)
    if not os.path.isdir(work): work = b['banks'] if os.path.isabs(b['banks']) else os.path.join(os.path.dirname(recp), b['banks'])
    files_rec = b['files']
    s3 = rec['scenarios']['S3']['build']['files']
    s3_dir = os.path.join(folder, 'S3')
    fd = os.path.join(folder, rec['pipeline_outputs']['from_disc']['folder'])
    tracks = cue_tracks(cue)
    img = Image(tracks[0]['file'])
    ndata = tracks[0]['end']
    dirs, pvd = directories(img)
    film_end_s1 = 'FILM_END_S1' in r.get('switches', [])
    # the scene originals by their port names (the units' files), per scenario
    orig = {}
    for scen in ('S1', 'S2'):
        idx = json.load(open(os.path.join(fd, 'decomp_build', scen, 'originals', 'index.json'), encoding='utf-8'))
        orig[scen] = {os.path.basename(v['file']): x1 for x1, v in idx.items()}
    bdir = os.path.join(folder, 'banks')
    # every file once: its source -> a listing (directory path, record, its path on the image). The image keeps files with
    # the same bytes once (build_disc --dedupe), which the install follows, but a scenario's scene files are the
    # originals, which may differ where the builds were the same: each scene listing is its own original's
    def scene_of(key, name):
        e = files_rec.get(key)
        sc_ = e and e['stage'].split('/')[-1]
        return (sc_, orig[sc_][name]) if sc_ in ('S1', 'S2') and name in orig.get(sc_, {}) else None
    ext, src_of = {}, {}
    for path, d in dirs.items():
        for rr in d['recs'][2:]:
            if rr['flags'] & 2 or rr['lba'] >= ndata: continue
            key = (path + '/' if path else '') + rr['name']
            sk = ('scene',) + scene_of(key, rr['name']) if scene_of(key, rr['name']) else ('img', rr['lba'])
            src_of[(path, rr['off'])] = sk
            # (the listing the record names, if any, says what a shared extent is)
            if sk not in ext or (key in files_rec and ext[sk][2] not in files_rec): ext[sk] = (path, rr, key)
    out, units, blocks, stats = {}, [], [], {}
    back, code = relink_back(work), bank_code(work)

    def put(dpath, name, data):
        rel = 'files/' + (dpath or 'root') + '/' + name
        p = os.path.join(bdir, *rel.split('/'))
        if not (os.path.isfile(p) and os.path.getsize(p) == len(data) and sha1(open(p, 'rb').read()) == sha1(data)):
            write_file(p, data)
        return rel

    def count(k): stats[k] = stats.get(k, 0) + 1
    for n_, lba in enumerate(sorted(ext, key=lambda k: (ext[k][1]['lba'], k))):
        if n_ % 100 == 0: progress('banks:files', n_, len(ext), 'laying the installed files out')
        dpath, rr, key = ext[lba]
        name = rr['name']
        e = files_rec.get(key)
        m = CODE_NAME.match(name)
        src = unit = None
        if e and m and e.get('layout') in ('relinked', 'packed'):
            mod = m.group(1)
            base = open(os.path.join(s3_dir, mod + '.BIN'), 'rb').read()
            data = base
            if e.get('changed_after'):
                data = overlay(base, open(os.path.join(work, e['build']), 'rb').read(),
                               open(os.path.join(work, e['changed_after']), 'rb').read(),
                               code.get((dpath, mod), ()) if name != mod + '.BIN' else (), back, MODULE_BASE.get(mod, 0))
            if data == base and name == mod + '.BIN' and not dpath:
                src = '../S3/' + name; count('S3 module (its own bytes)')
            else:
                src = put(dpath, name, data); count('module with the bank step\'s data' if data != base else 'S3 module')
            unit = 's3_' + mod.lower()
        elif e and e['stage'].split('/')[-1] in ('S1', 'S2') and name in orig.get(e['stage'].split('/')[-1], {}):
            scen = e['stage'].split('/')[-1]
            x1 = orig[scen][name]
            d = scene_link(open(os.path.join(fd, 'decomp_build', scen, 'originals', x1), 'rb').read(), scen, root, film_end_s1)
            if scen == 'S1' and x1 == 'X1ENDING.BIN' and not film_end_s1:
                t = end_table_off(d, root)
                if not t: raise RuntimeError('S1 X1ENDING: no clip table')
                struct.pack_into('>I', d, t[0], 0xFFFFFFFF)
            src = put(dpath, name, bytes(d))
            unit = scen.lower() + 'sc_' + x1[:-4].lower()
            count(f'{scen} scene file (its original, linked data)')
        elif e and (e['stage'].startswith(('new/S3', 'new_opt/S3sw')) or e['stage'].startswith('effect') or e['layout'] == 'driver'):
            if name not in s3: raise RuntimeError(f'{key}: the builder built it for S3, but S3 has no {name}')
            src = '../S3/' + name; count('S3 file the builder compiled (its original)')
        else:
            data = img.read(rr['lba'], rr['size'])
            if not dpath and name in s3 and s3[name]['size'] == len(data) and s3[name]['sha1'] == sha1(data):
                src = '../S3/' + name; count('S3 file')
            else:
                src = put(dpath, name, data); count('the bank tools\' file')
                if e and e.get('map') and (e['stage'] == 'campsel' or 'bestiary' in e['stage']):
                    # (an overlay linked normally at 0x06078000: the Campaign select, a Bestiary) its data block, which the
                    # program's unit of the overlay names at a place of its own (units.py's block area)
                    syms = {s: int(a, 16) for a, t_, s in (ln.split() for ln in open(os.path.join(work, e['map']), encoding='utf-8')
                                                           if len(ln.split()) == 3)}
                    for s_, at in syms.items():
                        if s_.startswith('_') and s_.endswith('_block'):
                            end = min(v for v in syms.values() if v > at)
                            blocks.append((s_[1:], src, at - 0x06078000, end - at))
                    unit = 'ov_campsel' if e['stage'] == 'campsel' else 'ov_bestiary'
        out[lba] = dict(src=src, unit=unit, key=key)
    # the new places: the system sectors (the image's before its first file, the directories, the path tables), then each
    # file once in the image's order
    first = min(min(v[1]['lba'] for v in ext.values()), min(d['lba'] for d in dirs.values()))
    sysb = bytearray(img.read(0, first * 2048))
    nsys = first
    dir_at = {}
    for path in sorted(dirs, key=lambda p: (p.count('/'), p)):
        dir_at[path] = nsys
        nsys += (dirs[path]['size'] + 2047) // 2048
    pt_at = nsys
    names = sorted(dirs, key=lambda p: (p.count('/'), p))
    num = {p: k + 1 for k, p in enumerate(names)}
    def pt(le):
        t = b''
        for p in names:
            nm = b'\x00' if not p else p.split('/')[-1].encode()
            par = num[dirs[p]['parent']] if dirs[p]['parent'] is not None else 1
            t += bytes([len(nm), 0]) + struct.pack('<IH' if le else '>IH', dir_at[p], par) + nm + (b'\x00' if len(nm) & 1 else b'')
        return t
    ptl, ptm = pt(True), pt(False)
    npt = (len(ptl) + 2047) // 2048
    nsys += 2 * npt
    sysb += bytes((nsys - first) * 2048)
    lba_new, pos = {}, nsys
    for lba in sorted(out, key=lambda k: (ext[k][1]['lba'], k)):
        src = out[lba]['src']
        size = os.path.getsize(os.path.join(bdir, *src.split('/')))
        lba_new[lba] = (pos, size)
        out[lba].update(lba=pos, size=size)
        pos += (size + 2047) // 2048
    data_end = pos
    lay3 = open(os.path.join(s3_dir, 'layout.txt'), encoding='ascii').read().split('\n')
    aud = [ln.split() for ln in lay3 if ln.startswith('AUDIO ')]
    audio, a_pos = [], data_end
    for w in aud:
        t, l0, l1, p = int(w[1]), int(w[2]), int(w[3]), w[4]
        n = os.path.getsize(os.path.join(s3_dir, p)) // 2352
        audio.append((t, a_pos, a_pos + (l1 - l0), '../S3/' + p, l0, l1))
        a_pos += n
    t2 = tracks[1]['index1'] if len(tracks) > 1 else None   # (the image's audio track: CDDA2, its own entry)

    def new_place(sk, old_lba, old_size):
        if sk in lba_new: return lba_new[sk]
        if old_lba >= ndata and t2 is not None and audio: return audio[0][2] + (old_lba - t2), old_size
        raise RuntimeError(f'an entry at {old_lba} names no file the install keeps')
    for path, d in dirs.items():
        data = d['data']
        for k, rr in enumerate(d['recs']):
            if k == 0: nl, ns = dir_at[path], d['size']
            elif k == 1: nl, ns = (dir_at[d['parent']], dirs[d['parent']]['size']) if d['parent'] is not None else (dir_at[path], d['size'])
            elif rr['flags'] & 2:
                sub = (path + '/' if path else '') + rr['name']
                nl, ns = dir_at[sub], dirs[sub]['size']
            else:
                nl, ns = new_place(src_of.get((path, rr['off'])), rr['lba'], rr['size'])
            struct.pack_into('<I', data, rr['off'] + 2, nl); struct.pack_into('>I', data, rr['off'] + 6, nl)
            struct.pack_into('<I', data, rr['off'] + 10, ns); struct.pack_into('>I', data, rr['off'] + 14, ns)
        o = dir_at[path] * 2048
        sysb[o:o + len(data)] = data
    o = pt_at * 2048
    sysb[o:o + len(ptl)] = ptl
    sysb[o + npt * 2048:o + npt * 2048 + len(ptm)] = ptm
    pv = bytearray(sysb[16 * 2048:17 * 2048])
    struct.pack_into('<I', pv, 80, data_end); struct.pack_into('>I', pv, 84, data_end)
    struct.pack_into('<I', pv, 132, len(ptl)); struct.pack_into('>I', pv, 136, len(ptl))
    struct.pack_into('<I', pv, 140, pt_at); struct.pack_into('<I', pv, 144, 0)
    struct.pack_into('>I', pv, 148, pt_at + npt); struct.pack_into('>I', pv, 152, 0)
    struct.pack_into('<I', pv, 158, dir_at['']); struct.pack_into('>I', pv, 162, dir_at[''])
    struct.pack_into('<I', pv, 166, dirs['']['size']); struct.pack_into('>I', pv, 170, dirs['']['size'])
    sysb[16 * 2048:17 * 2048] = pv
    write_file(os.path.join(bdir, '_disc', 'system.bin'), bytes(sysb))
    # the record's ids and switches
    ids = stage_ids(r)
    sw = [s for s in r.get('switches', []) if s.split('=')[0] not in PC_FIXED]
    # (the switches the recipe itself turns on for every engine stage, beside the template's: SCENARIO_BANKS,
    # CAMPAIGN_SELECT, FILM_PICK)
    have = {s.split('=')[0] for s in r.get('switches', [])}
    for st in ('new_opt/relinked', 'new_opt/modules_high'):
        for f in b['stages'].get(st, {}).get('flags', []):
            m = re.match(r'-DOPT_(\w+)=(\S+)$', f)
            if m and m.group(1) not in have and m.group(1) not in PC_FIXED:
                have.add(m.group(1)); sw.append(m.group(1) if m.group(2) == '1' else f'{m.group(1)}={m.group(2)}')
    left = [s for s in r.get('switches', []) if s.split('=')[0] in PC_FIXED]
    write_file(os.path.join(bdir, 'switches.txt'), ('# the install\'s switches: the builder template\'s (' + r.get('template', '')
               + '), less those the generic program keeps compile-time: ' + (', '.join(left) or 'none') + '\n'
               + '\n'.join(sw) + '\n').encode())
    lines = ['SF3PC-DISC 2', '# An install\'s banks (SF3PC docs/INSTALL.md "The banks"): written by tools/installer/banks.py; '
             'the program reads it (p0/src/cdfile.cpp)',
             f'DATA 1 MODE1/2352 0 {data_end}', f'SYSTEM {nsys} _disc/system.bin']
    lines += [f'AUDIO {t} {n0} {n1} {p}' for t, n0, n1, p, l0, l1 in audio]
    lines.append(f'LEADOUT {a_pos}')
    lines += [f'ID {k} {v}' for k, v in sorted(ids.items())]
    lines.append('OPTS switches.txt')
    order = sorted(out, key=lambda k: out[k]['lba'])
    for lba in order:
        f = out[lba]
        lines.append(f'FILE {f["lba"]} {f["size"]} {f["src"]}')
    crc = {}
    for lba in order:
        f = out[lba]
        if not f['unit']: continue
        p = os.path.join(bdir, *f['src'].split('/'))
        if p not in crc: crc[p] = zlib.crc32(open(p, 'rb').read())
        lines.append(f'UNIT {f["unit"]} {f["lba"]} 0 {f["size"]} {crc[p]:08X}')
    for nm, src, off, size in blocks:
        lines.append(f'BLOCK {nm} {next(f["lba"] for f in out.values() if f["src"] == src)} {off} {size}')
    # S1's battle functions SF3X's port put in cartridge RAM, which S1's scene files name: where the bank step put them
    # (its X007 / X013 builds, which the install's modules carry at the same addresses: banks_build.py s1_functions.json)
    sf = os.path.join(work, 'bankfiles', 's1_functions.json')
    aliases = {int(k, 16): int(v) for k, v in json.load(open(sf, encoding='utf-8')).items()} if os.path.isfile(sf) else {}
    lines += [f'ALIAS {k:08X} {v:08X}' for k, v in sorted(aliases.items())]
    write_file(os.path.join(bdir, 'layout.txt'), ('\n'.join(lines) + '\n').encode())
    progress('banks:files', len(ext), len(ext), 'done')
    say(f'  banks: {len(dirs)} directories ({", ".join(p or "root" for p in names)}), {len(out)} files; '
        + ', '.join(f'{v} {k}' for k, v in sorted(stats.items())))
    say(f'  ids: {", ".join(f"{k} {v}" for k, v in sorted(ids.items()))}; {len(sw)} switches ({", ".join(left) or "none"} '
        f'compile-time here)')
    return dict(layout='banks/layout.txt', image=os.path.relpath(cue, folder).replace('\\', '/'),
                builder_record=os.path.relpath(recp, folder).replace('\\', '/'), template=r.get('template'),
                dirs={p or 'root': dict(entries=len(dirs[p]['recs']), lba=dir_at[p]) for p in names},
                banks={'0': 'root', '1': 'S1', '2': 'S2'}, ids=ids, switches=sw, switches_compile_time=left,
                files={f['key']: dict(src=f['src'], lba=f['lba'], size=f['size'], unit=f['unit']) for f in out.values()},
                stats=stats)
