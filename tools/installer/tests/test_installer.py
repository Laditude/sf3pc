"""Checks for the installer's data-safety and correctness findings (the review of 29 Nov 2026, findings 1-7, 11, 13, 15, 16, 17).

    python -I tools/installer/tests/test_installer.py [--installer DIR] [--only N ...]

--installer DIR is the tools/installer folder to test (default: the one this file is in), so the same file shows each finding
on an older tree (FAIL: the bug) and on a fixed one (PASS). No disc data, no real install, nothing outside a scratch folder
under the system's temp folder: the disc reading and the steps' files are stand-ins (the way the review's harness did it),
the program's save import is a function that writes a save file.  Exit code: the number of FAILs.
"""
import os, sys, io, json, shutil, errno, struct, tempfile, argparse, threading, subprocess, contextlib, importlib, time

HERE = os.path.dirname(os.path.abspath(__file__))
SCRATCH = tempfile.mkdtemp(prefix='sf3pc_installer_test_')
_SF3 = r'P:\Projects\Modding - SF3 Project\SF3Sync\sf3sync'
if os.path.isdir(_SF3): os.environ.setdefault('SF3SYNC_ROOT', _SF3)
RESULTS, LOADED, COUNT = [], [], {}
CONTENT = {}                                   # slot -> the content hash the stand-in identify reports (a test changes it)
MODULES = ('sf3install', 'discid', 'shared', 'folderdisc', 'units', 'banks', 'server')


def check(finding, what, ok, detail=''):
    RESULTS.append((finding, what, bool(ok)))
    print(f'  [{finding:>2}] {"PASS" if ok else "FAIL"}  {what}' + (f'  ({detail})' if detail and not ok else ''), flush=True)


def load(inst):
    """the installer folder's modules, freshly imported (the previous tree's are dropped)"""
    inst = os.path.abspath(inst)
    for n in MODULES: sys.modules.pop(n, None)
    for p in LOADED: sys.path[:] = [x for x in sys.path if x != p]
    LOADED[:] = [inst, os.path.join(inst, 'gui')]
    for p in LOADED: sys.path.insert(0, p)
    return importlib.import_module('sf3install')


def scratch(*parts):
    p = os.path.join(SCRATCH, *parts)
    os.makedirs(os.path.dirname(p) if parts and '.' in os.path.basename(p) else p, exist_ok=True)
    return p


def fresh(name):
    p = os.path.join(SCRATCH, name)
    shutil.rmtree(p, ignore_errors=True)
    return p


def img(name):
    p = os.path.join(SCRATCH, 'discs', name)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    open(p, 'wb').close()
    return p


def run_main(m, argv):
    """sf3install.main() with ARGV: (exit code, the output)"""
    buf, old, rc = io.StringIO(), sys.argv, None
    sys.argv = ['sf3install.py'] + argv
    try:
        with contextlib.redirect_stdout(buf):
            try: m.main()
            except SystemExit as ex: rc = ex.code
    finally:
        sys.argv = old
    return rc, buf.getvalue()


def stub(m, find_program=False):
    """the disc reading and the steps' files stood in for: a disc is an empty file named SLOT.img (the review's harness)"""
    import discid
    CONTENT.clear()
    COUNT.clear()

    def identify(path, cache=None, with_files=False):
        path = os.path.abspath(path)
        slot = os.path.basename(path).split('.')[0]
        return dict(path=path, stamp=[[1, 1]], header=dict(state='ok', slot=slot, translated=False), tracks=[dict(n=1, sha1='t' + slot)],
                    content_sha1=CONTENT.get(slot, 'c' + slot), known='k' + slot, known_name='k', how='dump', file_count=1)

    def files(folder, rec, slot, stop_after):
        COUNT['files'] = COUNT.get('files', 0) + 1
        d = os.path.join(folder, slot)
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, 'A.BIN'), 'wb') as f: f.write(slot.encode())
        rec.setdefault('scenarios', {})[slot] = dict(folder=slot, build=dict(files={}))

    def ports(folder, rec, discs):
        d = os.path.join(folder, 'pipeline', 'from_disc', 'k')
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, 'ports.txt'), 'w') as f: f.write('ports')
        rec.setdefault('pipeline_outputs', {})['from_disc'] = dict(folder='pipeline/from_disc/k')

    def banks(folder, rec, discs):
        os.makedirs(os.path.join(folder, 'banks'), exist_ok=True)
        with open(os.path.join(folder, 'banks', 'layout.txt'), 'w') as f: f.write('banks')
        rec['banks'] = dict(x=1)

    discid.identify = identify
    m.step_files, m.step_ports, m.step_banks = files, ports, banks
    m.pipeline_identity = lambda: dict(sf3sync_root='x', commit='c', export=None, decomp_sha1='d', tools_sha1='t')
    if not find_program: m.find_program = lambda arg=None: None


def record(folder):
    return json.load(open(os.path.join(folder, 'sf3pc_install.json'), encoding='utf-8'))


def install(m, folder, *extra, discs=('S3',)):
    return run_main(m, ['install', folder] + [x for s in discs for x in ('--disc', f'{s}={img(s + ".img")}')]
                    + (list(extra) or ['--per-user', '--pointer', 'none']))


# ---------------------------------------------------------------------------------------------------------------------
def t1_saves(inst):
    """a replace keeps the player's save when the import fails, and never overwrites an earlier backup"""
    m = load(inst)
    saves = fresh('saves1')
    os.makedirs(os.path.join(saves, 'internal'))
    src = os.path.join(SCRATCH, 'some_backup.bkr')
    open(src, 'wb').write(b'emulator backup bytes')
    X = os.path.join(saves, 'internal', 'SF3_DATA_01.sf3sav')
    mode = ['fail']

    class CP:
        def __init__(self, rc, out): self.returncode, self.stdout, self.stderr = rc, out, ''

    def program(cmd, **kw):                      # (the program's import: the save file named from the source's bytes; a name already there is kept)
        folder = cmd[cmd.index('--saves') + 1]
        if mode[0] == 'fail': return CP(1, 'unreadable')
        p = os.path.join(folder, 'internal', 'SF3_DATA_01.sf3sav')
        if not os.path.exists(p) or '--replace' in cmd:
            os.makedirs(os.path.dirname(p), exist_ok=True)
            open(p, 'wb').write(mode[0].encode())
        return CP(0, 'sf3pc: 1 save(s) imported')

    real = m.subprocess.run
    m.subprocess.run = program
    ns = lambda: type('A', (), dict(paths=[src], saves=saves, program=sys.executable, to=None, replace=False, plan=False,
                                    replace_names=['internal/SF3_DATA_01']))()
    try:
        open(X, 'wb').write(b"the player's own save")
        with contextlib.redirect_stdout(io.StringIO()): m.saves_import(ns())
        kept = os.path.isfile(X) and open(X, 'rb').read() == b"the player's own save"
        check(1, 'a failed import leaves the player\'s save where it was', kept, 'files: ' + str(sorted(os.listdir(os.path.join(saves, 'internal')))))
        mode[0] = 'save brought by the first replace'
        with contextlib.redirect_stdout(io.StringIO()): m.saves_import(ns())
        mode[0] = 'save brought by the second replace'
        with contextlib.redirect_stdout(io.StringIO()): m.saves_import(ns())
        held = [open(os.path.join(saves, 'internal', n), 'rb').read() for n in os.listdir(os.path.join(saves, 'internal'))]
        check(1, 'two replaces keep both earlier saves (the player\'s own and the first replace\'s)',
              b"the player's own save" in held and b'save brought by the first replace' in held, f'{len(held)} files')
        check(1, 'the new save is in place', open(X, 'rb').read() == b'save brought by the second replace' if os.path.isfile(X) else False)
        check(1, 'no scratch folder is left in the save folder', not any(n.startswith('.') for n in os.listdir(saves)))
    finally:
        m.subprocess.run = real


def t2_folder(inst):
    """the install deletes nothing it did not make; refuses a folder with other things in it and a drive root"""
    m = load(inst)
    stub(m)
    A = fresh('instA')
    os.makedirs(os.path.join(A, 'translation', 'Patches', 'S3_text'))
    open(os.path.join(A, 'translation', 'Patches', 'S3_text', 'metadata.json'), 'w').write('{}')
    try: install(m, A)
    except Exception as ex: pass
    check(2, 'a folder with the player\'s translation\\Patches and no record keeps them', os.path.isdir(os.path.join(A, 'translation', 'Patches')))
    check(2, 'and the install refuses it (nothing written into it)', not os.path.exists(os.path.join(A, 'sf3pc_install.json')))
    B = fresh('instB')
    install(m, B)
    os.makedirs(os.path.join(B, 'translation'), exist_ok=True)
    open(os.path.join(B, 'translation', 'trv_S3.json'), 'w').write('{}')
    open(os.path.join(B, 'translation', 'mine.txt'), 'w').write('the player\'s')
    r = record(B)
    r['files']['translation/trv_S3.json'] = dict(size=2, sha1='x')
    json.dump(r, open(os.path.join(B, 'sf3pc_install.json'), 'w'))
    install(m, B)
    check(2, 'an install with no translation linked removes the trv files the record lists, not the player\'s own', os.path.isfile(os.path.join(B, 'translation', 'mine.txt'))
          and not os.path.exists(os.path.join(B, 'translation', 'trv_S3.json')))
    sh = getattr(m, 'shared', None)
    root = os.path.splitdrive(SCRATCH)[0] + '\\'
    check(2, 'a drive root is refused, record or not (the install command calls this check first)', bool(sh) and bool(sh.folder_problem(root, False)) and bool(sh.folder_problem(root, True)))
    try:
        srv = importlib.import_module('server')
        try:
            srv.api('/api/install', dict(folder=os.path.join(SCRATCH, 'instA'), discs={}), {})
            win = False
        except RuntimeError: win = True
    except Exception: win = False
    check(2, 'the window refuses a folder with other things in it and no record', win and sh is not None)


def t3_sectors(inst):
    """the sector size comes from the file: a 2,048-byte .iso is not cut short; a bare .bin with the audio gets "choose the .cue"."""
    m = load(inst)
    n = 2000
    iso = os.path.join(SCRATCH, 'fake.iso')
    with open(iso, 'wb') as f:
        f.seek(n * 2048 - 1)
        f.write(b'\0')
    t = m.cue_tracks(iso)[0]
    check(3, f'a {n}-sector 2,048-byte .iso is {n} sectors', t['end'] == n, f'end {t["end"]}')
    cue = os.path.join(SCRATCH, 'fake.cue')
    open(cue, 'w', newline='\r\n').write('FILE "fake.iso" BINARY\n  TRACK 01 MODE1/2048\n    INDEX 01 00:00:00\n')
    t = m.cue_tracks(cue)[0]
    check(3, 'a cue whose FILE is that .iso says the same', t['end'] == n, f'end {t["end"]}')

    def raw(sectors, vol):
        p = os.path.join(SCRATCH, f'raw{sectors}.bin')
        with open(p, 'wb') as f:
            f.truncate(sectors * 2352)
            f.seek(0)
            f.write(b'\x00' + b'\xff' * 10 + b'\x00')
            f.seek(16 * 2352)
            f.write(b'\x00' + b'\xff' * 10 + b'\x00' + b'\x00\x00\x00\x01' + b'\x01CD001\x01' + b'\0' * 73 + struct.pack('<I', vol))
        return p
    try:
        t = m.cue_tracks(raw(30, 30))[0]
        okraw = t['end'] == 30 and t['mode'] == 'MODE1/2352'
    except SystemExit: okraw = False
    check(3, 'a raw data-only .bin is taken whole', okraw)
    try:
        m.cue_tracks(raw(1000, 30))
        said = ''
    except SystemExit as ex: said = str(ex)
    check(3, 'a bare .bin holding more than the data track says "choose the .cue"', '.cue' in said, said[:80] or 'no stop')


def t4_encoding(inst):
    """a path with a character outside the system's code page prints; the window reads pointer and log file from @json lines"""
    m = load(inst)
    folder = os.path.join(SCRATCH, '\u0141ukasz', 'inst')
    os.makedirs(folder, exist_ok=True)
    rec = dict(format='sf3pc-install 1', files={'\u0141ukasz.bin': dict(size=1, sha1='x')}, steps={}, sources={})
    json.dump(rec, open(os.path.join(folder, 'sf3pc_install.json'), 'w', encoding='utf-8'))
    env = {k: v for k, v in os.environ.items() if not k.startswith('PYTHON')}
    r = subprocess.run([sys.executable, '-I', '-B', os.path.join(os.path.dirname(m.__file__), 'sf3install.py'), 'verify', folder],
                       capture_output=True, env=env)
    check(4, 'a path with U+0141 prints through a pipe (UTF-8 out)', b'\xc5\x81' in r.stdout and r.returncode == 1,
          (r.stderr or b'')[-90:].decode('latin-1'))
    ptr = os.path.join(SCRATCH, 'ptr', 'install.json')
    inst_folder = os.path.join(SCRATCH, 'Jos\u00e9 \u0141', 'inst')
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        m.write_pointer(inst_folder, {}, ptr)
    js = [json.loads(l[6:]) for l in buf.getvalue().splitlines() if l.startswith('@json ')]
    check(4, 'the pointer goes out as an @json line (exact, ASCII on the wire)', bool(js) and js[0].get('pointer') == os.path.abspath(ptr)
          and all(ord(c) < 128 for l in buf.getvalue().splitlines() if l.startswith('@json ') for c in l))
    srv = importlib.import_module('server')

    class Proc:
        stdout = [b'  failed: x (logs/banks.log)\r\n', ('@json ' + json.dumps(dict(log_file='C:\\Users\\Jos\u00e9\\\u0141\\banks.log'))).encode() + b'\r\n']
        def wait(self): return 1
    real = srv.subprocess.Popen
    srv.subprocess.Popen = lambda *a, **k: Proc()
    try:
        j = srv.Job('install', ['install', 'x'])
        for _ in range(100):
            if j.status != 'running': break
            time.sleep(0.05)
        v = j.view()
    finally:
        srv.subprocess.Popen = real
    check(4, 'the window collects @json values (facts) and keeps them out of the log lines',
          (v.get('facts') or {}).get('log_file') == 'C:\\Users\\Jos\u00e9\\\u0141\\banks.log' and not any(l.startswith('@json') for l in v['lines']), str(v.get('facts')))


def t5_dropped(inst):
    """a changed disc set removes what the steps no longer planned made"""
    m = load(inst)
    stub(m)
    F = fresh('inst5')
    install(m, F, '--per-user', '--pointer', 'none', '--pipeline', discs=('S3', 'S1', 'S2'))
    have = [os.path.isdir(os.path.join(F, d)) for d in ('S1', 'S2', 'banks', 'pipeline/from_disc')]
    check(5, '(set-up) the S1+S2+S3 banks install made its folders', all(have), str(have))
    install(m, F, '--per-user', '--pointer', 'none')
    left = [d for d in ('S1', 'S2', 'banks', 'pipeline/from_disc') if os.path.isdir(os.path.join(F, d))]
    r = record(F)
    check(5, 'S3 alone afterwards: S1, S2, banks and the ports are gone from the folder', not left, 'left: ' + ', '.join(left))
    check(5, 'and from the record (scenarios, banks, steps, files)', sorted(r.get('scenarios', {})) == ['S3'] and 'banks' not in r
          and r['steps'].get('banks', {}).get('state') != 'done' and not any(k.startswith(('S1/', 'S2/', 'banks/')) for k in r['files']),
          str(sorted(r.get('scenarios', {}))))
    check(5, 'the S3 files stay', os.path.isfile(os.path.join(F, 'S3', 'A.BIN')))


def t6_upgrade(inst):
    """upgrade with an image away keeps its recorded hashes and steps and re-runs nothing"""
    m = load(inst)
    stub(m)
    F = fresh('inst6')
    s1 = img('S1.img')
    install(m, F, '--per-user', '--pointer', 'none', discs=('S3', 'S1'))
    os.remove(s1)
    before = COUNT.get('files', 0)
    rc, out = run_main(m, ['upgrade', F])
    r = record(F)
    check(6, 'no step re-runs for the images that are here', COUNT.get('files', 0) == before, f'{COUNT.get("files", 0) - before} files steps ran')
    check(6, 'the absent S1 stays in discs, sources and steps', 'S1' in r['discs'] and 'S1' in r['sources'] and r['steps'].get('files:S1', {}).get('state') == 'done',
          f'discs {sorted(r["discs"])}, sources {sorted(r["sources"])}')
    img('S1.img')


def t7_reidentify(inst):
    """install again identifies the images first: a re-patched image (same path) is a changed input"""
    m = load(inst)
    stub(m)
    F = fresh('inst7')
    install(m, F)
    before = COUNT.get('files', 0)
    CONTENT['S3'] = 'patched again'
    install(m, F)
    check(7, 'a changed image (same path) re-runs the files step', COUNT.get('files', 0) == before + 1, f'{COUNT.get("files", 0) - before} runs')
    check(7, 'the record holds the new content hash', record(F)['sources']['S3']['content_sha1'] == 'patched again')
    before = COUNT.get('files', 0)
    install(m, F)
    check(7, 'unchanged images: the steps stay kept', COUNT.get('files', 0) == before)


def t11_stamp(inst):
    """a banks stamp that is empty or cut short counts as no stamp: the builder runs (here the test builder, which fails)"""
    m = load(inst)
    import banks
    F = fresh('inst11')
    out = os.path.join(F, 'pipeline', 'banks')
    os.makedirs(out)
    open(os.path.join(out, 'x.cue'), 'w').write('')
    open(os.path.join(out, 'x.sf3sync.json'), 'w').write('{}')
    sp = os.path.join(out, banks.STAMP)
    os.environ['SF3PC_TEST_STEPS'] = 'banks=fail'
    stamp = dict(a=1)
    quiet = lambda *a, **k: None
    try:
        for label, text in (('empty', ''), ('cut short', '{"a": 1, "bui')):
            open(sp, 'w').write(text)
            try:
                banks.run_builder(F, {}, SCRATCH, quiet, io.StringIO(), stamp)
                what = 'no error'
            except RuntimeError: what = 'RuntimeError'
            except Exception as ex: what = type(ex).__name__
            check(11, f'a stamp that is {label}: the builder runs (the stand-in fails it: RuntimeError)', what == 'RuntimeError', what)
        json.dump(dict(stamp, build='normal', layout_sha1=None), open(sp, 'w'))
        r = banks.run_builder(F, {}, SCRATCH, quiet, io.StringIO(), stamp)
        check(11, 'a stamp of the same inputs still keeps the image', r[2].get('kept') is True)
        wr = getattr(banks, 'write_stamp', None)
        if wr:
            wr(sp, dict(b=2))
            check(11, 'the stamp is written whole through a .part file', json.load(open(sp)) == dict(b=2) and not os.path.exists(sp + '.part'))
        else:
            check(11, 'the stamp is written whole through a .part file (not in this tree)', False)
    finally:
        os.environ.pop('SF3PC_TEST_STEPS', None)


def t13_oserror(inst):
    """a full disk or a removed drive in a step is a failed step with a sentence; a SystemExit leaves no `running`"""
    m = load(inst)
    stub(m)
    F = fresh('inst13')

    def full(folder, rec, slot, stop_after):
        raise OSError(errno.ENOSPC, 'No space left on device', os.path.join(folder, slot, 'A.BIN'))
    m.step_files = full
    try:
        rc, out = install(m, F)
    except Exception as ex:
        rc, out = None, f'{type(ex).__name__}: {ex}'
    r = record(F) if os.path.isfile(os.path.join(F, 'sf3pc_install.json')) else {'steps': {}}
    st = r['steps'].get('files:S3', {})
    check(13, 'a full disk is a failed step (exit 2) with "not enough space"', rc == 2 and st.get('state') == 'failed' and 'not enough space' in st.get('why', ''), out.strip()[-100:])

    def gone(folder, rec, slot, stop_after):
        raise FileNotFoundError(errno.ENOENT, 'The system cannot find the path specified', os.path.join(SCRATCH, 'discs', 'S3.img'))
    m.step_files = gone
    try:
        rc, out = install(m, F)
    except Exception as ex:
        rc, out = None, f'{type(ex).__name__}: {ex}'
    why = record(F)['steps'].get('files:S3', {}).get('why', '') if os.path.isfile(os.path.join(F, 'sf3pc_install.json')) else ''
    check(13, 'a drive taken away says it can\'t read the image and asks if the drive was removed', rc == 2 and 'removed' in why and "can't read" in why, why or out.strip()[-100:])

    def boom(folder, rec, slot, stop_after):
        raise SystemExit('S3: not a disc')
    m.step_files = boom
    try: install(m, F)
    except BaseException: pass
    check(13, 'a SystemExit in a step is recorded as failed, not left running', record(F)['steps'].get('files:S3', {}).get('state') == 'failed',
          record(F)['steps'].get('files:S3', {}).get('state'))


def t15_kind(inst):
    """one default kind for a record with none: per-user, from one helper, in the CLI and the window"""
    m = load(inst)
    F = fresh('inst15')
    os.makedirs(F)
    rec = dict(format='sf3pc-install 1', steps={}, discs={}, files={})
    json.dump(rec, open(os.path.join(F, 'sf3pc_install.json'), 'w'))
    srv = importlib.import_module('server')
    win = srv.existing(F).get('kind')
    cli = m.install_kind(type('A', (), {})(), rec)
    check(15, 'the window and the CLI read a record with no kind the same way (per-user)', win == cli == 'per-user', f'window {win}, CLI {cli}')


def t16_program(inst):
    """placing the program: after identify, and a program that is running says "close SF3PC and try again" """
    m = load(inst)
    stub(m, find_program=True)
    F = fresh('inst16a')

    def refuse(path, cache=None, with_files=False): raise SystemExit('not a disc')
    real_id = m.discid.identify
    m.discid.identify = refuse
    try: install(m, F, '--portable')
    except BaseException: pass
    m.discid.identify = real_id
    check(16, 'a disc that is refused leaves no program or marker in the folder', not os.path.exists(os.path.join(F, 'portable.txt')))
    prog = os.path.join(SCRATCH, 'prog', 'sf3pc64.exe')
    os.makedirs(os.path.dirname(prog), exist_ok=True)
    open(prog, 'wb').write(b'version 1')
    F = fresh('inst16b')
    install(m, F, '--portable', '--program', prog)
    open(prog, 'wb').write(b'version 2')
    real = os.replace

    def locked(src, dst, *a, **k):
        if str(dst).endswith('sf3pc64.exe'): raise PermissionError(13, 'Access is denied', str(dst))
        return real(src, dst, *a, **k)
    os.replace = locked
    try:
        rc, out = install(m, F, '--portable', '--program', prog)
    except PermissionError as ex:
        rc, out = None, 'PermissionError traceback'
    finally:
        os.replace = real
    check(16, 'a program that is open says "close SF3PC and try again" (exit 2, no traceback)', rc == 2 and 'close SF3PC' in out, out.strip()[-100:])
    check(16, 'no .part file is left beside it', not os.path.exists(os.path.join(F, 'sf3pc64.exe.part')))


def t17_unit_table(inst):
    """a translated Scenario 3 with no unit table stops, as the linked form does"""
    m = load(inst)
    m.UNITS['rows'] = []
    rec = dict(sources={'S3': dict(path=os.path.join(SCRATCH, 'none.cue'), translated_release=True, tracks=[dict(sha1='x')])}, take_linked=[],
               pipeline=dict(commit=None, export=None, decomp_sha1='d'))
    try:
        m.step_files(fresh('inst17'), rec, 'S3', 0)
        said = 'no stop'
    except SystemExit as ex: said = str(ex)
    except Exception as ex: said = f'{type(ex).__name__}: {ex}'
    check(17, 'step_files stops: "no unit table"', 'unit table' in said, said[:90])


TESTS = {1: t1_saves, 2: t2_folder, 3: t3_sectors, 4: t4_encoding, 5: t5_dropped, 6: t6_upgrade, 7: t7_reidentify, 11: t11_stamp,
         13: t13_oserror, 15: t15_kind, 16: t16_program, 17: t17_unit_table}


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--installer', default=os.path.dirname(HERE), help='the tools/installer folder to test')
    ap.add_argument('--only', type=int, nargs='*')
    a = ap.parse_args()
    print(f'installer: {os.path.abspath(a.installer)}\nscratch:   {SCRATCH}')
    for n, fn in TESTS.items():
        if a.only and n not in a.only: continue
        print(f'finding {n}: {fn.__doc__.strip().splitlines()[0]}', flush=True)
        try: fn(a.installer)
        except BaseException as ex:
            import traceback
            check(n, f'the check itself stopped: {type(ex).__name__}: {str(ex)[:100]}', False)
            traceback.print_exc(limit=3, file=sys.stdout)
    shutil.rmtree(SCRATCH, ignore_errors=True)
    bad = [r for r in RESULTS if not r[2]]
    print(f'\n{len(RESULTS) - len(bad)} PASS, {len(bad)} FAIL')
    sys.exit(len(bad))


if __name__ == '__main__':
    main()
