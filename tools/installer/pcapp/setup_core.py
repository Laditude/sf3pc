"""Setup's own logic, without its window: the default folders, the disc search, the translation folder's report, the free
space, what an install folder holds, the arguments of sf3install.py's runs (install, saves import) and the lines those runs
print for a window (@json, @disc, @save, @saveproblem, @progress).

Moved here from gui/server.py (pcapp, phase 1): setup's window (gui/server.py) and pcapp's /api/pc/* routes call the same
functions. Every refusal is a RuntimeError with the wording's text (gui/text/wording.xlsx), which both answer as a 409.
"""
import os, re, sys, json, shutil

HERE = os.path.dirname(os.path.abspath(__file__))
INSTALLER = os.path.dirname(HERE)
if INSTALLER not in sys.path: sys.path.insert(0, INSTALLER)
import shared                       # (what the window and sf3install.py must agree on: the folder check, the default kind)
from .words import t

SF3INSTALL = os.path.join(INSTALLER, 'sf3install.py')
READY_SLOTS = ['S1', 'S2', 'S3']   # the scenarios the installer can install: S3 alone, or S1, S2 and S3 together (the scenario banks); the PD joins when it is in the banks
BANKS_SLOTS = ('S1', 'S2')         # ticking these runs the pipeline and the banks step (needs S3 too)
RECORD = 'sf3pc_install.json'      # (the install record sf3install.py writes into the folder)
# a plain line of an install's output that starts one of its steps (the window's "step")
STEP_RE = re.compile(r'^(identify|preflight|files:\w+|trv|pipeline:\w+|banks|record):$')


def default_saves():
    return os.path.join(os.environ.get('APPDATA') or os.path.expanduser('~'), 'SF3Sync', 'SF3PC', 'saves')


def default_install():
    """a per-user install's suggested folder"""
    return os.path.join(os.environ.get('LOCALAPPDATA') or os.path.expanduser('~'), 'SF3PC')


def default_portable(edition_name='Definitive Edition'):
    """a portable install's suggested folder: 'Shining Force III <EDITION_NAME>' next to the setup (a sibling of the folder
    the setup is unpacked in: the bundle's root, or tools/ in a checkout; the owner's choice, 28 Nov 2026, for the Definitive
    Edition; since Base on PC, 11 Dec 2026, the name of the edition chosen on the cards: 'Shining Force III Base Edition')"""
    root = os.path.dirname(INSTALLER)
    return os.path.join(os.path.dirname(root), 'Shining Force III ' + edition_name)


def program(arg=None):
    """the program setup installs and starts: ARG (--program), else SF3PC_PROGRAM, else beside the installer
    (shared.program_candidates), else sf3pc64 on PATH"""
    for c in shared.program_candidates(arg, INSTALLER):
        if c and os.path.isfile(c): return os.path.abspath(c)
    return shutil.which('sf3pc64')


def absdir(path):
    """a path as the page typed it, made absolute here: the engine runs in the installer's folder, not in this server's"""
    return os.path.abspath(os.path.expanduser(str(path or '').strip().strip('"')))


def find_cues(folder, depth=2):
    out = []
    base = os.path.abspath(folder)
    for root, dirs, files in os.walk(base):
        if root[len(base):].count(os.sep) >= depth: dirs[:] = []
        dirs.sort()
        out += [os.path.join(root, f) for f in sorted(files) if f.lower().endswith('.cue')]
    return out


def cues_of(body):
    """the images an identify run reads for the page's {file} or {folder}: the file (None when the typed path is not a
    file), else the .cue files two levels down the folder"""
    if body.get('file'):
        f = absdir(body['file'])
        return [f] if os.path.isfile(f) else None
    return find_cues(absdir(body['folder']))


# (26 Dec 2026, the owner's request: the R9 hotfix) the disc images a page takes: a .cue (in the folder with its track files) or
# an .iso. A typed path to another type (a track's .bin, an .img, a .chd) is refused at once, naming the .cue beside it that names
# it; a saved link to a .bin moves to that .cue, else the slot asks for a new file. sf3install's command line still takes a .bin
DISC_TYPES = ('.cue', '.iso')


def cue_file_names(cue):
    """the file names a .cue sheet's FILE lines give (quoted or not; the type word after them dropped), [] if unreadable"""
    try:
        with open(cue, 'rb') as f: text = f.read(1 << 16).decode('utf-8', 'replace')
    except OSError:
        return []
    out = []
    for ln in text.splitlines():
        ln = ln.strip()
        if ln[:5].upper() != 'FILE ': continue
        rest = ln[5:].strip()
        if rest.startswith('"') and '"' in rest[1:]: out.append(rest[1:rest.index('"', 1)])
        elif ' ' in rest: out.append(rest.rsplit(' ', 1)[0].strip())
        elif rest: out.append(rest)
    return out


def cue_names(cue, path):
    """the .cue CUE is in PATH's folder and one of its FILE lines names PATH's file"""
    if os.path.normcase(os.path.dirname(os.path.abspath(cue))) != os.path.normcase(os.path.dirname(os.path.abspath(path))): return False
    name = os.path.basename(path).lower()
    return any(os.path.basename(n.replace('\\', '/')).lower() == name for n in cue_file_names(cue))


def cue_naming(path):
    """the .cue in PATH's folder whose FILE lines name PATH's file (the first by name), '' if none"""
    folder = os.path.dirname(os.path.abspath(path))
    try: cues = sorted(f for f in os.listdir(folder) if f.lower().endswith('.cue'))
    except OSError: return ''
    return next((os.path.join(folder, c) for c in cues if cue_names(os.path.join(folder, c), path)), '')


def disc_refusal(path):
    """'' for a .cue or an .iso (or no path); else the plain message refusing PATH, naming the .cue beside it that names it"""
    if not str(path or '').strip(): return ''
    p = absdir(path)
    if os.path.splitext(p)[1].lower() in DISC_TYPES: return ''
    cue = cue_naming(p)
    if cue: return t('msg.disc_type_cue', name=os.path.basename(p), cue=os.path.basename(cue))
    return t('msg.disc_type', name=os.path.basename(p))


def saved_disc(path):
    """a saved disc link as a page takes it now: a .cue or an .iso as it is; another file: the .cue beside it that names it,
    else ''"""
    if not isinstance(path, str) or not path.strip(): return ''
    if os.path.splitext(path.strip().strip('"'))[1].lower() in DISC_TYPES: return path
    return cue_naming(absdir(path))


def refuse_disc_types(body):
    """a RuntimeError with the plain message for the first disc or linked image of BODY (an install's or an Update's) that is
    not a .cue or an .iso (pcapp's Install and Update; setup's page refuses one at once)"""
    for key in ('discs', 'linked'):
        for _slot, p in sorted((body.get(key) or {}).items()):
            why = disc_refusal(p)
            if why: raise RuntimeError(why)


def patch_folder(path):
    """the translation's Patches folder, as the builder's card reads it (SF3Sync discs.patch_folder): the folder itself or the
    one above it; its items are the folders holding a metadata.json. {state: ok|missing|wrong, path, items, found}"""
    p = os.path.normpath(os.path.expanduser((path or '').strip().strip('"')))
    r = dict(state='missing', path=p, items=0, found=os.path.isdir(p))
    if not path or not r['found']: return r
    if os.path.isdir(os.path.join(p, 'Patches')): p = r['path'] = os.path.join(p, 'Patches')
    r['items'] = sum(1 for d in os.listdir(p) if os.path.isfile(os.path.join(p, d, 'metadata.json')))
    r['state'] = 'ok' if r['items'] else 'wrong'
    return r


def free_space(path):
    p = os.path.abspath(path)
    while p and not os.path.exists(p):
        q = os.path.dirname(p)
        if q == p: break
        p = q
    return shutil.disk_usage(p).free, p


def space(path, check=False):
    """{free, on, problem}: the free space where PATH is (or would be), and (CHECK) why it can't be installed into"""
    where = absdir(path)
    free, on = free_space(where)
    parts = shared.problem_parts(where, os.path.isfile(os.path.join(where, RECORD))) if check else None
    return dict(free=free, on=on, problem=t(parts[0], **parts[1]) if parts else '')


def unfinished_steps(rec):
    """the steps an install record's last run left unfinished: those that failed or never ended, and the record itself when it is
    not done or a step ended after it. (17 Dec 2026, R8's Update check) an installer before R9 kept the record's "done" while an
    Update ran: the steps it was to redo were gone from the record and identify ended after the record, so an Update stopped
    before its first redone step (the program already copied) read as a complete install with its old data"""
    raw = {k: v or {} for k, v in (rec.get('steps') or {}).items() if k in shared.KNOWN_STEPS}
    out = [k for k, v in raw.items() if v.get('state') in ('failed', 'running')]
    if 'record' not in out:
        ended = (raw.get('record') or {}).get('ended')
        later = isinstance(ended, str) and any(isinstance(v.get('ended'), str) and v['ended'] > ended for k, v in raw.items() if k != 'record')
        if (raw.get('record') or {}).get('state') != 'done' or later: out.append('record')
    return out


def existing(folder):
    """what an install folder already holds, from its record: {found, kind, discs, linked, translation, steps, unfinished,
    missing}. unfinished: the steps that failed or never ended (a record whose last run stopped), so the window can offer
    "Carry on" instead of starting over; missing: the recorded disc images no longer where they were. running: another
    process holds the folder's run lock (an install is running there: no Carry on, nothing else started)"""
    if not (folder or '').strip().strip('"'): return dict(found=False)
    folder = absdir(folder)
    p = os.path.join(folder, RECORD)
    pid = shared.lock_holder(os.path.join(folder, shared.LOCK))
    if pid is not None: return dict(found=os.path.isfile(p), readable=True, running=True, pid=pid, unfinished=[], steps={})
    if not os.path.isfile(p): return dict(found=False)
    try:
        rec = shared.read_json(p)
        steps = {k: (v or {}).get('state') for k, v in (rec.get('steps') or {}).items() if k in shared.KNOWN_STEPS}
        unfinished = unfinished_steps(rec)
    except (OSError, ValueError, AttributeError):
        return dict(found=True, readable=False, unfinished=[], steps={})
    discs, linked = rec.get('discs') or {}, rec.get('linked') or {}
    tr = ((rec.get('sources') or {}).get('translation') or {}).get('path') or ''
    why = {k: (v or {}).get('why', '') for k, v in (rec.get('steps') or {}).items() if (v or {}).get('state') == 'failed'}
    return dict(found=True, readable=True, kind=shared.record_kind(rec), discs=discs, linked=linked, translation=tr, steps=steps,
                unfinished=unfinished, why=why, missing=[s for s, f in {**discs, **{'link ' + s: f for s, f in linked.items() if f not in discs.values()}}.items() if not os.path.isfile(f)],
                # (26 Dec 2026) the links as the page takes them now (saved_disc): a .bin moved to its .cue; one without: dropped
                page_discs={s: saved_disc(f) for s, f in discs.items()}, page_linked={s: saved_disc(f) for s, f in linked.items()},
                dropped={s: os.path.basename(f) for s, f in discs.items() if isinstance(f, str) and f.strip() and not saved_disc(f)})


def complete(folder):
    """FOLDER made absolute when it holds a complete install (its record found, nothing unfinished, no run going on), else a
    RuntimeError saying why (setup's "Open an install", pcapp's /api/pc/open-install)"""
    folder = absdir(folder)
    e = existing(folder)
    if not e.get('found'): raise RuntimeError(t('msg.launcher_no_install', folder=folder))
    if e.get('unfinished') or e.get('running'): raise RuntimeError(t('msg.launcher_not_ready'))
    return folder


def installed_folder(install=None, pointer=None):
    """the install the window opens the launcher for when it is started with no command: INSTALL (--install), else the
    default portable folder beside the setup, else the install pointer's folder (a per-user install); only one whose record
    says it is complete (existing: found, readable, nothing unfinished, no run going on). None: setup's wizard"""
    cands = [install] if install else [default_portable()]
    if not install:
        try:
            sys.path.insert(0, INSTALLER)
            import sf3install
            with open(sf3install.pointer_path(None if pointer in (None, 'none') else pointer), encoding='utf-8') as f:
                cands.append(json.load(f).get('install'))
        except (OSError, ValueError, AttributeError, ImportError, SystemExit):
            pass
    for c in cands:
        if not c: continue
        e = existing(c)
        if e.get('found') and e.get('readable') and not e.get('unfinished') and not e.get('running'): return absdir(c)
    return None


def forget_refused(folder):
    """(26 Dec 2026, the lead: A) setup's "Change the discs" after the builder's check refused a new install's discs: what
    those tries made in FOLDER (the record's refused_new.made: the record, logs, the pipeline's folder) is removed, so nothing of
    them is left there; anything else in the folder stays. Only for such a folder (that note, no step but identify, no files)
    with no install running there; else a RuntimeError. -> {removed: [names], log: the preflight log's text}"""
    folder = absdir(folder)
    try: rec = json.load(open(os.path.join(folder, RECORD), encoding='utf-8'))
    except (OSError, ValueError): rec = None
    ref = rec.get('refused_new') if isinstance(rec, dict) else None
    if not isinstance(ref, dict) or set(rec.get('steps') or {}) - {'identify'} or rec.get('files'):
        raise RuntimeError(t('msg.forget_not', folder=folder))
    pid = shared.lock_holder(os.path.join(folder, shared.LOCK))
    if pid is not None: raise RuntimeError(t('msg.running_here', folder=folder, pid=pid or '?'))
    names = [n for n in ref.get('made') or [] if isinstance(n, str) and n and n == os.path.basename(n) and n not in ('.', '..')]
    log = ''
    lp = os.path.join(folder, 'logs', 'preflight.log')
    if 'logs' in names and os.path.isfile(lp):
        with open(lp, encoding='utf-8', errors='replace') as f: log = f.read()[-200000:]
    removed = []
    for n in sorted(names, key=lambda n: n == RECORD):       # (the record last: a stop half-way leaves the note to try again)
        q = shared.long_path(os.path.join(folder, n))
        if os.path.isdir(q) and not os.path.islink(q): shutil.rmtree(q)
        elif os.path.lexists(q): os.remove(q)
        else: continue
        removed.append(n)
    return dict(removed=removed, log=log)


def install_args(body, exe, pointer=None):
    """sf3install.py's arguments for an install of the page's BODY: {folder, kind (portable | per-user), discs {slot: image},
    linked {slot: image}, translation, shortcut (setup: both places) or shortcuts [desktop, startmenu] (pcapp), pointer,
    no_default, set_default, import_saves [paths], saves, template (pcapp: the edition the banks are built from, ED1)}. EXE: the
    program (--program); POINTER: the pointer file when the body names none. A folder that can't be installed into, one where
    an install is running, or S1/S2 without all three scenarios: a RuntimeError with the wording's text"""
    folder = absdir(body['folder'])
    parts = shared.problem_parts(folder, os.path.isfile(os.path.join(folder, RECORD)))
    if parts: raise RuntimeError(t(parts[0], **parts[1]))
    pid = shared.lock_holder(os.path.join(folder, shared.LOCK))
    if pid is not None: raise RuntimeError(t('msg.running_here', folder=folder, pid=pid or '?'))
    discs = body.get('discs') or {}
    if any(s in discs for s in BANKS_SLOTS) and not all(s in discs for s in ('S1', 'S2', 'S3')):
        raise RuntimeError(t('msg.banks_need_all'))
    portable = body.get('kind', 'portable') != 'per-user'
    args = ['install', folder, '--progress'] + (['--portable'] if portable else ['--per-user'])
    if exe: args += ['--program', exe]
    places = [x for x in body.get('shortcuts') or [] if x in ('desktop', 'startmenu')]
    if portable and body.get('shortcut'): args += ['--shortcut', 'desktop,startmenu']       # (off unless ticked; the engine makes both)
    elif portable and places: args += ['--shortcut', ','.join(dict.fromkeys(places))]
    args += [x for s, p in discs.items() for x in ('--disc', f'{s}={absdir(p)}')]
    args += [x for s, p in (body.get('linked') or {}).items() for x in ('--linked', f'{s}={absdir(p)}')]   # (translation images: the pipeline's text input, never installed)
    if body.get('translation'): args += ['--translation', absdir(body['translation'])]      # (the patcher's Patches folder, optional: recorded with the install)
    if any(s in discs for s in BANKS_SLOTS): args += ['--pipeline']     # (the pipeline's steps and the banks step)
    ptr = absdir(body['pointer']) if body.get('pointer') else pointer
    if portable: pass                                             # (a portable install has no pointer)
    elif body.get('no_default'): args += ['--pointer', 'none']
    elif ptr: args += ['--pointer', ptr]
    if not portable and body.get('set_default'): args += ['--set-default']
    args += [x for p in body.get('import_saves') or [] for x in ('--import-saves', absdir(p))]
    if body.get('import_saves') and body.get('saves'): args += ['--saves', absdir(body['saves'])]
    if body.get('template'): args += ['--template', str(body['template'])]
    return args


def edition_problem(template, extra_dirs=()):
    """why this setup can't make the scenario banks of TEMPLATE, the edition an install is made for (ED1, 10 Dec 2026), as
    (kind: 'no_template' | 'no_layout', {placeholders}), or None when nothing says so before the install starts. Every setup is made for
    banks.TEMPLATE (the Definitive: bundle.py --record-layout records its banks' layout), which is never refused here. Another
    edition (the Base) needs (1) its template in the SF3Sync version setup installs from (SF3SYNC_ROOT: the bundle's
    sf3sync_src), and (2) a layout record of its banks among the bundle's (banks.layout_dirs, EXTRA_DIRS), since a player's
    computer has no SH-2 compiler for the normal build, unless the developer's normal build is allowed here and the compiler is
    found. The banks step's own check (banks.choose_build: the record of this exact switch list) still decides at its step"""
    import banks
    if not template or template == banks.TEMPLATE: return None
    root = os.environ.get('SF3SYNC_ROOT')
    if not root or not os.path.isfile(os.path.join(root, 'tools', 'builder', 'discs.py')): return None     # (the install says so)
    root = os.path.abspath(root)
    ids = set()
    for d, _dirs, files in os.walk(os.path.join(root, 'tools', 'builder', 'catalog', 'templates')):
        for f in files:
            if not f.endswith('.json'): continue
            try:
                with open(os.path.join(d, f), encoding='utf-8') as fh: ids.add(json.load(fh).get('id'))
            except (OSError, ValueError, AttributeError):
                pass
    export = os.path.basename(root.rstrip('\\/'))
    if template not in ids: return 'no_template', dict(export=export)
    sha = None                                  # (a bundle names its export's decomp/ SHA-1: the records are named by it)
    try:
        with open(os.path.join(root, 'sf3pc_bundle.json'), encoding='utf-8') as fh: sha = json.load(fh).get('decomp_sha1')
    except (OSError, ValueError, AttributeError):
        pass
    dirs = banks.layout_dirs(root, extra_dirs)
    for d in dirs:
        try: names = os.listdir(d)
        except OSError: continue
        if any(n.startswith(f'layout-{template}-') and n.endswith(('.json.gz', '.json')) and (not sha or n.split('.')[0].endswith('-' + sha[:12]))
               for n in names):
            return None
    if banks.ALLOW_NORMAL_BUILD and banks.toolchain(root): return None
    return 'no_layout', dict(export=export, folders=', '.join(dirs))


def saves_args(paths, saves, exe, action, replace=None, to=None):
    """sf3install.py's arguments for a saves import of PATHS into the folder SAVES: ACTION 'plan' (say what would be imported
    and which saves of the folder it meets) or 'import' (REPLACE: the names of the folder's saves to replace, the others kept)"""
    if not exe: raise RuntimeError(t('msg.no_program'))
    base = ['saves', 'import'] + [absdir(x) for x in paths] + ['--program', exe, '--saves', absdir(saves)]
    if to in ('internal', 'cartridge'): base += ['--to', to]
    if action == 'plan': return base + ['--plan']
    return base + (['--replace-names'] + list(replace) if replace else [])


def new_result(kind):
    """what a window keeps of one sf3install.py run's @-lines (take_line)"""
    return dict(kind=kind, step=None, progress=None, discs=[], saves=[], problems=[], facts={})


def take_line(r, line):
    """one line of an sf3install.py run into R (new_result): '@json {...}' values with any characters in them (pointer,
    log_file), '@disc', '@save', '@saveproblem' entries, '@progress STEP DONE TOTAL TEXT'. True when it is a line of the log
    (a plain line, which may also start a step; or an @-line that could not be read)"""
    try:
        if line.startswith('@json '): r['facts'].update(json.loads(line[6:]))
        elif line.startswith('@disc '): r['discs'].append(json.loads(line[6:]))
        elif line.startswith('@save '): r['saves'].append(json.loads(line[6:]))
        elif line.startswith('@saveproblem '): r['problems'].append(json.loads(line[13:]))
        elif line.startswith('@progress '):
            _, step, d, n, *text = line.split(None, 4)
            r['progress'] = dict(step=step, done=int(d), total=int(n), text=text[0] if text else '')
        else:
            m = STEP_RE.match(line)
            if m: r['step'] = m.group(1)
            return True
    except (ValueError, json.JSONDecodeError):
        return True
    return False
