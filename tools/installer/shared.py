"""What the installer (sf3install.py) and its window (gui/server.py) must agree on, in one place (no dependencies).

- folder_problem / problem_parts: whether a folder may be installed into (the install deletes and rewrites files in it);
- record_kind / DEFAULT_KIND: the kind (portable or per-user) of an install record, the one default for a record
  from before portable installs, read by both;
- KNOWN_STEPS: the step names a record may hold;
- the run lock (FileLock, install_lock, lock_holder): one install at a time in a folder;
- program_candidates: where the program (sf3pc64.exe) is looked for;
- replace_retry / read_json: the install record's writes and reads (and the window's own files'): a replace Windows refuses for
  a moment is tried again, and a reader holds the file only while it reads its bytes.
"""
import os, time

DEFAULT_KIND = 'per-user'      # a record with no `kind` is from before portable installs: the per-user layout
KNOWN_STEPS = ('identify', 'files:S1', 'files:S2', 'files:S3', 'files:PD', 'trv', 'wcdata', 'pipeline:ports', 'pipeline:pd', 'banks', 'fontpack', 'record')
LOCK = 'sf3pc_install.lock'    # in the install folder, held by the process that runs an install there
MAX_FOLDER = 150               # the longest install folder (characters; 150 is what was tested). The builder's deepest file is about 133
                               # characters below it, so a folder over SHORT_FOLDER is worked on in its extended-length form (long_path)
SHORT_FOLDER = 100             # up to here the plain path is used, as it always was (the deepest file is then under Windows' 260)

# what a folder may hold with no install record and still be an install folder: left by an install that stopped before
# its record was saved, or the player's own files of the program (never a folder of anything else)
OURS = ('sf3pc_install.json.part', LOCK, 'portable.txt', 'sf3pc64.exe', 'sdl3.dll', 'sf3pc.ini', 'input.ini', 'input.default.ini',
        'saves', 'screenshots', 'logs', 'pipeline')

# the refusals in English, for the command line; the window says the same from its own wording (gui/text/wording.xlsx: msg.folder_*)
PROBLEM_TEXT = {
    'msg.folder_is_drive': '{folder} is a whole drive: choose a folder of its own for the install (for example {example})',
    'msg.folder_not_empty': '{folder} already holds other files ({others}) and no SF3PC install: choose an empty folder or a new one, '
                            'so nothing of yours is mixed with the install or removed by it',
    'msg.folder_too_long': '{folder} is too long a path ({n} characters; at most {max}): the install makes folders and files many levels '
                           'below it, and the installer is tested to this length. Choose a shorter folder, for example {example}',
    'msg.running_here': 'An install is running in {folder} (process {pid}). Wait for it to end, or close it, then try again.',
}


EXT = '\\\\?\\'                  # the extended-length prefix: \\?\
EXT_UNC = EXT + 'UNC\\'


def long_path(p):
    """P as an extended-length path (\\\\?\\C:\\... or \\\\?\\UNC\\...) on Windows: made absolute and normalised first (the
    prefix switches Windows' own parsing off: no `..`, `/` or relative parts after it), and without Windows' 260-character
    limit. Any other system, or a path that has the prefix already: the absolute path."""
    p = os.path.abspath(p)
    if os.name != 'nt' or p.startswith(EXT): return p
    if p.startswith('\\\\'): return EXT_UNC + p[2:]
    return EXT + p


def plain_path(p):
    """P without the extended-length prefix (for what people and the program read: the pointer, messages, shortcuts)"""
    if p.startswith(EXT_UNC): return '\\\\' + p[len(EXT_UNC):]
    if p.startswith(EXT): return p[len(EXT):]
    return p


_join = [None]


def extended_join_on():
    """Under an extended-length path Windows does not turn `/` into `\\` (a name like `_disc/track02.bin` or a record's
    `banks/S1/X.BIN` joined on with os.path.join was fine in a plain path and is "Invalid argument" after the prefix). The
    installer is a process of its own, so os.path.join here also normalises the separators of a result that starts with the
    prefix (the SF3Sync modules it imports use the same function); every other path is joined as before. Idempotent."""
    if _join[0] is not None: return
    _join[0] = orig = os.path.join

    def join(*a, **k):
        r = orig(*a, **k)
        return r.replace('/', '\\') if r.startswith(EXT) else r
    os.path.join = join


def work_folder(p):
    """the install folder as the installer works on it: its plain absolute path, or its extended-length form when it is longer
    than SHORT_FOLDER (every path made below it then carries the prefix)"""
    p = os.path.abspath(plain_path(p))
    if len(p) <= SHORT_FOLDER: return p
    extended_join_on()
    return long_path(p)


def record_kind(rec):
    """'portable' or 'per-user': the record's kind, DEFAULT_KIND when it has none"""
    return (rec or {}).get('kind') or DEFAULT_KIND


def is_drive_root(folder):
    drive, rest = os.path.splitdrive(os.path.abspath(folder))
    return rest.strip('\\/') == ''


def problem_parts(folder, has_record):
    """None when FOLDER may be installed into, else (wording key, {placeholders}): a drive root (the install would hash and
    write into the whole drive), a path too long for the builder's deep folders, or a folder that holds other things and no
    install record (the install would mix its files with them, and its clean-ups would not know what is whose)"""
    folder = os.path.abspath(plain_path(folder))
    if is_drive_root(folder):
        return 'msg.folder_is_drive', dict(folder=folder, example=os.path.join(folder, 'Shining Force III'))
    if len(folder) > MAX_FOLDER:
        return 'msg.folder_too_long', dict(folder=folder, n=len(folder), max=MAX_FOLDER,
                                           example=os.path.join(os.path.splitdrive(folder)[0] + os.sep, 'Shining Force III'))
    if has_record or not os.path.isdir(folder): return None
    other = [n for n in sorted(os.listdir(folder)) if n.lower() not in OURS]
    if other:
        return 'msg.folder_not_empty', dict(folder=folder, others=', '.join(other[:4]) + (', ...' if len(other) > 4 else ''))
    return None


def folder_problem(folder, has_record):
    """problem_parts as one English sentence (the command line's), None when the folder is fine"""
    p = problem_parts(folder, has_record)
    return PROBLEM_TEXT[p[0]].format(**p[1]) if p else None


def program_candidates(arg=None, here=None):
    """the places the PC program is looked for, in order: ARG (--program), SF3PC_PROGRAM, then sf3pc64.exe in the installer's
    folder, the folder above it and the one above that (a bundle's root, a checkout's)"""
    here = here or os.path.dirname(os.path.abspath(__file__))
    return [arg, os.environ.get('SF3PC_PROGRAM')] + [os.path.join(d, 'sf3pc64.exe') for d in (here, os.path.dirname(here), os.path.dirname(os.path.dirname(here)))]


# ---- the run lock -------------------------------------------------------------------------------------------------
# One byte of the lock file, far beyond its text (a byte another process locks can't be read by it, and the text, the holder's
# process number, must stay readable), is locked for as long as the process lives: the system lets go when it ends, however
# it ends, so a lock left by a process that is gone is simply free ("stale") and the next run takes it over.
LOCK_AT = 1 << 16


class Busy(Exception):
    def __init__(self, pid): self.pid = pid


def _lock_fd(fd):
    """lock the lock byte of FD without waiting: False when another handle holds it"""
    os.lseek(fd, LOCK_AT, 0)
    try:
        import msvcrt
        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
    except ImportError:
        import fcntl
        try: fcntl.lockf(fd, fcntl.LOCK_EX | fcntl.LOCK_NB, 1, LOCK_AT)
        except OSError: return False
    except OSError:
        return False
    return True


def _unlock_fd(fd):
    try:
        os.lseek(fd, LOCK_AT, 0)
        try:
            import msvcrt
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        except ImportError:
            import fcntl
            fcntl.lockf(fd, fcntl.LOCK_UN, 1, LOCK_AT)
    except OSError:
        pass


def _pid_in(path):
    try:
        with open(path, 'rb') as f:
            return int(f.read(16).strip() or 0) or None
    except (OSError, ValueError):
        return None


class FileLock:
    """an exclusive lock on PATH for this process (acquire raises Busy(pid of the holder) when another holds it)"""
    def __init__(self, path):
        self.path, self.fd = path, None

    def acquire(self):
        os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
        fd = os.open(self.path, os.O_RDWR | os.O_CREAT | getattr(os, 'O_BINARY', 0))
        if not _lock_fd(fd):
            os.close(fd)
            raise Busy(_pid_in(self.path))
        self.fd = fd
        os.lseek(fd, 0, 0)
        os.write(fd, f'{os.getpid():>10}\n'.encode())        # (fixed width: it overwrites whatever a stale holder left)
        return self

    def release(self):
        if self.fd is None: return
        _unlock_fd(self.fd)
        os.close(self.fd)
        self.fd = None
        try: os.remove(self.path)
        except OSError: pass                                  # (another run has just taken it: leave the file to it)

    def __enter__(self): return self.acquire()

    def __exit__(self, *a): self.release()


def lock_holder(path):
    """the process number (or 0 when it can't be read) of whoever holds the lock at PATH, None when it is free or missing.
    A lock file whose holder is gone is free: nothing is shown for it"""
    if not os.path.isfile(path): return None
    try:
        fd = os.open(path, os.O_RDWR | getattr(os, 'O_BINARY', 0))
    except OSError:
        return 0
    try:
        if _lock_fd(fd):
            _unlock_fd(fd)
            return None
        return _pid_in(path) or 0
    finally:
        os.close(fd)


_HELD = {}


class install_lock:
    """the run lock of an install folder, for the length of a run. Held again by the same process (upgrade runs install) it is
    kept, not taken twice. Raises Busy when another process holds it"""
    def __init__(self, folder):
        self.key = os.path.normcase(os.path.abspath(folder))
        self.path = os.path.join(os.path.abspath(folder), LOCK)
        self.mine = None

    def __enter__(self):
        if self.key in _HELD:
            _HELD[self.key][1] += 1
        else:
            _HELD[self.key] = [FileLock(self.path).acquire(), 1]
        return self

    def __exit__(self, *a):
        h = _HELD[self.key]
        h[1] -= 1
        if h[1] == 0:
            del _HELD[self.key]
            h[0].release()


def clean_stale_scratch(folder, prefix):
    """remove the scratch folders PREFIX* a killed run left in FOLDER (each holds a lock file its run keeps for as long as it
    lives, so one that is still in use is left alone). -> the names removed"""
    import shutil
    gone = []
    try: names = sorted(os.listdir(folder))
    except OSError: return gone
    for n in names:
        d = os.path.join(folder, n)
        if not (n.startswith(prefix) and os.path.isdir(d)): continue
        if lock_holder(os.path.join(d, LOCK)) is not None: continue
        shutil.rmtree(d, ignore_errors=True)
        if not os.path.isdir(d): gone.append(n)
    return gone


def replace_retry(src, dst, tries=10, wait=0.5):
    """os.replace, tried again for a few seconds when Windows refuses it (PermissionError, "Access is denied"): a file just
    written can be held for a moment by another program, a virus scanner or the search indexer (seen 9 Dec 2026 on a
    from_disc folder that renamed fine by hand a minute later; code review rev3 P7). Windows does not replace a file that
    another process has open without delete sharing, and Python's open() opens a file that way. 23 Dec 2026, the owner's
    R8 -> R9 Update: the install record's second save in identify, a second after the first, was refused (WinError 5) and the
    Update stopped; the window's page reads the record while it polls (pcapp/core.py record(): 5 MB, parsed with the file
    open), and a virus scanner reads a new file"""
    for k in range(tries):
        try:
            return os.replace(src, dst)
        except PermissionError:
            if k == tries - 1: raise
            time.sleep(wait)


def read_json(path):
    """a JSON file (the install record, the window's own files) read whole and closed, then parsed: the file is open only while
    its bytes are read, not while a 5 MB record is parsed, so a save (replace_retry) meets it open as briefly as can be"""
    import json
    with open(path, 'rb') as f: data = f.read()
    return json.loads(data.decode('utf-8'))
