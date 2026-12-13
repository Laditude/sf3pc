"""A launcher profile's own data (the launcher's phase 3; DECISIONS.md 9 Dec 2026, round 19, L2 (b): "the launcher makes that
data again for a profile that differs"): the files a profile's build-step mods change, in INSTALL/banks-<profile>/ beside
the install's banks/, with its own layout.txt that names every other file where the install has it (../banks/files/...,
../S3/...). The program opens that folder in place of banks/ (the launcher passes it; a direct start reads sf3pc.ini's
[run] banks).

What the launcher's phase 3 research found (9 Dec 2026; docs/INSTALL.md "A profile's own data"): of the build-step switches
(catalog.BUILD_STEP_SWITCHES), on a Definitive install
- FIX_MAP_ANIMS, FIX_SPRITES, JANE_PD_DATA and PD_PORTRAITS belong to Core items: every profile of the install's template
  has them as the install has them (the builder's plan keeps a locked item on; PD_PORTRAITS needs the Premium Disc), so
  they never differ;
- EFFECTS_FROM_C rebuilds EFFECT.BIN's code, which the PC never takes (the install's EFFECT.BIN is S3's own and the
  program's units are the effects' code: banks.compose), so the PC has no data for it (NO_PC_DATA);
- the Growth Randomizer (GROWTH_*) rewrites the class rows of X033, X031 and X046 after the module is compiled
  (SF3Sync tools/decomp/hybrid.py growth_pass). Setup's data-only build skips that pass and its compose carries only the
  bank step's own changes onto S3's modules, so the banks step can't make it at all; this module makes it directly: the
  builder's own pass (tools/builder/growth_randomizer.py apply_to_module, read only from the export) on every file of the
  install's layout whose unit is one of those modules (S3's, and S1's and S2's own builds of X033, which run S3's rows).
  Pure Python, about a second, a few hundred KB: no SH-2 compiler, no layout record, no pipeline/from_disc.

Phase 4 (the owner's L5 (a), "a later phase, renames per profile"): the names of the builder's Rename characters (the item
rename-characters, its setting "names": {character id: name}, kept in the profile's selection as the builder's Export Selection
keeps them). The builder's build writes them into one file, the root's room text X5DREAM.BIN (SF3Sync banks_build.rename_root:
string 0x13A + c, which X033's new game copies into each record), with tools/text/rename_names.py `apply` (read only from the
export). Setup's data-only build runs that step with no names, so the install's banks/files/root/X5DREAM.BIN is the bank the
names go into; this module writes it again with them. The file's size changes with the names (the bank's text is encoded
again), and every place that holds the size has it: the directory records at its place (the root's, and S1's and S2's, whose
directories list the same file) in the system sectors, and the entries of the bank files' baked tables (_BANK0/1/2.BIN,
p0/src/cdfile.cpp bank_guard). Those are the profile's own too (_disc/system.bin, files/root/_BANKn.BIN). The file keeps its
place while it fits the sectors the install gave it (21 sectors, 43,008 bytes, for the 42,568-byte bank of the release smoke
install). Past them (the owner's L5 (c), 9 Dec 2026: the PC no tighter than the builder) it moves past the data track's end:
the install's data track has no free sectors, so the profile's layout makes the track longer by the file's sectors (its DATA
line's end; the audio tracks after it and the lead-out as much later, which the program's TOC and the CD block follow), its
FILE line at the old end, and the directory records (place and size, both byte orders), the bank tables' entries ({fad, size})
and the volume's size in the primary volume descriptor say so; its old place is left as zeros. Only the X5 area's 64 KB
(rename_names.apply's own check, limit None as the builder's cartridge builds) refuses names: the PC loads the bank at the
same place in the game's memory.

12 Dec 2026: Rogan joins (ROGAN_JOINS) has class rows of its own too: SF3Sync's tools/data/rogan_curves.py copies other characters'
growth curves onto his (data/rogan_curves.csv) in the same three modules, after the growth pass as in the builder (hybrid.build:
growth_pass, then rogan_pass). His two lines are in every install (banks.TEXT_ALSO).

The Premium Disc's room text (the PD Standalone's, banks_build rename_root 'pd') would be a
second file here, the PD install's own X5DREAM, made the same way; there is no PD install yet.
"""
import os, re, sys, json, time, zlib, struct, shutil, hashlib, importlib.util

FOLDER = 'banks-'                  # INSTALL/banks-<profile id>
STAMP = 'sf3pc_profile_data.json'  # what a profile's folder was made from (make): its inputs, so a changed one is made again
GROWTH = ('GROWTH_RANDOMIZER', 'GROWTH_METHOD', 'GROWTH_LEVEL_CAP', 'GROWTH_PROMO_CAP', 'GROWTH_SCOPE')
# build-step switches whose files the PC never takes (banks.compose: EFFECT.BIN is S3's own, the program's units are the effects)
NO_PC_DATA = {'EFFECTS_FROM_C'}
# build-data switches whose files are only missing when the install was made without them (a profile with the mod off runs as well with them;
# SYNC_EMBLEM, 13 Dec 2026: the switch emblem's file and the PC's large pictures)
FILE_ONLY = {'BATTLE_PREP', 'RESISTANCE_ICONS', 'SYNC_EMBLEM'}
# switches whose files every install has in each form since 12 Dec 2026 (banks.item_text_table): only an older install is short of them
ITEM_TEXT = {'WEAPON_TEXT', 'RESISTANCE_ICONS'}
ROGAN = 'ROGAN_JOINS'
# the units whose module holds the class rows the Growth Randomizer rewrites, by the module's name in growth_randomizer.MODULES
GROWTH_UNITS = {'s3_x033': 'X033.BIN', 's3_x031': 'X031.BIN', 's3_x046': 'X046.BIN'}
SECONDS = 2                        # about how long make takes (measured: under a second on the release smoke install)
RENAME_ITEM = 'rename-characters'  # the builder's item (renames.ITEM) and its setting (renames.SETTING)
ROOM = 'X5DREAM.BIN'               # the root's room text (rename_names.BANK): the bank a new game takes the names from
BANK_NAME = re.compile(r'^_BANK\w*\.BIN$')     # the scenario bank files, whose baked tables name the files' places and sizes
# the export's files each part of the data is made with (the stamp's tool: a changed one makes the data again)
TOOLS = {'growth': ('tools/builder/growth_randomizer.py',), 'rogan': ('tools/data/rogan_curves.py', 'data/rogan_curves.csv'), 'names': ('tools/text/rename_names.py', 'tools/text/x5lib.py')}


def growth(switches):
    """the Growth Randomizer's values of a plan's SWITCHES ('NAME' or 'NAME=V'), as hybrid.growth_args reads them: {seed,
    method, level_cap, promo_cap, scope}, or None when it is off (no seed, or seed 0)"""
    v = {}
    for s in switches or []:
        n, _, x = s.partition('=')
        if n in GROWTH:
            try: v[n] = int(x or '1', 0)
            except ValueError: v[n] = 0
    if not v.get('GROWTH_RANDOMIZER'): return None
    return dict(seed=v['GROWTH_RANDOMIZER'], method=v.get('GROWTH_METHOD') or 1, level_cap=v.get('GROWTH_LEVEL_CAP') or 7,
                promo_cap=v.get('GROWTH_PROMO_CAP') or 15, scope=v.get('GROWTH_SCOPE') or 1)


def names_of(names):
    """a plan's names ({id: text}: the builder's renames.plan_names, {} when the item is off) as the stamp keeps them: ids as
    text in their order, empty names left out"""
    out = {}
    for k, v in (names or {}).items():
        try: i = int(k)
        except (TypeError, ValueError): continue
        if isinstance(v, str) and v.strip(' '): out[str(i)] = v.strip(' ')
    return dict(sorted(out.items(), key=lambda kv: int(kv[0])))


def need(switches, names=None):
    """what of a plan's SWITCHES and NAMES (Rename characters') needs a profile's own data: {growth: ..., rogan: 1, names: ...}
    (each only when set) or None (the install's banks as they are)"""
    g, n = growth(switches), names_of(names)
    out = dict(growth=g) if g else {}
    if any(s.partition('=')[0] == ROGAN and s.partition('=')[2] != '0' for s in switches or []): out['rogan'] = 1
    if n: out['names'] = n
    return out or None


def safe_id(pid):
    """a profile id that names one folder in the install and nothing beyond it (no separators, not . or ..)"""
    return isinstance(pid, str) and bool(pid) and pid not in ('.', '..') and not any(c in pid for c in '/\\:') and os.path.basename(pid) == pid


def folder(install, pid):
    if not safe_id(pid): raise ValueError(f'not a profile id: {pid!r}')
    return os.path.join(install, FOLDER + pid)


def read_layout(path):
    """(lines, files {lba: (size, src)}, units [(line index, unit, lba)]) of a layout.txt (SF3PC-DISC 2)"""
    lines = open(path, encoding='ascii').read().split('\n')
    if lines and lines[-1] == '': lines.pop()
    if not lines or not lines[0].startswith('SF3PC-DISC 2'): raise RuntimeError(f'{path}: not an install\'s banks layout (SF3PC-DISC 2)')
    files, units = {}, []
    for i, ln in enumerate(lines):
        w = ln.split()
        if not w: continue
        if w[0] == 'FILE' and len(w) >= 4: files[int(w[1])] = (int(w[2]), ' '.join(w[3:]))
        elif w[0] == 'UNIT' and len(w) == 6: units.append((i, w[1], int(w[2])))
    return lines, files, units


def tool_sha(root, nd=None):
    """the export's files the data ND needs is made with (TOOLS: growth_randomizer.py for the growth rows, rename_names.py and
    x5lib.py for the names; none: the growth's): the SHA-1 of their bytes in that order (the growth's alone: that file's own
    SHA-1, as phase 3 stamped it), or None"""
    parts = [k for k in TOOLS if k in (nd or {'growth': 1})]
    h = hashlib.sha1()
    try:
        for k in parts:
            for f in TOOLS[k]: h.update(open(os.path.join(root, *f.split('/')), 'rb').read())
    except OSError:
        return None
    return h.hexdigest()


def data_name(install, data_dir):
    """the launcher's data folder as a stamp names it: relative to the install when inside it (the install can be moved), else
    in full (the launcher reads either: launcher.py init)"""
    d = os.path.abspath(data_dir)
    try: r = os.path.relpath(d, os.path.abspath(install))
    except ValueError: return d
    return d if os.path.isabs(r) or r == os.pardir or r.startswith(os.pardir + os.sep) else r


def stamp_for(install, nd, root, data_dir):
    """the inputs of a profile's data: what it needs, the install's layout (setup may have made banks/ again) and the tool;
    the launcher's data folder it belongs to (data_name)"""
    try: lay = hashlib.sha1(open(os.path.join(install, 'banks', 'layout.txt'), 'rb').read()).hexdigest()
    except OSError: lay = None
    return {'format': 1, 'need': nd, 'install_layout': lay, 'tool': tool_sha(root, nd), 'data': data_name(install, data_dir)}


def made(install, pid):
    """the stamp of a profile's folder when it is whole (layout.txt and its stamp there), else None"""
    d = folder(install, pid)
    if not os.path.isfile(os.path.join(d, 'layout.txt')): return None
    try: return json.load(open(os.path.join(d, STAMP), encoding='utf-8'))
    except (OSError, ValueError): return None


def current(install, pid, nd, root, data_dir):
    """whether the profile's folder holds the data ND needs, made from this install and tool"""
    st = made(install, pid)
    want = stamp_for(install, nd, root, data_dir)
    return bool(st) and all(st.get(k) == want[k] for k in ('format', 'need', 'install_layout', 'tool'))


def estimate(install, nd=None):
    """(seconds, bytes) a profile's folder takes for ND (none: the growth rows): the files it holds of its own (the class rows'
    modules; for names the room text, the system sectors and the bank files) and its layout"""
    p = os.path.join(install, 'banks', 'layout.txt')
    try: lines, files, units = read_layout(p)
    except (OSError, RuntimeError): return SECONDS, 0
    srcs = {}
    if nd is None or nd.get('growth') or nd.get('rogan'):
        srcs.update({files[lba][1]: files[lba][0] for _, u, lba in units if u in GROWTH_UNITS and lba in files})
    if nd and nd.get('names'):
        srcs.update({src: size for size, src in files.values() if os.path.basename(src) == ROOM or BANK_NAME.match(os.path.basename(src))})
        sysl = next((ln.split() for ln in lines if ln.startswith('SYSTEM ')), None)
        if sysl and len(sysl) >= 3: srcs[sysl[2]] = int(sysl[1]) * 2048
    return SECONDS, sum(srcs.values()) + os.path.getsize(p) + 4096


def rename_module(root):
    """the export's tools/text/rename_names.py (the builder's names into a bank; it brings x5lib), read only: its folders are on
    sys.path only while it loads (it puts them there itself), and it is sys.modules' rename_names, so the builder's own
    `import rename_names` (renames.problems) finds this one"""
    p = os.path.abspath(os.path.join(root, 'tools', 'text', 'rename_names.py'))
    m = sys.modules.get('rename_names')
    if m is not None and os.path.normcase(os.path.abspath(getattr(m, '__file__', '') or '')) == os.path.normcase(p): return m
    saved = list(sys.path)
    sys.dont_write_bytecode = True
    spec = importlib.util.spec_from_file_location('rename_names', p)
    m = importlib.util.module_from_spec(spec)
    sys.modules['rename_names'] = m
    try:
        spec.loader.exec_module(m)
    except BaseException:
        sys.modules.pop('rename_names', None)
        raise
    finally:
        sys.path[:] = saved
    return m


class _System:
    """the install's system sectors read as an image's (banks.directories): every directory of the banks is in them"""
    def __init__(self, data): self.data = data

    def read(self, lba, size):
        if lba * 2048 + size > len(self.data): raise RuntimeError('a directory lies past the system sectors')
        return self.data[lba * 2048:lba * 2048 + size]


def room_text(install):
    """the room text the install's program loads at a new game: the root directory's X5DREAM.BIN in the install's banks
    (banks/_disc/system.bin, its FILE line in banks/layout.txt) -> dict(src: its path in the layout, lba, size, data, room: the
    bytes up to the next file's place or the data track's end, end: the data track's end (its sectors), system: (SYSTEM line's
    sectors, its path), sysb: the system sectors, dirs: banks.directories of them). None: the install has no banks (Scenario 3
    alone)"""
    import banks
    bdir = os.path.join(install, 'banks')
    if not os.path.isfile(os.path.join(bdir, 'layout.txt')): return None
    lines, files, units = read_layout(os.path.join(bdir, 'layout.txt'))
    sysl = next((ln.split() for ln in lines if ln.startswith('SYSTEM ')), None)
    datl = next((ln.split() for ln in lines if ln.startswith('DATA ')), None)
    if not sysl or len(sysl) < 3: raise RuntimeError('the install\'s banks/layout.txt has no SYSTEM line')
    sysb = open(os.path.join(bdir, *sysl[2].split('/')), 'rb').read()
    dirs, _pvd = banks.directories(_System(sysb))
    rec = next((r for r in dirs['']['recs'][2:] if r['name'] == ROOM and not r['flags'] & 2), None)
    if rec is None or rec['lba'] not in files: raise RuntimeError(f'the install\'s banks have no {ROOM} in their root directory')
    size, src = files[rec['lba']]
    data = open(os.path.join(bdir, *src.split('/')), 'rb').read()
    if len(data) != size or size != rec['size']:
        raise RuntimeError(f'{src}: {len(data)} bytes, the layout says {size} and the directory {rec["size"]} (the install is damaged)')
    if not datl or len(datl) < 5: raise RuntimeError('the install\'s banks/layout.txt has no DATA line')
    end = int(datl[4])
    nxt = min([lba for lba in files if lba > rec['lba']] + [end])
    return dict(src=src, lba=rec['lba'], size=size, data=data, room=(nxt - rec['lba']) * 2048, end=end,
                system=(int(sysl[1]), sysl[2]), sysb=sysb, dirs=dirs)


class NoRoom(RuntimeError):
    """the names make the room text larger than the X5 area of the game's memory it is loaded into (64 KB): .size, .room (bytes)"""
    def __init__(self, size, room):
        super().__init__(f'{ROOM} with the names is {size} bytes; the X5 area holds {room}')
        self.size, self.room = size, room


X5_PAST = re.compile(r' is (\d+) bytes with the names, past the X5 area \((\d+)\)')    # (rename_names.apply's words for it)


def with_names(install, names, root, rt=None):
    """the room text with NAMES ({id: text}) written by the builder's rename_names.apply -> (new bytes, the report lines, RT:
    room_text's). A name the bank's font or the windows can't take: RuntimeError (the builder's words for it); a bank past the
    X5 area's 64 KB: NoRoom (a bank past its place in the install moves: names_part)"""
    rt = rt or room_text(install)
    if rt is None: raise RuntimeError('the install has no banks to hold the names (Scenario 3 alone)')
    rn = rename_module(root)
    try:
        new, rep = rn.apply(rt['data'], {int(k): v for k, v in (names or {}).items()}, None)
    except SystemExit as e:                       # (apply stops the way a build does: its own words)
        why = str(e.code if e.code is not None else e)
        m = X5_PAST.search(why)
        if m: raise NoRoom(int(m.group(1)), int(m.group(2)))
        raise RuntimeError(why)
    return bytes(new), rep, rt


PVD_SPACE = 16 * 2048 + 80             # the primary volume descriptor's volume space size (both byte orders: +80, +84)


def names_part(install, bdir, files, names, root, say):
    """the files a profile's names change -> ({install src: (the profile's path, bytes)}, the system sectors or None, the move or
    None). The room text's directory records (every directory listing its place: the root's, S1's, S2's) and the bank files'
    table entries for it get its new size; nothing when the names leave the bank as it is. A bank past its place in the install
    moves past the data track's end (the owner's L5 (c)): the move {lba: its place, to: the old end, shift: its sectors, by which
    the data track's end, the audio tracks and the lead-out come later (make)}, and the records, the tables and the volume's size
    say its new place"""
    import banks
    new, rep, rt = with_names(install, names, root)
    for x in rep: say(f'  {own_name(rt["src"])}: {x}')
    if new == rt['data']: return {}, None, None
    lba, old, n = rt['lba'], rt['size'], len(new)
    own = {rt['src']: (own_name(rt['src']), new)}
    if n == old:                                 # (the same size: the directories and the bank tables stay the install's)
        say(f'  {ROOM}: {n} bytes, as before: the directory records and the bank tables are the install\'s')
        return own, None, None
    move, to = None, lba
    if n > rt['room']:
        to = rt['end']
        move = dict(lba=lba, to=to, shift=(n + 2047) // 2048, end=rt['end'])
    sysb, recs = bytearray(rt['sysb']), 0
    for path, d in rt['dirs'].items():
        for r in d['recs'][2:]:
            if r['lba'] == lba and not r['flags'] & 2:
                at = d['lba'] * 2048 + r['off']
                struct.pack_into('<I', sysb, at + 2, to)
                struct.pack_into('>I', sysb, at + 6, to)
                struct.pack_into('<I', sysb, at + 10, n)
                struct.pack_into('>I', sysb, at + 14, n)
                recs += 1
    if move and len(sysb) >= PVD_SPACE + 8 and struct.unpack_from('<I', sysb, PVD_SPACE)[0] == rt['end']:
        struct.pack_into('<I', sysb, PVD_SPACE, rt['end'] + move['shift'])
        struct.pack_into('>I', sysb, PVD_SPACE + 4, rt['end'] + move['shift'])
    tabs = []
    for flba, (size, src) in sorted(files.items()):
        if not BANK_NAME.match(os.path.basename(src)): continue
        data = bytearray(open(os.path.join(bdir, *src.split('/')), 'rb').read())
        t = banks.dir_table(data)
        if not t: continue
        at, cnt = t
        hit = [i for i in range(cnt) if struct.unpack_from('>II', data, at + 12 * i) == (lba + 150, old)]
        for i in hit: struct.pack_into('>II', data, at + 12 * i, to + 150, n)
        if hit:
            own[src] = (own_name(src), bytes(data))
            tabs.append(os.path.basename(src))
    where = (f'past its place ({rt["room"]} bytes): moved from {lba} to the data track\'s end, {to}, which comes {move["shift"]} '
             'sectors later, with the audio tracks; its place and size' if move else f'at its place ({rt["room"]} bytes); its size')
    say(f'  {ROOM}: {old} -> {n} bytes {where} in {recs} directory records and the tables of {", ".join(tabs) or "no bank file"}')
    return own, bytes(sysb), move


def growth_module(root):
    """the export's tools/builder/growth_randomizer.py, read only (no bytecode written)"""
    spec = importlib.util.spec_from_file_location('sf3sync_growth_randomizer', os.path.join(root, 'tools', 'builder', 'growth_randomizer.py'))
    m = importlib.util.module_from_spec(spec)
    sys.dont_write_bytecode = True
    spec.loader.exec_module(m)
    return m


def rogan_module(root):
    """the export's tools/data/rogan_curves.py, read only (it finds data/rogan_curves.csv beside itself)"""
    spec = importlib.util.spec_from_file_location('sf3sync_rogan_curves', os.path.join(root, 'tools', 'data', 'rogan_curves.py'))
    m = importlib.util.module_from_spec(spec)
    sys.dont_write_bytecode = True
    spec.loader.exec_module(m)
    return m


def own_name(src):
    """the profile's own path for a file the install's layout names SRC (../S3/X033.BIN -> files/S3/X033.BIN; files/S1/... as it is)"""
    if src.startswith('../'): return 'files/' + src[3:]
    return src


def make(install, pid, nd, root, data_dir, say=print):
    """INSTALL/banks-<PID>: the install's layout with the files ND changes as the profile's own; every other file named where the
    install has it. Written into banks-<PID>.part and renamed when whole. -> {folder, files, bytes, seconds}"""
    t0 = time.time()
    bdir = os.path.join(install, 'banks')
    lines, files, units = read_layout(os.path.join(bdir, 'layout.txt'))
    d = folder(install, pid)
    part = d + '.part'
    if os.path.isdir(part): shutil.rmtree(part)
    os.makedirs(part)
    own, sysb, move = {}, None, None                 # (install src -> (the profile's path, its bytes); the own system sectors;
                                                     #  the room text's move past the data track's end: names_part)
    try:
        g = nd.get('growth')
        if g:
            gr = growth_module(root)
            for _, unit, lba in units:
                name = GROWTH_UNITS.get(unit)
                if not name or lba not in files: continue
                size, src = files[lba]
                if src in own: continue
                data = bytearray(open(os.path.join(bdir, *src.split('/')), 'rb').read())
                rep = gr.apply_to_module(name, data, g['seed'], g['method'], g['level_cap'], g['promo_cap'], scope=g['scope'])
                if rep is None:
                    raise RuntimeError(f'{src}: no class rows at {name}\'s place: the Growth Randomizer can\'t be applied to this install')
                own[src] = (own_name(src), bytes(data))
                say(f'  {own_name(src)}: Growth Randomizer, seed {g["seed"]}: {rep.get("curves")} curves, {rep.get("promos")} promotion rows')
        if nd.get('rogan'):                      # (after the growth rows, as the builder: his curves are copies of others')
            rc, seen = rogan_module(root), set()
            for _, unit, lba in units:
                name = GROWTH_UNITS.get(unit)
                if not name or lba not in files or files[lba][1] in seen: continue
                src = files[lba][1]
                seen.add(src)
                data = bytearray(own[src][1] if src in own else open(os.path.join(bdir, *src.split('/')), 'rb').read())
                was = bytes(data)
                try: line = rc.module(name, data)
                except SystemExit as e: raise RuntimeError(f'Rogan joins: {e}')     # (it stops the way a build does)
                if bytes(data) == was: raise RuntimeError(f'{src}: Rogan\'s curves can\'t be written in this install ({line})')
                own[src] = (own_name(src), bytes(data))
                say(f'  {own_name(src)}: {line}')
        if nd.get('names'):
            nown, sysb, move = names_part(install, bdir, files, nd['names'], root, say)
            own.update(nown)
    except BaseException:
        shutil.rmtree(part, ignore_errors=True)
        raise
    nbytes = 0
    for rel, data in own.values():
        p = os.path.join(part, *rel.split('/'))
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, 'wb') as f: f.write(data)
        nbytes += len(data)
    if sysb is not None:
        os.makedirs(os.path.join(part, '_disc'), exist_ok=True)
        with open(os.path.join(part, '_disc', 'system.bin'), 'wb') as f: f.write(sysb)
        nbytes += len(sysb)
    by_lba = {lba: own[src] for lba, (size, src) in files.items() if src in own}
    k = move['shift'] if move else 0                # (the sectors the data track grows by: the moved room text's)
    at = lambda x: move['to'] if move and x == move['lba'] else x
    out, moved = [], None
    for ln in lines:
        w = ln.split()
        if w and w[0] == 'FILE' and len(w) >= 4:
            src = ' '.join(w[3:])
            # (the size by what the profile's file changes: the room text's with the names; a module's stays the layout's)
            size = int(w[2]) + (len(own[src][1]) - os.path.getsize(os.path.join(bdir, *src.split('/'))) if src in own else 0)
            src = own[src][0] if src in own else src if src.startswith('../') else '../banks/' + src
            ln = f'FILE {at(int(w[1]))} {size} {src}'
            if move and int(w[1]) == move['lba']:
                moved = ln                          # (its line goes after the last file's: the layout's files in their order)
                continue
        elif w and w[0] == 'DATA' and len(w) >= 5 and move:
            ln = f'DATA {w[1]} {w[2]} {w[3]} {int(w[4]) + k}'          # (the room text past the old end: the track that much longer)
        elif w and w[0] == 'AUDIO' and len(w) >= 5 and move:
            ln = f'AUDIO {w[1]} {int(w[2]) + k} {int(w[3]) + k} {" ".join(w[4:])}'     # (each audio track that much later)
        elif w and w[0] == 'LEADOUT' and len(w) >= 2 and move:
            ln = f'LEADOUT {int(w[1]) + k}'
        elif w and w[0] == 'BLOCK' and len(w) == 5 and move and int(w[2]) == move['lba']:
            ln = f'BLOCK {w[1]} {move["to"]} {w[3]} {w[4]}'
        elif w and w[0] in ('SYSTEM',) and len(w) >= 3 and sysb is not None:
            ln = f'SYSTEM {w[1]} _disc/system.bin'          # (the profile's own: the room text's size in its directory records)
        elif w and w[0] in ('SYSTEM',) and len(w) >= 3 and not w[2].startswith('../'):
            ln = f'{w[0]} {w[1]} ../banks/{" ".join(w[2:])}'
        elif w and w[0] == 'OPTS' and len(w) >= 2 and not w[1].startswith('../'):
            ln = f'OPTS ../banks/{" ".join(w[1:])}'          # (the install's own switches: the launcher's file is applied over them)
        elif w and w[0] == 'UNIT' and len(w) == 6 and int(w[2]) in by_lba:
            o, n = int(w[3]), int(w[4])
            ln = f'UNIT {w[1]} {at(int(w[2]))} {w[3]} {w[4]} {zlib.crc32(by_lba[int(w[2])][1][o:o + n]):08X}'
        elif ln.startswith('# An install\'s banks'):
            ln = (f'# A launcher profile\'s own data ({FOLDER}{pid}): written by tools/installer/profdata.py from the install\'s '
                  'banks/layout.txt; the program reads it (p0/src/cdfile.cpp)')
        out.append(ln)
    if moved:
        last = max((i for i, x in enumerate(out) if x.startswith('FILE ')), default=len(out) - 1)
        out.insert(last + 1, moved)
    with open(os.path.join(part, 'layout.txt'), 'w', encoding='ascii', newline='\n') as f: f.write('\n'.join(out) + '\n')
    st = dict(stamp_for(install, nd, root, data_dir), profile=pid,
              files=sorted([r for r, _ in own.values()] + (['_disc/system.bin'] if sysb is not None else [])), bytes=nbytes,
              made=time.strftime('%Y-%m-%dT%H:%M:%S'))
    with open(os.path.join(part, STAMP), 'w', encoding='utf-8', newline='\n') as f: json.dump(st, f, indent=1)
    remove(install, pid, part=False)
    os.replace(part, d)
    return {'folder': d, 'files': len(own) + (sysb is not None), 'bytes': nbytes + os.path.getsize(os.path.join(d, 'layout.txt')),
            'seconds': round(time.time() - t0, 1)}


def remove(install, pid, part=True):
    """a profile's folder (and an unfinished banks-<pid>.part, PART), only when it is one this module made (its stamp there):
    the install's own folders are never touched"""
    d, gone = folder(install, pid), False
    for x in (d, d + '.part') if part else (d,):
        if os.path.isdir(x) and (os.path.isfile(os.path.join(x, STAMP)) or x.endswith('.part')) and not os.path.islink(x):
            shutil.rmtree(x)
            gone = True
    return gone


def folders(install):
    """{profile id: stamp} of the profile folders in the install (banks-<id> with this module's stamp)"""
    out = {}
    try: names = os.listdir(install)
    except OSError: return out
    for n in names:
        if n.startswith(FOLDER) and not n.endswith('.part'):
            st = made(install, n[len(FOLDER):])
            if st: out[n[len(FOLDER):]] = st
    return out
