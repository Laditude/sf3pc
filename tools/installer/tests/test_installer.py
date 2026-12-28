"""Checks for the installer's findings (the review of 29 Nov 2026: round A 1-7, 11, 13, 15, 16, 17; round B 8-10, 12, 14, 18-24, and round A's two
leftovers, as test 99).

    python -I tools/installer/tests/test_installer.py [--installer DIR] [--only N ...]

--installer DIR is the tools/installer folder to test (default: the one this file is in), so the same file shows each finding
on an older tree (FAIL: the bug) and on a fixed one (PASS). No disc data, no real install, nothing outside a scratch folder
under the system's temp folder: the disc reading and the steps' files are stand-ins (the way the review's harness did it),
the program's save import is a function that writes a save file. Finding 8 starts the window's server (--no-open) and asks it over HTTP.
Finding 51 compiles sf3pc-launcher.exe with llvm-mingw (SF3PC_LLVM, else SF3_PROJECT's or the repository's parent's Toolchain folder).
Finding 52 (10 Dec 2026, a portable install moved): synthetic portable installs with the launcher's records, renamed, and the launcher
started on them again (a stand-in program); setup's server with a pointer file that isn't there, for "Open an install's launcher".
Finding 53 (10 Dec 2026, the one app): pcapp attached to a builder export's modules (SF3SYNC_ROOT's, and each folder in
SF3PC_TEST_EXPORTS, separated by the path separator), each in a process of its own with a stand-in sf3install.py; its plan
compared with today's launcher's; with SF3PC_TEST_ONEAPP (an export whose server attaches pcapp), that server itself.
Finding 54 (10 Dec 2026, the owner's IA4): a newer translation noticed by its files' contents (step signatures, the work folders).
Finding 55 (10 Dec 2026, pcapp phase 2): with SF3PC_TEST_ONEAPP, that export's own server with this pcapp and a synthetic install:
the page modules served (main.js and every module it imports), the Config rows read and written in a scratch sf3pc.ini.
Finding 56 (10 Dec 2026, Enhanced restored as a preset of the Definitive): a profile of a preset template ("preset_of")
launches on its base's install; another template is still refused.
Finding 57 (10 Dec 2026, pcapp phase 3: OS1R (a), ED1 (a)): the small Launch on every step (step.launch) and the one Launch
flow (launch.js launchFlow), each edition's profiles on each edition's install, the Install tab's --template, setup's
edition check, the plan's switch_classes; with SF3PC_TEST_ONEAPP, that export's server with synthetic installs, and its
page in a headless Brave, Chrome or Edge (SF3PC_TEST_BROWSER) over the DevTools protocol when one is found.
Finding 58 (11 Dec 2026, fd1: the front door): with SF3PC_TEST_ONEAPP (an export whose server has --open), a bundle of this
installer and that export (bundle.py build --whole-export; the release's Python and trace when they are on this machine), its
sf3pc-setup.cmd and sf3pc-launcher.exe started as the owner starts them, in a scratch APPDATA: the one app (front.py), its first
screen the edition cards with PC preselected, the Install tab and a synthetic install through the app's API, the exe again on
the saved platform (Saturn: the home; PC: ready to Launch), a stub server's --platform and --idle-exit, another setup's app on
the port giving way, and release.py's smoke install through the app. SF3PC_T58_SHOTS: a folder for the page's pictures.
Finding 59 (11 Dec 2026, art1: the owner's art in a local setup): front.py's copy of the setup's art folder into the builder's data
folder (sync_art, then a start with a stand-in server); bundle.py build --art (exactly ART_FILES), --public refusing it, a
missing art file; sf3pc-launcher.exe's icon resource (with --art) read from its PE resource tree. Every art file is a stand-in
made here (an .ico of one 16x16 image): never the owner's art.
Exit code: the number of FAILs.
"""
import os, sys, io, json, shutil, errno, struct, tempfile, argparse, threading, subprocess, contextlib, importlib, time

HERE = os.path.dirname(os.path.abspath(__file__))
SCRATCH = tempfile.mkdtemp(prefix='sf3pc_installer_test_')
_SF3 = os.environ.get('SF3SYNC_ROOT') or os.path.normpath(os.path.join(HERE, '..', '..', '..', '..', 'SF3Sync', 'sf3sync'))    # (the decomp's checkout beside this repo's folder)
if os.path.isdir(_SF3): os.environ.setdefault('SF3SYNC_ROOT', _SF3)
RESULTS, LOADED, COUNT = [], [], {}
CONTENT = {}                                   # slot -> the content hash the stand-in identify reports (a test changes it)
MODULES = ('sf3install', 'discid', 'shared', 'folderdisc', 'units', 'banks', 'server',
           'pcapp', 'pcapp.words', 'pcapp.dialogs', 'pcapp.setup_core', 'pcapp.core', 'pcapp.app')     # (pcapp: the tree's own)


def check(finding, what, ok, detail=''):
    RESULTS.append((finding, what, bool(ok)))
    line = f'  [{finding:>2}] {"PASS" if ok else "FAIL"}  {what}' + (f'  ({detail})' if detail and not ok else '')
    try: print(line, flush=True)
    except UnicodeEncodeError: print(line.encode('ascii', 'backslashreplace').decode('ascii'), flush=True)     # (a console's code page)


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
    # the stand-in discs must never reach the real pipeline's check-only run (build.py --check exists on SF3Sync's main since
    # 76b37129): for the real root the check is "not available"; t27 drives it through its test hook and a fake root
    import banks as bk
    real = getattr(bk, '_real_preflight_available', bk.preflight_available)
    bk._real_preflight_available = real
    bk.preflight_available = lambda root: False if root == discid.sf3sync_root() else real(root)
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
    # (18 Dec 2026, R9) a kept step whose files are not the record's runs again in the Update, and its closing line names it as
    # redone, not kept
    rel = next(k for k in sorted(r.get('files', {})) if k.startswith('S3/'))
    with open(os.path.join(F, rel), 'ab') as f: f.write(b'x')
    rc, out = run_main(m, ['upgrade', F])
    last = next((ln for ln in reversed(out.splitlines()) if ln.startswith('upgrade: redone')), '')
    check(6, 'a step run again for its files is named redone in the closing line', rc == 0 and '(its files)' in last
          and 'files:S3 (its files)' in last and m.outputs_ok(F, record(F), 'S3/'), last[:120])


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
        sig = getattr(banks, 'shop_sig', None)
        if sig:                                           # (SF3Sync's Extended shop lists, 14 Dec 2026: the owner's workbook is an input)
            wb = os.path.join(F, 'shops.xlsx')
            open(wb, 'wb').write(b'one')
            os.environ[banks.SHOP_ENV] = wb
            try:
                try:
                    r = banks.run_builder(F, {}, SCRATCH, quiet, io.StringIO(), stamp)
                    what = 'kept' if r[2].get('kept') else 'built'
                except RuntimeError: what = 'RuntimeError'
                check(11, 'a shop inventories workbook given: the stamp differs, the builder runs (the stand-in fails it)', what == 'RuntimeError', what)
                one = sig(os.environ)
                open(wb, 'wb').write(b'two')
                check(11, 'the workbook changed: its stamp entry changes', sig(os.environ) != one and set(one) == {'shop_inventories'})
            finally:
                del os.environ[banks.SHOP_ENV]
            check(11, 'no workbook: no stamp entry (an older stamp still matches)', sig(os.environ) == {})
            json.dump(dict(stamp, build='normal', layout_sha1=None), open(sp, 'w'))
            r = banks.run_builder(F, {}, SCRATCH, quiet, io.StringIO(), stamp)
            check(11, 'no workbook: the stamp of the same inputs keeps the image again', r[2].get('kept') is True)
        else:
            check(11, 'the shop inventories workbook in the stamp (not in this tree)', False)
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


# ---------------------------------------------------------------------------------------------------------------------
# round B: findings 8-10, 12, 14, 18-24 and the leftovers of round A
def http(url, path, method='GET', token=None, body=None, timeout=10):
    """(status, bytes) of one request to the window's server; a refused connection is (0, b'')"""
    import urllib.request, urllib.error
    req = urllib.request.Request(url.rstrip('/') + path, method=method, data=(json.dumps(body or {}).encode() if method == 'POST' else None))
    if token: req.add_header('X-SF3-Token', token)
    if method == 'POST': req.add_header('Content-Type', 'application/json')
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r: return r.status, r.read()
    except urllib.error.HTTPError as ex:
        return ex.code, ex.read()
    except Exception:
        return 0, b''


def t8_api(inst):
    """the window's server: GET only for state, wording, job and ping; the token on every call; /app/ stays inside its folder; no cancel"""
    import re
    root = os.environ.get('SF3SYNC_ROOT')
    srv_py = os.path.join(os.path.abspath(inst), 'gui', 'server.py')
    # (--setup: the wizard even if this machine's install pointer names a complete install, which would open its launcher)
    p = subprocess.Popen([sys.executable, '-I', '-B', srv_py, '--no-open', '--setup', '--export', root], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                         env={k: v for k, v in os.environ.items() if not k.startswith('PYTHON')})
    try:
        line = p.stdout.readline()
        m = re.search(r'(http://127\.0\.0\.1:\d+/)', line)
        if not m:
            check(8, 'the server starts', False, line.strip()[:100])
            return
        url = m.group(1)
        st, page = http(url, '/')
        tok = (re.search(rb'name="sf3-token" content="([0-9a-f]+)"', page) or [None, b''])[1].decode()
        check(8, 'a normal page load works: / with its token, the builder\'s stylesheet, the page\'s script, the wording',
              st == 200 and bool(tok) and http(url, '/static/css/builder.css')[0] == 200 and http(url, '/app/app.js')[0] == 200
              and http(url, '/api/wording')[0] == 200, f'{st}')
        s0 = http(url, '/api/state')[0]
        check(8, 'GET /api/state without the token is refused (403)', s0 == 403, str(s0))
        check(8, 'GET /api/state, /api/job and /api/ping with the token work', all(http(url, f'/api/{x}', token=tok)[0] == 200 for x in ('state', 'job', 'ping')))
        c = http(url, '/api/cancel', token=tok)[0]
        check(8, 'GET /api/cancel is not an answer, token or not', c not in (200, 0), str(c))
        # (POST a call that does nothing harmful: the unknown /api/cancel must not exist any more)
        c = http(url, '/api/cancel', 'POST', token=tok)[0]
        check(10, 'there is no /api/cancel (nothing in the page asks for it; it ended only sf3install, not its children)', c == 404, str(c))
        check(10, 'the page does not call /api/cancel', 'api/cancel' not in open(os.path.join(inst, 'gui', 'static', 'app.js'), encoding='utf-8').read())
        for pth in ('/api/pick', '/api/reveal', '/api/play', '/api/install'):
            if pth == '/api/pick': continue                  # (on a tree that answers it, it would open a dialog)
            c = http(url, pth, token=tok)[0]
            check(8, f'GET {pth} (with the token) is refused', c in (403, 404, 405), str(c))
        q0 = http(url, '/api/quit')[0]
        alive = http(url, '/api/state', token=tok)[0] == 200
        check(8, 'GET /api/quit without the token is refused and the server goes on', q0 == 403 and alive, f'{q0}, alive={alive}')
        q1 = http(url, '/api/quit', token=tok)[0]
        alive = http(url, '/api/state', token=tok)[0] == 200
        check(8, 'GET /api/quit even with the token is refused (a quit is a POST)', q1 in (403, 404, 405) and alive, f'{q1}, alive={alive}')
        w = http(url, '/app/C:/Windows/win.ini')[0]
        check(19, '/app/ will not serve a file by a drive path (C:/Windows/win.ini)', w == 404, str(w))
        check(19, '/app/ will not serve a file by a backslash or .. path',
              all(http(url, x)[0] in (404, 400, 403) for x in ('/app/..%5Cserver.py', '/app/../server.py', '/app/%5C%5CWindows%5Cwin.ini')))
    finally:
        p.kill()
        p.wait()


def t8_quit(inst):
    """/api/quit refuses while a job runs"""
    load(inst)
    srv = importlib.import_module('server')
    old = srv.JOB[0]
    srv.JOB[0] = type('J', (), dict(status='running'))()
    try:
        srv.api('/api/quit', {}, {})
        what = 'no refusal'
    except RuntimeError: what = 'RuntimeError'
    except Exception as ex: what = type(ex).__name__
    finally:
        srv.JOB[0] = old
    check(8, 'a quit while a job runs is refused (RuntimeError, a 409 to the page)', what == 'RuntimeError', what)


def t9_lock(inst):
    """one install at a time in a folder: a lock file held by the running install; a stale one is taken over; the window says "running" """
    m = load(inst)
    stub(m)
    sh = importlib.import_module('shared')
    srv = importlib.import_module('server')
    F = fresh('inst9')
    os.makedirs(F)
    code = ('import sys, time; sys.path.insert(0, sys.argv[1]); import shared; l = shared.install_lock(sys.argv[2]); l.__enter__(); '
            'print("locked", flush=True); time.sleep(300)')
    holder = subprocess.Popen([sys.executable, '-I', '-B', '-c', code, os.path.abspath(inst), F], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        got = holder.stdout.readline().strip()
        check(9, '(set-up) another process holds the install\'s lock', got == 'locked', (holder.stderr.read() if got != 'locked' else '')[-120:])
        ex = srv.existing(F)
        check(9, 'the window\'s existing() says an install is running there, offers no Carry on', bool(ex.get('running')) and not ex.get('unfinished'), str(ex)[:100])
        try: srv.api('/api/install', dict(folder=F, discs={'S3': img('S3.img')}), {}); said = ''
        except RuntimeError as e: said = str(e)
        except Exception as e: said = type(e).__name__
        check(9, 'the window will not start an install there (a plain sentence)', 'running' in said, said[:80])
        rc, out = install(m, F)
        check(9, 'a second install in that folder is refused with "an install is running here"', 'running' in str(rc) and not os.path.exists(os.path.join(F, 'sf3pc_install.json')), str(rc)[:100])
    finally:
        holder.kill()
        holder.wait()
        holder.stdout.close()
        holder.stderr.close()
    time.sleep(0.2)
    check(9, 'the holder is gone but its lock file stays: the lock is stale, not shown as running', os.path.exists(os.path.join(F, 'sf3pc_install.lock')) and not srv.existing(F).get('running'),
          str(sorted(os.listdir(F))))
    rc, out = install(m, F)
    check(9, 'a stale lock is taken over: the install runs', rc == 0 and os.path.isfile(os.path.join(F, 'sf3pc_install.json')), f'{rc} {out[-100:]}')
    check(9, 'the lock is released at the end (not running afterwards)', not srv.existing(F).get('running'))
    rec = record(F)
    check(9, 'the lock file is not in the record\'s files', 'sf3pc_install.lock' not in rec['files'])
    G = fresh('inst9b')
    os.makedirs(G)
    open(os.path.join(G, 'sf3pc_install.lock'), 'w').write('99999999\n')
    rc, out = install(m, G)
    check(9, 'a lock file with a dead process number and no lock held is taken over too', rc == 0, f'{rc} {out[-80:]}')
    H = fresh('inst9c')
    os.makedirs(H)
    open(os.path.join(H, 'sf3pc_install.lock'), 'w').write('1')
    check(9, 'a folder with only a lock file counts as an install folder (not "other files")', sh.folder_problem(H, False) is None)


def t12_cue(inst):
    """a cue with a byte order mark, one in the code page with an accented name, one naming a missing file"""
    m = load(inst)
    n = 50
    with open(os.path.join(SCRATCH, 'cuea.iso'), 'wb') as f: f.truncate(n * 2048)
    with open(os.path.join(SCRATCH, 'Jos\u00e9.iso'), 'wb') as f: f.truncate(n * 2048)
    body = 'FILE "%s" BINARY\r\n  TRACK 01 MODE1/2048\r\n    INDEX 01 00:00:00\r\n'
    bom = os.path.join(SCRATCH, 'bom.cue')
    open(bom, 'wb').write(b'\xef\xbb\xbf' + (body % 'cuea.iso').encode('utf-8'))
    try:
        t = m.cue_tracks(bom)
        ok = len(t) == 1 and t[0]['end'] == n
        what = 'ok'
    except Exception as ex: ok, what = False, f'{type(ex).__name__}: {ex}'
    check(12, 'a cue with a UTF-8 byte order mark reads', ok, what)
    ansi = os.path.join(SCRATCH, 'ansi.cue')
    open(ansi, 'wb').write((body % 'Jos\u00e9.iso').encode('cp1252'))
    try:
        t = m.cue_tracks(ansi)
        ok = t[0]['file'].endswith('Jos\u00e9.iso') and t[0]['end'] == n
        what = 'ok'
    except Exception as ex: ok, what = False, f'{type(ex).__name__}: {ex}'
    check(12, 'a cue in the code page with an accented file name finds the file', ok, what)
    u8 = os.path.join(SCRATCH, 'u8.cue')
    open(u8, 'wb').write((body % 'Jos\u00e9.iso').encode('utf-8'))
    try: ok = m.cue_tracks(u8)[0]['file'].endswith('Jos\u00e9.iso')
    except Exception as ex: ok = False
    check(12, 'and one in UTF-8 does too', ok)
    gone = os.path.join(SCRATCH, 'gone.cue')
    open(gone, 'wb').write((body % 'nothere.iso').encode('utf-8'))
    try:
        m.cue_tracks(gone)
        said = 'no stop'
    except SystemExit as ex: said = str(ex)
    except Exception as ex: said = f'{type(ex).__name__}: {ex}'
    check(12, 'a cue naming a file that is not there stops in a plain message that names the file', 'nothere.iso' in said and 'not in' in said and 'Traceback' not in said, said[:100])
    import discid
    try:
        r = discid.identify(gone)
        said = (r['header'].get('message') or '') if r['header'].get('state') != 'ok' else 'ok'
    except BaseException as ex: said = f'{type(ex).__name__}: {ex}'
    check(12, 'identify says the same for it (what the window shows and the install quotes)', 'nothere.iso' in said and 'not in' in said, said[:100])


def t14_long(inst):
    """an install folder longer than 150 characters is refused, in the CLI and the window, in a plain sentence; up to 150 works (101-150 through extended-length paths)"""
    m = load(inst)
    stub(m)
    srv = importlib.import_module('server')
    base = os.path.join(SCRATCH, 'long')
    pad = lambda total: os.path.join(base, 'x' * (total - len(base) - 1))
    long_ = pad(151)
    ok_ = pad(150)
    mid = pad(101)
    check(14, '(set-up) the paths are 151, 150 and 101 characters', len(long_) == 151 and len(ok_) == 150 and len(mid) == 101)
    rc, out = install(m, long_)
    check(14, 'the CLI refuses 151 characters, says how long and what to do, and writes nothing', 'too long' in str(rc) and not os.path.exists(long_), str(rc)[:120])
    try: srv.api('/api/install', dict(folder=long_, discs={'S3': img('S3.img')}), {}); said = ''
    except RuntimeError as e: said = str(e)
    except Exception as e: said = type(e).__name__
    check(14, "the window's install refuses it too", 'too long' in said, said[:100])
    sp = srv.api('/api/space', dict(path=long_, check=True), {})
    check(14, 'and its space check says so while the folder is typed (the page shows it before Install)', 'too long' in (sp.get('problem') or ''), str(sp)[:100])
    sp = srv.api('/api/space', dict(path=ok_, check=True), {})
    check(14, "150 characters passes the window's check", not (sp.get('problem') or ''), str(sp)[:100])
    rc, out = install(m, ok_)
    check(14, '150 characters is accepted and installs (every file by its extended-length path)', rc == 0 and os.path.isfile(os.path.join(ok_, 'S3', 'A.BIN')), f'{rc} {out[-80:]}')
    import shared
    sf = shared.work_folder(ok_)
    check(14, 'the work folder of 150 characters is the extended-length form, a 100-character one the plain path',
          sf.startswith(shared.EXT) and shared.plain_path(sf) == ok_ and shared.work_folder(pad(100)) == pad(100), sf[:40])
    check(14, 'os.path.join under it turns / into backslash (a name like _disc/track02.bin)', os.path.join(sf, 'a/b', 'c/d').endswith(os.sep.join(['', 'a', 'b', 'c', 'd'])), os.path.join(sf, 'a/b'))
    rc, out = run_main(m, ['verify', ok_])
    check(14, 'verify of the 150-character install reads it back', rc == 0 and 'verify: OK' in out, f'{rc} {out[-100:]}')
    rc, out = install(m, mid)
    check(14, '101 characters is accepted too', rc == 0, f'{rc} {out[-80:]}')


def t28_directory_room(inst):
    """a built image's directory that cannot hold its entries is named with its free bytes (banks.check_directories)"""
    m = load(inst)
    import banks
    def rec(off, ln, name): return dict(off=off, len=ln, name=name, lba=1, size=1, flags=0)
    good = dict(data=bytearray(4096), size=4096, recs=[rec(0, 34, '.'), rec(34, 34, '..'), rec(68, 46, 'A.BIN'), rec(2048, 46, 'B.BIN')])
    lines = []
    room = banks.check_directories({'S1': good}, lines.append)
    check(28, 'a directory is reported with its entries and free bytes', room['S1']['free'] == (2048 - 114) + (2048 - 46) and 'S1' in lines[0] and 'bytes free' in lines[0], f'{room} {lines}')
    full = dict(data=bytearray(2048), size=2048, recs=[rec(0, 34, '.'), rec(34, 34, '..'), rec(68, 1950, 'BIG.BIN')])
    lines = []
    banks.check_directories({'': full}, lines.append)
    check(28, 'a full directory says so ("root" ... full)', 'directory root' in lines[0] and 'full' in lines[0], str(lines))
    over = dict(data=bytearray(2048), size=2048, recs=[rec(0, 34, '.'), rec(2040, 46, 'LATE.BIN')])
    try: banks.check_directories({'S2': over}, lambda *a: None); said = ''
    except RuntimeError as e: said = str(e)
    check(28, 'an entry that runs past its sector stops the step naming the directory, the entry and the free bytes', 'S2' in said and 'LATE.BIN' in said and 'bytes free' in said, said)
    short = dict(data=bytearray(1024), size=2048, recs=[rec(0, 34, '.')])
    try: banks.check_directories({'S1': short}, lambda *a: None); said = ''
    except RuntimeError as e: said = str(e)
    check(28, 'an area shorter than its size stops it too', 'S1' in said and '1024 of its 2048' in said, said)


def t29_dir_tables(inst):
    """(bankguard, 2 Dec 2026) a bank file's baked directory table gets the install's places (banks.rebake_tables)"""
    m = load(inst)
    import banks
    def rec(lba, size, name, flags=0): return dict(off=0, len=34, name=name, lba=lba, size=size, flags=flags)
    # the image's root: ".", "..", S1 (a directory), _BANK1.BIN; S1: ".", "..", A.BIN
    dirs = {'': dict(recs=[rec(20, 2048, '.', 2), rec(20, 2048, '..', 2), rec(22, 2048, 'S1', 2), rec(30, 4096, '_BANK1.BIN')]),
            'S1': dict(recs=[rec(22, 2048, '.', 2), rec(20, 2048, '..', 2), rec(40, 1000, 'A.BIN')])}
    newpl = {'': [(16, 2048), (16, 2048), (17, 2048), (50, 4096)], 'S1': [(17, 2048), (16, 2048), (60, 1000)]}
    def table(recs):
        t = bytearray(b''.join(struct.pack('>IIBBBB', r['lba'] + 150, r['size'], 0, 0, 0, 0x80 if r['flags'] & 2 else 0) for r in recs))
        t[-1] |= 1
        return t
    bdir = scratch('t29', 'banks')
    os.makedirs(os.path.join(bdir, 'files', 'root'), exist_ok=True)
    def bank(tab, at=2048):
        b = bytearray(at) + tab + bytearray((-len(tab)) % 2048)
        b[:4] = b'BANK'
        struct.pack_into('>II', b, 76, at, len(tab) // 12 if tab else 0)
        return b
    p = os.path.join(bdir, 'files', 'root', '_BANK1.BIN')
    out = {('img', 30): dict(src='files/root/_BANK1.BIN')}
    ext = {('img', 30): ('', dirs['']['recs'][3], '_BANK1.BIN')}
    def w(path, data): open(path, 'wb').write(data)
    w(p, bank(table(dirs['S1']['recs'])))
    done = banks.rebake_tables(out, ext, dirs, newpl, bdir, w)
    d = open(p, 'rb').read()
    got = [struct.unpack_from('>II', d, 2048 + 12 * i) for i in range(3)]
    check(29, 'the S1 table found by its records and written with the install\'s places', got == [(17 + 150, 2048), (16 + 150, 2048), (60 + 150, 1000)]
          and d[2048 + 35] & 1 and done and 'S1' in done[0], f'{got} {done}')
    w(p, bank(table(dirs['S1']['recs'][:2] + [rec(41, 1000, 'A.BIN')])))
    try: banks.rebake_tables(out, ext, dirs, newpl, bdir, w); said = ''
    except RuntimeError as e: said = str(e)
    check(29, 'a table that is none of the image\'s directories stops the step', '_BANK1.BIN' in said and 'none of the image' in said, said)
    old = bytearray(6144); old[:4] = b'BANK'; struct.pack_into('>II', old, 76, 0x00010267, 0x5A5)      # (the 76-byte head: S1's first row)
    w(p, bytes(old))
    done = banks.rebake_tables(out, ext, dirs, newpl, bdir, w)
    check(29, 'a bank file of the 76-byte head is left as it is', not done and open(p, 'rb').read() == bytes(old), str(done))


def t18_upgrade_banks(inst):
    """upgrade keeps a failed banks step's reason (tries it again), and an install made with --no-banks stays without them"""
    m = load(inst)
    stub(m)
    F = fresh('inst18')
    calls = []

    def bad(folder, rec, discs):
        calls.append(1)
        raise RuntimeError('the builder said no (test)')
    m.step_banks = bad
    rc, out = install(m, F, '--per-user', '--pointer', 'none', '--pipeline', discs=('S3', 'S1', 'S2'))
    st = record(F)['steps'].get('banks', {})
    check(18, '(set-up) the banks step failed with a reason', st.get('state') == 'failed' and 'no (test)' in st.get('why', ''), str(st)[:100])
    rc, out = run_main(m, ['upgrade', F])
    st = record(F)['steps'].get('banks', {})
    check(18, 'upgrade tries it again and the step is failed with its reason (not "waiting (--no-banks)")',
          st.get('state') == 'failed' and 'no (test)' in st.get('why', '') and len(calls) == 2, f'{st.get("state")}: {st.get("why", "")[:70]}; calls {len(calls)}')
    G = fresh('inst18b')
    n0 = len(calls)
    install(m, G, '--per-user', '--pointer', 'none', '--pipeline', '--no-banks', discs=('S3', 'S1', 'S2'))
    run_main(m, ['upgrade', G])
    st = record(G)['steps'].get('banks', {})
    check(18, 'an install made with --no-banks stays without the banks after an upgrade', len(calls) == n0 and st.get('state') == 'waiting', f'{st.get("state")}, calls {len(calls) - n0}')


def t20_relative(inst):
    """the window turns a relative folder and relative image paths into absolute ones before the engine (another folder) runs them"""
    load(inst)
    srv = importlib.import_module('server')
    seen = {}

    def fake(kind, args, env=None):
        seen['args'] = args
        return type('J', (), dict(id='x'))()
    real = srv.start_job
    srv.start_job = fake
    cwd = os.getcwd()
    try:
        os.chdir(SCRATCH)
        srv.api('/api/install', dict(folder='rel_inst', kind='per-user', discs={'S3': 'rel_disc.cue'}, linked={}), {})
    finally:
        os.chdir(cwd)
        srv.start_job = real
    a = seen.get('args') or []
    check(20, 'the folder and the disc path reach the engine absolute', len(a) > 1 and os.path.isabs(a[1]) and any(v.startswith('S3=') and os.path.isabs(v[3:]) for v in a), str(a[:6]))


def t21_dialog_lock(inst):
    """a folder dialog that stays open does not hold the lock the job's output and the polls need"""
    load(inst)
    srv = importlib.import_module('server')
    gate = threading.Event()
    real = srv.subprocess.run

    def dialog(*a, **k):
        gate.wait(10)
        return type('R', (), dict(returncode=0, stdout=b'', stderr=b''))()
    srv.subprocess.run = dialog
    th = threading.Thread(target=lambda: srv.pick('folder'), daemon=True)
    th.start()
    time.sleep(0.3)
    got = []
    t2 = threading.Thread(target=lambda: (got.append(srv.LOCK.acquire(timeout=1.5)), got[0] and srv.LOCK.release()), daemon=True)
    t2.start()
    t2.join(3)
    free = bool(got and got[0])
    gate.set()
    th.join(3)
    srv.subprocess.run = real
    check(21, 'with a dialog open, the job lock can be taken (the output reader and /api/job are not stalled)', free)


def t22_same_disc(inst):
    """the same disc at another place (a new drive letter) keeps every step; images are identified once per run"""
    m = load(inst)
    stub(m)
    import discid
    n_ident = {}
    real = discid.identify

    def counted(path, cache=None, with_files=False):
        path = os.path.abspath(path)
        if cache and path in cache and cache[path].get('content_sha1') == CONTENT.get(os.path.basename(path).split('.')[0], 'c' + os.path.basename(path).split('.')[0]):
            return cache[path]                                  # (the real one's stamp check: the file is as it was)
        n_ident[path] = n_ident.get(path, 0) + 1
        return real(path, cache, with_files)
    discid.identify = counted
    F = fresh('inst22')
    install(m, F)
    check(22, 'a fresh install identifies an image once', all(v == 1 for v in n_ident.values()) and n_ident, str(list(n_ident.values())))
    before = COUNT.get('files', 0)
    moved = os.path.join(SCRATCH, 'drive2', 'S3.img')
    os.makedirs(os.path.dirname(moved), exist_ok=True)
    open(moved, 'wb').close()
    rc, out = run_main(m, ['install', F, '--disc', f'S3={moved}', '--per-user', '--pointer', 'none'])
    r = record(F)
    check(22, 'the same content at another path: no step runs again', COUNT.get('files', 0) == before, f'{COUNT.get("files", 0) - before} files steps ran')
    check(22, 'and the record names the new place', r['discs'].get('S3') == os.path.abspath(moved) and r['sources']['S3']['path'] == os.path.abspath(moved))
    CONTENT['S3'] = 'another disc entirely'
    run_main(m, ['install', F, '--disc', f'S3={moved}', '--per-user', '--pointer', 'none'])
    check(22, 'another content at the new place does run the files step', COUNT.get('files', 0) == before + 1)


def t23_cleanups(inst):
    """the dead and duplicated code of review nit 23 and INSTALL.md's server-end rule"""
    import re
    m = load(inst)
    srv = importlib.import_module('server')
    sh = importlib.import_module('shared')
    import banks, inspect
    check(23, 'KNOWN_STEPS lives in shared only (the window and the engine read one list)', not hasattr(srv, 'KNOWN_STEPS') and hasattr(sh, 'KNOWN_STEPS'))
    code = open(os.path.join(inst, 'gui', 'server.py'), encoding='utf-8').read()
    check(23, 'CFG["ping"] is not written (it was never read)', "CFG['ping']" not in code)

    class Proc:
        stdout = [b'files:S3:\r\n', b'trv:\r\n']
        def wait(self): return 0
    real = srv.subprocess.Popen
    srv.subprocess.Popen = lambda *a, **k: Proc()
    try:
        j = srv.Job('install', ['install', 'x'])
        for _ in range(100):
            if j.status != 'running': break
            time.sleep(0.05)
    finally:
        srv.subprocess.Popen = real
    check(23, 'the job\'s step follows the trv step too', j.view()['step'] == 'trv', str(j.view()['step']))
    check(23, 'banks.scene_link takes what it uses (d, root)', len(inspect.signature(banks.scene_link).parameters) == 2)
    srv.CFG['program'] = None
    c1 = [x for x in getattr(sh, 'program_candidates', lambda *a: [])(None, srv.INSTALLER) if x]
    check(23, 'the program is looked for in one list (shared.program_candidates), by the engine and the window', bool(c1) and 'program_candidates' in inspect.getsource(m.find_program) and 'program_candidates' in inspect.getsource(srv.program))
    doc = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(inst))), 'docs', 'INSTALL.md')
    txt = open(doc, encoding='utf-8').read() if os.path.isfile(doc) else ''
    check(23, 'INSTALL.md no longer says the server ends after 25 s of silence (the code: 15 minutes)', bool(txt) and not re.search(r'closed for 25 s', txt))


def t24_pointer(inst):
    """a run again does not make this install the default over one the player chose since; --set-default does"""
    m = load(inst)
    stub(m)
    F = fresh('inst24')
    ptr = os.path.join(SCRATCH, 'ptr24', 'install.json')
    install(m, F, '--per-user', '--pointer', ptr)
    first = json.load(open(ptr))
    check(24, '(set-up) the first install wrote the pointer naming it', os.path.normcase(first.get('install', '')) == os.path.normcase(F), str(first)[:100])
    json.dump(dict(first, install=r'D:\Games\Other SF3PC install'), open(ptr, 'w'))
    install(m, F, '--per-user', '--pointer', ptr)
    now_ = json.load(open(ptr)).get('install')
    check(24, 'a Try again leaves the default the player chose since', now_ == r'D:\Games\Other SF3PC install', str(now_))
    rc, out = install(m, F, '--per-user', '--pointer', ptr, '--set-default')
    check(24, '--set-default makes this install the default again', os.path.normcase(json.load(open(ptr)).get('install', '')) == os.path.normcase(F), str(rc))


def t25_leftovers(inst):
    """round A's leftovers: the window's refusal text from its wording; a killed saves import's scratch folder is cleaned"""
    m = load(inst)
    srv = importlib.import_module('server')
    sh = importlib.import_module('shared')
    w = srv.wording()
    keys = ('msg.folder_is_drive', 'msg.folder_not_empty', 'msg.folder_too_long')
    check('L1', 'the wording file has the window\'s folder refusals', all(k in w for k in keys), str([k for k in keys if k not in w]))
    mirror = open(os.path.join(inst, 'gui', 'text', 'wording.txt'), encoding='utf-8').read()
    check('L1', 'and its wording.txt mirror has them', all(k + '\t' in mirror for k in keys))
    A = fresh('instL1')
    os.makedirs(A)
    open(os.path.join(A, 'mine.txt'), 'w').write('x')
    try: srv.api('/api/install', dict(folder=A, discs={}), {}); said = ''
    except RuntimeError as e: said = str(e)
    except Exception as e: said = type(e).__name__
    check('L1', 'the refusal the window gives is the wording\'s text', said == srv.t('msg.folder_not_empty', folder=A, others='mine.txt') and 'mine.txt' in said, said[:100])
    # a scratch folder a killed import left
    saves = fresh('savesL2')
    stale = os.path.join(saves, '.sf3pc_import_dead1')
    os.makedirs(os.path.join(stale, 'internal'))
    open(os.path.join(stale, 'internal', 'X.sf3sav'), 'wb').write(b'half')
    live = os.path.join(saves, '.sf3pc_import_live1')
    os.makedirs(live)
    lk = None
    if hasattr(sh, 'FileLock'):
        lk = sh.FileLock(os.path.join(live, 'sf3pc_install.lock')).acquire()
    src = os.path.join(SCRATCH, 'l2_backup.bkr')
    open(src, 'wb').write(b'backup')

    class CP:
        returncode, stdout, stderr = 0, 'sf3pc: 0 save(s) imported', ''
    real = m.subprocess.run
    m.subprocess.run = lambda *a, **k: CP()
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            m.saves_import(type('A', (), dict(paths=[src], saves=saves, program=sys.executable, to=None, replace=False, plan=False, replace_names=['internal/X']))())
    finally:
        m.subprocess.run = real
        if lk: lk.release()
    check('L2', 'a scratch folder a killed import left is removed at the next import', not os.path.exists(stale), str(sorted(os.listdir(saves))))
    check('L2', 'one whose import is still running is left alone', os.path.exists(live))


def t8(inst):
    """the window's local API: GET only for state, wording, job and ping; the token on every call; no cancel; quit refuses while a job runs; /app/ contained"""
    t8_api(inst)
    t8_quit(inst)

def setup_source(inst):
    """the setup window's server source: gui/server.py, and pcapp/setup_core.py where its logic moved (pcapp, 10 Dec 2026)"""
    out = ''
    for rel in (('gui', 'server.py'), ('pcapp', 'setup_core.py')):
        f = os.path.join(os.path.abspath(inst), *rel)
        if os.path.isfile(f): out += open(f, encoding='utf-8').read()
    return out


def lnk_of(path):
    """(TargetPath, WorkingDirectory) of a .lnk, read back through the Windows shell"""
    ps = "$l=(New-Object -ComObject WScript.Shell).CreateShortcut($env:LNK); [Console]::Out.Write($l.TargetPath + '|' + $l.WorkingDirectory)"
    r = subprocess.run(['powershell', '-NoProfile', '-NonInteractive', '-Command', ps], capture_output=True, text=True,
                       env=dict(os.environ, LNK=path), timeout=120)
    return tuple(r.stdout.strip().split('|', 1)) if r.returncode == 0 and '|' in r.stdout else (None, None)


def t26_shortcut(inst):
    """the optional shortcuts (--shortcut desktop,startmenu): .lnk files to the install's program, only when asked, only in the folders given"""
    m = load(inst)
    base = os.environ.get('SF3PC_SHORTCUT_TEST_DIR', os.path.join(SCRATCH, 'shortcut'))    # (never the real Desktop or Start menu)
    run = os.path.join(base, 'run_' + str(os.getpid()))
    shutil.rmtree(run, ignore_errors=True)
    desk, menu, F = os.path.join(run, 'desktop'), os.path.join(run, 'startmenu'), os.path.join(run, 'install')
    os.makedirs(F)
    for k in ('SF3PC_SHORTCUT_DESKTOP', 'SF3PC_SHORTCUT_STARTMENU'): os.environ.pop(k, None)
    rc, out = run_main(m, ['shortcut', F, 'desktop', '--shortcut-desktop-dir', desk])
    check(26, 'no program in the folder: no shortcut, exit 2, and it says why', rc == 2 and not os.path.exists(desk) and 'no sf3pc64.exe' in out, out[-120:])
    exe = os.path.join(F, 'sf3pc64.exe')
    open(exe, 'wb').write(b'MZ')
    rc, out = run_main(m, ['shortcut', F, 'desktop,startmenu', '--shortcut-desktop-dir', desk, '--shortcut-startmenu-dir', menu])
    ld, lm = os.path.join(desk, m.SHORTCUT_NAME), os.path.join(menu, m.SHORTCUT_NAME)
    check(26, 'both shortcuts are made in the folders given', rc == 0 and os.path.isfile(ld) and os.path.isfile(lm), out[-200:])
    check(26, "the desktop one targets the install's program with the install folder as its working directory",
          lnk_of(ld) == (exe, F), str(lnk_of(ld)))
    check(26, 'the Start menu one does too', lnk_of(lm) == (exe, F), str(lnk_of(lm)))
    shutil.rmtree(desk); shutil.rmtree(menu)
    rc, out = run_main(m, ['shortcut', F, 'startmenu', '--shortcut-startmenu-dir', menu])
    check(26, 'one place only: the other folder is left alone', os.path.isfile(lm) and not os.path.exists(desk))
    rc, out = run_main(m, ['shortcut', F, 'desktop,taskbar', '--shortcut-desktop-dir', desk])
    check(26, 'an unknown place is refused before anything is made', rc not in (0, None) and not os.path.exists(desk), str(rc))
    # the environment variables name the folders when no argument does (how the tests keep off the real ones)
    os.environ['SF3PC_SHORTCUT_DESKTOP'] = desk
    try: rc, out = run_main(m, ['shortcut', F, 'desktop'])
    finally: os.environ.pop('SF3PC_SHORTCUT_DESKTOP', None)
    check(26, 'SF3PC_SHORTCUT_DESKTOP names the folder when no argument does', rc == 0 and os.path.isfile(ld), out[-200:])
    # an install: none by default, the shortcut with --shortcut (the disc reading stood in for)
    stub(m, find_program=True)
    prog = os.path.join(run, 'prog', 'sf3pc64.exe')
    os.makedirs(os.path.dirname(prog)); open(prog, 'wb').write(b'MZ')
    shutil.rmtree(desk); shutil.rmtree(menu)
    os.environ['SF3PC_SHORTCUT_DESKTOP'], os.environ['SF3PC_SHORTCUT_STARTMENU'] = desk, menu
    try:
        I1 = os.path.join(run, 'inst_plain')
        install(m, I1, '--portable', '--program', prog)
        check(26, 'an install without --shortcut makes none', not os.path.exists(desk) and not os.path.exists(menu))
        I2 = os.path.join(run, 'inst_lnk')
        rc, out = install(m, I2, '--portable', '--program', prog, '--shortcut', 'desktop,startmenu')
        check(26, 'an install with --shortcut makes both, to its own program', rc == 0 and lnk_of(ld) == (os.path.join(I2, 'sf3pc64.exe'), I2)
              and os.path.isfile(lm), out[-200:])
    finally:
        for k in ('SF3PC_SHORTCUT_DESKTOP', 'SF3PC_SHORTCUT_STARTMENU'): os.environ.pop(k, None)
    # the window: the tick box is off by default, the server passes it only when ticked, the wording is in the file and its mirror
    gui = os.path.join(inst, 'gui')
    js = open(os.path.join(gui, 'static', 'app.js'), encoding='utf-8').read()
    check(26, "the window's tick box starts unticked and sits on the portable install page", 'shortcut: false' in js and "id: 'shortcut-box'" in js)
    srv = setup_source(inst)
    check(26, 'the server adds --shortcut only for a portable install whose box was ticked', "portable and body.get('shortcut')" in srv)
    w = importlib.import_module('server').wording()
    keys = ('ui.where.shortcut', 'ui.where.shortcut_box', 'ui.where.shortcut_help')
    mirror = open(os.path.join(gui, 'text', 'wording.txt'), encoding='utf-8').read()
    check(26, 'its wording is in wording.xlsx and the mirror', all(k in w and k + '	' in mirror for k in keys))
    shutil.rmtree(run, ignore_errors=True)


def t27_preflight(inst):
    """the builder's check-only run: a failure stops the install before anything is built or placed; a pipeline without --check skips it"""
    m = load(inst)
    stub(m)
    import banks
    F = fresh('inst27')
    old_hook = os.environ.get('SF3PC_TEST_STEPS')
    os.environ['SF3PC_TEST_STEPS'] = 'preflight=fail'
    try:
        ran = []
        m.step_banks = lambda folder, rec, discs: ran.append(1)
        rc, out = install(m, F, '--per-user', '--pointer', 'none', '--pipeline', discs=('S3', 'S1', 'S2'))
        check(27, 'a failed check ends the install with exit 2, the builder\'s BAD line shown ("builder said:")',
              rc == 2 and 'builder said: test hook: a disc the build cannot use.' in out, f'{rc} {out[-200:]}')
        check(27, 'and nothing was installed or built', not ran and not os.path.isdir(os.path.join(F, 'S3')) and 'preflight.log' in out, out[-120:])
        rc, out = install(m, fresh('inst27b'), '--per-user', '--pointer', 'none', '--pipeline', '--no-preflight', discs=('S3', 'S1', 'S2'))
        check(27, '--no-preflight skips it', rc == 0 and 'preflight' not in out, f'{rc}')
        rc, out = install(m, fresh('inst27c'), '--per-user', '--pointer', 'none', discs=('S3', 'S1', 'S2'))
        check(27, 'an install with no pipeline has no check', rc == 0 and 'preflight' not in out, f'{rc}')
    finally:
        if old_hook is None: os.environ.pop('SF3PC_TEST_STEPS', None)
        else: os.environ['SF3PC_TEST_STEPS'] = old_hook
    d = scratch('fakeroot', 'tools', 'builder')
    open(os.path.join(d, 'build.py'), 'w').write("ap.add_argument('--force')\n")
    check(27, 'a pipeline whose build.py has no --check is "not available"', not banks.preflight_available(os.path.join(SCRATCH, 'fakeroot')))
    open(os.path.join(d, 'build.py'), 'w').write("ap.add_argument('--check')\n")
    check(27, '... one with --check but no checkrun.py too', not banks.preflight_available(os.path.join(SCRATCH, 'fakeroot')))
    open(os.path.join(d, 'checkrun.py'), 'w').write('\n')
    check(27, '... and one with both is', banks.preflight_available(os.path.join(SCRATCH, 'fakeroot')))
    check(27, 'the window knows the step (server regex, page stage)',
          'identify|preflight|files' in setup_source(inst)
          and "step === 'preflight'" in open(os.path.join(inst, 'gui', 'static', 'app.js'), encoding='utf-8').read())


def t30_relink_back(inst):
    """(s1crash, 9 Dec 2026) S1's transplanted code is turned back through the battle modules' maps only (banks.relink_back)"""
    m = load(inst)
    import banks
    work = fresh('t30')
    def maps(**mods):
        for d in ('relinked', 'modules_high'):
            shutil.rmtree(os.path.join(work, 'new_opt', d), ignore_errors=True)
        for name, lines in mods.items():
            d, mod = name.split('__') if '__' in name else ('relinked', name)
            p = scratch('t30', 'new_opt', d, mod + '.BIN.map')
            open(p, 'w', encoding='utf-8').write(f'{mod}: header\n' + ''.join(f'{a} -> {b}     16 bytes\n' for a, b in lines))
    # SF3Sync 6697646e's case: X012's x012_field_u8 and X026's x026_ailing relinked to the same address; X007's
    # x007_unit_obj and X008's x008_item_info too (X026 and X008 sort after X012 and X007)
    maps(X007=[('0605B9F4', '06059ED4')], X008=[('0605A6E4', '06059ED4')], X012=[('0607AE64', '0607ACE0'), ('06070384', '06070384')],
         X026=[('0607B028', '0607ACE0')], modules_high__X026=[('0607B028', '0607ACE0')])
    back = banks.relink_back(work)
    check(30, 'a relinked address two modules share turns back to the battle module\'s function (X012, X007), not X026\'s or X008\'s',
          back.get(0x0607ACE0) == 0x0607AE64 and back.get(0x06059ED4) == 0x0605B9F4, str({f'{k:08X}': f'{v:08X}' for k, v in back.items()}))
    check(30, 'a function kept at its address is no entry', 0x06070384 not in back)
    base = bytes(64)
    built = bytes(64)
    changed = bytearray(64); struct.pack_into('>II', changed, 8, 0x0607ACE0, 0x06059ED4)
    out = banks.overlay(base, built, bytes(changed), [(0x06054508, 0x06054510)], back, 0x06054500)
    check(30, 'the transplanted code\'s words name the original functions', struct.unpack_from('>II', out, 8) == (0x0607AE64, 0x0605B9F4),
          ' '.join(f'{v:08X}' for v in struct.unpack_from('>II', out, 8)))
    maps(X011=[('06068100', '0606A000')], X012=[('06070200', '0606A000')])
    try: banks.relink_back(work); said = ''
    except RuntimeError as e: said = str(e)
    check(30, 'two battle modules giving one relinked address two originals stop the step', '0606A000' in said and 'X011' in said and 'X012' in said, said)
    maps(X012=[('06070200', '0607ACE0')], X013=[('0607ACE0', '0607ACE0')])
    try: banks.relink_back(work); said = ''
    except RuntimeError as e: said = str(e)
    check(30, '... a function kept at that address counts', '0607ACE0' in said, said)


def t31_patch_folder(inst):
    """(9 Dec 2026) the install's own translation Patches folder reaches the shared pipeline as SF3_PATCH_FOLDER, and the
    pipeline steps' inputs name it only when one is linked"""
    m = load(inst)
    rec = dict(sources={'S3': dict(content_sha1='a' * 40)}, pipeline=dict(tools_sha1='t', decomp_sha1='d'))
    before = {n: m.step_sig(rec, n) for n in ('pipeline:ports', 'pipeline:pd', 'banks')}
    os.environ['SF3_PATCH_FOLDER'] = 'C:/somewhere/else'
    got = m.patch_folder_env(rec)
    check(31, 'no translation linked: a variable already in the environment is dropped', got is None and 'SF3_PATCH_FOLDER' not in os.environ)
    rec['sources']['translation'] = dict(path='X:/Patches', state='wrong', items={})
    check(31, '... and a folder that is not the Patches folder is not passed', m.patch_folder_env(rec) is None)
    check(31, "without a linked folder the pipeline steps' inputs are as before (an upgrade redoes nothing)",
          all(m.step_sig(rec, n) == before[n] for n in before) and all('translation' not in before[n] for n in before))
    rec['sources']['translation'] = dict(path='X:/Patches', state='ok', items={'English Translation Sc1': 'f' * 40})
    got = m.patch_folder_env(rec)
    check(31, "a linked folder is the pipeline's SF3_PATCH_FOLDER", got == 'X:/Patches' and os.environ.get('SF3_PATCH_FOLDER') == 'X:/Patches')
    import banks
    check(31, "... and the builder's runs get it", banks.builder_env('d', 't').get('SF3_PATCH_FOLDER') == 'X:/Patches')
    sig1 = m.step_sig(rec, 'banks')
    rec['sources']['translation']['items'] = {'English Translation Sc1': 'e' * 40}
    check(31, "the ports and banks steps' inputs name the folder's items (another folder content runs them again)",
          'translation' in sig1 and m.step_sig(rec, 'banks') != sig1 and 'translation' in m.step_sig(rec, 'pipeline:ports'))
    os.environ.pop('SF3_PATCH_FOLDER', None)


# ---- (tpfhook, 9 Dec 2026) an original's English files from the translation's Patches folder --------------------------
def dirrec(name, lba, size, flags=0):
    """an ISO 9660 directory record"""
    n = name.encode() + (b';1' if name not in ('\0', '\1') else b'')
    r = bytearray(33 + len(n))
    r[2:6] = struct.pack('<I', lba); r[6:10] = struct.pack('>I', lba)
    r[10:14] = struct.pack('<I', size); r[14:18] = struct.pack('>I', size)
    r[25] = flags; r[32] = len(n); r[33:] = n
    if len(r) & 1: r += b'\0'
    r[0] = len(r)
    return bytes(r)


def synth_track(files, extra=(), product=b'GS-9203   V1.001', end=None):
    """a made-up 2,048-byte data track (SYNTHETIC: no disc data): a system area with a product code and version at 0x20, the
    volume descriptor, the root directory at sector 18, FILES [(name, lba, bytes)] from sector 20; EXTRA [(name, lba, size)]:
    directory entries outside it (an audio track's). -> (the track's bytes, its sectors)"""
    end = end or max(lba + (len(b) + 2047) // 2048 for _, lba, b in files)
    d = dirrec('\0', 18, 2048, 2) + dirrec('\1', 18, 2048, 2) + b''.join(dirrec(n, lba, len(b)) for n, lba, b in files) \
        + b''.join(dirrec(n, lba, size) for n, lba, size in extra)
    t = bytearray(end * 2048)
    t[0:16] = b'TEST BOOT SECTOR'
    t[0x20:0x30] = product
    pvd = 16 * 2048
    t[pvd:pvd + 8] = b'\x01CD001\x01\x00'
    t[pvd + 80:pvd + 88] = struct.pack('<I', end) + struct.pack('>I', end)
    t[pvd + 156:pvd + 190] = dirrec('\0', 18, len(d), 2)[:34]
    t[18 * 2048:18 * 2048 + len(d)] = d
    for n, lba, b in files: t[lba * 2048:lba * 2048 + len(b)] = b
    return bytes(t), end


# the made-up S3 disc: X003.BIN (code a unit stands for), X5TEST.BIN (text), A.CHR (art), PLAIN.BIN (the same in both), the
# audio track's directory entry (CDDA2) past the data track; its English form: the text a whole new file that grows (3
# sectors: it moves to the data track's end), two bytes of the art and of the code changed (DFR edits), CDDA2 empty at the end
SYN_CODE, SYN_TEXT, SYN_ART, SYN_PLAIN = bytes(range(256)) * 16, b'J' * 1000, b'c' * 2048, b'p' * 100
SYN_TEXT_EN, SYN_ART_EN = b'E' * 5000, b'AB' + b'c' * 2046
SYN_CODE_EN = bytes([0x55, 0x66]) + SYN_CODE[2:]


def synth_original(d):
    """the made-up original S3 disc in D: a .cue with its data track (2,048-byte sectors) and an audio track. -> the .cue"""
    track, end = synth_track([('X003.BIN', 20, SYN_CODE), ('X5TEST.BIN', 22, SYN_TEXT), ('A.CHR', 23, SYN_ART), ('PLAIN.BIN', 24, SYN_PLAIN)],
                             extra=[('CDDA2', 25 + 150, 200 * 2048)])
    os.makedirs(d, exist_ok=True)
    open(os.path.join(d, 's3.iso'), 'wb').write(track)
    open(os.path.join(d, 's3_t2.bin'), 'wb').write(bytes(range(256)) * (200 * 2352 // 256) + bytes(200 * 2352 % 256))
    cue = os.path.join(d, 's3.cue')
    open(cue, 'w').write('FILE "s3.iso" BINARY\n  TRACK 01 MODE1/2048\n    INDEX 01 00:00:00\n'
                         'FILE "s3_t2.bin" BINARY\n  TRACK 02 AUDIO\n    INDEX 00 00:00:00\n    INDEX 01 00:02:00\n')
    return cue


def synth_patches(d):
    """the made-up Patches folder in D: the translation's two items (metadata.json each), the S3 product folder with the text as a
    whole file and the art's and code's edits as DFR lines, and an item that is not the translation's"""
    t1, t2 = os.path.join(d, 'English Translation Sc1'), os.path.join(d, 'English Translation Sc2-PD')
    for p in (t1, t2, os.path.join(d, 'Some Fix')): os.makedirs(p, exist_ok=True); open(os.path.join(p, 'metadata.json'), 'w').write('{}')
    os.makedirs(os.path.join(t2, 'GS-9203', 'V1.001'), exist_ok=True)
    open(os.path.join(t2, 'GS-9203', 'X5TEST.BIN'), 'wb').write(SYN_TEXT_EN)
    open(os.path.join(t2, 'GS-9203', 'A.CHR.DFR'), 'w').write('; made up\r\n0000,6363,4142\r\n')
    open(os.path.join(t2, 'GS-9203', 'V1.001', 'X003.BIN.DFR'), 'w').write('0000,0001,5566\r\n')
    return d


class StandInMaker:
    """patch_view's interface (make_folder, sig_for, PatchError) for a pipeline that has none: make_folder writes the made-up
    disc's English form as an installed disc folder (the files, _disc/system.bin, layout.txt), as the pipeline's maker makes
    it of the made-up disc and Patches folder above"""
    class PatchError(Exception):
        pass

    def __init__(self, sig='s1'):
        self.sig, self.made = sig, 0

    def sig_for(self, source, patches):
        return self.sig if os.path.isfile(os.path.join(patches, 'English Translation Sc2-PD', 'GS-9203', 'X5TEST.BIN')) else ''

    def make_folder(self, original, patches, tag, out, log=print):
        if tag != 'S3': raise self.PatchError('not S3')
        self.made += 1
        files = [('X003.BIN', 20, SYN_CODE_EN), ('A.CHR', 23, SYN_ART_EN), ('PLAIN.BIN', 24, SYN_PLAIN), ('X5TEST.BIN', 25, SYN_TEXT_EN)]
        track, end = synth_track(files, extra=[('CDDA2', 28, 0)], end=28)
        os.makedirs(os.path.join(out, '_disc'), exist_ok=True)
        open(os.path.join(out, '_disc', 'system.bin'), 'wb').write(track[:20 * 2048])
        for n, lba, b in files: open(os.path.join(out, n), 'wb').write(b)
        open(os.path.join(out, 'layout.txt'), 'w', newline='\n').write(f'SF3PC-DISC 1\nDATA 1 MODE1/2352 0 {end}\nSYSTEM 20 _disc/system.bin\nLEADOUT {end}\n')
        return out


def patch_rec(m, cue, patches, take=('S3',)):
    """an install record as identify and the plan leave it: the original S3 (its content hash), the Patches folder (ok)"""
    return dict(sources={'S3': dict(path=cue, content_sha1='o' * 40, tracks=[dict(sha1='t')], known='kS3'),
                         'translation': dict(path=patches, state='ok', items={'English Translation Sc2-PD': 'i' * 40})},
                pipeline=dict(commit='c', export=None, decomp_sha1='d', tools_sha1='t'), patch_text={'S3': 's1'}, take_folder=list(take))


def t32_patch_plan(inst):
    """(tpfhook) which scenarios take their text from the Patches folder, and which take their files from it (S3 with no pipeline step)"""
    m = load(inst)
    F = fresh('t32')
    pv = StandInMaker()
    m.patch_view_mod = lambda: pv
    pat = synth_patches(scratch('t32p', 'Patches'))
    rec = dict(sources={'translation': dict(path=pat, state='ok', items={})})
    with contextlib.redirect_stdout(io.StringIO()):
        text, take = m.plan_patch_text(F, rec, {'S3': 'S3.cue'}, lambda s: False)
    check(32, 'an original S3, the folder linked, no pipeline: its text and its files come from the folder', text == {'S3': 's1'} and take == ['S3']
          and rec['patch_text'] == text and rec['take_folder'] == ['S3'], f'{text} {take}')
    with contextlib.redirect_stdout(io.StringIO()):
        text, take = m.plan_patch_text(F, rec, {'S3': 'S3.cue', 'S1': 'S1.cue'}, lambda s: True)
    check(32, '... with a pipeline step for it: its text from the folder (the pipeline\'s), its files the original\'s', text == {'S3': 's1', 'S1': 's1'} and take == [], f'{text} {take}')
    with contextlib.redirect_stdout(io.StringIO()):
        text, take = m.plan_patch_text(F, rec, {}, lambda s: False)
    check(32, 'a scenario with a translated image (not among the originals) takes nothing from the folder', text == {} and take == [])
    pv.sig = ''
    with contextlib.redirect_stdout(io.StringIO()):
        text, take = m.plan_patch_text(F, rec, {'S3': 'S3.cue'}, lambda s: False)
    check(32, 'a disc the folder has no patches for (sig_for "") keeps its own text', text == {} and take == [])
    pv.sig = 's1'
    rec['sources']['translation']['state'] = 'wrong'
    with contextlib.redirect_stdout(io.StringIO()):
        text, take = m.plan_patch_text(F, rec, {'S3': 'S3.cue'}, lambda s: False)
    check(32, 'a folder that is not the translation\'s Patches folder gives nothing', text == {} and take == [])
    rec['sources']['translation']['state'] = 'ok'
    m.patch_view_mod = lambda: None
    with contextlib.redirect_stdout(io.StringIO()):
        text, take = m.plan_patch_text(F, rec, {'S3': 'S3.cue', 'S1': 'S1.cue'}, lambda s: s == 'S1')
    check(32, 'a pipeline from before patch_view: no text from the folder, but S3 with no pipeline step is planned from it (its files step says why it cannot)',
          text == {} and take == ['S3'], f'{text} {take}')
    m.patch_view_mod = lambda: pv
    rec.update(patch_text={'S3': 'old'}, take_folder=['S3'])
    with contextlib.redirect_stdout(io.StringIO()):
        text, take = m.plan_patch_text(F, rec, {'S3': 'S3.cue'}, lambda s: False, absent={'S3'})
    check(32, 'an image that is not here (an upgrade with a drive away) keeps its recorded plan', text == {'S3': 'old'} and take == ['S3'])
    os.makedirs(os.path.join(F, 'pipeline', 'english', 'S3'), exist_ok=True)
    open(os.path.join(F, 'pipeline', 'english', 'S3.json'), 'w').write('{}')
    with contextlib.redirect_stdout(io.StringIO()):
        m.plan_patch_text(F, rec, {'S3': 'S3.cue'}, lambda s: True)
    check(32, 'a made folder no longer planned (S3 now with a pipeline step) is removed', not os.listdir(os.path.join(F, 'pipeline', 'english')))


def t33_files_from_folder(inst):
    """(tpfhook) the S3 files step from the English files made from the Patches folder: text and art from it, code and boot code and audio the original's; made once"""
    m = load(inst)
    import discid
    F = fresh('t33')
    cue = synth_original(scratch('t33d'))
    pat = synth_patches(scratch('t33p', 'Patches'))
    real = m.patch_view_mod()
    pv = real or StandInMaker()
    made_n = [0]
    real_make = pv.make_folder
    def counted(*a, **k):
        made_n[0] += 1
        return real_make(*a, **k)
    pv.make_folder = counted
    m.patch_view_mod = lambda: pv
    m.UNITS.update(rows=[dict(name='x003_test', disc='S3', file='X003.BIN', offset=0, size=16, crc=0)], sha1='u', src='test')
    try:
        rec = patch_rec(m, cue, pat)
        rec['patch_text'] = {'S3': pv.sig_for(cue, pat)}
        with contextlib.redirect_stdout(io.StringIO()) as out:
            m.step_files(F, rec, 'S3', 0)
        d = os.path.join(F, 'S3')
        rd = lambda n: open(os.path.join(d, n), 'rb').read()
        check(33, f"the text and art are the made folder's ({'the pipeline' if real else 'a stand-in'}'s maker)",
              rd('X5TEST.BIN') == SYN_TEXT_EN and rd('A.CHR') == SYN_ART_EN, out.getvalue()[-300:])
        check(33, "the code file a unit stands for and the unchanged file are the original's", rd('X003.BIN') == SYN_CODE and rd('PLAIN.BIN') == SYN_PLAIN)
        sysb = rd(os.path.join('_disc', 'system.bin'))
        check(33, "the boot sectors are the original's, the directory the made folder's (the text's new place and size)",
              sysb[:16] == b'TEST BOOT SECTOR' and dirrec('X5TEST.BIN', 25, len(SYN_TEXT_EN))[2:18] in sysb)
        lay = open(os.path.join(d, 'layout.txt')).read()
        check(33, "the original's audio track, after the made folder's data track (28 sectors)", 'DATA 1 MODE1/2352 0 28' in lay and 'AUDIO 2 28 178 _disc/track02.bin' in lay
              and rd(os.path.join('_disc', 'track02.bin')) == open(os.path.join(os.path.dirname(cue), 's3_t2.bin'), 'rb').read(), lay)
        sc = rec['scenarios']['S3']
        ft = sc.get('folder_text') or {}
        check(33, 'the record: folder_text names the taken text and art, the kept code, the made folder; each taken file says "patches"',
              set(ft.get('files', {})) == {'X5TEST.BIN', 'A.CHR'} and ft['files']['A.CHR']['kind'] == 'art' and set(ft.get('original_code', {})) == {'X003.BIN'}
              and ft.get('made') == 'pipeline/english/S3' and sc['build']['files']['X5TEST.BIN'].get('source') == 'patches' and 'linked_text' not in sc, json.dumps(ft)[:300])
        with contextlib.redirect_stdout(io.StringIO()):
            m.step_files(F, rec, 'S3', 0)
        check(33, 'run again with the same inputs: the made folder is kept, not made again', made_n[0] == 1, f'{made_n[0]} makes')
        os.remove(os.path.join(F, 'pipeline', 'english', 'S3', 'PLAIN.BIN'))
        with contextlib.redirect_stdout(io.StringIO()):
            m.step_files(F, rec, 'S3', 0)
        check(33, '... a made folder with a file gone is made again', made_n[0] == 2, f'{made_n[0]} makes')
        rec['sources']['S3']['content_sha1'] = 'x' * 40
        with contextlib.redirect_stdout(io.StringIO()):
            m.step_files(F, rec, 'S3', 0)
        check(33, '... and so is one whose original disc changed', made_n[0] == 3, f'{made_n[0]} makes')
        sig = m.step_sig(rec, 'files:S3')
        check(33, "the step's inputs: the original, the patch files' fingerprint, the maker, the unit table",
              set(sig) == {'S3', 'patches S3', 'patches content', 'english maker', 'units_table'} and sig['patches S3'] == rec['patch_text']['S3'], str(sig))
        rec['patch_text']['S3'] = 'other'
        check(33, '... another fingerprint is another input (the step runs again)', m.step_sig(rec, 'files:S3') != sig)
        files = m.hash_tree(F)
        check(33, "the made folder is a work folder: not in the record's files", not any(k.startswith('pipeline/') for k in files) and 'S3/X5TEST.BIN' in files)
        open(os.path.join(pat, 'English Translation Sc2-PD', 'GS-9203', 'A.CHR.DFR'), 'w').write('0000,FFFF,4142\r\n')
        rec['sources']['S3']['content_sha1'] = 'y' * 40
        if real:
            try:
                with contextlib.redirect_stdout(io.StringIO()): m.step_files(F, rec, 'S3', 0)
                said = ''
            except SystemExit as ex: said = str(ex.code)
            check(33, "an edit whose old bytes are not the disc's stops the step, naming the file", 'A.CHR' in said and 'Patches folder' in said, said[:200])
        else:
            check(33, "(the pipeline has no maker: the stand-in's run stands for the old-bytes check)", True)
    finally:
        pv.make_folder = real_make
        m.UNITS.update(rows=[], sha1=None, src=None)


def t34_trv_patch(inst):
    """(tpfhook) the trv step: a scenario whose text comes from the Patches folder takes the English layout values (extract patch=True); a translated image keeps its own"""
    m = load(inst)
    import discid
    F = fresh('t34')
    calls = []

    class TV:
        class Mismatch(Exception): pass
        @staticmethod
        def sites(): return dict(sites=[dict(id='A', default=1, english=5), dict(id='B', default=2, english=6)])
        @staticmethod
        def defaults(doc): return {s['id']: s['default'] for s in doc['sites']}
        @staticmethod
        def extract(discs, translated, doc=None, patch=False):
            calls.append((dict(discs), dict(translated), patch))
            v, src = TV.defaults(doc), {}
            for t in discs:
                if translated.get(t): v['A'], src['A'] = 7, t
            if patch:
                for s in doc['sites']:
                    if s['id'] not in src: v[s['id']], src[s['id']] = s['english'], 'patch folder'
            return v, src
        @staticmethod
        def write_json(values, path, doc=None):
            json.dump({'format': 1, 'values': values}, open(path, 'w'))

    real_import = discid.sf3sync_import
    discid.sf3sync_import = lambda *n: [TV] if n == ('transl_values',) else real_import(*n)
    try:
        rec = dict(sources={'S3': dict(path='s3.cue', content_sha1='o' * 40), 'S1': dict(path='s1.cue', content_sha1='p' * 40),
                            'linked:S1': dict(path='s1en.cue', content_sha1='q' * 40), 'S2': dict(path='s2.cue', content_sha1='r' * 40),
                            'translation': dict(path='Patches', state='ok', items={})},
                   pipeline=dict(tools_sha1='t', decomp_sha1='d'), patch_text={'S3': 's1', 'S1': 's1'})
        check(34, 'the scenarios: S3 from the folder; S1 has a translated image (it wins); S2 neither', m.trv_patch(rec) == {'S3': 's1'} and set(m.trv_sources(rec)) == {'S1'})
        with contextlib.redirect_stdout(io.StringIO()):
            m.step_trv(F, rec)
        v = lambda s: json.load(open(os.path.join(F, 'translation', f'trv_{s}.json')))['values']
        check(34, "S3 (text from the folder) takes the engine's English table: the translated images' values, then sites.json english "
              "(extract patch=True)", v('S3') == {'A': 7, 'B': 6} and ({'S1': 's1en.cue'}, {'S1': True}, True) in calls, str(calls))
        check(34, "S1 keeps its translated image's own values first, the English table for the rest",
              v('S1') == {'A': 7, 'B': 6} and ({'S1': 's1en.cue'}, {'S1': True}, False) in calls, str(calls))
        check(34, 'S2 gets no file', not os.path.exists(os.path.join(F, 'translation', 'trv_S2.json')))
        tv_ = rec['translation_values']['scenarios']['S3']
        check(34, 'the record names the folder as the source', tv_.get('source') == 'patch folder' and tv_.get('english') == 1
              and tv_.get('from_other_images') == 1 and tv_.get('differ') == 2, str(tv_))
        sig = m.step_sig(rec, 'trv')
        check(34, "the step's inputs name the folder's scenarios and the rule", sig.get('patch folder S3') == 's1' and 'patch folder S1' not in sig
              and sig.get('rule') == m.TRV_RULE, str(sig))
        rec2 = dict(rec, patch_text={})
        check(34, '... and an install with no text from the folder has only its image, the reader and the rule',
              set(m.step_sig(rec2, 'trv')) == {'translation image S1', 'translation_reader', 'rule'})
        rec['patch_text'] = {}
        with contextlib.redirect_stdout(io.StringIO()):
            m.step_trv(F, rec)
        check(34, 'a scenario no longer from the folder loses its file', not os.path.exists(os.path.join(F, 'translation', 'trv_S3.json')))
    finally:
        discid.sf3sync_import = real_import


def t35_patch_env(inst):
    """(tpfhook) the pipeline's views go under the install; with no Patches folder none is used; an old pipeline's S3-alone install stops with a reason"""
    m = load(inst)
    keep = {k: os.environ.get(k) for k in ('SF3_PATCH_FOLDER', 'SF3_VIEW_DIR', 'SF3_NO_DEV_DISCS')}
    try:
        F = fresh('t35')
        rec = dict(sources={'translation': dict(path='X:/Patches', state='ok', items={})})
        m.patch_folder_env(rec, F)
        check(35, "a linked folder: the pipeline's views (SF3_VIEW_DIR) under the install's work folder pipeline/views",
              os.path.normcase(os.environ.get('SF3_VIEW_DIR', '')) == os.path.normcase(os.path.join(F, 'pipeline', 'views')))
        rec['sources']['translation']['state'] = 'missing'
        m.patch_folder_env(rec, F)
        check(35, "none linked: no folder and no view folder, and the pipeline takes no developer's default (SF3_NO_DEV_DISCS)",
              'SF3_PATCH_FOLDER' not in os.environ and 'SF3_VIEW_DIR' not in os.environ and os.environ.get('SF3_NO_DEV_DISCS') == '1')
        for rel in ('pipeline/views/k/X5A.BIN', 'pipeline/english/S3/X5A.BIN', 'pipeline/from_disc/k/a.bin'):
            p = scratch('t35', *rel.split('/'))
            open(p, 'wb').write(b'x')
        files = m.hash_tree(F)
        check(35, "the views and the made folder are not in the record's files; the pipeline's outputs are", set(files) == {'pipeline/from_disc/k/a.bin'}, str(sorted(files)))
        # an install of an original S3 with the folder and a pipeline from before patch_view: the files step says why it stops
        real_files = m.step_files
        stub(m)
        m.step_files = real_files
        m.patch_view_mod = lambda: None
        pat = synth_patches(scratch('t35p', 'Patches'))
        G = fresh('t35i')
        rc, out = install(m, G, '--per-user', '--pointer', 'none', '--translation', pat)
        r = record(G)
        check(35, "an old pipeline (no patch_view): the S3 files step stops and says so; nothing Japanese is installed unasked",
              'patch_view' in str(rc) and r['steps'].get('files:S3', {}).get('state') == 'failed' and r.get('take_folder') == ['S3']
              and not os.path.isdir(os.path.join(G, 'S3')), f'{rc} {out[-200:]}')
    finally:
        for k, v in keep.items():
            if v is None: os.environ.pop(k, None)
            else: os.environ[k] = v

def t36_trv_english(inst):
    """(trvall, 9 Dec 2026) every scenario whose text is English gets the engine's English table (its own image first, the
    other translated images in source order, then sites.json english); an English release (S1 USA) counts; Japanese text none"""
    m = load(inst)
    import discid
    F = fresh('t36')
    calls = []
    VALS = {'S3': {'A': 7}, 'S2': {'A': 8, 'B': 9}}

    class TV:
        class Mismatch(Exception): pass
        @staticmethod
        def sites(): return dict(source_order=['S3', 'PD', 'S2', 'S1'],
                                 sites=[dict(id='A', default=1, english=5), dict(id='B', default=2, english=6)])
        @staticmethod
        def defaults(doc): return {s['id']: s['default'] for s in doc['sites']}
        @staticmethod
        def extract(discs, translated, doc=None, patch=False):
            calls.append((dict(discs), dict(translated), patch))
            v, src = TV.defaults(doc), {}
            for t in doc['source_order']:
                if translated.get(t) and discs.get(t):
                    for k, x in VALS.get(t, {}).items():
                        if k not in src: v[k], src[k] = x, t
            if patch:
                for s in doc['sites']:
                    if s['id'] not in src: v[s['id']], src[s['id']] = s['english'], 'patch folder'
            return v, src
        @staticmethod
        def write_json(values, path, doc=None):
            json.dump({'format': 1, 'values': values}, open(path, 'w'))

    hdr = lambda region, tr=False: dict(state='ok', region=region, translated=tr)
    real_import = discid.sf3sync_import
    discid.sf3sync_import = lambda *n: [TV] if n == ('transl_values',) else real_import(*n)
    v = lambda s: json.load(open(os.path.join(F, 'translation', f'trv_{s}.json')))['values']
    have = lambda s: os.path.exists(os.path.join(F, 'translation', f'trv_{s}.json'))
    try:
        # S1 USA with Japanese S2 and S3 originals, no translation at all
        rec = dict(sources={'S1': dict(path='s1.cue', content_sha1='u' * 40, header=hdr('USA')),
                            'S2': dict(path='s2.cue', content_sha1='j' * 40, header=hdr('Japan')),
                            'S3': dict(path='s3.cue', content_sha1='k' * 40, header=hdr('Japan'))},
                   pipeline=dict(tools_sha1='t', decomp_sha1='d'))
        check(36, 'S1 USA is an English release; the Japanese originals are not', m.trv_release(rec) == {'S1': 'u' * 40} and m.trv_english(rec) == ['S1'])
        with contextlib.redirect_stdout(io.StringIO()):
            m.step_trv(F, rec)
        check(36, "S1 USA takes the English layout values (no image, extract patch=True); S2 and S3 (Japanese text) get no file",
              v('S1') == {'A': 5, 'B': 6} and ({}, {}, True) in calls and not have('S2') and not have('S3'), str(calls))
        r1 = rec['translation_values']['scenarios']['S1']
        check(36, "the record says why", r1.get('text') == 'English release' and r1.get('source') == 'english release' and r1.get('english') == 2, str(r1))
        check(36, "the step's inputs name the release", m.step_sig(rec, 'trv').get('english release S1') == 'u' * 40)
        # translated S2 and S3 images, S1 USA: each English scenario's own image first, then the others (S3, PD, S2, S1), then english
        rec['sources'].update({'linked:S2': dict(path='s2en.cue', content_sha1='m' * 40), 'linked:S3': dict(path='s3en.cue', content_sha1='n' * 40)})
        calls.clear()
        with contextlib.redirect_stdout(io.StringIO()):
            m.step_trv(F, rec)
        check(36, "S3's file: its own A, then S2's B (another translated image)", v('S3') == {'A': 7, 'B': 9}, str(v('S3')))
        check(36, "S2's file: its own A and B first", v('S2') == {'A': 8, 'B': 9}, str(v('S2')))
        check(36, "S1 USA: the engine table (S3's A wins in source order, S2's B)", v('S1') == {'A': 7, 'B': 9}, str(v('S1')))
        check(36, 'one engine table read with every translated image and patch=True',
              ({'S2': 's2en.cue', 'S3': 's3en.cue'}, {'S2': True, 'S3': True}, True) in calls, str(calls))
        # a translated S1 image is not an English release (its own image is the source)
        rec['sources']['linked:S1'] = dict(path='s1en.cue', content_sha1='q' * 40)
        check(36, 'a scenario with a translated image is not counted as a release', m.trv_release(rec) == {})
        # Japanese text again: the file goes
        rec = dict(sources={'S2': dict(path='s2.cue', content_sha1='j' * 40, header=hdr('Japan'))}, pipeline=dict(tools_sha1='t', decomp_sha1='d'))
        with contextlib.redirect_stdout(io.StringIO()):
            m.step_trv(F, rec)
        check(36, 'a scenario whose text is no longer English loses its file', not have('S1') and not have('S2') and not have('S3'))
    finally:
        discid.sf3sync_import = real_import



def lhttp(url, path, method='GET', cookie=None, body=None, headers=None, timeout=120):
    """(status, headers, bytes) of one request to the launcher's server (its page's cookie, extra headers); refused: (0, {}, b'')"""
    import urllib.request, urllib.error
    req = urllib.request.Request(url.rstrip('/') + path, method=method, data=(json.dumps(body or {}).encode() if method == 'POST' else None))
    if cookie: req.add_header('Cookie', cookie)
    if method == 'POST': req.add_header('Content-Type', 'application/json')
    for k, v in (headers or {}).items(): req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r: return r.status, dict(r.headers), r.read()
    except urllib.error.HTTPError as ex:
        return ex.code, dict(ex.headers), ex.read()
    except Exception:
        return 0, {}, b''


def synth_launcher_install(d, switches):
    """an install folder the launcher can open, without a disc: its record (S1, S2, S3, a translation folder, the banks of the
    Definitive template), banks/layout.txt naming its switches file, the switches, and a stand-in program (a .cmd that says
    its arguments)"""
    os.makedirs(os.path.join(d, 'banks'), exist_ok=True)
    hd = lambda slot, prod, title: dict(state='ok', slot=slot, product=prod, version='V1.000', title=title, region='JAPAN', translated=False,
                                        game=title, message='')
    rec = dict(format=1, kind='portable',
               sources=dict(S1=dict(path='X:/s1.cue', header=hd('S1', 'GS-9188', 'Scenario 1')), S2=dict(path='X:/s2.cue', header=hd('S2', '6106979', 'Scenario 2')),
                            S3=dict(path='X:/s3.cue', header=hd('S3', 'GS-9203', 'Scenario 3')),
                            translation=dict(path='X:/Patches', state='ok', items={'English Translation Sc1': 'f' * 40})),
               scenarios=dict(S1=dict(state='runs: its bank'), S2=dict(state='runs: its bank'), S3=dict(state='runs')),
               banks=dict(template='definitive', layout='banks/layout.txt', switches=list(switches)))
    json.dump(rec, open(os.path.join(d, 'sf3pc_install.json'), 'w', encoding='utf-8'))
    open(os.path.join(d, 'banks', 'layout.txt'), 'w', newline='\n').write('SF3PC-DISC 2\nOPTS switches.txt\n')
    open(os.path.join(d, 'banks', 'switches.txt'), 'w', newline='\n').write('# test\n' + '\n'.join(switches) + '\n')
    stub = os.path.join(d, 'stub.cmd')
    open(stub, 'w', newline='\r\n').write('@echo stub program: %*\n@echo stub front: [%SF3PC_FRONT%]\n@exit /b 0\n')    # (r2pc O1)
    return stub


def t37_launcher(inst):
    """the launcher (gui/launcher.py): the builder's page served unmodified but for its overrides, the page's cookie, the PC plan, profiles, Launch"""
    import re
    root = os.environ.get('SF3SYNC_ROOT') or ''
    bstatic = os.path.join(root, 'tools', 'builder', 'static')
    if not os.path.isfile(os.path.join(bstatic, 'js', 'build', 'view.js')):
        check(37, 'SF3SYNC_ROOT names an SF3Sync tree with the builder (the launcher serves its page)', False, root)
        return
    gui = os.path.join(os.path.abspath(inst), 'gui')
    if not os.path.isfile(os.path.join(gui, 'launcher.py')):
        check(37, 'the launcher is there (gui/launcher.py)', False)
        return
    env = {k: v for k, v in os.environ.items() if not k.startswith('PYTHON')}
    r = subprocess.run([sys.executable, '-I', '-B', os.path.join(gui, 'server.py'), 'check', '--export', root], capture_output=True, text=True, env=env)
    check(37, 'the wording check passes (the launcher\'s keys; its overrides name builder keys)', r.returncode == 0, (r.stdout + r.stderr).strip()[-200:])
    # (14 Dec 2026, R5 FAULT 1) the job chip: each PC job names its own words in result.chip (the game's in core.py, the
    # installer's jobs' in app.py), every key is in the wording and its mirror, and no builder chip key is overridden for all
    pc = os.path.join(os.path.abspath(inst), 'pcapp')
    chip = set()
    for n in ('core.py', 'app.py'):
        chip |= set(re.findall(r"""['"]((?:pcapp|launcher)\.chip\.[a-z0-9_]+|pcapp\.job\.(?:done|cancelled|failed))['"]""",
                               open(os.path.join(pc, n), encoding='utf-8').read()))
    wtxt = dict(ln.rstrip('\n').split('\t', 1) for ln in open(os.path.join(gui, 'text', 'wording.txt'), encoding='utf-8') if '\t' in ln)
    sys.path.insert(0, os.path.abspath(inst))
    wx = {r[0].strip(): r[2] for r in importlib.import_module('pcapp.words').read_xlsx(os.path.join(gui, 'text', 'wording.xlsx'))}
    want = {'launcher.chip.game_running', 'pcapp.chip.install', 'pcapp.chip.update', 'pcapp.chip.verify', 'pcapp.chip.identify'}
    check(37, 'the job chip: the game and each installer job name their own words, all in wording.xlsx and wording.txt',
          want <= chip and all(k in wtxt and k in wx for k in chip), str(sorted(k for k in chip if k not in wtxt or k not in wx) or sorted(want - chip)))
    check(37, 'and the builder\'s chip words are not overridden for every PC job',
          not any(k.startswith('launcher.over.ui.app.build') for k in list(wtxt) + list(wx)))
    F = fresh('launcher37')
    stub = synth_launcher_install(F, ['SCENARIO_BANKS'])
    p = subprocess.Popen([sys.executable, '-I', '-B', os.path.join(gui, 'server.py'), 'launcher', '--install', F, '--no-open', '--export', root,
                          '--program', stub], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env)
    try:
        line = p.stdout.readline()
        m = re.search(r'(http://127\.0\.0\.1:\d+/)', line)
        if not m:
            check(37, 'the launcher\'s server starts', False, line.strip()[:200])
            return
        url = m.group(1)
        port = url.rstrip('/').rsplit(':', 1)[1]
        st, hd, page = lhttp(url, '/')
        ck = (hd.get('Set-Cookie') or '').split(';')[0]
        check(37, 'the page (/) sets its token as an HttpOnly, SameSite=Strict cookie named after the port',
              st == 200 and ck.startswith(f'sf3pc_launcher_{port}=') and 'HttpOnly' in hd.get('Set-Cookie', '') and 'SameSite=Strict' in hd.get('Set-Cookie', ''),
              f'{st} {hd.get("Set-Cookie")}')
        J = lambda r: json.loads(r[2] or b'null')
        check(37, '/api/state: refused without the cookie (403) and with a wrong one, answered with it',
              lhttp(url, '/api/state')[0] == 403 and lhttp(url, '/api/state', cookie=f'sf3pc_launcher_{port}=00')[0] == 403 and lhttp(url, '/api/state', cookie=ck)[0] == 200)
        check(37, 'a POST from another site\'s page (its Origin) is refused, even with the cookie',
              lhttp(url, '/api/plan', 'POST', ck, {}, {'Origin': 'http://example.com'})[0] == 403)
        same = lambda rel: lhttp(url, '/static/' + rel)[2] == open(os.path.join(bstatic, *rel.split('/')), 'rb').read()
        check(37, 'the builder\'s files are served as they are (its store, Mods and Build steps, Review, stylesheet)',
              all(same(x) for x in ('js/store.js', 'js/build/mods.js', 'js/build/buildstep.js', 'js/build/review.js', 'css/builder.css')))
        over = lhttp(url, '/static/js/build/confirm.js')[2]
        check(37, 'the one whole module the launcher overrides is its own (js/build/confirm.js)',
              over == open(os.path.join(gui, 'launcher', 'overrides', 'js', 'build', 'confirm.js'), 'rb').read()
              and over != open(os.path.join(bstatic, 'js', 'build', 'confirm.js'), 'rb').read())
        check(37, 'nothing else of SF3SYNC_ROOT or this folder is served (.., the builder\'s Python and catalog, the overrides\' folder)',
              all(lhttp(url, x)[0] == 404 for x in ('/static/../server.py', '/static/js/../../server.py', '/static/catalog/x.json',
                                                    '/launcher/overrides/js/build/confirm.js', '/launcher/../launcher.py')))
        w = J(lhttp(url, '/api/wording'))
        mirror = lambda f: dict(ln.rstrip('\n').split('\t', 1) for ln in open(f, encoding='utf-8') if '\t' in ln)
        own, bw = mirror(os.path.join(gui, 'text', 'wording.txt')), mirror(os.path.join(root, 'tools', 'builder', 'text', 'wording.txt'))
        check(37, 'the page\'s wording: the builder\'s, its Build reading the launcher\'s word, and the launcher\'s own keys',
              w.get('ui.common.build') == own.get('launcher.over.ui.common.build') and w.get('ui.mods.deselect_all') == bw.get('ui.mods.deselect_all')
              and w.get('launcher.nav.play') == own.get('launcher.nav.play'), f'{w.get("ui.common.build")}')
        # the plan, as the PC sees it
        s = J(lhttp(url, '/api/state', cookie=ck))
        cat = s['catalog']['items']
        defaults = list(cat['definitive'].get('defaults') or [])
        sel = dict(template='definitive', enabled=defaults, disabled=[], settings={}, target='none', save_target='internal')
        pl = J(lhttp(url, '/api/plan', 'POST', ck, dict(selection=sel)))
        ids = {x['id'] for x in pl.get('limits') or []}
        check(38, 'the Definitive plan on its banks install can be launched; the Saturn\'s budgets are kept aside',
              pl.get('can_build') is True and not ids & {'ram', 'cart', 'save', 'disc', 'files'} and pl.get('hardware') is None
              and pl.get('code_space') is None and 'saturn' in pl and pl.get('target') == 'emulator', f'{pl.get("reasons")} {sorted(ids)}')
        check(38, 'the scenario the install hasn\'t (the PD) is not linked, and is no reason', any(d['slot'] == 'PD' and not d['ok'] for d in pl.get('discs') or [])
              and not pl.get('reasons'), str(pl.get('reasons')))
        check(38, 'a mod with a Saturn-only switch (RAMCART_CACHE) is unavailable, with the reason',
              any('RAMCART_CACHE' in str(v) for v in (pl.get('unavailable') or {}).values()))
        other = next((i for i, m in cat.items() if m.get('kind') == 'template' and i != 'definitive' and not m.get('standalone_of')), None)
        if other:
            po = J(lhttp(url, '/api/plan', 'POST', ck, dict(selection=dict(sel, template=other, enabled=[]))))
            check(38, f'another template ({other}) can\'t be launched on a Definitive install: the reason names it',
                  po.get('can_build') is False and any(cat['definitive']['name'] in r for r in po.get('reasons') or []), str(po.get('reasons'))[:200])
        # profiles: the page's selection and its output folder are the profile's
        prof = os.path.join(F, 'launcher', 'profiles')
        mysel = dict(template='definitive', enabled_by_template={'definitive': defaults[:3]}, settings={})
        st = lhttp(url, '/api/settings', 'POST', ck, dict(selection=mysel))[0]
        saved = json.load(open(os.path.join(prof, 'default.json'), encoding='utf-8'))
        check(39, 'the page\'s selection is saved in the profile\'s file (profiles/default.json)', st == 200 and saved.get('selection') == mysel
              and saved.get('format') == 'sf3pc-profile')
        check(39, 'the first profile keeps the install\'s usual saves folder (a portable install: its saves/, kept relative to it)',
              saved.get('saves') == 'saves', saved.get('saves'))
        check(39, 'the discs and the translation folder are the install\'s: the page can\'t change them (409)',
              lhttp(url, '/api/settings', 'POST', ck, dict(discs={'S3': 'X:/other.cue'}))[0] == 409 and lhttp(url, '/api/disc', 'POST', ck, dict(path='X:/a.cue'))[0] == 409)
        check(39, 'the Saturn builder\'s image calls answer 409 with a reason (test-play, images, emulator)',
              all(lhttp(url, x, 'POST', ck, {})[0] == 409 and J(lhttp(url, x, 'POST', ck, {})).get('error') for x in ('/api/play', '/api/builds', '/api/emulator')))
        nw = J(lhttp(url, '/api/pc/profile', 'POST', ck, dict(action='new', name='Test Two')))
        cur = json.load(open(os.path.join(F, 'launcher', 'launcher.json'), encoding='utf-8')).get('profile')
        check(39, 'a new profile: a copy of the one in use, its own saves folder beside the usual one, and the one in use now',
              nw.get('id') == 'test-two' and nw.get('selection') == mysel and os.path.normcase(nw.get('saves') or '') == os.path.normcase(os.path.join(F, 'saves-test-two'))
              and cur == 'test-two', str(nw)[:200])
        sh = J(lhttp(url, '/api/pc/profile', 'POST', ck, dict(action='share', id='test-two')))
        check(39, 'a profile as a file: the builder\'s selection format with the profile\'s name, never its saves folder',
              sh.get('format') == 'sf3sync-selection' and sh.get('enabled') == defaults[:3] and (sh.get('profile') or {}).get('name') == 'Test Two'
              and 'saves' not in json.dumps(sh), str(sh)[:200])
        im = J(lhttp(url, '/api/pc/profile', 'POST', ck, dict(action='import', file=sh, name='From a file')))
        check(39, 'a profile file loads as a new profile with the same mods', im.get('id') == 'from-a-file'
              and (im.get('selection') or {}).get('enabled_by_template') == {'definitive': defaults[:3]}, str(im)[:200])
        d1 = lhttp(url, '/api/pc/profile', 'POST', ck, dict(action='delete', id='from-a-file'))[0]
        check(39, 'a profile is deleted (its file only)', d1 == 200 and not os.path.exists(os.path.join(prof, 'from-a-file.json')))
        check(39, 'a file that is not a selection is refused (409)', lhttp(url, '/api/pc/profile', 'POST', ck, dict(action='import', file={'format': 'other'}))[0] == 409)
        # Launch: the install's switches are the template's plan and its layout's; the profile turns one of the template's off
        base = list(pl.get('switches') or [])
        synth_launcher_install(F, base + ['SCENARIO_BANKS'])
        names = {x.split('=')[0] for x in base}
        off = next((i for i in defaults if (cat.get(i) or {}).get('kind') == 'mod' and i not in (pl.get('locked') or []) and not cat[i].get('extension')
                    and len(cat[i].get('switches') or []) == 1 and cat[i]['switches'][0] in names and i not in (pl.get('optional_core') or [])), None)
        lsel = dict(sel, enabled=[i for i in defaults if i != off])
        lp = J(lhttp(url, '/api/plan', 'POST', ck, dict(selection=lsel)))
        sw_off = cat[off]['switches'][0] if off else '?'
        r = J(lhttp(url, '/api/build', 'POST', ck, dict(selection=lsel, replace=False)))
        job = {}
        for _ in range(60):
            job = J(lhttp(url, '/api/job?since=0', cookie=ck)) or {}
            if job.get('status') != 'running': break
            time.sleep(0.5)
        log = '\n'.join(x[2] for x in job.get('lines') or [])
        txt = open(r['switches'], encoding='utf-8').read() if r.get('switches') and os.path.isfile(r['switches']) else ''
        lines = [x for x in txt.splitlines() if x and not x.startswith('#')]
        check(40, 'Launch (the builder\'s Build call) starts the install\'s program with the profile\'s switches file and saves folder',
              r.get('ok') and job.get('status') == 'done' and f'--opts {r["switches"]}' in log and f'--saves {os.path.join(F, "saves-test-two")}' in log
              and 'stub program:' in log, f'{str(r)[:200]} {log[-300:]}')
        check(40, 'Launch asks the program to bring its window to the front when it first shows: SF3PC_FRONT=1 in its environment (r2pc O1)',
              'stub front: [1]' in log, log[-300:])
        check(40, 'the file: the plan\'s switches, not the fixed one (CONFIG_PAGE) nor the install\'s layout switch (SCENARIO_BANKS)',
              bool(lines) and all(x.split('=')[0] not in ('CONFIG_PAGE', 'SCENARIO_BANKS') for x in lines)
              and {x.split('=')[0] for x in lp.get('switches') or []} - {'CONFIG_PAGE'} <= {x.split('=')[0] for x in lines}, str(lines[:5]))
        check(40, f'a switch of the install the profile turns off ({sw_off}) goes back to its options.h value (NAME=N)',
              bool(off) and any(re.fullmatch(re.escape(sw_off) + r'=-?\d+', x) for x in lines) and sw_off not in lines,
              str([x for x in lines if x.startswith(sw_off)]))
        check(40, 'the job\'s result is the profile\'s saves folder (the log\'s Show button opens it)',
              (job.get('result') or {}).get('folder') == os.path.join(F, 'saves-test-two'))
        check(40, 'the launcher doesn\'t make the saves folder (the program makes it when it saves)', not os.path.exists(os.path.join(F, 'saves-test-two')))
    finally:
        p.kill()
        p.wait()


def t41_launcher_direct(inst):
    """the launcher, phase 2: sf3pc.ini's direct-start keys (the program's own writer's rules, the other keys kept), the program's
    own switch list (--list-switches) and the older program's fallback, the PC's words, the confirmation override, setup's way in"""
    import re, importlib.util
    root = os.environ.get('SF3SYNC_ROOT') or ''
    gui = os.path.join(os.path.abspath(inst), 'gui')
    if not os.path.isfile(os.path.join(root, 'tools', 'builder', 'static', 'js', 'build', 'view.js')) or not os.path.isfile(os.path.join(gui, 'launcher.py')):
        check(41, 'SF3SYNC_ROOT names an SF3Sync tree with the builder, and the launcher is there', False, root)
        return
    # the ini writer on its own: the program's rules (runtime/app/ini.cpp ini_update)
    spec = importlib.util.spec_from_file_location('launcher_t41', os.path.join(gui, 'launcher.py'))
    lm = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(lm)
    F = fresh('launcher41ini')
    os.makedirs(F, exist_ok=True)
    ini = os.path.join(F, 'sf3pc.ini')
    open(ini, 'w', newline='\n').write('# the player\'s settings\n[video]\nscale = 3              # the window\'s scale\n\n[run]\npacing = 1\n'
                                       'cpu_budget =            # empty: the default\n[saves]\nfolder =                # the save folder\ncartridge = 1\n')
    lm.ini_update(ini, {'run.opts': 'X:/x/launch/a.txt', 'saves.folder': 'X:/x/saves-a'})
    txt = open(ini, encoding='utf-8').read()
    got = lm.ini_read(ini)
    check(41, "sf3pc.ini: the launcher's keys are written, every other line (keys, comments, blank lines) kept",
          got.get('run.opts') == 'X:/x/launch/a.txt' and got.get('saves.folder') == 'X:/x/saves-a' and got.get('video.scale') == '3'
          and got.get('run.pacing') == '1' and got.get('saves.cartridge') == '1' and "# the player's settings" in txt and "# the window's scale" in txt, txt)
    check(41, "a key's comment stays on its line; a new key goes at the end of its own section",
          re.search(r'^folder = X:/x/saves-a\s+# the save folder$', txt, re.M) is not None
          and txt.index('opts = ') > txt.index('pacing = 1') and txt.index('opts = ') < txt.index('[saves]'), txt)
    lm.ini_update(ini, {'video.scale': '4'})              # (what the program's in-game settings do: its own keys only)
    got2 = lm.ini_read(ini)
    check(41, "the program's own keys written after the launcher's leave the launcher's keys as they were",
          got2.get('run.opts') == 'X:/x/launch/a.txt' and got2.get('video.scale') == '4')
    lm.ini_update(os.path.join(F, 'new.ini'), {'run.opts': 'a.txt', 'saves.folder': ''})
    check(41, 'a missing file: made with the sections it needs', lm.ini_read(os.path.join(F, 'new.ini')) == {'run.opts': 'a.txt', 'saves.folder': ''})
    # the launcher against a synthetic portable install whose program can list its switches
    env = {k: v for k, v in os.environ.items() if not k.startswith('PYTHON')}
    F = fresh('launcher41')
    stub = synth_launcher_install(F, ['SCENARIO_BANKS'])
    open(os.path.join(F, 'portable.txt'), 'w').write('portable\n')
    rec = json.load(open(os.path.join(F, 'sf3pc_install.json'), encoding='utf-8'))
    rec['banks']['ids'] = {'SPEC_BLOCK_FILE': 1200}
    json.dump(rec, open(os.path.join(F, 'sf3pc_install.json'), 'w', encoding='utf-8'))
    open(ini := os.path.join(F, 'sf3pc.ini'), 'w', newline='\n').write('[video]\nscale = 2   # mine\n[saves]\ncartridge = 0\n')
    p = subprocess.Popen([sys.executable, '-I', '-B', os.path.join(gui, 'server.py'), 'launcher', '--install', F, '--no-open', '--export', root,
                          '--program', stub], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env)
    out = []
    try:
        line = p.stdout.readline()
        m = re.search(r'(http://127\.0\.0\.1:\d+/)', line)
        if not m:
            check(41, "the launcher's server starts", False, line.strip()[:200])
            return
        url = m.group(1)
        st, hd, _ = lhttp(url, '/')
        ck = (hd.get('Set-Cookie') or '').split(';')[0]
        J = lambda r: json.loads(r[2] or b'null')
        s = J(lhttp(url, '/api/state', cookie=ck))
        cat = s['catalog']['items']
        own = dict(ln.rstrip('\n').split('\t', 1) for ln in open(os.path.join(gui, 'text', 'wording.txt'), encoding='utf-8') if '\t' in ln)
        un = lambda x: x.replace('\\n', '\n')
        check(42, "the builder's words untrue on the PC are the PC's in its Python too (the template's summary, a film's Form help)",
              cat['definitive'].get('summary') == un(own.get('launcher.over.item.definitive.summary', '?'))
              and any(x.get('help') == un(own.get('launcher.over.item.film-opening-s1.setting.form.help', '?')) for x in cat.get('film-opening-s1', {}).get('settings') or []),
              str(cat['definitive'].get('summary')))
        defaults = list(cat['definitive'].get('defaults') or [])
        sel = dict(template='definitive', enabled=defaults, disabled=[], settings={})
        pl = J(lhttp(url, '/api/plan', 'POST', ck, dict(selection=sel)))
        spec_row = next((x for x in pl.get('limits') or [] if x.get('id') == 'specials'), {})
        check(42, "Specials past 255 on an install with the specials block: said so, not 'not known yet ... once the data tables have been made'",
              spec_row.get('text') == own.get('launcher.plan.specials_in_install') and 'value' not in spec_row, str(spec_row))
        planned = [x for x in pl.get('issues') or [] if (x.get('tech') or '').startswith('include_planned:')]
        head = own.get('launcher.over.msg.plan.developer_includes_planned', '?').split('{')[0]
        check(42, "the planned changes' line is the PC's (the game includes them), as information",
              not planned or all(x['text'].startswith(head) and x['level'] == 'info' for x in planned), str(planned)[:200])
        conf = lhttp(url, '/static/js/build/confirm.js')[2]
        check(42, "the confirmation before Launch is the launcher's own module (the PC's rows, no 4 MB cartridge row)",
              conf == open(os.path.join(gui, 'launcher', 'overrides', 'js', 'build', 'confirm.js'), 'rb').read()
              and b'ram_cartridge' not in conf and b'launcher.confirm.profile' in conf and lhttp(url, '/launcher/pcstate.js')[0] == 200)
        # an older program (the stub: no --list-switches): the switch names are options.h's, said in the file and the console
        nw = J(lhttp(url, '/api/pc/profile', 'POST', ck, dict(action='new', name='Direct')))
        got = lm.ini_read(ini)
        sw = os.path.join(F, 'launcher', 'launch', 'direct.txt')
        opts = lambda g: os.path.normcase(os.path.join(os.path.dirname(ini), g.get('run.opts') or '?'))   # (a relative one: the ini's folder's, as the program reads it)
        check(43, "a profile in use is the direct start's: sf3pc.ini's [run] opts names its switches file (relative to the ini's folder), [saves] folder its saves",
              opts(got) == os.path.normcase(sw) and not os.path.isabs(got.get('run.opts') or '') and os.path.isfile(sw)
              and os.path.normcase(got.get('saves.folder') or '') == os.path.normcase(os.path.join(F, 'saves-direct')), str(got))
        check(43, "the folder the launcher wrote is marked ([run] launcher_saves), so it is never taken for the player's usual one",
              got.get('run.launcher_saves') == got.get('saves.folder'), str(got))
        check(43, "the player's own keys in sf3pc.ini are kept", got.get('video.scale') == '2' and got.get('saves.cartridge') == '0'
              and '# mine' in open(ini, encoding='utf-8').read())
        check(43, 'an older program (no --list-switches): the names come from options.h, said in the switches file',
              '# the switch names checked against: ' + own.get('launcher.file.names_options_h', '?') in open(sw, encoding='utf-8').read())
        lhttp(url, '/api/pc/profile', 'POST', ck, dict(action='use', id='default'))
        got = lm.ini_read(ini)
        check(43, "the usual saves folder (a portable install's saves/) stays the program's default: [saves] folder is left empty",
              got.get('saves.folder') == '' and opts(got) == os.path.normcase(os.path.join(F, 'launcher', 'launch', 'default.txt')), str(got))
        lst = json.load(open(os.path.join(F, 'launcher', 'launcher.json'), encoding='utf-8'))
        check(43, 'the usual saves folder is recorded once, before the first write (launcher.json; null: the program\'s default)',
              'usual_saves' in lst and lst['usual_saves'] is None, str(lst))
        # a program that lists its switches: its names and its fixed ones decide
        base = [x for x in (pl.get('switches') or []) if x.split('=')[0] != 'CONFIG_PAGE']
        drop = base[0].split('=')[0] if base else 'NONE'
        fixed = base[1].split('=')[0] if len(base) > 1 else 'NONE'
        listed = [dict(name=x.split('=')[0], default=0, fixed=x.split('=')[0] == fixed, **{'class': 'Live'}) for x in base if x.split('=')[0] != drop]
        listed += [dict(name=n, default=0, fixed=False, **{'class': 'On load'}) for n in ('SCENARIO_BANKS', 'CONFIG_PAGE')]
        json.dump(dict(format='sf3pc-switches', version=1, program='stub', count=len(listed), switches=listed),
                  open(os.path.join(F, 'list.json'), 'w', encoding='utf-8'))
        open(stub, 'w', newline='\r\n').write('@if "%1"=="--list-switches" (type "%~dp0list.json" & exit /b 0)\n@echo stub program: %*\n@exit /b 0\n')
        r = J(lhttp(url, '/api/build', 'POST', ck, dict(selection=sel)))
        job = {}
        for _ in range(60):
            job = J(lhttp(url, '/api/job?since=0', cookie=ck)) or {}
            if job.get('status') != 'running': break
            time.sleep(0.5)
        txt = open(r['switches'], encoding='utf-8').read() if r.get('switches') and os.path.isfile(r['switches']) else ''
        on = [x.split('=')[0] for x in txt.splitlines() if x and not x.startswith('#')]
        check(44, "with a program that lists its switches, Launch checks the names against that list (--list-switches)",
              r.get('ok') and '# the switch names checked against: ' + own.get('launcher.file.names_program', '?') in txt
              and own.get('launcher.log.names_program', '?') in '\n'.join(x[2] for x in job.get('lines') or []), txt[:300])
        check(44, "a switch the program doesn't list is left out (its start would stop), and one it keeps fixed at another value",
              drop not in on and fixed not in on and re.search(r'^# left out \(the program does not know them.*\b' + re.escape(drop) + r'\b', txt, re.M) is not None
              and re.search(r'^# left out \(the program keeps them fixed\).*\b' + re.escape(fixed) + r'\b', txt, re.M) is not None, txt[:600])
        check(44, "Launch makes the launched profile the direct start's too", opts(lm.ini_read(ini)) == os.path.normcase(r.get('switches') or ''))
        # the owner's answers of 9 Dec 2026 (L1, L3, L4, L5): three builder modules served with exact replacements
        bstatic = os.path.join(root, 'tools', 'builder', 'static')
        served = lambda rel: (lhttp(url, '/static/' + rel)[2] or b'').decode('utf-8')
        orig = lambda rel: open(os.path.join(bstatic, *rel.split('/')), encoding='utf-8').read()
        ok_all = all(served(rel) == lm.patched(orig(rel), rel) and served(rel) != orig(rel) for rel in lm.PATCHES)
        check(46, "the builder's view.js, bars.js and link.js are served with the launcher's replacements, each matching once (PATCHES; pause.js the builder's own since R7)",
              ok_all and sorted(lm.PATCHES) == ['js/build/bars.js', 'js/build/link.js', 'js/build/view.js'], str(sorted(lm.PATCHES)))
        v = served('js/build/view.js')
        check(46, 'L4: four steps (Link, Mods, Review, Launch): no Test-play step, nothing imports playstep.js',
              "id: 'play'" not in v and 'playstep.js' not in v and all(f"id: '{x}'" in v for x in ('link', 'mods', 'review', 'build'))
              and 'js/build/playstep.js' not in lm.OVERRIDES)
        b = served('js/build/bars.js')
        lim = {x.get('id') for x in pl.get('limits') or []}
        check(46, "L1: the bar row draws the plan's PC limits (characters, items, specials) with the builder's own cell and bar",
              'for (const l of plan.limits || [])' in b and 'cells.push(cell(l.label' in b and {'specials'} <= lim
              and not lim & {'ram', 'cart', 'save', 'disc'} and pl.get('code_space') is None, str(lim))
        k = served('js/build/link.js')
        check(46, "L3: the discs and the translation folder are read only, no Browse, no 'Look for discs in a folder', one 'Change in setup'",
              k.count("readonly: true, button: h('span', { class: 'lf-nobrowse' })") == 2 and "href: '#discs'" not in k
              and k.count("t('launcher.link.change_in_setup')") == 1 and "fetch('/api/pc/setup'" in k)
        try:
            lm.patched('nothing of the builder', 'js/build/view.js')
            stale = False
        except Exception:
            stale = True
        check(46, "a builder file that no longer has a replacement's text is refused, not served half changed", stale)
        st, _, body = lhttp(url, '/api/rename', 'POST', ck, dict(selection=sel))
        rn = json.loads(body or b'{}')
        check(46, "L5 (phase 4): Rename characters' call is answered from the install's own files, not a disc (this install has no "
              "room text: the PC's words), and it is not the Saturn's", st == 200 and rn.get('ok') is False
              and rn.get('why') == own.get('launcher.over.msg.rename.no_bank') and rn.get('rows') == [], f'{st} {body[:200]}')
        st, _, body = lhttp(url, '/api/pc/setup', 'POST', ck, {})
        su = json.loads(body or b'{}')
        args = su.get('started') or []
        check(46, "L3: 'Change in setup' opens setup's own window for this install (server.py --setup --install, its own process)",
              st == 200 and '--setup' in args and os.path.normcase(args[args.index('--install') + 1]) == os.path.normcase(F)
              and '--no-open' in args, f'{st} {body[:300]}')
        if su.get('pid'):
            subprocess.run(['taskkill', '/PID', str(su['pid']), '/T', '/F'], capture_output=True)
    finally:
        p.kill()
        out = p.stdout.read() if p.stdout else ''
        p.wait()
    check(43, "an older program: the launcher's console says the names come from options.h",
          'can\'t list its switches' in out, out[-300:])
    # setup's way in: a complete install opens its launcher; --setup the wizard; setup refuses to open an unfinished install's launcher
    G = fresh('launcher41setup')
    synth_launcher_install(G, ['SCENARIO_BANKS'])
    first = lambda *extra: subprocess.run([sys.executable, '-I', '-B', '-c',
                                           'import subprocess,sys; p=subprocess.Popen(sys.argv[1:],stdout=subprocess.PIPE,text=True); print(p.stdout.readline().strip()); p.kill()',
                                           sys.executable, '-I', '-B', os.path.join(gui, 'server.py'), '--no-open', '--install', G, '--export', root,
                                           '--pointer', os.path.join(G, 'no_pointer.json')] + list(extra), capture_output=True, text=True, env=env, timeout=120).stdout
    check(45, 'setup started on an install whose record is not complete: the wizard', first().startswith('SF3PC setup:'))
    rec = json.load(open(os.path.join(G, 'sf3pc_install.json'), encoding='utf-8'))
    rec['steps'] = {'record': {'state': 'done'}}
    json.dump(rec, open(os.path.join(G, 'sf3pc_install.json'), 'w', encoding='utf-8'))
    check(45, 'setup started on a complete install: its launcher (Play, Profiles, Mods)', first().startswith('SF3PC launcher:'))
    check(45, '--setup: the wizard even for a complete install', first('--setup').startswith('SF3PC setup:'))
    app = open(os.path.join(gui, 'static', 'app.js'), encoding='utf-8').read()
    check(45, "setup's last page offers the launcher (/api/launcher) beside Play", "call('/api/launcher'" in app and "t('ui.play.open_launcher')" in app
          and "call('/api/play'" in app)


def t47_profile_data(inst):
    """the launcher, phase 3: a profile's own data (profdata.py: INSTALL/banks-<profile>, its layout naming the install's other
    files), [run] banks, the PC-only items and link box, the ini's missing keys"""
    import re, zlib, importlib.util
    gui = os.path.join(os.path.abspath(inst), 'gui')
    if not os.path.isfile(os.path.join(os.path.abspath(inst), 'profdata.py')):
        check(47, 'profdata.py is there', False)
        return
    # (12 Dec 2026) the lines of every mod a profile can tick are in every install: a switch in SF3Sync's line lists is on in the
    # Definitive or named by banks.TEXT_ALSO; (15 Dec 2026) or not on the PC yet (banks.PC_NOT_YET: no profile can tick it there)
    root_ = os.environ.get('SF3SYNC_ROOT') or ''
    if os.path.isfile(os.path.join(root_, 'data', 'text', 'shared_lines.csv')):
        import csv, banks as banks_
        sws = {r['switch'] for f in ('shared_lines.csv', 'added_lines.csv')
               for r in csv.DictReader(open(os.path.join(root_, 'data', 'text', f), encoding='utf-8', newline='')) if r.get('switch')}
        off = sws - {'FIX_PRISON_GLITCH'} - set(banks_.TEXT_ALSO) - set(banks_.PC_NOT_YET)          # (Core, always on)
        check(47, 'every line list\'s switch is a Core one, in banks.TEXT_ALSO (its lines are in every install) or in banks.PC_NOT_YET (unavailable on the PC)',
              not off, str(sorted(off)))
    spec = importlib.util.spec_from_file_location('profdata_t47', os.path.join(os.path.abspath(inst), 'profdata.py'))
    P = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(P)
    # a stand-in export: growth_randomizer.apply_to_module flips the module's first bytes by the seed
    R = fresh('pd47root')
    os.makedirs(os.path.join(R, 'tools', 'builder'))
    open(os.path.join(R, 'tools', 'builder', 'growth_randomizer.py'), 'w', newline='\n').write(
        'def apply_to_module(name, data, seed, method, lcap, pcap, scope=1):\n'
        '    if data[:4] == b"NONE": return None\n'
        '    for i in range(8): data[i] ^= (seed + i) & 0xFF\n'
        '    return {"curves": 1, "promos": 2, "name": name}\n')
    F = fresh('pd47')
    for d in ('banks/files/S1', 'banks/_disc', 'S3'): os.makedirs(os.path.join(F, *d.split('/')))
    mod = lambda tag: bytes(range(64)) + tag.encode() * 8
    open(os.path.join(F, 'S3', 'X033.BIN'), 'wb').write(mod('x033'))
    open(os.path.join(F, 'S3', 'X031.BIN'), 'wb').write(mod('x031'))
    open(os.path.join(F, 'banks', 'files', 'S1', '_S1X033.BIN'), 'wb').write(mod('s1'))
    crc = lambda b: f'{zlib.crc32(b):08X}'
    lay = ['SF3PC-DISC 2', "# An install's banks (test)", 'SYSTEM 146 _disc/system.bin', 'AUDIO 2 10 20 ../S3/_disc/track02.bin',
           'OPTS switches.txt', 'FILE 100 96 ../S3/X033.BIN', 'FILE 200 96 ../S3/X031.BIN', 'FILE 300 96 files/S1/_S1X033.BIN',
           'FILE 400 10 files/S1/OTHER.BIN', f'UNIT s3_x033 100 0 96 {crc(mod("x033"))}', f'UNIT s3_x031 200 0 96 {crc(mod("x031"))}',
           f'UNIT s3_x033 300 0 96 {crc(mod("s1"))}', 'UNIT s3_x001 400 0 10 00000000']
    open(os.path.join(F, 'banks', 'layout.txt'), 'w', newline='\n').write('\n'.join(lay) + '\n')
    before = {p: open(os.path.join(F, *p.split('/')), 'rb').read() for p in ('S3/X033.BIN', 'S3/X031.BIN', 'banks/files/S1/_S1X033.BIN', 'banks/layout.txt')}
    sw = ['FIX_MAP_ANIMS', 'GROWTH_RANDOMIZER=5', 'GROWTH_METHOD=2', 'GROWTH_SCOPE=2']
    check(47, 'what a plan needs: the Growth Randomizer\'s values (the builder\'s defaults where not set); none without a seed',
          P.need(sw) == {'growth': dict(seed=5, method=2, level_cap=7, promo_cap=15, scope=2)} and P.need(['FIX_MAP_ANIMS']) is None
          and P.need(['GROWTH_RANDOMIZER=0']) is None, str(P.need(sw)))
    nd = P.need(sw)
    r = P.make(F, 'mine', nd, R, os.path.join(F, 'launcher'), say=lambda *a: None)
    d = os.path.join(F, 'banks-mine')
    got = open(os.path.join(d, 'layout.txt'), encoding='ascii').read().split('\n')
    ex = lambda b: bytes(x ^ ((5 + i) & 0xFF) if i < 8 else x for i, x in enumerate(b))
    own = {p: open(os.path.join(d, *p.split('/')), 'rb').read() for p in ('files/S3/X033.BIN', 'files/S3/X031.BIN', 'files/S1/_S1X033.BIN')}
    check(47, 'make: the class rows\' modules are the profile\'s own (S3\'s and S1\'s X033), changed by the builder\'s pass',
          r['files'] == 3 and own['files/S3/X033.BIN'] == ex(mod('x033')) and own['files/S3/X031.BIN'] == ex(mod('x031'))
          and own['files/S1/_S1X033.BIN'] == ex(mod('s1')), str(r))
    check(47, "its layout names every other file where the install has it, and those units' CRCs are the new files'",
          'FILE 100 96 files/S3/X033.BIN' in got and 'FILE 300 96 files/S1/_S1X033.BIN' in got and 'FILE 400 10 ../banks/files/S1/OTHER.BIN' in got
          and 'SYSTEM 146 ../banks/_disc/system.bin' in got and 'OPTS ../banks/switches.txt' in got and 'AUDIO 2 10 20 ../S3/_disc/track02.bin' in got
          and f'UNIT s3_x033 100 0 96 {crc(own["files/S3/X033.BIN"])}' in got and f'UNIT s3_x033 300 0 96 {crc(own["files/S1/_S1X033.BIN"])}' in got
          and 'UNIT s3_x001 400 0 10 00000000' in got, '\n'.join(got))
    check(47, "the install's own files are unchanged", all(open(os.path.join(F, *p.split('/')), 'rb').read() == b for p, b in before.items()))
    check(47, 'it is current for the same plan; not for another seed, nor once the install\'s banks are made again',
          P.current(F, 'mine', nd, R, 'x') and not P.current(F, 'mine', P.need(['GROWTH_RANDOMIZER=6']), R, 'x'))
    open(os.path.join(F, 'banks', 'layout.txt'), 'a', newline='\n').write('# again\n')
    check(47, '(the install\'s layout changed)', not P.current(F, 'mine', nd, R, 'x'))
    os.makedirs(os.path.join(F, 'banks-hand'))
    check(47, 'remove: a profile folder this module made goes; a folder without its stamp (or the install\'s banks) is never touched',
          P.remove(F, 'mine') and not os.path.exists(d) and not P.remove(F, 'hand') and os.path.isdir(os.path.join(F, 'banks-hand'))
          and os.path.isdir(os.path.join(F, 'banks')))
    # (12 Dec 2026) Rogan joins: his curves are the profile's own data too, written after the growth rows (a stand-in rogan_curves.py)
    os.makedirs(os.path.join(R, 'tools', 'data'))
    os.makedirs(os.path.join(R, 'data'))
    open(os.path.join(R, 'data', 'rogan_curves.csv'), 'w').write('tier')
    open(os.path.join(R, 'tools', 'data', 'rogan_curves.py'), 'w', newline='\n').write(
        'def module(name, data):\n    data[20:24] = data[0:4]\n    return name + ": Rogan curves"\n')
    rn, both = P.need(['ROGAN_JOINS=1']), P.need(sw + ['ROGAN_JOINS'])
    check(47, 'Rogan joins needs a profile\'s own data, alone or with the Growth Randomizer; off it needs none',
          rn == {'rogan': 1} and both == dict(nd, rogan=1) and P.need(['ROGAN_JOINS=0']) is None, f'{rn} {both}')
    r = P.make(F, 'rogan', both, R, 'x', say=lambda *a: None)
    x = ex(mod('x033'))
    check(47, 'Rogan joins: his curves are in each module with the class rows, copied from the rows as the growth pass left them',
          r['files'] == 3 and open(os.path.join(F, 'banks-rogan', 'files', 'S3', 'X033.BIN'), 'rb').read() == x[:20] + x[:4] + x[24:]
          and P.current(F, 'rogan', both, R, 'x') and not P.current(F, 'rogan', nd, R, 'x'), str(r))
    P.remove(F, 'rogan')
    open(os.path.join(F, 'S3', 'X031.BIN'), 'wb').write(b'NONE' + mod('x031')[4:])
    try:
        P.make(F, 'bad', nd, R, 'x', say=lambda *a: None)
        refused = False
    except RuntimeError:
        refused = True
    check(47, 'a module without the class rows: refused, and no half-made folder left', refused and not os.path.exists(os.path.join(F, 'banks-bad'))
          and not os.path.exists(os.path.join(F, 'banks-bad.part')))
    # the launcher: the PC-only items, the link box, [run] banks
    root = os.environ.get('SF3SYNC_ROOT') or ''
    if not os.path.isfile(os.path.join(root, 'tools', 'builder', 'static', 'js', 'build', 'view.js')):
        check(47, 'SF3SYNC_ROOT names an SF3Sync tree with the builder', False, root)
        return
    env = {k: v for k, v in os.environ.items() if not k.startswith('PYTHON')}
    G = fresh('pd47launcher')
    stub = synth_launcher_install(G, ['SCENARIO_BANKS'])
    open(os.path.join(G, 'portable.txt'), 'w').write('portable\n')
    os.makedirs(os.path.join(G, 'banks-gone'))
    json.dump({'format': 1, 'data': os.path.join(G, 'launcher')}, open(os.path.join(G, 'banks-gone', P.STAMP), 'w'))
    open(os.path.join(G, 'banks-gone', 'layout.txt'), 'w').write('SF3PC-DISC 2\n')
    p = subprocess.Popen([sys.executable, '-I', '-B', os.path.join(gui, 'server.py'), 'launcher', '--install', G, '--no-open', '--export', root,
                          '--program', stub], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env)
    try:
        early = [p.stdout.readline() for _ in range(2)]      # (the leftover's removal is said before the address)
        line = next((x for x in early if 'http://' in x), early[-1])
        m = re.search(r'(http://127\.0\.0\.1:\d+/)', line)
        check(47, "the leftover's removal is said in the console", any('banks-gone' in x for x in early), str(early))
        if not m:
            check(47, "the launcher's server starts", False, line.strip()[:200])
            return
        url = m.group(1)
        st, hd, _ = lhttp(url, '/')
        ck = (hd.get('Set-Cookie') or '').split(';')[0]
        J = lambda r: json.loads(r[2] or b'null')
        own = dict(ln.rstrip('\n').split('\t', 1) for ln in open(os.path.join(gui, 'text', 'wording.txt'), encoding='utf-8') if '\t' in ln)
        lst = json.load(open(os.path.join(G, 'launcher', 'launcher.json'), encoding='utf-8'))
        check(47, 'Q-F: the usual saves folder is recorded at the launcher\'s first start, before any write of sf3pc.ini (null: the program\'s default)',
              'usual_saves' in lst and lst['usual_saves'] is None and not os.path.exists(os.path.join(G, 'sf3pc.ini')), str(lst))
        check(47, 'a profile\'s own data whose profile is gone (this DATA folder\'s) is taken away at the start', not os.path.exists(os.path.join(G, 'banks-gone')))
        s = J(lhttp(url, '/api/state', cookie=ck))
        cat = s['catalog']['items']
        defaults = list(cat['definitive'].get('defaults') or [])
        sel = dict(template='definitive', enabled=defaults, disabled=[], settings={})
        pl = J(lhttp(url, '/api/plan', 'POST', ck, dict(selection=sel)))
        if 'film-space' in cat:
            check(47, 'Q-J: the films\' disc space is unavailable on the PC, with the reason',
                  (pl.get('unavailable') or {}).get('film-space') == own.get('launcher.msg.film_space_pc'), str((pl.get('unavailable') or {}).get('film-space')))
        check(47, 'EFFECTS_FROM_C (no files on the PC) and a plan without the Growth Randomizer: no build-step warning, no own data',
              not any('EFFECTS_FROM_C' in (x.get('tech') or '') for x in pl.get('issues') or []) and pl.get('profile_data') is None)
        k = (lhttp(url, '/static/js/build/link.js')[2] or b'').decode('utf-8')
        check(47, 'Q-I: a scenario the install hasn\'t shows "Not installed." in its box, no placeholder, no builder help; Q-K: setup closes the page',
              'const absent = d && d.installed === false;' in k and "value: absent ? d.message" in k and "placeholder: absent ? ''" in k
              and 'window.close()' in k)
        lhttp(url, '/api/pc/profile', 'POST', ck, dict(action='use', id='default'))
        ini = os.path.join(G, 'sf3pc.ini')
        got = open(ini, encoding='utf-8').read() if os.path.isfile(ini) else ''
        check(47, "[run] banks is written for the direct start: empty for a profile with no own data (the install's banks/)",
              re.search(r'^banks =\s*$', got, re.M) is not None, got[:400])
        # Q-A (c): the Mods page changed, then Quit without launching: the direct start's switches file is the new selection
        swf = os.path.join(G, 'launcher', 'launch', 'default.txt')
        before = open(swf, encoding='utf-8').read() if os.path.isfile(swf) else ''
        drop = next((i for i in defaults if (cat.get(i) or {}).get('kind') == 'mod' and i not in (pl.get('locked') or [])
                     and (cat[i].get('switches') or [])), None)
        lhttp(url, '/api/settings', 'POST', ck, dict(selection=dict(template='definitive', enabled_by_template={'definitive': [i for i in defaults if i != drop]}, settings={})))
        q = lhttp(url, '/api/quit', 'POST', ck, {})[0]
        try: p.wait(timeout=60)
        except subprocess.TimeoutExpired: pass
        after = open(swf, encoding='utf-8').read() if os.path.isfile(swf) else ''
        check(47, 'Q-A: Quit writes the direct start for the profile as it is now (its switches file follows the Mods change)',
              q == 200 and p.poll() is not None and bool(drop) and before != after and bool(after), f'{q} {drop} {p.poll()}')
    finally:
        p.kill()
        p.wait()


# ---- (launcher phase 4, 10 Dec 2026) Rename characters per profile --------------------------------------------------
ROOM_NAMES = {c: 'W' * 14 if c == 0 else f'Ab{c}' for c in range(60)}     # the made-up bank's 60 names: 0 the widest (14 x 8 px)


def synth_room_bank(x5, names, pad=0, kanji=0):
    """a made-up room text (SYNTHETIC: no disc data): x5lib's own encoding (the export's) of 800 strings, NAMES at 0x13A + c, PAD
    letters of filler after them; its base font draws 0x21-0x7E (W and M 8 px wide, the others 4; the space 3); KANJI blank
    glyphs of 24 bytes after it (to make the bank as large as a test needs)"""
    font = bytearray()
    for k in range(224):
        c = 0x20 + k
        font += struct.pack('>H', 8 if chr(c) in 'WM' else 3 if c == 0x20 else 4) + (b'\x18' * 24 if 0x21 <= c <= 0x7E else bytes(24))
    strings = [[ord(ch) for ch in f'Line {k}'] for k in range(800)]
    for c, n in names.items(): strings[0x13A + c] = [ord(ch) for ch in n]
    for k in range(0, pad, 60): strings[0x200 + k // 60] += [0x61 + (k // 60 + j) % 26 for j in range(min(60, pad - k))]
    return bytes(x5.encode(strings, bytes(font), bytes(24 * kanji), check=False))


def synth_room_install(d, bank, extra_files=()):
    """INSTALL D's banks (SYNTHETIC): system sectors 0-19 (the volume descriptor, the root directory at 18, S1's at 19), the room
    text X5DREAM.BIN at 20 (listed by the root and by S1, one extent), NEXT.BIN right after its sectors, _BANK0.BIN (the root's
    baked table), _BANK1.BIN (S1's), S1's own OWN.BIN; EXTRA_FILES [(name, bytes, unit)] more root files with a UNIT row; an
    audio track after the data track (its file not there: nothing here reads it) and the lead-out.
    -> {name: lba, 'DATA_END': the data track's end}"""
    import zlib
    k = (len(bank) + 2047) // 2048
    place = {'X5DREAM.BIN': 20, 'NEXT.BIN': 20 + k}
    files = {'X5DREAM.BIN': bank, 'NEXT.BIN': b'n' * 100}
    at = 21 + k
    for name, data, _u in extra_files:
        place[name], files[name] = at, data
        at += (len(data) + 2047) // 2048
    place['OWN.BIN'], files['OWN.BIN'] = at, b'o' * 300
    root_names = [n for n in files if n != 'OWN.BIN']
    recs = lambda path: ([('\0', 18 if path == '' else 19, 2048, 2), ('\1', 18, 2048, 2)] + ([('S1', 19, 2048, 2)] if path == '' else [])
                         + ([(n, place[n], len(files[n]), 0) for n in root_names] if path == '' else
                            [('X5DREAM.BIN', place['X5DREAM.BIN'], len(bank), 0), ('OWN.BIN', place['OWN.BIN'], len(files['OWN.BIN']), 0)]))
    def bankfile(path):
        rs = recs(path)
        tab = bytearray(b''.join(struct.pack('>IIBBBB', lba + 150, size, 0, 0, 0, 0x80 if fl & 2 else 0) for _n, lba, size, fl in rs))
        tab[-1] |= 1
        b = bytearray(2048) + tab + bytearray((-len(tab)) % 2048)
        b[:4] = b'BANK'
        struct.pack_into('>II', b, 76, 2048, len(rs))
        return bytes(b)
    # the bank files' places first (a table of fewer than 170 entries: the head's sector and one sector of table, 4,096 bytes)
    place['_BANK0.BIN'], files['_BANK0.BIN'] = at + 1, bytes(4096)
    place['_BANK1.BIN'], files['_BANK1.BIN'] = at + 3, bytes(4096)
    root_names = [n for n in files if n != 'OWN.BIN']
    files['_BANK0.BIN'], files['_BANK1.BIN'] = bankfile(''), bankfile('S1')
    assert len(files['_BANK0.BIN']) == len(files['_BANK1.BIN']) == 4096
    end = place['_BANK1.BIN'] + (len(files['_BANK1.BIN']) + 2047) // 2048
    sysb = bytearray(20 * 2048)
    pvd = 16 * 2048
    sysb[pvd:pvd + 8] = b'\x01CD001\x01\x00'
    sysb[pvd + 80:pvd + 88] = struct.pack('<I', end) + struct.pack('>I', end)
    rootd = b''.join(dirrec(n, lba, size, fl) for n, lba, size, fl in recs(''))
    s1d = b''.join(dirrec(n, lba, size, fl) for n, lba, size, fl in recs('S1'))
    sysb[pvd + 156:pvd + 190] = dirrec('\0', 18, 2048, 2)[:34]
    sysb[18 * 2048:18 * 2048 + len(rootd)] = rootd
    sysb[19 * 2048:19 * 2048 + len(s1d)] = s1d
    bdir = os.path.join(d, 'banks')
    for sub in ('_disc', 'files/root', 'files/S1'): os.makedirs(os.path.join(bdir, *sub.split('/')), exist_ok=True)
    open(os.path.join(bdir, '_disc', 'system.bin'), 'wb').write(bytes(sysb))
    lay = ['SF3PC-DISC 2', "# An install's banks (test)", f'DATA 1 MODE1/2352 0 {end}', 'SYSTEM 20 _disc/system.bin',
           f'AUDIO 2 {end} {end + 150} ../S3/_disc/track02.bin', f'LEADOUT {end + 300}', 'OPTS switches.txt',
           'ID BANK_FILE_S3 ' + str(next(i for i, r in enumerate(recs('')) if r[0] == '_BANK0.BIN')),
           'ID BANK_FILE_S1 ' + str(next(i for i, r in enumerate(recs('')) if r[0] == '_BANK1.BIN'))]
    for n, data in files.items():
        src = ('files/S1/' if n == 'OWN.BIN' else 'files/root/') + n
        open(os.path.join(bdir, *src.split('/')), 'wb').write(data)
        lay.append(f'FILE {place[n]} {len(data)} {src}')
    for name, data, unit in extra_files:
        lay.append(f'UNIT {unit} {place[name]} 0 {len(data)} {zlib.crc32(data):08X}')
    open(os.path.join(bdir, 'layout.txt'), 'w', newline='\n').write('\n'.join(lay) + '\n')
    if not os.path.isfile(os.path.join(bdir, 'switches.txt')): open(os.path.join(bdir, 'switches.txt'), 'w').write('# test\n')
    return dict(place, DATA_END=end)


def t48_renames(inst):
    """the launcher, phase 4: Rename characters per profile (L5 (a)): the names in the profile's selection, the builder's own window
    answered from the install's files, the room text with the names in the profile's own data (its size in the directories and
    the bank tables), with the growth rows in one folder, its stamp and its room"""
    import re, zlib, importlib.util
    root = os.environ.get('SF3SYNC_ROOT') or ''
    gui = os.path.join(os.path.abspath(inst), 'gui')
    if not os.path.isfile(os.path.join(root, 'tools', 'text', 'rename_names.py')) or not os.path.isfile(os.path.join(root, 'tools', 'builder', 'renames.py')):
        check(48, 'SF3SYNC_ROOT names an SF3Sync tree with the builder\'s renames and tools/text/rename_names.py', False, root)
        return
    if not os.path.isfile(os.path.join(os.path.abspath(inst), 'profdata.py')):
        check(48, 'profdata.py is there', False)
        return
    load(inst)                                                 # (the installer's modules: profdata's own `import banks`)
    import banks
    spec = importlib.util.spec_from_file_location('profdata_t48', os.path.join(os.path.abspath(inst), 'profdata.py'))
    P = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(P)
    # a stand-in export: the builder's rename_names.py and x5lib.py as they are, a stand-in growth pass
    R = fresh('pd48root')
    for sub in ('tools/text', 'tools/builder'): os.makedirs(os.path.join(R, *sub.split('/')))
    for f in ('rename_names.py', 'x5lib.py'): shutil.copyfile(os.path.join(root, 'tools', 'text', f), os.path.join(R, 'tools', 'text', f))
    open(os.path.join(R, 'tools', 'builder', 'growth_randomizer.py'), 'w', newline='\n').write(
        'def apply_to_module(name, data, seed, method, lcap, pcap, scope=1):\n'
        '    for i in range(8): data[i] ^= (seed + i) & 0xFF\n'
        '    return {"curves": 1, "promos": 2, "name": name}\n')
    rn = P.rename_module(R)
    x5 = sys.modules['x5lib']
    # the made-up bank tuned so that 30 longer names take it past its last sector (the release's bank: 42,568 bytes in 21 sectors)
    longer = {str(c): 'Abcdefghijklmn' for c in range(1, 31)}
    bank = None
    for pad in range(0, 6000, 13):
        b = synth_room_bank(x5, ROOM_NAMES, pad)
        grown, _ = rn.apply(b, {int(k): v for k, v in longer.items()}, None)
        if len(grown) > -(-len(b) // 2048) * 2048: bank = b; break
    if bank is None:
        check(48, '(set-up) a made-up bank that 30 longer names take past its sectors', False)
        return
    F = fresh('pd48')
    mod = bytes(range(64)) + b'x033' * 8
    place = synth_room_install(F, bank, [('X033.BIN', mod, 's3_x033')])
    bdir = os.path.join(F, 'banks')
    before = {}
    for dp, dn, fn in os.walk(bdir):
        for f in fn: before[os.path.relpath(os.path.join(dp, f), bdir)] = open(os.path.join(dp, f), 'rb').read()
    # names that change the bank's size (so its directory records and bank tables change too; a size kept: below)
    size_of = lambda nm: len(rn.apply(bank, {int(k): v for k, v in nm.items()}, None)[0])
    names = next((c for c in ({'1': 'Nick', '7': 'Jules', '20': 'Med'}, {'1': 'Nicholas', '7': 'Julesmith', '20': 'Medionne'},
                              {'1': 'Nicholasxyz', '7': 'Julesmithson', '20': 'Medionnexyz'}) if size_of(c) != len(bank)), None)
    if names is None:
        check(48, '(set-up) names that change the made-up bank\'s size', False)
        return
    mixed = {int(k): v for k, v in reversed(list(names.items()))}
    mixed['3'] = '  '
    check(48, "what a plan needs: the names of Rename characters (ids as text, in order, empty ones left out), with or without the growth rows",
          P.need([], mixed) == {'names': names} and P.need([], {}) is None and P.need(['FIX_MAP_ANIMS'], None) is None
          and P.need(['GROWTH_RANDOMIZER=5'], names) == {'growth': dict(seed=5, method=1, level_cap=7, promo_cap=15, scope=1), 'names': names},
          str(P.need([], names)))
    nd = P.need([], names)
    lines = []
    r = P.make(F, 'mine', nd, R, os.path.join(F, 'launcher'), say=lines.append)
    d = os.path.join(F, 'banks-mine')
    got = open(os.path.join(d, 'layout.txt'), encoding='ascii').read().split('\n')
    own = open(os.path.join(d, 'files', 'root', 'X5DREAM.BIN'), 'rb').read() if os.path.isfile(os.path.join(d, 'files', 'root', 'X5DREAM.BIN')) else b''
    info = rn.Info(own) if own else None
    old = rn.Info(bank)
    check(48, "make: the room text is the profile's own, with the names written by the builder's rename_names.apply (its reader shows them; every other name as it was)",
          info is not None and all(rn.show(info.names[int(k)]) == v for k, v in names.items())
          and all(info.names[c] == old.names[c] for c in range(60) if str(c) not in names) and any('rename: 3 names' in x for x in lines), str(lines)[:300])
    sysb = open(os.path.join(d, '_disc', 'system.bin'), 'rb').read() if os.path.isfile(os.path.join(d, '_disc', 'system.bin')) else b''

    class Sys:
        def __init__(self, b): self.b = b
        def read(self, lba, n): return self.b[lba * 2048:lba * 2048 + n]
    dirs = banks.directories(Sys(sysb))[0] if sysb else {}
    at_place = [(p_, x['size']) for p_, dd in dirs.items() for x in dd['recs'][2:] if x['lba'] == place['X5DREAM.BIN']]
    check(48, "its size is the new file's in every directory record at its place (the root's and S1's), in the profile's own system sectors",
          sorted(at_place) == [('', len(own)), ('S1', len(own))] and len(sysb) == 20 * 2048
          and sum(1 for i in range(len(sysb)) if sysb[i] != before[os.path.join('_disc', 'system.bin')][i]) <= 16, str(at_place))
    tabs_ok = []
    for n, path in (('_BANK0.BIN', ''), ('_BANK1.BIN', 'S1')):
        bf = open(os.path.join(d, 'files', 'root', n), 'rb').read() if os.path.isfile(os.path.join(d, 'files', 'root', n)) else b''
        t = banks.dir_table(bf)
        ents = [struct.unpack_from('>II', bf, t[0] + 12 * i) for i in range(t[1])] if t else []
        tabs_ok.append(bool(dirs) and ents == [(x['lba'] + 150, x['size']) for x in dirs[path]['recs']])
    check(48, "the bank files' baked tables (the root's, S1's) name the new size too, record for record with the directories (the program's bank_guard rule)",
          all(tabs_ok) and len(tabs_ok) == 2, str(tabs_ok))
    want = [f'FILE {place["X5DREAM.BIN"]} {len(own)} files/root/X5DREAM.BIN', 'SYSTEM 20 _disc/system.bin', 'OPTS ../banks/switches.txt',
            f'FILE {place["NEXT.BIN"]} 100 ../banks/files/root/NEXT.BIN', f'FILE {place["OWN.BIN"]} 300 ../banks/files/S1/OWN.BIN',
            f'FILE {place["X033.BIN"]} {len(mod)} ../banks/files/root/X033.BIN', f'FILE {place["_BANK0.BIN"]} {len(before[os.path.join("files", "root", "_BANK0.BIN")])} files/root/_BANK0.BIN']
    check(48, "its layout: the room text, the system sectors and the bank files its own; every other file named where the install has it",
          all(w in got for w in want) and r['files'] == 4, '\n'.join(got))
    after = {}
    for dp, dn, fn in os.walk(bdir):
        for f in fn: after[os.path.relpath(os.path.join(dp, f), bdir)] = open(os.path.join(dp, f), 'rb').read()
    check(48, "the install's own files are unchanged", after == before)
    st = json.load(open(os.path.join(d, P.STAMP), encoding='utf-8'))
    check(48, 'the stamp holds the names: current for the same names; a changed name, or a changed rename_names.py, makes it again',
          st.get('need') == nd and P.current(F, 'mine', nd, R, 'x') and not P.current(F, 'mine', P.need([], dict(names, **{'7': 'Jul'})), R, 'x')
          and st.get('tool') == P.tool_sha(R, nd) and P.tool_sha(R, nd) != P.tool_sha(R, None), str(st)[:300])
    e = P.estimate(F, nd)[1]
    check(48, 'the room it takes is known before (the room text, the system sectors, the bank files and the layout)',
          e >= r['bytes'] and e < r['bytes'] + 3 * 4096 + len(bank), f'{e} {r["bytes"]}')
    # growth and names: one folder holds both
    both = P.need(['GROWTH_RANDOMIZER=5'], names)
    r2 = P.make(F, 'mine', both, R, 'x', say=lambda *a: None)
    got2 = open(os.path.join(d, 'layout.txt'), encoding='ascii').read().split('\n')
    m2 = open(os.path.join(d, 'files', 'root', 'X033.BIN'), 'rb').read() if os.path.isfile(os.path.join(d, 'files', 'root', 'X033.BIN')) else b''
    check(48, "with the Growth Randomizer too: one folder holds both (the class rows' module and the names), the unit's CRC the new file's",
          r2['files'] == 5 and m2 and m2 != mod and f'UNIT s3_x033 {place["X033.BIN"]} 0 {len(mod)} {zlib.crc32(m2):08X}' in got2
          and f'FILE {place["X5DREAM.BIN"]} {len(own)} files/root/X5DREAM.BIN' in got2 and P.current(F, 'mine', both, R, 'x'), '\n'.join(got2[-12:]))
    # the names as they are: nothing of the room text is the profile's
    P.make(F, 'same', P.need([], {'1': 'Ab1'}), R, 'x', say=lambda *a: None)
    check(48, 'a name the same as now changes nothing: the room text stays the install\'s',
          not os.path.exists(os.path.join(F, 'banks-same', 'files', 'root', 'X5DREAM.BIN'))
          and f'FILE {place["X5DREAM.BIN"]} {len(bank)} ../banks/files/root/X5DREAM.BIN' in open(os.path.join(F, 'banks-same', 'layout.txt')).read().split('\n'))
    # a new name that keeps the bank's size (its letters reordered): only the room text is the profile's
    keep = next(({str(c): ROOM_NAMES[c][::-1]} for c in range(1, 60) if size_of({str(c): ROOM_NAMES[c][::-1]}) == len(bank)), None)
    if keep:
        rk = P.make(F, 'keep', P.need([], keep), R, 'x', say=lambda *a: None)
        lk = open(os.path.join(F, 'banks-keep', 'layout.txt')).read().split('\n')
        check(48, "a name that keeps the room text's size: only the room text is the profile's (the directories and the bank tables "
              "stay the install's)", rk['files'] == 1 and 'SYSTEM 20 ../banks/_disc/system.bin' in lk
              and f'FILE {place["X5DREAM.BIN"]} {len(bank)} files/root/X5DREAM.BIN' in lk
              and f'FILE {place["_BANK0.BIN"]} 4096 ../banks/files/root/_BANK0.BIN' in lk, '\n'.join(lk))
    else:
        check(48, '(set-up) a reordered name that keeps the made-up bank\'s size', False)
    # past its place (the owner's L5 (c)): the room text moves past the data track's end, which comes that many sectors later
    end = place['DATA_END']
    try:
        rb = P.make(F, 'big', P.need([], longer), R, 'x', say=lambda *a: None)
    except Exception as ex:
        rb = {'error': repr(ex)}
    db = os.path.join(F, 'banks-big')
    lb = open(os.path.join(db, 'layout.txt'), encoding='ascii').read().split('\n') if os.path.isfile(os.path.join(db, 'layout.txt')) else []
    nb = open(os.path.join(db, 'files', 'root', 'X5DREAM.BIN'), 'rb').read() if os.path.isfile(os.path.join(db, 'files', 'root', 'X5DREAM.BIN')) else b''
    kb = -(-len(nb) // 2048)
    fl = [x for x in lb if x.startswith('FILE ')]
    check(48, "names past the room text's place: made, the file at the old end of the data track (its line the last file's), the "
          "track that much longer, the audio track and the lead-out as much later, its old place left out",
          'error' not in rb and len(nb) > -(-len(bank) // 2048) * 2048 and fl and fl[-1] == f'FILE {end} {len(nb)} files/root/X5DREAM.BIN'
          and f'DATA 1 MODE1/2352 0 {end + kb}' in lb and f'AUDIO 2 {end + kb} {end + kb + 150} ../S3/_disc/track02.bin' in lb
          and f'LEADOUT {end + kb + 300}' in lb and not any(x.startswith(f'FILE {place["X5DREAM.BIN"]} ') for x in lb), str(rb) + '\n' + '\n'.join(lb))
    sb = open(os.path.join(db, '_disc', 'system.bin'), 'rb').read() if os.path.isfile(os.path.join(db, '_disc', 'system.bin')) else b''
    dirs_b = banks.directories(Sys(sb))[0] if sb else {}
    recs_b = [(p_, x['lba'], x['size'], struct.unpack_from('>I', sb, dd['lba'] * 2048 + x['off'] + 6)[0],
               struct.unpack_from('>I', sb, dd['lba'] * 2048 + x['off'] + 14)[0])
              for p_, dd in dirs_b.items() for x in dd['recs'][2:] if x['name'] == 'X5DREAM.BIN']
    check(48, "its directory records (the root's, S1's) name its new place and size in both byte orders, and the volume its new size",
          sorted(recs_b) == [(p_, end, len(nb), end, len(nb)) for p_ in ('', 'S1')]
          and struct.unpack_from('<I', sb, 16 * 2048 + 80)[0] == struct.unpack_from('>I', sb, 16 * 2048 + 84)[0] == end + kb, str(recs_b))
    tabs_b = []
    for n, path in (('_BANK0.BIN', ''), ('_BANK1.BIN', 'S1')):
        bf = open(os.path.join(db, 'files', 'root', n), 'rb').read() if os.path.isfile(os.path.join(db, 'files', 'root', n)) else b''
        t = banks.dir_table(bf)
        ents = [struct.unpack_from('>II', bf, t[0] + 12 * i) for i in range(t[1])] if t else []
        tabs_b.append(bool(dirs_b) and ents == [(x['lba'] + 150, x['size']) for x in dirs_b[path]['recs']] and (end + 150, len(nb)) in ents)
    info_b = rn.Info(nb) if nb else None
    after = {}
    for dp, dn, fn in os.walk(bdir):
        for f in fn: after[os.path.relpath(os.path.join(dp, f), bdir)] = open(os.path.join(dp, f), 'rb').read()
    check(48, "the bank tables name its new place and size, record for record with the directories; the builder's reader shows the "
          "names; the install's files unchanged", all(tabs_b) and len(tabs_b) == 2 and info_b is not None
          and all(rn.show(info_b.names[int(k)]) == v for k, v in longer.items()) and after == before, str(tabs_b))
    # past the X5 area of the game's memory (64 KB): the only refusal, with both sizes; nothing left
    b0 = synth_room_bank(x5, ROOM_NAMES)
    q = (0x10000 - len(b0)) // 24
    while q > 0 and len(synth_room_bank(x5, ROOM_NAMES, 0, q)) > 0x10000: q -= 1
    big64 = synth_room_bank(x5, ROOM_NAMES, 0, q)
    F64 = fresh('pd48x5')
    synth_room_install(F64, big64)
    try:
        P.make(F64, 'big', P.need([], longer), R, 'x', say=lambda *a: None)
        over = None
    except P.NoRoom as ex:
        over = ex
    check(48, "names that take the room text past the X5 area's 64 KB (rename_names.apply's own limit, the builder's) are refused "
          "with both sizes, and no folder is left", len(big64) <= 0x10000 and over is not None and over.size > over.room == 0x10000
          and not os.path.exists(os.path.join(F64, 'banks-big')) and not os.path.exists(os.path.join(F64, 'banks-big.part')),
          f'{len(big64)} {over!r}')
    # the launcher: the builder's window answered from the install's files, the plan, Use and Launch
    env = {k: v for k, v in os.environ.items() if not k.startswith('PYTHON')}
    G = fresh('pd48launcher')
    stub = synth_launcher_install(G, ['SCENARIO_BANKS'])
    open(os.path.join(G, 'portable.txt'), 'w').write('portable\n')
    synth_room_install(G, bank)
    p = subprocess.Popen([sys.executable, '-I', '-B', os.path.join(gui, 'server.py'), 'launcher', '--install', G, '--no-open', '--export', root,
                          '--program', stub], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env)
    try:
        line = p.stdout.readline()
        m = re.search(r'(http://127\.0\.0\.1:\d+/)', line)
        if not m:
            check(48, "the launcher's server starts", False, line.strip()[:200])
            return
        url = m.group(1)
        st_, hd, _ = lhttp(url, '/')
        ck = (hd.get('Set-Cookie') or '').split(';')[0]
        J = lambda r: json.loads(r[2] or b'null')
        own_w = dict(ln.rstrip('\n').split('\t', 1) for ln in open(os.path.join(gui, 'text', 'wording.txt'), encoding='utf-8') if '\t' in ln)
        s = J(lhttp(url, '/api/state', cookie=ck))
        cat = s['catalog']['items']
        defaults = list(cat['definitive'].get('defaults') or [])
        sel = dict(template='definitive', enabled=defaults + ['rename-characters'], disabled=[], settings={})
        bstatic = os.path.join(root, 'tools', 'builder', 'static')
        check(48, "the Rename window is the builder's own (js/build/names.js and the item's Options served as they are, no replacement)",
              lhttp(url, '/static/js/build/names.js')[2] == open(os.path.join(bstatic, 'js', 'build', 'names.js'), 'rb').read()
              and lhttp(url, '/static/js/build/options.js')[2] == open(os.path.join(bstatic, 'js', 'build', 'options.js'), 'rb').read())
        st_, _, body = lhttp(url, '/api/rename', 'POST', ck, dict(selection=sel))
        tab = json.loads(body or b'{}')
        lim = tab.get('limits') or {}
        check(48, "/api/rename: the builder's table (renames.table) with the font and the names of the install's room text, not a disc's",
              st_ == 200 and tab.get('ok') is True and lim.get('max_px') == 112 and (lim.get('widest') or [''])[0] == 'W' * 14
              and lim.get('record_max') == 14 and 'W' in (lim.get('widths') or {}) and isinstance(tab.get('rows'), list), f'{st_} {body[:300]}')
        w = J(lhttp(url, '/api/wording'))
        check(48, "the window's words untrue on the PC are the PC's (where it reads from, the intro, the item off)",
              w.get('ui.rename.loading') == own_w.get('launcher.over.ui.rename.loading') and w.get('ui.rename.intro') == own_w.get('launcher.over.ui.rename.intro')
              and w.get('ui.rename.item_off') == own_w.get('launcher.over.ui.rename.item_off') and w.get('ui.rename.meter') and 'launcher.msg.rename_later' not in own_w)
        with_names = dict(sel, settings={'rename-characters': {'names': names}})
        pl = J(lhttp(url, '/api/plan', 'POST', ck, dict(selection=with_names)))
        warn = [x for x in pl.get('issues') or [] if 'pc: profile data' in (x.get('tech') or '')]
        check(48, "a plan with names needs the profile's own data: a warning on Rename characters with its time and room (no pause: Launch makes it)",
              pl.get('can_build') is True and (pl.get('profile_data') or {}).get('need') == {'names': names} and len(warn) == 1
              and warn[0].get('item') == 'rename-characters' and warn[0]['level'] == 'warn' and warn[0].get('pause') is False, f'{pl.get("reasons")} {warn}')
        if (cat.get('rename-characters') or {}).get('hidden'):
            # (SF3 Decomp c4854df3, pin 4: the builder's Characters tab; the item is hidden and "the plan switches it on by itself
            # once a name is set", its x-decided, the owner's play notes of 10 Dec, row 6) the item off is a selection with no names
            off = J(lhttp(url, '/api/plan', 'POST', ck, dict(selection=dict(sel, enabled=defaults, settings={}))))
            by_names = J(lhttp(url, '/api/plan', 'POST', ck, dict(selection=dict(with_names, enabled=defaults))))
            check(48, 'the item off (the Characters tab: no names) needs nothing; names set, not ticked, still need the profile\'s data '
                      '(the builder turns the hidden item on by itself)',
                  off.get('profile_data') is None and (by_names.get('profile_data') or {}).get('need') == {'names': names},
                  f"{off.get('profile_data')} {by_names.get('profile_data')}")
        else:
            off = J(lhttp(url, '/api/plan', 'POST', ck, dict(selection=dict(with_names, enabled=defaults))))
            check(48, 'the item off: its names are kept but need nothing', off.get('profile_data') is None)
        # (the made-up font draws no half-width katakana, which the discs' fonts do: the check is the install's room text's)
        kana = J(lhttp(url, '/api/plan', 'POST', ck, dict(selection=dict(sel, settings={'rename-characters': {'names': {'1': 'Abｱ'}}}))))
        no_glyph = (w.get('msg.rename.no_glyph') or '?').split('{')[0]
        check(48, "a name the install's font can't draw: the builder's own check, against the install's room text, stops the launch",
              kana.get('can_build') is False and any(x.get('item') == 'rename-characters' and x['level'] == 'bad' and no_glyph in x['text']
                                                       for x in kana.get('issues') or []), str(kana.get('reasons'))[:300])
        far = J(lhttp(url, '/api/plan', 'POST', ck, dict(selection=dict(sel, settings={'rename-characters': {'names': longer}}))))
        head = own_w.get('launcher.msg.rename_no_room', '?').split('{size}')[0].replace('{name}', cat['rename-characters']['name'])
        check(48, "names past the room text's place in the install can be launched (its data moves it): no reason, the data's warning",
              far.get('can_build') is True and not any(r_.startswith(head) for r_ in far.get('reasons') or [])
              and any('pc: profile data' in (x.get('tech') or '') for x in far.get('issues') or []), str(far.get('reasons'))[:300])
        mysel = dict(template='definitive', enabled_by_template={'definitive': defaults + ['rename-characters']}, settings={'rename-characters': {'names': names}})
        lhttp(url, '/api/settings', 'POST', ck, dict(selection=mysel))
        prof = json.load(open(os.path.join(G, 'launcher', 'profiles', 'default.json'), encoding='utf-8'))
        sh = J(lhttp(url, '/api/pc/profile', 'POST', ck, dict(action='share', id='default')))
        check(48, "the names are the profile's: its selection's settings, where the builder's Export Selection keeps them (no key of its own)",
              (prof.get('selection') or {}).get('settings') == {'rename-characters': {'names': names}}
              and sh.get('settings') == {'rename-characters': {'names': names}} and 'rename-characters' in sh.get('enabled'), str(sh)[:300])
        lhttp(url, '/api/pc/profile', 'POST', ck, dict(action='use', id='default'))
        ini = os.path.join(G, 'sf3pc.ini')
        txt = open(ini, encoding='utf-8').read() if os.path.isfile(ini) else ''
        made = os.path.join(G, 'banks-default', 'files', 'root', 'X5DREAM.BIN')
        check(48, "Use makes the profile's own data with the names and writes [run] banks for the direct start",
              os.path.isfile(made) and [rn.show(rn.Info(open(made, 'rb').read()).names[int(k)]) for k in names] == list(names.values())
              and re.search(r'^banks = banks-default\s*$', txt, re.M) is not None, txt[:300])
        rl = J(lhttp(url, '/api/build', 'POST', ck, dict(selection=with_names)))
        job = {}
        for _ in range(60):
            job = J(lhttp(url, '/api/job?since=0', cookie=ck)) or {}
            if job.get('status') != 'running': break
            time.sleep(0.5)
        log = '\n'.join(x[2] for x in job.get('lines') or [])
        check(48, 'Launch starts the program with the profile\'s own folder in place of the install', rl.get('ok') and job.get('status') == 'done'
              and os.path.join(G, 'banks-default') in log and 'stub program:' in log, log[-300:])
        lhttp(url, '/api/settings', 'POST', ck, dict(selection=dict(mysel, settings={})))
        lhttp(url, '/api/pc/profile', 'POST', ck, dict(action='use', id='default'))
        check(48, 'the names taken away: the profile\'s folder goes', not os.path.exists(os.path.join(G, 'banks-default')))
        # an install whose room text the names take past the X5 area's 64 KB: the reason, with both sizes
        synth_room_install(G, big64)
        x5r = J(lhttp(url, '/api/plan', 'POST', ck, dict(selection=dict(sel, settings={'rename-characters': {'names': longer}}))))
        check(48, "names past the X5 area's 64 KB: a reason with both sizes, so the profile can't be launched",
              x5r.get('can_build') is False and any(r_.startswith(head) and '65,536' in r_ for r_ in x5r.get('reasons') or []),
              str(x5r.get('reasons'))[:300])
    finally:
        p.kill()
        p.wait()


def t49_new_game(inst):
    """the launcher, phase 5 (the owner's L7 (a)): Launch records what the program ran with; the plan warns when a New game switch differs from the profile's last launch, naming the mod"""
    import re
    root = os.environ.get('SF3SYNC_ROOT') or ''
    gui = os.path.join(os.path.abspath(inst), 'gui')
    if not os.path.isfile(os.path.join(root, 'tools', 'builder', 'static', 'js', 'build', 'pause.js')) or not os.path.isfile(os.path.join(gui, 'launcher.py')):
        check(49, 'SF3SYNC_ROOT names an SF3Sync tree with the builder, and the launcher is there', False, root)
        return
    env = {k: v for k, v in os.environ.items() if not k.startswith('PYTHON')}
    F = fresh('launcher49')
    stub = synth_launcher_install(F, ['SCENARIO_BANKS'])
    p = subprocess.Popen([sys.executable, '-I', '-B', os.path.join(gui, 'server.py'), 'launcher', '--install', F, '--no-open', '--export', root,
                          '--program', stub], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env)
    try:
        m = re.search(r'(http://127\.0\.0\.1:\d+/)', p.stdout.readline())
        if not m:
            check(49, "the launcher's server starts", False)
            return
        url = m.group(1)
        ck = (lhttp(url, '/')[1].get('Set-Cookie') or '').split(';')[0]
        J = lambda r: json.loads(r[2] or b'null')
        own = dict(ln.rstrip('\n').split('\t', 1) for ln in open(os.path.join(gui, 'text', 'wording.txt'), encoding='utf-8') if '\t' in ln)
        cat = J(lhttp(url, '/api/state', cookie=ck))['catalog']['items']
        defaults = list(cat['definitive'].get('defaults') or [])
        sel = dict(template='definitive', enabled=defaults, disabled=[], settings={})
        plan = lambda s: J(lhttp(url, '/api/plan', 'POST', ck, dict(selection=s)))
        sw = lambda q: {x.split('=')[0] for x in q.get('switches') or []}
        pl = plan(sel)
        base = sw(pl)
        synth_launcher_install(F, sorted(pl.get('switches') or []) + ['SCENARIO_BANKS'])     # (the install: the template's plan and its layout's)
        # two mods a profile can switch on, each adding switches to the plan: A's are listed New game, B's (and all the rest) Live
        skip = set(pl.get('locked') or []) | set(pl.get('optional_core') or []) | set(pl.get('unavailable') or {}) | set(defaults)
        found = []
        for i, it in sorted(cat.items()):
            if len(found) == 2: break
            if it.get('kind') != 'mod' or i in skip or it.get('extension') or not it.get('switches'): continue
            q = plan(dict(sel, enabled=defaults + [i]))
            add = sw(q) - base
            if q.get('can_build') and add and not any(add & f[1] for f in found): found.append((i, add))
        if len(found) < 2:
            check(49, 'two mods a profile can switch on that add switches', False, str(found))
            return
        (a, a_sw), (b, b_sw) = found
        listed = [dict(name=n, default=0, fixed=False, **{'class': 'New game' if n in a_sw else 'Live'})
                  for n in sorted(base | a_sw | b_sw | {'SCENARIO_BANKS'})]
        json.dump(dict(format='sf3pc-switches', version=1, program='stub', count=len(listed), switches=listed),
                  open(os.path.join(F, 'list.json'), 'w', encoding='utf-8'))
        open(stub, 'w', newline='\r\n').write('@if "%1"=="--list-switches" (type "%~dp0list.json" & exit /b 0)\n@echo stub program: %*\n@exit /b 0\n')
        sel_a, sel_b = dict(sel, enabled=defaults + [a]), dict(sel, enabled=defaults + [b])
        ngi = lambda q: [x for x in q.get('issues') or [] if (x.get('tech') or '').startswith('pc: new game')]
        last = os.path.join(F, 'launcher', 'launch', 'default.last.txt')
        check(49, 'a profile never launched: no warning, even with a New game mod changed', not ngi(plan(sel_a)) and not os.path.exists(last))

        def launch(s):
            r = J(lhttp(url, '/api/build', 'POST', ck, dict(selection=s)))
            job = {}
            for _ in range(60):
                job = J(lhttp(url, '/api/job?since=0', cookie=ck)) or {}
                if job.get('status') != 'running': break
                time.sleep(0.5)
            got = {}
            if os.path.isfile(last):
                for ln in open(last, encoding='utf-8'):
                    ln = ln.split('#', 1)[0].strip()
                    if ln: got[ln.split('=')[0]] = ln.split('=', 1)[1] if '=' in ln else '1'
            return bool(r.get('ok')) and job.get('status') == 'done', got
        ok, got = launch(sel)
        check(49, "Launch records the switches the program ran with (launch/<id>.last.txt): the install's own and the file's, each with its value",
              ok and got.get('SCENARIO_BANKS') == '1' and base - {'CONFIG_PAGE'} <= set(got) and not (a_sw | b_sw) & set(got), str(sorted(got))[:300])
        check(49, 'the plan launched: no warning', not ngi(plan(sel)))
        qa = plan(sel_a)
        wa = ngi(qa)
        name_a = cat[a].get('name') or a
        head = own.get('launcher.msg.new_game_one', '?').split('{mods}')[1][:40]
        check(49, f'a New game switch on since the last launch ({a}: {", ".join(sorted(a_sw))}): one warning in the plan\'s issues, not a reason',
              len(wa) == 1 and wa[0].get('level') == 'warn' and head in wa[0].get('text', '') and qa.get('can_build') is True, str(wa)[:300])
        check(49, 'the warning names the mod (the item that sets the switch) and its switch', bool(wa) and wa[0].get('item') == a
              and name_a in wa[0]['text'] and all(n in wa[0]['text'] for n in a_sw), str(wa)[:300])
        check(49, f'a Live switch changed ({b}: {", ".join(sorted(b_sw))}): no warning', not ngi(plan(sel_b)))
        pause = (lhttp(url, '/static/js/build/pause.js')[2] or b'').decode('utf-8')
        check(49, "Launch doesn't pause on it (pause: false; the builder's pause.js, served as it is, has that one filter); the other warnings pause as before",
              bool(wa) and wa[0].get('pause') is False and "plan.issues.filter(x => x.level === 'warn' && x.pause !== false)" in pause
              and pause == open(os.path.join(root, 'tools', 'builder', 'static', 'js', 'build', 'pause.js'), encoding='utf-8').read())
        ok, got = launch(sel_a)
        check(49, 'a new launch updates the record: the mod launched, no warning; the plan without it warns again',
              ok and all(got.get(n) == '1' for n in a_sw) and not ngi(plan(sel_a)) and len(ngi(plan(sel))) == 1, str(sorted(got))[:200])
        nw = J(lhttp(url, '/api/pc/profile', 'POST', ck, dict(action='new', name='Fresh')))
        check(49, 'a new profile (a copy of the one in use) has no last launch: no warning', nw.get('id') == 'fresh' and not ngi(plan(sel)))
        lhttp(url, '/api/pc/profile', 'POST', ck, dict(action='use', id='default'))
        open(stub, 'w', newline='\r\n').write('@echo stub program: %*\n@exit /b 0\n')       # (an older program: no --list-switches)
        qo = plan(sel)
        check(49, 'an older program (no classes): no warning and no error', qo.get('can_build') is True and not ngi(qo), str(qo.get('reasons'))[:200])
    finally:
        p.kill()
        p.wait()


def t50_review_fixes(inst):
    """the code review of the next pin's range (rev3, 10 Dec 2026): a stopped run's view locks go at the first step (P5); a refused folder rename is tried again (P7); the launcher names the item of an 'also' switch (P9); the launcher's setup-step switches take the decomp's BUILD_DATA_SWITCHES too (P3)"""
    import ast, types
    m = load(inst)
    F = fresh('t50')
    v = os.path.join(F, 'pipeline', 'views')
    for n in ('k1.lock', 'k1.tmp', 'k1', 'k2.lock'):
        os.makedirs(os.path.join(v, n))
    open(os.path.join(v, 'k1', '.done'), 'w').close()
    keep = {k: os.environ.get(k) for k in ('SF3_PATCH_FOLDER', 'SF3_VIEW_DIR', 'SF3_NO_DEV_DISCS')}
    try:
        m.patch_folder_env(dict(sources={'translation': dict(path='X:/Patches', state='ok', items={})}), F)
    finally:
        for k, x in keep.items():
            if x is None: os.environ.pop(k, None)
            else: os.environ[k] = x
    check(50, "P5: a linked folder's first step removes the stopped run's view locks and .tmp folders, and keeps the made view",
          sorted(os.listdir(v)) == ['k1'] and os.path.isfile(os.path.join(v, 'k1', '.done')), str(sorted(os.listdir(v))))
    os.makedirs(os.path.join(v, 'k3.lock'))
    check(50, "P5: once a process (a lock made later in the same run is the run's own)", m.clear_stale_views(F) == [] and os.path.isdir(os.path.join(v, 'k3.lock')))
    src, dst = scratch('t50', 'a.tmp'), scratch('t50', 'a.out')     # (a name with a dot: scratch() makes the folder of it, not it)
    open(src, 'w').close()
    real, calls = m.os.replace, []
    def flaky(a, b):
        calls.append(a)
        if len(calls) < 3: raise PermissionError(13, 'Access is denied')
        return real(a, b)
    m.os.replace = flaky
    try:
        m.replace_retry(src, dst, tries=5, wait=0)
        ok = os.path.isfile(dst) and len(calls) == 3
        calls.clear(); open(src, 'w').close()
        try: m.replace_retry(src, dst, tries=2, wait=0); gave_up = False
        except PermissionError: gave_up = True
    finally:
        m.os.replace = real
    check(50, 'P7: a rename Windows refuses twice is done at the third try; one that keeps failing still fails', ok and gave_up)
    # (the launcher's logic: gui/launcher.py's, since pcapp (10 Dec 2026) pcapp/core.py's; item_of and the helper it uses)
    lsrc = [os.path.join(os.path.abspath(inst), *x) for x in (('pcapp', 'core.py'), ('gui', 'launcher.py'))]
    src_l = open(next(f for f in lsrc if os.path.isfile(f)), encoding='utf-8').read()
    fns = [n for n in ast.parse(src_l).body if isinstance(n, ast.FunctionDef) and n.name in ('item_of', 'item_switches')]
    ns = {}
    exec(compile(ast.Module(body=fns, type_ignores=[]), 'launcher.py', 'exec'), ns)
    cat = types.SimpleNamespace(items={'extended-specials': {'switches': ['EXTENDED_SPECIALS'], 'setting_switches': {'step': {
        'switch': 'SPECIALS_CART', 'values': {}, 'also': [{'switch': 'SPECIALS_RAM'}, {'switch': 'SPECIALS_TABLE'}]}}}})
    check(50, "P9: an 'also' switch of a setting (SPECIALS_TABLE, SPECIALS_RAM) names its item",
          ns['item_of']('SPECIALS_TABLE', {}, cat) == 'extended-specials' and ns['item_of']('SPECIALS_RAM', {'on': ['extended-specials']}, cat) == 'extended-specials'
          and ns['item_of']('NOT_A_SWITCH', {}, cat) is None)
    # P3 (SF3 Decomp 3ef8f4eb): its catalog's BUILD_DATA_SWITCHES (a sibling of BUILD_STEP_SWITCHES) are setup-step switches too
    fn = next(n for n in ast.parse(src_l).body if isinstance(n, ast.FunctionDef) and n.name == 'setup_step_switches')
    exec(compile(ast.Module(body=[fn], type_ignores=[]), 'launcher.py', 'exec'), ns)
    sss = ns['setup_step_switches']
    old = types.SimpleNamespace(BUILD_STEP_SWITCHES={'FIX_MAP_ANIMS', 'SPECIALS_TABLE'})
    new = types.SimpleNamespace(BUILD_STEP_SWITCHES={'FIX_MAP_ANIMS', 'SPECIALS_TABLE'}, BUILD_DATA_SWITCHES={'ROGAN_JOINS', 'SPECIALS_RAM', 'SPECIALS_TABLE'})
    # the export's own two lists (SF3SYNC_ROOT's tools/builder/catalog.py, read as literals: nothing imported)
    root, real = os.environ.get('SF3SYNC_ROOT') or '', {}
    cp = os.path.join(root, 'tools', 'builder', 'catalog.py')
    if os.path.isfile(cp):
        for n in ast.parse(open(cp, encoding='utf-8').read()).body:
            if isinstance(n, ast.Assign) and len(n.targets) == 1 and getattr(n.targets[0], 'id', '') in ('BUILD_STEP_SWITCHES', 'BUILD_DATA_SWITCHES'):
                real[n.targets[0].id] = set(ast.literal_eval(n.value))
    check(50, "P3: the launcher warns for the export's BUILD_STEP_SWITCHES and BUILD_DATA_SWITCHES (an export with only the first: those)",
          sss(old) == {'FIX_MAP_ANIMS', 'SPECIALS_TABLE'} and sss(new) == {'FIX_MAP_ANIMS', 'SPECIALS_TABLE', 'ROGAN_JOINS', 'SPECIALS_RAM'}
          and sss(types.SimpleNamespace()) == set() and bool(real.get('BUILD_STEP_SWITCHES'))
          and sss(types.SimpleNamespace(**real)) == set().union(*real.values()), f'{cp}: {sorted(real)}')


def pe_header(path):
    """(machine, subsystem) from a program's PE header (subsystem 2: Windows GUI, 3: console); None when it is not one"""
    with open(path, 'rb') as f: b = f.read(4096)
    if len(b) < 0x40 or b[:2] != b'MZ': return None
    pe = struct.unpack_from('<I', b, 0x3c)[0]
    if b[pe:pe + 4] != b'PE\0\0' or struct.unpack_from('<H', b, pe + 24)[0] not in (0x10b, 0x20b): return None
    return struct.unpack_from('<H', b, pe + 4)[0], struct.unpack_from('<H', b, pe + 24 + 68)[0]   # (Subsystem: offset 68 in both forms)


# the launcher exe check's stand-in front.py: what it was given, its console, and a child started as Launch starts the game
LEXE_STUB = r'''import os, sys, json, subprocess
def console():
    try:
        import ctypes
        k, u = ctypes.windll.kernel32, ctypes.windll.user32
        k.GetConsoleWindow.restype = ctypes.c_void_p
        hw = k.GetConsoleWindow()
        return bool(hw and u.IsWindowVisible(ctypes.c_void_p(hw)))
    except ImportError:
        return None
if sys.argv[1:2] == ['child']:
    print('lexe child: console window shown', console(), flush=True)
    sys.exit(0)
out = os.environ['LEXE_OUT']
subprocess.Popen([sys.executable, '-I', '-B', __file__, 'child']).wait()
json.dump(dict(argv=sys.argv[1:], root=os.environ.get('SF3SYNC_ROOT'), cwd=os.getcwd(), shown=console()), open(out, 'w'))
print('lexe stub: on stdout', flush=True)
print('lexe stub: on stderr', file=sys.stderr, flush=True)
sys.exit(int(os.environ.get('LEXE_EXIT') or 0))
'''


def t51_launcher_exe(inst):
    """sf3pc-launcher.exe (exe/sf3pc-launcher.c): every bundle with the front door has it, a Windows GUI program, which starts front.py as sf3pc-setup.cmd does"""
    inst = os.path.abspath(inst)
    F = fresh('t51')
    emb, exp, trace, out = (os.path.join(F, n) for n in ('embed', 'export', 'trace', 'SF3PC-setup'))
    name = 'exp51'
    root = os.path.join(exp, name)
    os.makedirs(emb); os.makedirs(trace)
    open(os.path.join(emb, 'LICENSE.txt'), 'w').write('stand-in licence\n')
    open(os.path.join(emb, 'python.exe'), 'wb').close()
    css = os.path.join(root, 'tools', 'builder', 'static', 'css', 'builder.css')
    os.makedirs(os.path.dirname(css)); open(css, 'w').close()
    bsrv = os.path.join(root, 'tools', 'builder', 'server.py')            # (fd1, 11 Dec 2026: the front door runs the builder's server)
    open(bsrv, 'w').close()
    with open(os.path.join(trace, '1.txt'), 'w', encoding='utf-8') as f:     # (a trace: the front door and the builder's server ran)
        for p in (os.path.join(inst, 'sf3install.py'), os.path.join(inst, 'front.py'), bsrv, css): f.write('O\t' + p + '\n')
        f.write('X\tsys\n')
    r = subprocess.run([sys.executable, '-I', '-B', os.path.join(inst, 'bundle.py'), 'build', out, '--embed', emb, '--export', root,
                        '--trace', trace], capture_output=True, text=True, errors='replace')
    exe = os.path.join(out, 'sf3pc-launcher.exe')
    check(51, 'a bundle with the front door gets sf3pc-launcher.exe beside sf3pc-setup.cmd (bundle.py build)',
          r.returncode == 0 and os.path.isfile(exe) and os.path.isfile(os.path.join(out, 'sf3pc-setup.cmd')),
          (r.stdout + r.stderr)[-300:] + ' (the compiler: SF3PC_LLVM, or SF3_PROJECT\'s Toolchain)')
    if not os.path.isfile(exe): return
    check(51, 'it is a 64-bit Windows GUI program (PE header: machine x64, subsystem 2), not a console one', pe_header(exe) == (0x8664, 2), str(pe_header(exe)))
    man = open(os.path.join(out, 'MANIFEST.txt'), encoding='utf-8').read()
    check(51, 'MANIFEST.txt lists it', any(ln.endswith('  sf3pc-launcher.exe') for ln in man.splitlines()))
    # a run on the bundle with this Python as its python (its stdlib named by a ._pth) and a stand-in front.py
    py = os.path.join(out, 'python')
    shutil.rmtree(py); os.makedirs(py)
    base, v = sys.base_prefix, f'{sys.version_info[0]}{sys.version_info[1]}'
    for n in os.listdir(base):
        if n.lower() == 'python.exe' or (n.lower().endswith('.dll') and n.lower().startswith(('python', 'vcruntime'))):
            shutil.copyfile(os.path.join(base, n), os.path.join(py, n))
    with open(os.path.join(py, f'python{v}._pth'), 'w') as f:
        f.write(''.join(p + '\n' for p in (os.path.join(base, f'python{v}.zip'), os.path.join(base, 'DLLs'), os.path.join(base, 'Lib'), base) if os.path.exists(p)))
    open(os.path.join(out, 'installer', 'front.py'), 'w', encoding='utf-8').write(LEXE_STUB)
    res, log = os.path.join(F, 'stub.json'), os.path.join(out, 'logs', 'launcher.log')
    env = dict(os.environ, SF3PC_LAUNCHER_QUIET='1', LEXE_OUT=res)
    env.pop('SF3SYNC_ROOT', None)
    args = ['--install', os.path.join(F, 'a folder'), 'q"uote', 'end\\', '']
    r = subprocess.run([exe] + args, env=env, cwd=F, timeout=120)
    got = json.load(open(res)) if os.path.isfile(res) else {}
    check(51, "the run: front.py gets the exe's arguments unchanged, SF3SYNC_ROOT = sf3sync_src\\<export>, the caller's folder, exit 0",
          r.returncode == 0 and got.get('argv') == args and got.get('root') == os.path.join(out, 'sf3sync_src', name) and got.get('cwd') == F,
          f'exit {r.returncode}, {got}')
    text = open(log, encoding='mbcs', errors='replace').read() if os.path.isfile(log) else ''
    check(51, "Python's stdout and stderr, and a child's (started as Play starts the game), go to logs\\launcher.log",
          all(s in text for s in ('lexe stub: on stdout', 'lexe stub: on stderr', 'lexe child:', '-I -B')), text[-300:])
    shown = [got.get('shown'), 'lexe child: console window shown False' in text]
    check(51, 'no console window is shown, for front.py or the child' + (' (not checked: no ctypes in this Python)' if got.get('shown') is None else ''),
          got.get('shown') is None or (shown == [False, True]), str(shown))
    env['LEXE_EXIT'] = '3'
    r = subprocess.run([exe], env=env, cwd=F, timeout=120)
    text = open(log, encoding='mbcs', errors='replace').read()
    check(51, "front.py's error exit is the exe's exit code, and the log says it (the box: SF3PC_LAUNCHER_QUIET keeps it off)",
          r.returncode == 3 and 'Python ended with exit code 3' in text, f'exit {r.returncode}')
    shutil.rmtree(py)
    r = subprocess.run([exe], env=env, cwd=F, timeout=120)
    text = open(log, encoding='mbcs', errors='replace').read()
    check(51, 'no python\\python.exe: exit 2, and the log names the missing file', r.returncode == 2 and os.path.join(py, 'python.exe') in text, f'exit {r.returncode}')


# ---- (pmove, 10 Dec 2026) a portable install moved: "Move or copy the whole folder anywhere" (portable.txt) -----------------

def launcher_up(gui, root, folder, stub, env):
    """the launcher's server on FOLDER (--no-open, the program a stand-in): (process, url, page cookie, its first console lines)"""
    import re
    p = subprocess.Popen([sys.executable, '-I', '-B', os.path.join(gui, 'server.py'), 'launcher', '--install', folder, '--no-open', '--export', root,
                          '--program', stub], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env)
    early = []
    for _ in range(6):
        ln = p.stdout.readline()
        early.append(ln.rstrip('\n'))
        m = re.search(r'(http://127\.0\.0\.1:\d+/)', ln)
        if m: return p, m.group(1), (lhttp(m.group(1), '/')[1].get('Set-Cookie') or '').split(';')[0], early
        if not ln: break
    return p, None, None, early


def launcher_down(p, url, ck):
    """Quit (the launcher writes the direct start as it closes), the process gone"""
    if url: lhttp(url, '/api/quit', 'POST', ck, {})
    try: p.wait(timeout=60)
    except subprocess.TimeoutExpired: p.kill(); p.wait()


def launch_now(url, ck):
    """Launch of the profile in use (its own selection), waited for: (the answer, the job's log)"""
    r = json.loads(lhttp(url, '/api/build', 'POST', ck, {})[2] or b'{}')
    job = {}
    for _ in range(60):
        job = json.loads(lhttp(url, '/api/job?since=0', cookie=ck)[2] or b'{}') or {}
        if job.get('status') != 'running': break
        time.sleep(0.5)
    return r, job.get('status'), '\n'.join(x[2] for x in job.get('lines') or [])


def names_place(folder, place):
    """the small files under FOLDER whose text names PLACE in full (as it is, or JSON's doubled backslashes), case ignored"""
    keys = {place.lower(), place.lower().replace('\\', '\\\\'), place.lower().replace('\\', '/')}
    out = []
    for d, _dirs, files in os.walk(folder):
        for n in files:
            f = os.path.join(d, n)
            if os.path.getsize(f) > 1 << 20: continue
            text = open(f, encoding='utf-8', errors='replace').read().lower()
            if any(k in text for k in keys): out.append(os.path.relpath(f, folder))
    return sorted(out)


def t52_moved_install(inst):
    """a portable install moved (pmove): the launcher's records name nothing of the install in full (the default saves folder as null, the rest relative), and an earlier launcher's full paths heal at its start"""
    import re
    root = os.environ.get('SF3SYNC_ROOT') or ''
    gui = os.path.join(os.path.abspath(inst), 'gui')
    if not os.path.isfile(os.path.join(root, 'tools', 'builder', 'static', 'js', 'build', 'view.js')) or not os.path.isfile(os.path.join(gui, 'launcher.py')):
        check(52, 'SF3SYNC_ROOT names an SF3Sync tree with the builder, and the launcher is there', False, root)
        return
    base = fresh('t52')
    env = {k: v for k, v in os.environ.items() if not k.startswith('PYTHON')}
    env['APPDATA'] = os.path.join(base, 'appdata')             # (a per-user default saves folder in the scratch folder)
    J = lambda r: json.loads(r[2] or b'null')
    norm = lambda x: os.path.normcase(os.path.abspath(x)) if x else ''
    ini_opts = lambda d: (lambda v: os.path.join(d, v) if v and not os.path.isabs(v) else v)(ini_get(d).get('run.opts'))
    portable_install = lambda d: (synth_launcher_install(d, ['SCENARIO_BANKS']), open(os.path.join(d, 'portable.txt'), 'w').write('portable\n'))[0]

    def ini_get(d):
        out, sec = {}, ''
        try: lines = open(os.path.join(d, 'sf3pc.ini'), encoding='utf-8').read().splitlines()
        except OSError: return out
        for ln in lines:
            x = ln.split('#', 1)[0].strip()
            if x.startswith('['): sec = x[1:].split(']', 1)[0].strip()
            elif '=' in x: out[sec + '.' + x.split('=', 1)[0].strip()] = x.split('=', 1)[1].strip()
        return out
    rec = lambda d, *p: json.load(open(os.path.join(d, 'launcher', *p), encoding='utf-8'))

    # 1. this launcher's records: made at A, the folder moved to B, the launcher on B
    A, B = os.path.join(base, 'old place', 'Shining Force III Definitive Edition'), os.path.join(base, 'new place', 'SF3 moved')
    os.makedirs(os.path.dirname(B))
    stub = portable_install(A)
    p, url, ck, early = launcher_up(gui, root, A, stub, env)
    if not url:
        check(52, "the launcher's server starts", False, str(early)[:200])
        p.kill(); p.wait()
        return
    try:
        cat = J(lhttp(url, '/api/state', cookie=ck))['catalog']['items']
        defaults = list(cat['definitive'].get('defaults') or [])
        lhttp(url, '/api/settings', 'POST', ck, dict(selection=dict(template='definitive', enabled_by_template={'definitive': defaults}, settings={})))
        r0, s0, _ = launch_now(url, ck)                                       # (Default: the program's own saves folder)
        two = J(lhttp(url, '/api/pc/profile', 'POST', ck, dict(action='new', name='Two')))    # (a folder of its own, in use from now)
        r1, s1, log1 = launch_now(url, ck)
    finally:
        launcher_down(p, url, ck)
    check(52, "this launcher's records at the old place: the default saves folder null, a profile's own folder and [run] opts relative",
          s0 == 'done' and s1 == 'done' and rec(A, 'launcher.json').get('usual_saves', '?') is None and rec(A, 'profiles', 'default.json').get('saves', '?') is None
          and rec(A, 'profiles', 'two.json').get('saves') == 'saves-two' and ini_get(A).get('run.opts') == os.path.join('launcher', 'launch', 'two.txt'),
          f'{s0} {s1} {rec(A, "launcher.json")} {ini_get(A).get("run.opts")}')
    check(52, "...and nothing else names the install in full but the ini's [saves] folder (in full: the program takes a relative one as the working folder's)",
          names_place(A, A) == ['sf3pc.ini'] and norm(ini_get(A).get('saves.folder')) == norm(os.path.join(A, 'saves-two')), str(names_place(A, A)))
    os.rename(A, B)
    stub = os.path.join(B, 'stub.cmd')
    p, url, ck, early = launcher_up(gui, root, B, stub, env)
    try:
        g = ini_get(B)
        check(52, "moved: at the launcher's start the direct start is the moved install's: [run] opts found there, [saves] folder the profile's own there",
              os.path.isfile(ini_opts(B) or '') and norm(ini_opts(B)) == norm(os.path.join(B, 'launcher', 'launch', 'two.txt'))
              and norm(g.get('saves.folder')) == norm(os.path.join(B, 'saves-two')) and g.get('run.launcher_saves') == g.get('saves.folder'), f'{g} {early}')
        st = J(lhttp(url, '/api/state', cookie=ck))['pc']
        ps = {x['id']: x for x in st.get('profiles') or []}
        check(52, "moved: the usual saves folder and each profile's are the moved install's (saves, saves-two)",
              norm(st.get('usual_saves')) == norm(os.path.join(B, 'saves')) and norm(ps.get('default', {}).get('saves')) == norm(os.path.join(B, 'saves'))
              and norm(ps.get('two', {}).get('saves')) == norm(os.path.join(B, 'saves-two')), str(st.get('usual_saves')))
        r2, s2, log2 = launch_now(url, ck)
        q = lambda a: f'"{a}"' if ' ' in a else a                # (the log's command line, as the job writes it)
        check(52, 'moved: Launch starts the moved program on the moved install, its switches file and its saves folder there',
              s2 == 'done' and f'--opts {q(os.path.join(B, "launcher", "launch", "two.txt"))}' in log2 and f'--saves {q(os.path.join(B, "saves-two"))}' in log2
              and f'{q(stub)} {q(B)} ' in log2, log2[-400:])
    finally:
        launcher_down(p, url, ck)
    check(52, 'moved: no record names the old place, and the old place was not made again', not names_place(B, A) and not os.path.exists(A),
          str(names_place(B, A)))

    # 2. the records an earlier launcher (e0f0e2a) wrote: full paths into the old place (the owner's install as moved, 10 Dec 2026)
    C, D = os.path.join(base, 'old place', 'SF3 two'), os.path.join(base, 'new place', 'SF3 two moved')
    stub = portable_install(C)
    sel = dict(template='definitive', enabled_by_template={'definitive': defaults}, settings={})
    prof = lambda saves: dict(name='x', saves=saves, selection=sel, format='sf3pc-profile', version=1, updated='2026-12-10T12:12:09')
    os.makedirs(os.path.join(C, 'launcher', 'profiles'))
    os.makedirs(os.path.join(C, 'launcher', 'launch'))
    os.makedirs(os.path.join(C, 'saves', 'internal'))
    open(os.path.join(C, 'saves', 'internal', 'SF3_SAVE.BUP'), 'wb').write(b'the player\'s save')
    json.dump(dict(format=1, usual_saves=os.path.join(C, 'saves'), profile='default'), open(os.path.join(C, 'launcher', 'launcher.json'), 'w'), indent=1)
    json.dump(prof(os.path.join(C, 'saves')), open(os.path.join(C, 'launcher', 'profiles', 'default.json'), 'w'), indent=1)
    json.dump(prof(os.path.join(C, 'saves-two')), open(os.path.join(C, 'launcher', 'profiles', 'two.json'), 'w'), indent=1)
    open(os.path.join(C, 'launcher', 'launch', 'default.txt'), 'w').write('# the last profile\'s switches\n')
    open(os.path.join(C, 'sf3pc.ini'), 'w', newline='\n').write(
        f'[run]\nopts = {os.path.join(C, "launcher", "launch", "default.txt")}\nbanks = \nlauncher_saves = \npacing = 1\n'
        '[saves]\nfolder = \ncartridge = 1           # the backup cartridge\n\n[video]\nscale = 2               # mine\n')
    for pid in ('gone', 'two'):                                  # (a profile's own data: one whose profile was deleted by hand)
        os.makedirs(os.path.join(C, 'banks-' + pid))
        open(os.path.join(C, 'banks-' + pid, 'layout.txt'), 'w').write('SF3PC-DISC 2\n')
        json.dump({'format': 1, 'data': os.path.join(C, 'launcher')}, open(os.path.join(C, 'banks-' + pid, 'sf3pc_profile_data.json'), 'w'))
    os.rename(C, D)
    check(52, "(the earlier launcher's records, moved: the direct start's [run] opts is not there, launcher.json's usual saves folder is the old place's)",
          not os.path.isfile(ini_opts(D)) and norm(rec(D, 'launcher.json')['usual_saves']) == norm(os.path.join(C, 'saves')))
    stub = os.path.join(D, 'stub.cmd')
    p, url, ck, early = launcher_up(gui, root, D, stub, env)
    try:
        g = ini_get(D)
        said = any(C in x and D in x for x in early)               # (the console: moved from C, the records name D)
        check(52, "an earlier launcher's records heal at the start: usual saves and Default's folder the default (null), Two's relative, [run] opts relative and there",
              rec(D, 'launcher.json').get('usual_saves', '?') is None and rec(D, 'profiles', 'default.json').get('saves', '?') is None
              and rec(D, 'profiles', 'two.json').get('saves') == 'saves-two' and g.get('run.opts') == os.path.join('launcher', 'launch', 'default.txt')
              and os.path.isfile(ini_opts(D)) and g.get('saves.folder') == '' and said, f'{g} {early}')
        check(52, "the player's own keys stay; a profile's own data whose profile is gone (its stamp naming the old place) is taken away, the other kept",
              g.get('video.scale') == '2' and g.get('saves.cartridge') == '1' and not os.path.exists(os.path.join(D, 'banks-gone'))
              and os.path.isdir(os.path.join(D, 'banks-two')))
        st = J(lhttp(url, '/api/state', cookie=ck))['pc']
        r3, s3, log3 = launch_now(url, ck)
        g = ini_get(D)
        check(52, "Launch: the saves folder is the moved install's own (the program's default there, with the player's save), no --saves, [saves] folder empty",
              s3 == 'done' and norm(st.get('usual_saves')) == norm(os.path.join(D, 'saves')) and norm(st['profile'].get('saves')) == norm(os.path.join(D, 'saves'))
              and os.path.isfile(os.path.join(D, 'saves', 'internal', 'SF3_SAVE.BUP')) and '--saves' not in log3 and g.get('saves.folder') == ''
              and g.get('run.launcher_saves') == '' and norm(ini_opts(D)) == norm(os.path.join(D, 'launcher', 'launch', 'default.txt')), f'{s3} {g} {log3[-300:]}')
    finally:
        launcher_down(p, url, ck)
    check(52, "healed: no record names the old place, and the old place was not made again", not names_place(D, C) and not os.path.exists(C),
          str(names_place(D, C)))

    # 3. a per-user install keeps its records as before: its folders in full, the ini beside the setup's program
    E, S = os.path.join(base, 'per-user'), os.path.join(base, 'setup')
    synth_launcher_install(E, ['SCENARIO_BANKS'])
    r = json.load(open(os.path.join(E, 'sf3pc_install.json'), encoding='utf-8'))
    json.dump(dict(r, kind='per-user'), open(os.path.join(E, 'sf3pc_install.json'), 'w', encoding='utf-8'))
    os.makedirs(S)
    shutil.copyfile(os.path.join(E, 'stub.cmd'), os.path.join(S, 'stub.cmd'))
    p, url, ck, early = launcher_up(gui, root, E, os.path.join(S, 'stub.cmd'), env)
    try:
        J(lhttp(url, '/api/state', cookie=ck))
        lhttp(url, '/api/settings', 'POST', ck, dict(selection=sel))
        lhttp(url, '/api/pc/profile', 'POST', ck, dict(action='saves', id='default', saves=os.path.join(E, 'mysaves')))
    finally:
        launcher_down(p, url, ck)
    g = ini_get(S)
    check(52, "a per-user install: a folder inside it is kept in full; [run] opts in full (the ini is the setup program's); usual saves the default",
          rec(E, 'profiles', 'default.json').get('saves') == os.path.join(E, 'mysaves') and norm(g.get('run.opts')) == norm(os.path.join(E, 'launcher', 'launch', 'default.txt'))
          and os.path.isabs(g.get('run.opts') or '') and norm(g.get('saves.folder')) == norm(os.path.join(E, 'mysaves'))
          and rec(E, 'launcher.json').get('usual_saves', '?') is None, f'{g} {rec(E, "profiles", "default.json").get("saves")}')

    # 4. setup's way to a moved install: its first page opens the launcher of a folder the player chooses
    app = open(os.path.join(gui, 'static', 'app.js'), encoding='utf-8').read()
    check(52, "setup's first page: 'Open an install's launcher' with the folder dialog, then /api/launcher (setup closes)",
          "t('ui.discs.open_install')" in app and "browse('folder', '', t('ui.discs.open_install_title'))" in app
          and "call('/api/launcher', { folder: p[0] })" in app)
    rd = json.load(open(os.path.join(D, 'sf3pc_install.json'), encoding='utf-8'))
    json.dump(dict(rd, steps={'record': {'state': 'done'}}), open(os.path.join(D, 'sf3pc_install.json'), 'w', encoding='utf-8'))
    sp = subprocess.Popen([sys.executable, '-I', '-B', os.path.join(gui, 'server.py'), '--no-open', '--export', root, '--program', stub,
                           '--pointer', os.path.join(base, 'no_pointer.json')], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env)
    pid = None
    try:
        first = sp.stdout.readline()
        m = re.search(r'(http://127\.0\.0\.1:\d+/)', first)
        surl = m.group(1) if m else ''
        tok = (re.search(rb'name="sf3-token" content="([0-9a-f]+)"', http(surl, '/')[1]) or [None, b''])[1].decode() if m else ''
        st, body = http(surl, '/api/launcher', 'POST', tok, dict(folder=os.path.join(base, 'new place')))
        own = dict(ln.rstrip('\n').split('\t', 1) for ln in open(os.path.join(gui, 'text', 'wording.txt'), encoding='utf-8') if '\t' in ln)
        no_inst = own.get('msg.launcher_no_install', '?').split('{folder}')[1][:30]
        check(52, "setup with the install moved away opens its wizard; /api/launcher on a folder with no install: refused, saying so",
              first.startswith('SF3PC setup:') and st == 409 and no_inst in body.decode('utf-8', 'replace'), f'{first.strip()} {st} {body[:200]}')
        st, body = http(surl, '/api/launcher', 'POST', tok, dict(folder=D))
        got = json.loads(body or b'{}')
        pid = got.get('pid')
        args = got.get('started') or []
        check(52, "/api/launcher on the moved install: its launcher (server.py launcher --install FOLDER) in its own process",
              st == 200 and 'launcher' in args and norm(args[args.index('--install') + 1]) == norm(D) and '--no-open' in args, f'{st} {body[:300]}')
    finally:
        if pid: subprocess.run(['taskkill', '/PID', str(pid), '/T', '/F'], capture_output=True)
        sp.kill()
        sp.wait()


# ---- (pcapp, 10 Dec 2026) the one app: SF3PC's pcapp attached to the builder's server (pcapp/CONTRACT.md) ------------------

T53_STANDIN = '''"""a stand-in for sf3install.py (finding 53): install copies the template install SF3PC_T53_TEMPLATE into its folder; verify
says two files are damaged (exit code 1); identify says each image's disc; saves says one save; the rest say what they were
given. Every run's arguments go to SF3PC_T53_ARGS (one JSON line each); SF3PC_T53_RC_<COMMAND> is a run's exit code"""
import os, sys, json, shutil
a = sys.argv[1:]
with open(os.environ['SF3PC_T53_ARGS'], 'a', encoding='utf-8') as f: f.write(json.dumps(a) + chr(10))
cmd = a[0]
if cmd == 'install':
    print('identify:', flush=True)
    print('@progress files:S3 1 2 copying', flush=True)
    shutil.copytree(os.environ['SF3PC_T53_TEMPLATE'], a[1], dirs_exist_ok=True)
    print('record:', flush=True)
    print('@json ' + json.dumps({'log_file': os.path.join(a[1], 'logs', 'install.log')}), flush=True)
    print('installed', flush=True)
elif cmd == 'verify':
    print('  missing: S3/A.BIN')
    print('  changed: banks/layout.txt')
    print('verify: FAILED')
    sys.exit(1)
elif cmd == 'identify':
    for p in a[1:]: print('@disc ' + json.dumps({'path': p, 'slot': 'S3'}))
elif cmd == 'saves':
    print('@save ' + json.dumps({'name': 'SF3_01', 'from': a[2]}))
else:
    print(cmd + ' done')
sys.exit(int(os.environ.get('SF3PC_T53_RC_' + cmd.upper(), '0')))
'''
T53_ROUTES = {'/api/pc/' + x for x in ('state', 'identify', 'patch', 'existing', 'space', 'install', 'update', 'verify', 'shortcut', 'saves',
                                      'open-install', 'profiles', 'profile', 'launch', 'last', 'switches', 'config', 'log', 'quit', 'edition', 'profile-copy')}
T53_OUT = {'routes', 'plan', 'state', 'wording', 'names', 'save_selection', 'pick', 'static'}
T55_POINTS = ('tab.install', 'tab.profiles', 'header.profile', 'link.disc-detail', 'build.launch', 'step.launch', 'confirm.rows', 'config.pc', 'config.next')     # (the page's mount points)
T53_PLAN_KEYS = ('template', 'target', 'on', 'switches', 'reasons', 'can_build', 'launch', 'issues', 'limits', 'unavailable', 'discs',
                 'profile_data', 'saturn')


def t53_install(d):
    """the template install: the launcher's synthetic one (synth_launcher_install), its record complete (setup's "Open an
    install" takes it), a log in its logs folder. -> its stand-in program"""
    stub = synth_launcher_install(d, ['SCENARIO_BANKS'])
    rec = record(d)
    rec['steps'] = {'record': {'state': 'done'}}
    rec['discs'] = {s: x['path'] for s, x in rec['sources'].items() if s in ('S1', 'S2', 'S3')}
    json.dump(rec, open(os.path.join(d, 'sf3pc_install.json'), 'w', encoding='utf-8'))
    os.makedirs(os.path.join(d, 'logs'), exist_ok=True)
    open(os.path.join(d, 'logs', 'install.log'), 'w', newline='\n').write('one\ntwo\nthree\n')
    open(os.path.join(d, 'portable.txt'), 'w').write('portable\n')
    return stub


def t53_child(inst, root, work, lplan_file):
    """finding 53's checks in one builder's process (a process per builder export: the builder's modules are its own). Its
    lines: T53, 1 or 0, what, detail"""
    import types, importlib.util
    def out(ok, what, detail=''):
        print('T53\t%d\t%s\t%s' % (bool(ok), what, str(detail).replace('\n', ' ').replace('\t', ' ')[:300]), flush=True)
    def wait_job(runner, secs=60):
        for _ in range(secs * 10):
            j = runner.job
            if j and j.status != 'running': break
            time.sleep(0.1)
        return runner.snapshot() or {}
    args_file = os.environ['SF3PC_T53_ARGS']
    last_args = lambda: json.loads(open(args_file, encoding='utf-8').read().splitlines()[-1])
    os.makedirs(os.path.join(work, 'prog'), exist_ok=True)
    prog = os.path.join(work, 'prog', 'stub.cmd')
    open(prog, 'w', newline='\r\n').write('@echo stub program: %*\n@exit /b 0\n')
    os.environ.update(SF3SYNC_BUILDER_DATA=os.path.join(work, 'data'), SF3_NO_DEV_DISCS='1', SF3PC_PROGRAM=prog)
    sys.dont_write_bytecode = True
    bdir = os.path.join(root, 'tools', 'builder')
    sys.path.insert(0, bdir)
    spec = importlib.util.spec_from_file_location('sf3sync_builder_server', os.path.join(bdir, 'server.py'))
    srv = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(srv)
    import catalog, wording, renames, app_paths
    sys.path.insert(0, inst)
    import pcapp
    from pcapp import app, core, setup_core, dialogs, words
    setup_core.SF3INSTALL = os.path.join(work, 'sf3install_standin.py')
    open(setup_core.SF3INSTALL, 'w', encoding='utf-8', newline='\n').write(T53_STANDIN)
    fields = dict(version=1, catalog=catalog, get_catalog=srv.get_catalog, make_plan=srv.make_plan, RUNNER=srv.RUNNER, wording=wording,
                  renames=renames, app_paths=app_paths)

    # attach: refused for a version it doesn't know or a ctx without the contract's fields; the out-dict's keys exactly
    refused = []
    for bad in (dict(fields, version=2), dict(fields, version=None), {k: v for k, v in fields.items() if k != 'RUNNER'}):
        try: pcapp.attach(bad); refused.append(None)
        except pcapp.Refused as ex: refused.append(str(ex))
    out(issubclass(pcapp.Refused, RuntimeError) and all(refused) and '2' in refused[0] and 'RUNNER' in refused[2]
        and refused[0] == words.t('pcapp.msg.contract_version', version=2, known='1'),
        'attach refuses an unknown ctx.version (2, none) and a ctx without RUNNER: pcapp.Refused, a sentence from the wording', refused)
    quit_ev = threading.Event()
    o = pcapp.attach(types.SimpleNamespace(token='tok53', shutdown=quit_ev.set, **fields))
    out(set(o) == T53_OUT and set(o['routes']) == T53_ROUTES and all(callable(o[k]) for k in T53_OUT - {'routes', 'static'}),
        "attach (a SimpleNamespace ctx, version 1): the out-dict's keys, every /api/pc/ route of CONTRACT.md", sorted(set(o['routes']) ^ T53_ROUTES))
    man = json.load(open(os.path.join(o['static'], 'manifest.json'), encoding='utf-8'))
    out(man.get('contract') == 1 and man.get('module') == 'js/main.js' and set(man.get('mounts') or {}) == set(T55_POINTS)
        and all(os.path.isfile(os.path.join(o['static'], *f.split('/'))) for f in [man['module']] + list(man['mounts'].values())),
        "static: a folder with manifest.json {contract: 1, module: js/main.js, mounts}: a module for each of the page's points, every file there", man)
    # the PC's Config rows are the builder's data/config_rows.json (pcapp has no list of its own): none in a builder without it
    try: brows = [r for r in json.load(open(os.path.join(bdir, 'data', 'config_rows.json'), encoding='utf-8'))['rows'] if r.get('pc_only')]
    except OSError: brows = []

    TOK = {'X-SF3-Token': 'tok53'}
    def R(path, m='GET', b=None, q=None, h=TOK):
        return o['routes'][path](m, b, q or {}, h)
    no_inst = words.t('pcapp.msg.no_install')

    # before the first install
    st, s = R('/api/pc/state')
    it = s.get('install_time') or {}
    import profdata
    sw = set(it.get('switches') or [])
    out(st == 200 and s['available'] and s['install'] is None and s['profile'] is None and s['target']['id'] == 'emulator'
        and sw and not sw & set(profdata.GROWTH) and it.get('items') and all(set(x['switches']) <= sw and x['name'] for x in it['items'])
        and it.get('install') is None,
        'state before an install: no install, no profile, the target This PC; install_time lists the build-data switches (no Growth) and the mods that set them', (st, it.get('switches'), len(it.get('items') or [])))
    hs = o['state']({})
    out(hs['installed'] is False and hs['install'] is None and hs['version'] == 1 and hs['target']['id'] == 'emulator' and hs['install_time']['switches'] == it['switches'],
        "the state hook: installed false, the contract's version, the target, install_time", hs.get('installed'))
    a1, a2, a3 = (R('/api/pc/patch', 'POST', {'path': ''}, h=x) for x in ({}, {'X-SF3-Token': 'wrong'}, {'x-sf3-token': 'tok53'}))
    out(a1[0] == 403 and a2[0] == 403 and a3[0] == 200 and a1[1]['error'] == words.t('pcapp.msg.token'),
        'the token (ctx.token set): a POST without it or with another is 403; the header found in any case', (a1[0], a2[0], a3[0]))
    out(R('/api/pc/state', 'GET', h={})[0] == 200, 'a GET needs no token')
    out(R('/api/pc/patch', 'GET')[0] == 405 and R('/api/pc/state', 'POST', {})[0] == 405, 'a method the route does not take: 405')
    out(R('/api/pc/space', 'POST', [1])[0] == 400 and R('/api/pc/space', 'POST', {})[0] == 400 and R('/api/pc/last', 'GET', q={'profile': ['x']})[0] == 409,
        'a body that is not an object, or without what the route needs: 400')
    st, sp = R('/api/pc/space', 'POST', {'path': work})
    out(st == 200 and sp.get('free', 0) > 0 and 'problem' in sp, 'space: free space of a folder', sp)
    out(R('/api/pc/existing', 'POST', {'folder': os.path.join(work, 'nothing here')}) == (200, {'found': False}), 'existing: a folder with no install')
    cues = os.path.join(work, 'discs')
    os.makedirs(cues, exist_ok=True)
    i1, i2 = R('/api/pc/identify', 'POST', {'folder': cues}), R('/api/pc/identify', 'POST', {'file': os.path.join(cues, 'none.cue')})
    out(i1 == (200, {'started': False, 'count': 0}) and i2[1].get('missing') is True, 'identify: a folder with no .cue files, a file that is not there', (i1, i2))
    need = [('/api/pc/profiles', 'GET', None), ('/api/pc/profile', 'GET', None), ('/api/pc/launch', 'POST', {}), ('/api/pc/last', 'GET', None),
            ('/api/pc/config', 'POST', {'audio.vol_music': 50}), ('/api/pc/update', 'POST', {}), ('/api/pc/verify', 'POST', {}),
            ('/api/pc/shortcut', 'POST', {'places': ['desktop']}), ('/api/pc/saves', 'POST', {'action': 'plan', 'from': ['x']})]
    got = [(p, R(p, m, b)) for p, m, b in need]
    out(all(r == (409, {'error': no_inst}) for _p, r in got), 'before an install the profile, Launch, config and install routes answer 409: nothing is installed yet',
        [(p, r[0]) for p, r in got if r != (409, {'error': no_inst})])
    out(R('/api/pc/open-install', 'POST', {'folder': cues})[0] == 409 and R('/api/pc/shortcut', 'POST', {'folder': cues})[0] == 400
        and R('/api/pc/saves', 'POST', {'action': 'nope', 'from': ['x']})[0] == 400, 'open-install of a folder with no install: 409; no shortcut places, an unknown saves action: 400')
    st, c = R('/api/pc/config')
    out(st == 200 and c['exists'] is False and c['installed'] is False and [r['key'] for r in c['rows']] == [r['key'] for r in brows]
        and c['values'] == {r['key']: r.get('d') for r in brows if r.get('pc_key')} and not any(r['usable'] for r in c['rows']) and not hasattr(app, 'CONFIG'),
        "config before an install: the builder's PC rows (%d here) with their defaults, none usable yet; pcapp keeps no list of its own" % len(brows), (st, c.get('exists'), len(c.get('rows') or [])))
    out(R('/api/pc/log') == (200, {'folder': None, 'files': [], 'job_log_file': None}) and R('/api/pc/switches')[0] == 200, 'log and switches before an install')

    # the hooks before an install: wording, its thread scope, the selection kept (D4), the plan of the page's own discs, names, pick
    w = o['wording']()
    over, own = w.get('over') or {}, w.get('own') or {}
    out(w['file'].endswith('wording.xlsx') and over and not any(k.startswith('launcher.') for k in over) and 'pcapp.msg.no_install' in own
        and any(k.startswith('launcher.') for k in own) and not any(k.startswith(('ui.', 'msg.', 'launcher.over.')) for k in own),
        "wording: {file, over (builder keys), own (launcher.* and pcapp.*, no setup ui./msg. keys)}", (len(over), len(own)))
    bload = wording.load.builder_load
    k = next((x for x in sorted(over) if x in bload() and bload()[x] != over[x]), None)
    seen = {}
    with core.pc_scope():
        inside = wording.load().get(k)
        th = threading.Thread(target=lambda: seen.update(other=wording.load().get(k)))
        th.start(); th.join()
    out(k and wording.load()[k] == bload()[k] and inside == over[k] and seen['other'] == bload()[k],
        "the PC's words apply inside pcapp's calls only: outside pc_scope, and in another thread meanwhile, the builder's own", k)
    cat = srv.get_catalog()
    sel = dict(template='definitive', enabled=list(cat.items['definitive'].get('defaults') or []), settings={})
    r = o['save_selection'](sel)
    out(r == {'profile': None, 'selection': sel} and app.app_state().get('selection') == sel and R('/api/pc/state')[1]['selection'] == sel,
        "save_selection before an install: kept in the app's own file (DATA_DIR/pcapp.json, D4)", r)
    p = o['plan'](None, cat, sel)
    out(p.get('launch', {}).get('ok') is False and no_inst in p['reasons'] and 'saturn' in p and p.get('profile_data') is None and p.get('output_name') is None,
        "the plan before an install: the PC's layer (saturn apart, Launch's reasons: nothing installed yet)", p.get('reasons'))
    n = o['names'](sel)
    out(isinstance(n, dict), 'names before an install: the Rename table', type(n).__name__)
    # (CF2) the Config page's Next: a dated copy of the choice is always kept, the profile named when a name is given
    import re
    NAME = re.compile(r'\d{4}-\d\d-\d\d \d\d\.\d\d( \(\d+\))?\.json')
    sfile = dict(format='sf3sync-selection', version=1, template='definitive', enabled=sel['enabled'], disabled=[], settings={}, config_values={'colour_s1': 19},
                 config_preset='custom', config_custom={'on': [], 'off': [], 'settings': {}, 'values': {'colour_s1': 19}})
    st, cn = R('/api/pc/profile-copy')
    sc, k0 = R('/api/pc/profile-copy', 'POST', {'file': sfile, 'as': cn.get('name'), 'name': ' First run '})
    kd = os.path.join(work, 'data', 'profile-copies')
    out(st == sc == 200 and NAME.fullmatch(cn['name']) and cn['folder'] == k0['folder'] == kd and k0['name'] == cn['name'] and k0['profile'] == 'First run'
        and json.load(open(os.path.join(kd, k0['name']), encoding='utf-8')) == dict(sfile, profile={'name': 'First run'}) and app.app_state().get('profile_name') == 'First run',
        "Next before an install: the copy under the name shown, in the app's own data folder; the name given is kept for the first profile", (st, cn, sc, k0))
    real_run = dialogs.subprocess.run
    picked = os.path.join(work, 'discs', 'S3.cue')
    try:
        dialogs.subprocess.run = lambda *a, **kw: subprocess.CompletedProcess(a, 0, picked.encode(), b'')
        p1 = o['pick']('disc', work, 'Pick')
        dialogs.subprocess.run = lambda *a, **kw: subprocess.CompletedProcess(a, 0, b'', b'')
        p2 = o['pick']('folder')
        dialogs.subprocess.run = lambda *a, **kw: subprocess.CompletedProcess(a, 1, b'', b'no')
        try: o['pick']('folder'); p3 = None
        except RuntimeError as ex: p3 = str(ex)
    finally:
        dialogs.subprocess.run = real_run
    out(p1 == os.path.normpath(picked) and p2 == '' and p3, 'pick: the path chosen, empty when cancelled, a RuntimeError with no dialog', (p1, p2, p3))

    # busy: one job at a time on the builder's RUNNER
    hold = threading.Event()
    srv.RUNNER.start('t53 hold', lambda job: hold.wait(20))
    b1, b2, b3 = (R('/api/pc/install', 'POST', {'folder': os.path.join(work, 'x')}), R('/api/pc/quit', 'POST', {}),
                  R('/api/pc/verify', 'POST', {'folder': cues}))
    hold.set()
    wait_job(srv.RUNNER)
    out(b1[0] == b2[0] == b3[0] == 409 and 't53 hold' in b1[1]['error'] and not quit_ev.is_set(), 'while a job runs: install, verify and quit refused (409, naming the job)', (b1, b2[0], b3[0]))

    # install: a job with the stand-in; when it ends well, the app's install, its first profile the selection kept (D4)
    F = os.path.join(work, 'Install Here')
    img = os.path.join(cues, 'S3.iso')            # (26 Dec 2026: pcapp's Install takes a .cue or an .iso only, finding 71)
    open(img, 'wb').close()
    st, r = R('/api/pc/install', 'POST', {'folder': F, 'kind': 'portable', 'discs': {'S3': img}, 'shortcuts': ['desktop']})
    j = wait_job(srv.RUNNER)
    res = j.get('result') or {}
    a = last_args()
    out(st == 200 and r['job']['status'] == 'running' and j.get('status') == 'done' and a[:4] == ['install', F, '--progress', '--portable']
        and a[a.index('--program') + 1] == prog and a[a.index('--shortcut') + 1] == 'desktop' and f'S3={img}' in a,
        "install: sf3install's install as a job on the builder's RUNNER, its arguments setup's (and pcapp's shortcut places)", (st, j.get('status'), a))
    lines = [x[2] for x in j.get('lines') or []]
    out(res.get('step') == 'record' and (res.get('progress') or {}).get('step') == 'files:S3' and res['facts'].get('log_file') == os.path.join(F, 'logs', 'install.log')
        and 'installed' in lines and not any(x.startswith('@') for x in lines) and res.get('rc') == 0,
        "the run's @-lines in job.result (step, progress, facts), its plain lines in the log", res)
    st, s = R('/api/pc/state')
    pid = (s.get('profile') or {}).get('id')
    out(res.get('install') == F and res.get('profile') == pid and app.app_state().get('install') == F and s['install']['folder'] == F
        and s['profile']['selection'] == sel and len(s['profiles']) == 1 and s['data']['profiles'] == os.path.join(F, 'launcher'),
        "the finished install is the app's (pcapp.json); its first profile holds the selection kept before it (D4); profiles in INSTALL/launcher", (res.get('install'), pid, s.get('data')))
    out(o['state']({})['installed'] is True and o['state']({})['install_time']['install'] == {x: ('SCENARIO_BANKS' if x == 'SCENARIO_BANKS' else None) for x in it['switches']},
        "state after the install: installed, install_time with the install's own values")

    # with the install: profiles, the selection, config, the log, check, update, identify, saves, plan, names, Launch, last
    sel2 = dict(sel, enabled=sel['enabled'][:1])
    r = o['save_selection'](sel2)
    out(r == {'profile': pid, 'selection': sel2} and core.current()['selection'] == sel2, 'save_selection: into the profile in use', r)
    # (CF2) Next with an install: copies beside the profiles, none ever written over, the name only when one is given
    kd = os.path.join(F, 'launcher', 'profile-copies')
    was = R('/api/pc/state')[1]
    copy = lambda **kw: R('/api/pc/profile-copy', 'POST', dict({'file': sfile}, **kw))
    cn = R('/api/pc/profile-copy')[1]
    ks = [copy(**{'as': cn['name']}), copy(**{'as': cn['name']}), copy(**{'as': '..\\x.json'}), copy(), copy(name='Blue run', **{'as': '2026-01-02 03.04.json'})]
    names = [x[1].get('name') for x in ks]
    got = {n_: json.load(open(os.path.join(kd, n_), encoding='utf-8')) for n_ in os.listdir(kd)}
    now = R('/api/pc/state')[1]
    out(was['profile']['name'] == 'First run' and was['data']['copies'] is None and now['data']['copies'] == kd and [x[0] for x in ks] == [200] * 5 and names[0] == cn['name']
        and len(set(names)) == 5 and set(got) == set(names) and all(NAME.fullmatch(x) for x in names) and names[4] == '2026-01-02 03.04.json'
        and [got[x]['profile']['name'] for x in names] == ['First run'] * 4 + ['Blue run'] and now['profile']['name'] == 'Blue run' and now['profile']['id'] == pid
        and now['profile']['selection'] == sel2 and now['profile']['saves'] == was['profile']['saves'],
        "Next with an install: INSTALL/launcher/profile-copies; a name taken, or no name of this kind, gets a free one; without a name the profile keeps its own", (names, sorted(got)))
    bads = [copy(file=x)[0] for x in (None, {}, {'format': 'other', 'enabled': []}, {'format': 'sf3sync-selection'})]
    st, im = R('/api/pc/profile', 'POST', {'action': 'import', 'file': got[names[4]]})
    sh = R('/api/pc/profile', 'POST', {'action': 'share', 'id': im.get('id')})[1]
    R('/api/pc/profile', 'POST', {'action': 'delete', 'id': im.get('id')})
    cfgk = ('config_values', 'config_preset', 'config_custom')
    out(bads == [409] * 4 and len(os.listdir(kd)) == 5 and st == 200 and im['name'] == 'Blue run' and {x: im['selection'].get(x) for x in cfgk} == {x: sfile[x] for x in cfgk}
        and {x: sh.get(x) for x in cfgk} == {x: sfile[x] for x in cfgk} and im['selection']['enabled_by_template'] == {'definitive': sel['enabled']},
        "a copy is the choice whole: loaded as a profile file it brings the mods and the Config values back; what is no selection is refused (409), nothing kept", (bads, im))
    st, n2 = R('/api/pc/profile', 'POST', {'action': 'new', 'name': 'Two'})
    pr = R('/api/pc/profiles')[1]
    sv = R('/api/pc/profile', 'POST', {'action': 'save', 'id': n2.get('id'), 'selection': sel})
    g = R('/api/pc/profile', q={'id': [n2.get('id')]})
    dl = R('/api/pc/profile', 'POST', {'action': 'delete', 'id': n2.get('id')})
    out(st == 200 and n2['name'] == 'Two' and pr['current'] == n2['id'] and len(pr['profiles']) == 2 and sv[1]['selection'] == sel
        and g[1]['id'] == n2['id'] and dl == (200, {'deleted': n2['id']}) and R('/api/pc/profiles')[1]['current'] == pid
        and R('/api/pc/profile', q={'id': ['nobody']})[0] == 409,
        'profiles: new, list, save a selection, get, delete (the first in use again); an unknown id: 409', (st, n2.get('id')))
    # the rows' defaults are the program's real ones (runtime/app/defaults/sf3pc.ini; a key SF3PC main doesn't read yet, such
    # as audio.fast_forward, is not there)
    dflt = core.ini_read(os.path.join(os.path.dirname(os.path.dirname(inst)), 'runtime', 'app', 'defaults', 'sf3pc.ini'))
    wrong = [r_['key'] for r_ in brows if r_.get('pc_key') in dflt and app.row_value(r_, dflt[r_['pc_key']]) != r_.get('d')]
    out(not wrong, "config's rows: each default is the program's own (runtime/app/defaults sf3pc.ini) (%d rows with a key here)" % sum(1 for r_ in brows if r_.get('pc_key')), wrong)
    ini = os.path.join(os.path.dirname(prog), 'sf3pc.ini')
    keyed = {r_['key'] for r_ in brows if r_.get('pc_key')}
    if {'vol_music', 'vsync'} <= keyed:
        st, c = R('/api/pc/config', 'POST', {'vol_music': 55, 'video.vsync': False})
        got_i = core.ini_read(ini)
        g = R('/api/pc/config')[1]
        out(st == 200 and c['ok'] and got_i.get('audio.vol_music') == '55' and got_i.get('video.vsync') == '0' and g['values']['vol_music'] == 55
            and g['values']['vsync'] is False and g['ini']['audio.vol_music'] == '55',
            "config: written to sf3pc.ini beside the program by a row's key or its pc_key, and read back", (st, c))
        bad = [R('/api/pc/config', 'POST', x)[0] for x in ({'audio.nope': 1}, {'vol_music': 101}, {'win_mode': 3}, {'crt': 'x'}, {'vsync': 'maybe'},
                                                            {'sound_test': 1}, {'text_font': 9}, {'vol_music': 10, 'nope': 1})]
        out(bad == [409] * 8 and core.ini_read(ini).get('audio.vol_music') == '55',
            'config: a key that is no PC row, a value the row does not take, a row In development (box off): 409, nothing written', bad)
    else:
        st, c = R('/api/pc/config', 'POST', {'vol_music': 55})
        out(st == 409 and not os.path.isfile(ini), 'config: a builder without PC rows: every key refused (409), nothing written', (st, c))
    # (15 Dec 2026, the lead's audit item 4; the owner's round 3 answer 6) quick enemy turns: sf3pc.ini's [run] quick_enemy_turns
    # is 0 for a Base edition's profile and empty (the program's default, on in play) for every other edition; a value the player
    # set by hand stays, and the launcher's own value is replaced when the edition changes
    tpls = sorted(x for x, m_ in cat.items.items() if m_.get('kind') == 'template')
    eds = {x: core.quick_turns_value(x) for x in tpls}
    out(eds and all(v == ('0' if core.base_of(cat, x) in ('base-edition', 'base') else '') for x, v in eds.items())
        and eds.get('base-edition') == '0' and eds.get('base') == '0' and eds.get('definitive') == '' and eds.get('enhanced', '') == '',
        'quick enemy turns per edition: 0 in the Base editions, empty (on) in the others', eds)
    qini = os.path.join(work, 'quick_check.ini')
    open(qini, 'w', encoding='utf-8').write('[run]\nquick_enemy_turns =     # a comment\n')
    steps = []
    for tpl, hand in (('base-edition', None), ('definitive', None), ('base', None), ('base', '1'), ('definitive', None), ('enhanced', '')):
        if hand is not None: core.ini_update(qini, {'run.quick_enemy_turns': hand})
        w_ = core.remember_quick_turns(qini, tpl)
        core.ini_update(qini, w_)
        steps.append((tpl, hand, w_, core.ini_read(qini).get('run.quick_enemy_turns', '')))
    out([x[3] for x in steps] == ['0', '', '0', '1', '1', ''] and steps[3][2] == {} and steps[4][2] == {}
        and '# a comment' in open(qini, encoding='utf-8').read(),
        "quick enemy turns into sf3pc.ini: Base 0, Definitive empty, Base 0; a 1 set by hand kept through Base and Definitive; "
        "emptied by hand, the edition's again (Enhanced: empty); the key's comment kept", steps)
    # (15 Dec 2026, FR1 A, the owner's round 33: "A), provided that Base can be changed with no issue to the 60fps") Frame Rate's
    # starting value: 30 for a Base edition's profile, empty (the program's 60) for the others. A rate the player sets stays through
    # relaunches and edition changes (the condition: Base can be set to 60); the defaults file's 60 counts as untouched only until
    # the launcher first writes the key (an install made before FR1)
    fr = {x: core.frame_rate_value(x) for x in tpls}
    out(fr and all(v == ('30' if core.base_of(cat, x) in ('base-edition', 'base') else '') for x, v in fr.items())
        and fr.get('base-edition') == '30' and fr.get('definitive') == '',
        'frame rate per edition: 30 in the Base editions, empty (60) in the others', fr)
    core.write_json(os.path.join(core.L['data'], 'launcher.json'), {k: v for k, v in core.launcher_state().items() if k != 'fps_written'})
    fini = os.path.join(work, 'fps_check.ini')
    open(fini, 'w', encoding='utf-8').write('[video]\nframe_rate = 60         # the defaults file\'s line\n')
    steps = []
    for tpl, hand in (('base-edition', None), ('definitive', None), ('base', None), ('base', '60'), ('base', None), ('definitive', None),
                      ('base-edition', '')):
        if hand is not None: core.ini_update(fini, {'video.frame_rate': hand})
        w_ = core.remember_frame_rate(fini, tpl)
        core.ini_update(fini, w_)
        steps.append((tpl, hand, w_, core.ini_read(fini).get('video.frame_rate', '')))
    out([x[3] for x in steps] == ['30', '', '30', '60', '60', '60', '30'] and [x[2] for x in steps[3:6]] == [{}, {}, {}]
        and "# the defaults file's line" in open(fini, encoding='utf-8').read(),
        "frame rate into sf3pc.ini: the defaults file's 60 -> Base 30; Definitive empty (60); Base 30; a 60 set by hand in Base kept "
        "through a relaunch and Definitive; emptied by hand, Base 30 again; the key's comment kept", steps)
    # (15 Dec 2026, P1b A, the owner's rounds 9 and 33) the depot's most of one item: 9 for a Base edition's profile, empty (the program's
    # 99) for the others; a value the player sets by hand stays through relaunches and edition changes
    dm = {x: core.depot_most_value(x) for x in tpls}
    out(dm and all(v == ('9' if core.base_of(cat, x) in ('base-edition', 'base') else '') for x, v in dm.items())
        and dm.get('base-edition') == '9' and dm.get('definitive') == '',
        'depot most per edition: 9 in the Base editions, empty (99) in the others', dm)
    dini = os.path.join(work, 'depot_check.ini')
    open(dini, 'w', encoding='utf-8').write('[run]\ndepot_most =            # the defaults file\'s line\n')
    steps = []
    for tpl, hand in (('base-edition', None), ('definitive', None), ('base', None), ('base', '50'), ('definitive', None), ('enhanced', '')):
        if hand is not None: core.ini_update(dini, {'run.depot_most': hand})
        w_ = core.remember_depot_most(dini, tpl)
        core.ini_update(dini, w_)
        steps.append((tpl, hand, w_, core.ini_read(dini).get('run.depot_most', '')))
    out([x[3] for x in steps] == ['9', '', '9', '50', '50', ''] and steps[3][2] == {} and steps[4][2] == {}
        and "# the defaults file's line" in open(dini, encoding='utf-8').read(),
        "depot most into sf3pc.ini: Base 9, Definitive empty, Base 9; a 50 set by hand kept through Base and Definitive; emptied by "
        "hand, the edition's again (Enhanced: empty); the key's comment kept", steps)
    # (15 Dec 2026, IC1 A, the owner's round 33) the game window's icon: the builder's art\app-icon.ico (front.py's copy of the
    # setup's art) is put beside the program as art\app-icon.ico at each launch, again when it changes; none when the setup has
    # none. A stand-in .ico made here (never the owner's art)
    ico_src = os.path.join(core.B['app_paths'].DATA_DIR, *core.ICON)
    ico_dst = os.path.join(work, *core.ICON)
    had = os.path.isfile(ico_src)
    seen_ = [core.place_icon(fini) if not had else 'skip']
    os.makedirs(os.path.dirname(ico_src), exist_ok=True)
    stand = struct.pack('<HHH', 0, 1, 1) + struct.pack('<BBBBHHII', 16, 16, 0, 0, 1, 32, 40 + 16 * 16 * 4 + 64, 22) \
        + struct.pack('<IiiHHIIiiII', 40, 16, 32, 1, 32, 0, 0, 0, 0, 0, 0) + b'\x80\x40\x20\xff' * 256 + b'\0' * 64
    open(ico_src, 'wb').write(stand)
    seen_ += [core.place_icon(fini), core.place_icon(fini)]
    open(ico_src, 'wb').write(stand[:-1] + b'\1')
    seen_.append(core.place_icon(fini))
    same_ = open(ico_dst, 'rb').read() == open(ico_src, 'rb').read()
    if not had: os.remove(ico_src)
    out(seen_[0] in (None, 'skip') and seen_[1] == ico_dst and seen_[2] is None and seen_[3] == ico_dst and same_,
        "the game window's icon: the builder's art\\app-icon.ico copied beside the program (art\\app-icon.ico), not again when the "
        "same, again when it changed; nothing without one", seen_)
    # (15 Dec 2026, the lead's audit item 3b; the owner's F3 "A)", 3 Dec) Frame Rate offers only the rates a connected display can
    # show: the program's --display-rates (the stub program here gives none: every rate), core.rates_shown
    rs = [core.rates_shown([30.0, 60.0, 120.0], hz) for hz in (None, [60.0], [59.94], [119.88], [144.0], [50.0], [60.0, 144.0])]
    out(rs == [[30, 60, 120], [30, 60], [30, 60], [30, 60, 120], [30, 60, 120], [30], [30, 60, 120]],
        'frame rates a display list shows: unknown all; 60 and 59.94 Hz 30/60; 119.88 and 144 Hz all; 50 Hz 30 only; the fastest display counts', rs)
    if 'fps' in keyed:
        keep = core.display_rates
        seen = []
        try:
            for hz in (None, [60.0], [144.0], [59.94, 120.0]):
                core.display_rates = lambda exe=None, hz=hz: hz
                g = R('/api/pc/config')[1]
                seen.append(next((x['missing'] for x in g['rows'] if x['key'] == 'fps'), None))
            ini_fps = core.ini_read(ini).get('video.frame_rate')
            core.ini_update(ini, {'video.frame_rate': '120'})
            core.display_rates = lambda exe=None: [60.0]
            g = R('/api/pc/config')[1]
            saved = (next(x['missing'] for x in g['rows'] if x['key'] == 'fps'), g['values'].get('fps'))
            core.ini_update(ini, {'video.frame_rate': ini_fps or ''})
        finally:
            core.display_rates = keep
        out(seen == [[], [2], [], []] and saved == ([2], 2),
            'config: Frame Rate leaves out 120 when no display shows it (60 Hz); all with a 144 Hz or 120 Hz display or none known; '
            'a saved 120 on a 60 Hz display keeps its value (the page lists the value now)', (seen, saved))
    # (15 Dec 2026, the lead's suite failure 47) an item whose switch the PC can't run yet (banks.PC_NOT_YET: the Expanded Bookcase,
    # BOOKCASE_SECTIONS, its tables made from the disc at build time) is unavailable on the PC with the reason, and a profile's
    # switch list leaves the switch out
    import banks as banks_ny
    away_ = core.saturn_only_items(cat)
    want_ = {i for i, m_ in cat.items.items() if banks_ny.PC_NOT_YET & set(m_.get('switches') or [])}
    head_ = words.t('launcher.msg.pc_not_yet_item', switches='').split('(')[0]
    out(want_ <= set(away_) and all(away_[i].startswith(head_) for i in want_),
        'not on the PC yet: each item with a banks.PC_NOT_YET switch is unavailable, the reason saying so (%d in this catalog)' % len(want_),
        {i: away_.get(i) for i in want_})
    ls_ = core.launch_switches({'switches': ['BOOKCASE_SECTIONS', 'SCENARIO_BANKS']})
    out('BOOKCASE_SECTIONS' in ls_[3] and 'BOOKCASE_SECTIONS' not in ls_[0],
        "not on the PC yet: a profile's BOOKCASE_SECTIONS is left out of the program's switches (with the fixed ones)", ls_[:4])
    # (16 Dec 2026, the lead) Combat Models up to 552 Polygons (COMBAT_POLYS_552): the PC keeps 512 until its colour ramps are moved,
    # so the item is unavailable there with that reason (its own wording, launcher.msg.pc_not_yet_polys), and a profile's switch is left out
    p552_ = [i for i, m_ in cat.items.items() if 'COMBAT_POLYS_552' in (m_.get('switches') or [])]
    why_ = words.t('launcher.msg.pc_not_yet_polys', switches='COMBAT_POLYS_552')
    out(p552_ and all(away_.get(i) == why_ for i in p552_) and '512' in why_ and not why_.startswith('launcher.'),
        'not on the PC yet: Combat Models up to 552 Polygons is unavailable, its reason the PC\'s 512 polygons', {i: away_.get(i) for i in p552_})
    ls2_ = core.launch_switches({'switches': ['COMBAT_POLYS_552', 'SCENARIO_BANKS']})
    out('COMBAT_POLYS_552' in ls2_[3] and 'COMBAT_POLYS_552' not in ls2_[0],
        "not on the PC yet: a profile's COMBAT_POLYS_552 is left out of the program's switches (with the fixed ones)", ls2_[:4])
    # (16 Dec 2026, R7, the lead) the shared effect colour hook (FX_SHARED_HOOK) is the Saturn's only (its C is left out under
    # PLATFORM_PC): its item is unavailable on the PC with the Saturn-only reason, and a profile's switch is left out
    fxh_ = [i for i, m_ in cat.items.items() if 'FX_SHARED_HOOK' in (m_.get('switches') or [])]
    why2_ = words.t('launcher.msg.saturn_only_item', switches='FX_SHARED_HOOK')
    out(fxh_ and all(away_.get(i) == why2_ for i in fxh_) and not why2_.startswith('launcher.'),
        'Saturn only: the shared effect colour hook is unavailable on the PC, with the reason', {i: away_.get(i) for i in fxh_})
    ls3_ = core.launch_switches({'switches': ['FX_SHARED_HOOK', 'SCENARIO_BANKS']})
    out('FX_SHARED_HOOK' in ls3_[3] and 'FX_SHARED_HOOK' not in ls3_[0],
        "Saturn only: a profile's FX_SHARED_HOOK is left out of the program's switches (with the fixed ones)", ls3_[:4])
    # (17 Dec 2026, the lead; SF3Sync b30d8f1e) Difficulty Config (DIFFICULTY_CONFIG) was unavailable on the PC (its settings on the
    # options' Difficulty page, which the PC doesn't have). (18 Dec 2026, the owner's DC-PC "A)") the PC's Escape menu has its own
    # Difficulty page now: the item is available on the PC (no reason; not in banks.PC_NOT_YET), its retired reason's key is gone
    # from the wording, and a profile's DIFFICULTY_CONFIG goes into the program's switches; an export from before the item has none
    # to check
    pdc_ = [i for i, m_ in cat.items.items() if 'DIFFICULTY_CONFIG' in (m_.get('switches') or [])]
    out('DIFFICULTY_CONFIG' not in banks_ny.PC_NOT_YET and not any(i in away_ for i in pdc_)
        and words.t('launcher.msg.pc_not_yet_dcfg', switches='DIFFICULTY_CONFIG').startswith('launcher.'),
        'on the PC: Difficulty Config is available (no reason), its old not-yet reason gone (%d such item in this catalog)' % len(pdc_),
        {i: away_.get(i) for i in pdc_})
    ls4_ = core.launch_switches({'switches': ['DIFFICULTY_CONFIG', 'SCENARIO_BANKS']})
    out('DIFFICULTY_CONFIG' in ls4_[0] and 'DIFFICULTY_CONFIG' not in ls4_[3],
        "on the PC: a profile's DIFFICULTY_CONFIG goes into the program's switches (not left out with the fixed ones)", ls4_[:4])
    stub_rates = core.display_rates(prog)
    out(stub_rates is None, 'display rates: a program that cannot list them (the stub) gives None, and the row offers every rate', stub_rates)
    st, lg = R('/api/pc/log', q={'file': ['install.log'], 'lines': ['2']})
    out(st == 200 and lg['folder'] == os.path.join(F, 'logs') and [x['name'] for x in lg['files']] == ['install.log'] and lg['file'] == {'name': 'install.log', 'lines': ['two', 'three']}
        and lg['job_log_file'] == os.path.join(F, 'logs', 'install.log') and R('/api/pc/log', q={'file': ['..\\x.log']})[0] == 409,
        "log: the install's logs, a file's last lines, the last job's log file; a name not in the folder: 409", lg)
    st, r = R('/api/pc/verify', 'POST', {'deep': True})
    j = wait_job(srv.RUNNER)
    res = j.get('result') or {}
    out(st == 200 and j['status'] == 'done' and res.get('ok') is False and res.get('damaged') == [{'state': 'missing', 'file': 'S3/A.BIN'}, {'state': 'changed', 'file': 'banks/layout.txt'}]
        and last_args() == ['verify', F, '--deep'], "verify: a job; exit code 1 is a finished check with ok false and the damaged files", (j.get('status'), res))
    os.environ['SF3PC_T53_RC_UPGRADE'] = '3'
    R('/api/pc/update', 'POST', {})
    j1 = wait_job(srv.RUNNER)
    os.environ.pop('SF3PC_T53_RC_UPGRADE')
    R('/api/pc/update', 'POST', {'translation': cues})
    j2 = wait_job(srv.RUNNER)
    out(j1['status'] == 'failed' and words.t('pcapp.msg.run_failed', title=words.t('pcapp.job.update'), rc=3) in [x[2] for x in j1['lines']]
        and j2['status'] == 'done' and last_args() == ['upgrade', F, '--program', prog, '--translation', cues],
        "update: sf3install upgrade of the app's install; a failed run fails the job, saying so", (j1['status'], j2['status']))
    open(os.path.join(cues, 'S3.cue'), 'w').write('FILE "S3.img" BINARY\n')
    st, r = R('/api/pc/identify', 'POST', {'folder': cues})
    j = wait_job(srv.RUNNER)
    out(st == 200 and r['started'] and r['count'] == 1 and j['status'] == 'done' and [x['slot'] for x in j['result']['discs']] == ['S3'],
        "identify: a job; its @disc lines in job.result.discs", (st, r.get('count'), j.get('status')))
    st, r = R('/api/pc/saves', 'POST', {'action': 'plan', 'from': [img]})
    j = wait_job(srv.RUNNER)
    a = last_args()
    out(st == 200 and j['status'] == 'done' and len(j['result']['saves']) == 1 and a[:3] == ['saves', 'import', img] and '--plan' in a
        and a[a.index('--saves') + 1] == core.current()['saves'] or core.usual_saves(), "saves: a plan job into the profile's saves folder", (st, a))
    p = o['plan'](None, cat, sel2)
    out(no_inst not in p['reasons'] and 'launch' in p and 'profile_data' in p, "the plan with the install: the install's (its reasons, the profile's data)", p.get('reasons'))
    out(isinstance(o['names'](sel2), dict), 'names with the install')
    # D5 (b), the Developer Template box off: the planned items the install's banks hold are present; a planned mod ticked by
    # hand is held back (U1); one the banks don't hold keeps the builder's refusal
    dsel = dict(sel, enabled=list(cat.items['definitive'].get('defaults') or []))
    full = core.plan(dsel, planned=True, since_launch=False)              # (setup's plan of the banks: the planned items in)
    planned = list(full.get('planned') or [])
    hand = None
    for i, m_ in sorted(cat.items.items()):
        if m_.get('kind') != 'mod' or m_.get('status') != 'planned' or m_.get('core') or m_.get('extension') or i in full['on']: continue
        if i in core.plan(dict(dsel, enabled=dsel['enabled'] + [i]), planned=True, since_launch=False)['on']: hand = i; break
    bank_sw = os.path.join(F, 'banks', 'switches.txt')
    open(bank_sw, 'w', newline='\n').write('# t53\n' + '\n'.join(sorted(set(full.get('switches') or []) | {'SCENARIO_BANKS'})) + '\n')
    pb = o['plan'](None, cat, dict(dsel, enabled=dsel['enabled'] + [hand]))
    ours = set(pb.get('planned_in_install') or [])
    out(planned and pb['launch']['ok'] and ours == set(planned) - {hand} and hand in pb['planned_held'] and hand not in pb['on']
        and any(x.get('tech', '').startswith('pc: planned items in the install') for x in pb['issues'])
        and not any(x.get('tech', '').startswith('include_planned:') for x in pb['issues']),
        f"D5 (b): box off, the default Definitive on an install whose banks hold its {len(planned)} planned items: Launch allowed; a planned mod ticked by hand ({hand}) held back",
        (pb['launch'], sorted(ours), pb.get('planned_held')))
    # (17 Dec 2026, SF3 Decomp snow7) Changing Weather and Select Weather have their code in the cartridge code block in the Definitive's
    # Saturn build (catalog cart_in): a PC plan of the Definitive with them on brings no CART_CODE and neither refuses nor asks for the
    # cartridge; their PC texts say no cartridge, and (18 Dec 2026, PSN1 A) the snow ground in an install with Scenarios 1, 2 and 3, not yet with
    # Scenario 3 alone (launcher.over.item.<id>.description)
    cw_ = [i for i in ('changing-weather', 'select-weather') if 'definitive' in ((cat.items.get(i) or {}).get('cart_in') or [])]
    pw_ = core.plan(dict(dsel, enabled=dsel['enabled'] + cw_), planned=True, since_launch=False)
    # (23 Dec 2026, the decomp's wfw1) the larger-save note (catalog: tech 'unified save ... SU_BIG', level info) says "no cartridge is
    # needed": not a cartridge issue
    cart_ = [x.get('text') for x in pw_.get('issues') or [] if not (x.get('level') == 'info' and 'SU_BIG' in (x.get('tech') or ''))
             and ('cart' in (x.get('tech') or '') or 'cartridge' in (x.get('text') or '').lower())]
    out(all(i in pw_['on'] for i in cw_) and 'CART_CODE' not in (pw_.get('switches') or []) and not cart_ and not any('cartridge' in r.lower() for r in pw_['reasons']),
        'cartridge: a PC plan of the Definitive with Changing Weather and Select Weather (cart_in, %d in this catalog) brings no CART_CODE, no cartridge issue or reason' % len(cw_),
        (cw_, [i for i in cw_ if i not in pw_['on']], cart_, pw_['reasons']))
    ov_ = {i: words.t('launcher.over.item.%s.description' % i) for i in ('changing-weather', 'snow-freeze', 'select-weather')}
    out(all(not v.startswith('launcher.') and 'cartridge' not in v and 'all-in-one' not in v for v in ov_.values())
        and all('in an install with Scenarios 1, 2 and 3' in ov_[i] and 'Scenario 3 alone' in ov_[i] and 'no snow on the ground yet' in ov_[i]
                for i in ('changing-weather', 'snow-freeze')) and 'not on the PC yet' not in ov_['changing-weather'],
        "the PC's texts of Changing Weather, Snow Freeze and Select Weather: no cartridge; snow on the ground with Scenarios 1, 2 and 3, not yet "
        "with Scenario 3 alone", {k: v[:60] for k, v in ov_.items()})
    core.save_profile(dict(core.current(), selection=dict(dsel, enabled=dsel['enabled'] + [hand])))
    st, r = R('/api/pc/launch', 'POST', {})
    j = wait_job(srv.RUNNER)
    out(st == 200 and r.get('ok') and j['status'] == 'done', "...and Launch runs, the box off", (st, r.get('reasons'), j.get('status')))
    rf = os.path.join(F, 'sf3pc_install.json')
    keep = open(rf, encoding='utf-8').read()
    rj = json.loads(keep)
    rj['banks']['template'] = None                      # (banks made without them: none of the planned items is the install's)
    json.dump(rj, open(rf, 'w', encoding='utf-8'))
    pn = o['plan'](None, cat, dsel)
    open(rf, 'w', encoding='utf-8').write(keep)
    pp = pn.get('planned') or []
    refusal = (wording.t('msg.plan.count_of_the_chosen_changes_are', count=len(pp)) if len(pp) > 1 else
               wording.t('msg.plan.name_is_planned_not_ready_yet', name=cat.items[pp[0]]['name']) if pp else None)
    out(pn['launch']['ok'] is False and pp and not pn.get('planned_in_install') and refusal in pn['reasons'],
        "...an install whose banks don't hold them: refused, with the builder's reason", pn['reasons'])
    app_paths.save_settings({'show_developer': True})
    pd = o['plan'](None, cat, dict(dsel, enabled=dsel['enabled'] + [hand]))
    out(hand in pd['on'] and not pd.get('planned_held'), "the box on: the planned mod ticked by hand is in (D5)", pd.get('planned_held'))
    core.save_profile(dict(core.current(), selection=sel2))
    st, r = R('/api/pc/launch', 'POST', {})
    j = wait_job(srv.RUNNER)
    log_ = '\n'.join(x[2] for x in j.get('lines') or [])
    out(st == 200 and r.get('ok') and j['status'] == 'done' and 'stub program:' in log_, 'Launch: the program started as a job (the stand-in)', (st, r.get('reasons'), j.get('status')))
    st, la = R('/api/pc/last')
    out(st == 200 and la['profile'] == pid and isinstance(la['switches'], dict) and la['when'] and (la['job'] or {}).get('status') == 'done',
        "last: the profile's last launch", la)

    # IA1, IA4: what the page's discs and translation folder would change (Update, "Update and Launch"); IA5: installed
    recd = core.record()
    same = {'settings': {'discs': dict(recd['discs']), 'patch_folder': recd['sources']['translation']['path']}}
    u0, u1 = o['state'](same)['update'], o['state']({'settings': {'discs': dict(recd['discs'], S3=img), 'patch_folder': cues}})['update']
    out(u0 == {'needed': False, 'discs': {}, 'translation': None, 'program': None, 'unfinished': [], 'notes': []} and u1['needed'] and u1['discs'] == {'S3': {'page': img, 'install': recd['discs']['S3']}}
        and u1['translation'] == {'page': cues, 'install': recd['sources']['translation']['path'], 'why': 'path'}
        and u1['notes'] == ['pcapp.install.update_needed'],
        "state's update: nothing when the page's discs and translation folder are the install's; another image or folder: needed, naming them", (u0, u1))
    rf = os.path.join(F, 'sf3pc_install.json')
    rj = json.load(open(rf, encoding='utf-8'))
    # R2 (11 Dec 2026): the page names the patcher's folder, the record its Patches folder (setup_core.patch_folder): the same
    up = os.path.join(os.path.dirname(F), 'ia4_wizard')
    os.makedirs(os.path.join(up, 'Patches'), exist_ok=True)
    rj['sources']['translation']['path'] = os.path.join(up, 'Patches')
    json.dump(rj, open(rf, 'w', encoding='utf-8'))
    os.utime(rf, None)
    u3 = o['state']({'settings': {'discs': dict(recd['discs']), 'patch_folder': up}})['update']
    out(u3 == {'needed': False, 'discs': {}, 'translation': None, 'program': None, 'unfinished': [], 'notes': []},
        "...the page naming the folder above the install's Patches folder: nothing (the same translation)", u3)
    # R3 (11 Dec 2026): a portable install whose own program is not this setup's (an R2 install, the R3 setup folder): Update offered,
    # naming both, and Update gives the engine this setup's program (it was the install's own, so the install kept its old program)
    own = os.path.join(F, 'sf3pc64.exe')
    had = os.path.isfile(own)
    keepb = open(own, 'rb').read() if had else None
    with open(own, 'ab') as f: f.write(b'R2 program')
    mine = setup_core.program()
    u4 = o['state'](same)['update']
    # (the record names up's Patches folder here: the page's settings with that folder change nothing else)
    u6 = o['state']({'settings': {'discs': dict(recd['discs']), 'patch_folder': up}})['update']
    u5 = o['state']({'settings': {'discs': dict(recd['discs'], S3=img), 'patch_folder': up}})['update']
    if had: open(own, 'wb').write(keepb)
    else: os.remove(own)
    appsrc = open(app.__file__, encoding='utf-8').read()
    out((not mine or (u4['needed'] and u4['program'] == {'page': mine, 'install': own})) and core.portable()
        and "exe = setup_core.program() or program()" in appsrc,
        "...a portable install whose program is not this setup's: needed, naming both; Update gives the engine this setup's program (R3)", (mine, u4))
    # (15 Dec 2026, R5's "found, not fixed") the note above Update names the program when only the program differs, not the discs
    wk = words.wording()
    out(not mine or (u6['notes'] == ['pcapp.install.update_program'] and u5['notes'] == ['pcapp.install.update_needed', 'pcapp.install.update_program_also']
                     and all(wk.get(k) for k in ('pcapp.install.update_program', 'pcapp.install.update_program_also'))
                     and 'upd.notes' in open(os.path.join(os.path.dirname(app.__file__), 'static', 'js', 'install.js'), encoding='utf-8').read()),
        "...the note above Update: the program alone says the program (not 'Your discs or the translation differ'); with another disc too, both", (u6.get('notes'), u5.get('notes')))
    # (17 Dec 2026, HOTFIX 1's Update check: R5's fix reached the Install tab only) the Launch step's note and the small Launch's tip
    # say the program too when it alone differs: launch.js reads it from the same notes
    ljs = open(os.path.join(os.path.dirname(app.__file__), 'static', 'js', 'launch.js'), encoding='utf-8').read()
    out(all(wk.get(k) for k in ('pcapp.launch.update_note_program', 'pcapp.step.update_tip_program'))
        and "includes('pcapp.install.update_program')" in ljs
        and "s.program_only ? 'pcapp.launch.update_note_program'" in ljs and "s.program_only ? 'pcapp.step.update_tip_program'" in ljs,
        "...the Launch step's note and the small Launch's tip: the program alone says the program, from the same notes",
        [k for k in ('pcapp.launch.update_note_program', 'pcapp.step.update_tip_program') if not wk.get(k)])
    # (17 Dec 2026, R8's Update check) an Update stopped part of the way in this session: the install stays open here and its record
    # is unfinished (setup_core.unfinished_steps): Update is offered (it finishes it) with its own note, not "up to date" with the old
    # data; the Launch step's note and the small Launch's tip say so too
    keep7 = open(rf, encoding='utf-8').read()
    rj7 = json.loads(keep7)
    rj7['steps']['record'] = dict(state='running', started='2026-12-17T20:00:00')
    json.dump(rj7, open(rf, 'w', encoding='utf-8'))
    u7 = o['state']({'settings': {'discs': dict(recd['discs']), 'patch_folder': up}})['update']
    open(rf, 'w', encoding='utf-8').write(keep7)
    os.utime(rf, None)
    u8 = o['state']({'settings': {'discs': dict(recd['discs']), 'patch_folder': up}})['update']
    k7 = ('pcapp.install.update_unfinished', 'pcapp.launch.update_note_unfinished', 'pcapp.step.update_tip_unfinished')
    out(u7['needed'] and u7['unfinished'] == ['record'] and u7['notes'] == ['pcapp.install.update_unfinished'] and not u8['needed']
        and u8['unfinished'] == [] and all(wk.get(k) for k in k7)
        and "s.unfinished ? 'pcapp.launch.update_note_unfinished'" in ljs and "s.unfinished ? 'pcapp.step.update_tip_unfinished'" in ljs,
        "an Update stopped part of the way in this session: Update offered with its own note (not 'up to date'); the Launch step's note and tip too",
        (u7, u8, [k for k in k7 if not wk.get(k)]))
    rj['sources']['translation']['path'] = cues
    json.dump(rj, open(rf, 'w', encoding='utf-8'))
    os.utime(rf, (time.time() - 3600, time.time() - 3600))
    u2 = o['state']({'settings': {'discs': dict(recd['discs']), 'patch_folder': ''}})['update']
    out(u2['needed'] and u2['translation'] == {'page': cues, 'install': cues, 'why': 'newer'} and R('/api/pc/state')[1]['installed'] is True,
        "...a translation folder with files newer than the install's record: needed (why: newer; Update compares the contents)", u2)
    # IA2: the program's switch classes in the plan, per switch and per mod (the strictest of its switches)
    real_ps = core.program_switches
    try:
        allsw = sorted({x for m_ in cat.items.values() for x in core.item_switches(m_)})
        ia = next(i for i, m_ in sorted(cat.items.items()) if len(core.item_switches(m_)) >= 2)
        ib = next(i for i, m_ in sorted(cat.items.items()) if core.item_switches(m_) and not core.item_switches(m_) & core.item_switches(cat.items[ia]))
        ng = sorted(core.item_switches(cat.items[ia]))[0]
        ps = {x: {'name': x, 'default': 0, 'fixed': False, 'class': 'New game' if x == ng else 'Live'} for x in allsw}
        core.program_switches = lambda exe=None: ps
        cl = o['plan'](None, cat, sel2)['classes']
    finally:
        core.program_switches = real_ps
    out(cl['switches'][ng] == 'New game' and cl['items'][ia] == 'New game' and cl['items'][ib] == 'Live' and cl['free'] == ['On load', 'Live']
        and o['plan'](None, cat, sel2)['classes'] is None,
        "the plan's classes (IA2): each switch's class from the program, each mod's its strictest switch's; none when the program can't list them", (ia, ib, ng))

    # the plan: today's launcher's for the same install and selection (finding 53's parent asked it)
    if lplan_file:
        lp = json.load(open(lplan_file, encoding='utf-8'))
        os.environ['SF3PC_PROGRAM'] = lp['program']
        app_paths.save_settings({'show_developer': True})              # (the launcher's plan includes planned items: D5 in pcapp)
        st, s = R('/api/pc/open-install', 'POST', {'folder': lp['install']})
        mine = json.loads(json.dumps(o['plan'](None, srv.get_catalog(), lp['selection'])))
        diff = [k for k in T53_PLAN_KEYS if mine.get(k) != lp['plan'].get(k)]
        out(st == 200 and s['install']['folder'] == lp['install'] and not diff,
            "the PC plan is today's launcher's for the same install and selection (" + ', '.join(T53_PLAN_KEYS) + ')',
            '; '.join(f'{k}: {str(mine.get(k))[:80]} != {str(lp["plan"].get(k))[:80]}' for k in diff) or st)

    # quit: refused while a job runs (above); then the direct start written and the builder's shutdown called
    st, r = R('/api/pc/quit', 'POST', {})
    out(st == 200 and r == {} and quit_ev.wait(5) and core.L.get('closed'), "quit: the direct start written (closing), then ctx.shutdown", (st, r))


def t53_oneapp_child(inst, one, data):
    """the one app's own server (the builder's serve() of an export with attach_pc) on a free port, pcapp attached from INST"""
    os.environ.update(SF3SYNC_BUILDER_DATA=data, SF3PC_INSTALLER=inst, SF3_NO_DEV_DISCS='1')
    sys.dont_write_bytecode = True
    sys.path.insert(0, os.path.join(one, 'tools', 'builder'))
    import server
    srv = server.serve(0)
    if os.environ.get('SF3PC_T57_STANDIN'):          # (finding 57: pcapp's sf3install runs are the stand-in's, T53_STANDIN)
        sc = sys.modules.get('pcapp.setup_core')
        if sc: sc.SF3INSTALL = os.environ['SF3PC_T57_STANDIN']
    print(f'URL http://127.0.0.1:{srv.server_address[1]}/', flush=True)
    srv.serve_forever()
    print('ENDED', flush=True)


def t53_oneapp(inst, one, base, env):
    """the builder's own server of the one app (SF3PC_TEST_ONEAPP: an export with attach_pc) with this pcapp: its page's token,
    platforms.pc, a route, the PC plan, the wording's over, the selection, quit"""
    import re, urllib.request, urllib.error
    p = subprocess.Popen([sys.executable, '-I', '-B', os.path.abspath(__file__), '--t53-oneapp', inst, one, os.path.join(base, 'oneapp data')],
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env)
    url, early = None, []
    for _ in range(40):
        ln = p.stdout.readline()
        early.append(ln.rstrip('\n'))
        m = re.match(r'URL (http://\S+)', ln)
        if m: url = m.group(1); break
        if not ln: break
    if not url:
        check(53, "one app: the builder's server starts with SF3PC_INSTALLER", False, ' | '.join(early)[-300:])
        p.kill(); p.wait()
        return
    threading.Thread(target=lambda: [early.append(x.rstrip('\n')) for x in p.stdout], daemon=True).start()

    def req(path, method='GET', body=None, tok=None):
        rq = urllib.request.Request(url.rstrip('/') + path, method=method, data=json.dumps(body or {}).encode() if method == 'POST' else None)
        if method == 'POST': rq.add_header('Content-Type', 'application/json')
        if tok: rq.add_header('X-SF3-Token', tok)
        try:
            with urllib.request.urlopen(rq, timeout=120) as r: data = r.read(); st = r.status
        except urllib.error.HTTPError as ex: data = ex.read(); st = ex.code
        try: return st, json.loads(data)
        except ValueError: return st, data
    try:
        st, page = req('/')
        m = re.search(rb'<meta name="sf3-token" content="([^"]+)">', page if isinstance(page, bytes) else b'')
        tok = m.group(1).decode() if m else None
        st, s = req('/api/state')
        pc = (s.get('platforms') or {}).get('pc') or {}
        check(53, "one app: attach succeeds; /api/state's platforms.pc available (version 1, no install, This PC, install_time)",
              tok and pc.get('available') is True and pc.get('version') == 1 and pc.get('installed') is False and (pc.get('target') or {}).get('id') == 'emulator'
              and 'switches' in (pc.get('install_time') or {}), str(pc)[:300])
        a0, a1 = req('/api/pc/patch', 'POST', {'path': ''}), req('/api/pc/patch', 'POST', {'path': ''}, tok)
        st2, s2 = req('/api/pc/state')
        check(53, "one app: an /api/pc/ route through the page's token (403 without it), and a GET", a0[0] == 403 and a1[0] == 200 and 'state' in a1[1] and st2 == 200 and s2.get('install') is None,
              f'{a0[0]} {a1[0]} {st2}')
        defaults = s['catalog']['items']['definitive'].get('defaults') or []
        sel = dict(template='definitive', enabled=list(defaults), settings={})
        st, pl = req('/api/plan', 'POST', {'selection': sel, 'platform': 'pc'}, tok)
        st0, sp = req('/api/plan', 'POST', {'selection': sel}, tok)
        check(53, "one app: /api/plan with platform 'pc' is pcapp's (the PC layer: launch, saturn); without it the builder's own",
              st == 200 and (pl.get('launch') or {}).get('ok') is False and 'saturn' in pl and st0 == 200 and 'launch' not in sp and 'saturn' not in sp, f'{st} {str(pl)[:200]}')
        st, w = req('/api/wording')
        over = w.get('over') or {}
        k = next((x for x in sorted(over) if x in w and w[x] != over[x]), None)
        check(53, "one app: /api/wording has pcapp's own keys and its over apart (the builder's own text stays in the map)",
              st == 200 and over and 'pcapp.msg.no_install' in w and k, f'{st} {len(over)} {k}')
        st, ss = req('/api/settings', 'POST', {'selection': sel, 'platform': 'pc'}, tok)
        st3, rn = req('/api/rename', 'POST', {'selection': sel, 'platform': 'pc'}, tok)
        check(53, "one app: /api/settings with platform 'pc' keeps the selection in pcapp (its answer's pc); /api/rename is pcapp's names",
              st == 200 and ss.get('pc') == {'profile': None, 'selection': sel} and st3 == 200 and isinstance(rn, dict), f'{st} {str(ss.get("pc"))[:200]} {st3}')
        st, man = req('/pc/manifest.json')
        check(53, "one app: /pc/ serves pcapp's static folder", st == 200 and isinstance(man, dict) and man.get('contract') == 1 and man.get('module') == 'js/main.js', f'{st} {str(man)[:200]}')
        st, q = req('/api/pc/quit', 'POST', {}, tok)
        try: p.wait(timeout=30); ended = True
        except subprocess.TimeoutExpired: ended = False
        check(53, "one app: /api/pc/quit ends the builder's server (ctx.shutdown)", st == 200 and ended and 'ENDED' in early, f'{st} {ended} {early[-3:]}')
    finally:
        if p.poll() is None: p.kill(); p.wait()


def t53_pcapp(inst):
    """the one app (pcapp, 10 Dec 2026): pcapp attached to the builder's server by its contract (pcapp/CONTRACT.md): attach and its refusals, every /api/pc/ route's answers and refusals, the token, the hooks, the data folder before an install (D4), install and check as jobs with a stand-in sf3install, the plan as today's launcher's; the one app's own server when one is given"""
    root = os.environ.get('SF3SYNC_ROOT') or ''
    inst = os.path.abspath(inst)
    gui = os.path.join(inst, 'gui')
    if not os.path.isfile(os.path.join(inst, 'pcapp', 'app.py')):
        check(53, 'the installer has pcapp (pcapp/app.py)', False, inst)
        return
    # the builder exports: SF3SYNC_ROOT (the pin's) and SF3PC_TEST_EXPORTS (more, separated by os.pathsep)
    exports = [x for x in dict.fromkeys([root] + os.environ.get('SF3PC_TEST_EXPORTS', '').split(os.pathsep))
               if x and os.path.isfile(os.path.join(x, 'tools', 'builder', 'server.py'))]
    if root not in exports:
        check(53, 'SF3SYNC_ROOT names an SF3Sync tree with the builder', False, root)
        return
    base = fresh('t53')
    T = os.path.join(base, 'template')
    t53_install(T)
    env = {k: v for k, v in os.environ.items() if not k.startswith('PYTHON')}
    env.update(APPDATA=os.path.join(base, 'appdata'), SF3PC_INSTALL_POINTER=os.path.join(base, 'no pointer', 'install.json'),
               SF3PC_T53_TEMPLATE=T)
    # today's launcher's plan of an install (a copy of the template) for the definitive template's defaults
    LI = os.path.join(base, 'launcher install')
    shutil.copytree(T, LI)
    lplan = os.path.join(base, 'launcher_plan.json')
    p, url, ck, early = launcher_up(gui, root, LI, os.path.join(LI, 'stub.cmd'), env)
    if not url:
        check(53, "today's launcher starts (its plan to compare with)", False, str(early)[:200])
        p.kill(); p.wait()
        lplan = None
    else:
        try:
            cat = json.loads(lhttp(url, '/api/state', cookie=ck)[2])['catalog']['items']
            sel = dict(template='definitive', enabled=list(cat['definitive'].get('defaults') or []), settings={})
            pl = json.loads(lhttp(url, '/api/plan', 'POST', ck, {'selection': sel})[2])
            json.dump({'install': LI, 'program': os.path.join(LI, 'stub.cmd'), 'selection': sel, 'plan': pl}, open(lplan, 'w', encoding='utf-8'))
        finally:
            launcher_down(p, url, ck)
    for n, x in enumerate(exports):
        tag = 'pin' if x == root else os.path.basename(x.rstrip('\\/'))
        work = os.path.join(base, f'export{n}')
        os.makedirs(work)
        e = dict(env, SF3PC_T53_ARGS=os.path.join(work, 'args.txt'))
        r = subprocess.run([sys.executable, '-I', '-B', os.path.abspath(__file__), '--t53-child', inst, x, work, lplan if x == root and lplan else ''],
                           capture_output=True, text=True, encoding='utf-8', errors='replace', env=e, timeout=900)
        got = [ln.split('\t', 3) for ln in r.stdout.splitlines() if ln.startswith('T53\t')]
        for g in got: check(53, f'{tag}: {g[2]}', g[1] == '1', g[3] if len(g) > 3 else '')
        if r.returncode or len(got) < 40:
            check(53, f'{tag}: the checks ran to the end (exit code {r.returncode}, {len(got)} checks)', False, (r.stdout + r.stderr)[-600:])
    one = os.environ.get('SF3PC_TEST_ONEAPP')
    if one: t53_oneapp(inst, one, base, env)


def t54_translation_update(inst):
    """a newer translation (the owner's IA4, 10 Dec 2026): upgrade notices the Patches folder's files changed by their contents (the same path, names, sizes and times), runs again every step made from it and removes the work folders made from it"""
    m = load(inst)
    cue = synth_original(scratch('t54d'))
    pat = synth_patches(scratch('t54p', 'Patches'))
    F = fresh('t54')

    def items():                    # (identify in a new run: sf3install hashes a file once per run, by its size and time)
        r = {}
        m._HASHED.clear()
        with contextlib.redirect_stdout(io.StringIO()): m.step_identify(r, {}, pat)
        return r['sources']['translation']
    rec = patch_rec(m, cue, pat)
    rec['sources']['translation'] = items()
    steps = ('identify', 'files:S3', 'pipeline:ports', 'banks', 'trv')
    sig0 = {n: m.step_sig(rec, n) for n in steps}
    old = dict(rec['sources'])
    pv = m.patch_view_mod()
    fp0 = pv.sig_for(cue, pat) if pv else None
    rec['sources']['translation'] = items()
    check(54, "the same Patches folder again: no step's inputs change, and it is not a newer translation",
          all(not m.sig_diff(sig0[n], m.step_sig(rec, n)) for n in steps) and not m.translation_changed(old, rec))
    # a newer translation unpacked over it: a file's bytes changed, its size and time kept
    f = os.path.join(pat, 'English Translation Sc2-PD', 'GS-9203', 'X5TEST.BIN')
    st = os.stat(f)
    b = bytearray(open(f, 'rb').read())
    b[0] ^= 0xFF
    open(f, 'wb').write(bytes(b))
    os.utime(f, ns=(st.st_atime_ns, st.st_mtime_ns))
    rec['sources']['translation'] = items()
    changed = {n: m.sig_diff(sig0[n], m.step_sig(rec, n)) for n in steps}
    check(54, "a file of the translation changed in place (same name, size and time): identify, the S3 files from the folder, the pipeline, the banks and the engine values all have new inputs (upgrade runs them again)",
          all(changed.values()), str([n for n, v in changed.items() if not v]))
    check(54, "... though the pipeline's own fingerprint of the patch files (their names, sizes and times) is the same: the contents tell",
          pv is None or pv.sig_for(cue, pat) == fp0)
    views, english = (os.path.join(F, *rel.split('/')) for rel in (m.VIEW_DIR, m.ENGLISH_DIR))
    for d in (views, english): os.makedirs(os.path.join(d, 'k'))
    with contextlib.redirect_stdout(io.StringIO()):
        gone = m.drop_translation_work(F) if m.translation_changed(old, rec) else []
    check(54, "the work folders made from it (pipeline/views, pipeline/english) are removed, to be made again from the new files",
          sorted(gone) == sorted([m.VIEW_DIR, m.ENGLISH_DIR]) and not os.path.isdir(views) and not os.path.isdir(english), str(gone))
    away = dict(rec, sources=dict(rec['sources'], translation=dict(path='X:/gone', state='missing', message='', items={})))
    check(54, "a Patches folder that is away now is not taken for a newer one (nothing removed for it)", not m.translation_changed(old, away))
    # the wiring: upgrade_run and the install's identify call it (the source, as finding 50 reads item_of)
    import ast
    src = ast.parse(open(os.path.join(os.path.abspath(inst), 'sf3install.py'), encoding='utf-8').read())
    calls = {fn.name for fn in ast.walk(src) if isinstance(fn, ast.FunctionDef)
             for c in ast.walk(fn) if isinstance(c, ast.Call) and getattr(c.func, 'id', None) == 'drop_translation_work'}
    check(54, "upgrade and an install run again both look for a newer translation after identify", {'upgrade_run', 'identify_all'} <= calls, str(calls))


def t55_ini(path):
    """{section.key: value} as the program reads sf3pc.ini (# starts a comment), for finding 55"""
    out, sec = {}, ''
    try: lines = open(path, encoding='utf-8').read().splitlines()
    except OSError: return out
    for ln in lines:
        x = ln.split('#', 1)[0].strip()
        if x.startswith('['): sec = x[1:].split(']', 1)[0].strip()
        elif '=' in x: out[sec + '.' + x.split('=', 1)[0].strip()] = x.split('=', 1)[1].strip()
    return out


def t55_num(x):
    x = round(float(x), 6)
    return str(int(x)) if x == int(x) else f'{x:g}'


def t55_page_modules(inst):
    """pcapp's page modules (phase 2, 10 Dec 2026): the one app's own server (SF3PC_TEST_ONEAPP) serves /pc/js/main.js and every module it imports, and its /api/pc/config reads and writes each PC row of the builder's config_rows.json by its pc_key in a scratch sf3pc.ini (pc_values, "@key", pc_scale), every other line kept; rows In development refused with Developer Template off"""
    import re, urllib.request, urllib.error
    inst = os.path.abspath(inst)
    one = os.environ.get('SF3PC_TEST_ONEAPP')
    if not one:
        check(55, 'the one app (not checked: SF3PC_TEST_ONEAPP names no builder export)', True)
        return
    try: rows = [r for r in json.load(open(os.path.join(one, 'tools', 'builder', 'data', 'config_rows.json'), encoding='utf-8'))['rows'] if r.get('pc_only')]
    except (OSError, ValueError, KeyError) as ex:
        check(55, "the one app's export has the Config rows (tools/builder/data/config_rows.json)", False, ex)
        return
    base = fresh('t55')
    F = os.path.join(base, 'install')
    t53_install(F)
    os.makedirs(os.path.join(base, 'prog'))
    prog = os.path.join(base, 'prog', 'stub.cmd')
    open(prog, 'w', newline='\r\n').write('@echo stub program: %*\n@exit /b 0\n')
    ini = os.path.join(base, 'prog', 'sf3pc.ini')
    open(ini, 'w', encoding='utf-8', newline='\n').write('# a scratch sf3pc.ini (finding 55)\n[window]\nwidth = 1280\n[video]\n'
                                                          'scale = 2               # internal resolution, 1-8\nsgl_enhanced = 1\n[extra]\nkeep = me\n')
    data = os.path.join(base, 'data')
    os.makedirs(data)
    json.dump({'format': 1, 'install': F}, open(os.path.join(data, 'pcapp.json'), 'w', encoding='utf-8'))
    env = {k: v for k, v in os.environ.items() if not k.startswith('PYTHON')}
    env.update(APPDATA=os.path.join(base, 'appdata'), SF3PC_INSTALL_POINTER=os.path.join(base, 'no pointer', 'install.json'), SF3PC_PROGRAM=prog)
    p = subprocess.Popen([sys.executable, '-I', '-B', os.path.abspath(__file__), '--t53-oneapp', inst, one, data],
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env)
    url, early = None, []
    for _ in range(40):
        ln = p.stdout.readline()
        early.append(ln.rstrip('\n'))
        m = re.match(r'URL (http://\S+)', ln)
        if m: url = m.group(1).rstrip('/'); break
        if not ln: break
    if not url:
        check(55, "the one app's server starts with SF3PC_INSTALLER and an install", False, ' | '.join(early)[-300:])
        p.kill(); p.wait()
        return
    threading.Thread(target=lambda: [early.append(x.rstrip('\n')) for x in p.stdout], daemon=True).start()

    def req(path, method='GET', body=None, tok=None):
        rq = urllib.request.Request(url + path, method=method, data=json.dumps(body or {}).encode() if method == 'POST' else None)
        if method == 'POST': rq.add_header('Content-Type', 'application/json')
        if tok: rq.add_header('X-SF3-Token', tok)
        try:
            with urllib.request.urlopen(rq, timeout=120) as r: data_, st, ct = r.read(), r.status, r.headers.get('Content-Type', '')
        except urllib.error.HTTPError as ex: data_, st, ct = ex.read(), ex.code, ex.headers.get('Content-Type', '')
        try: return st, json.loads(data_), ct
        except ValueError: return st, data_, ct
    try:
        st, page, _ct = req('/')
        m = re.search(rb'<meta name="sf3-token" content="([^"]+)">', page if isinstance(page, bytes) else b'')
        tok = m.group(1).decode() if m else None
        st, s, _ct = req('/api/state')
        pc = (s.get('platforms') or {}).get('pc') or {}
        check(55, "the one app attaches pcapp with the scratch install (platforms.pc available, installed)", tok and pc.get('available') and pc.get('installed') is True, str(pc)[:200])

        # the page modules: main.js and every module it imports (pcapp's and the page's own), served as JavaScript; each name
        # pcapp imports from a page module is one that module exports
        st, man, _ct = req('/pc/manifest.json')
        todo, seen, bad, names = ['/pc/js/main.js'], {}, [], []
        while todo:
            u = todo.pop()
            if u in seen: continue
            st, src, ct = req(u)
            seen[u] = src if isinstance(src, bytes) else b''
            if st != 200 or not ct.startswith('text/javascript'): bad.append(f'{u} {st} {ct}'); continue
            if not u.startswith('/pc/'): continue
            for what, frm in re.findall(r"""import\s*\{([^}]*)\}\s*from\s*'([^']+)'""", seen[u].decode('utf-8')):
                tgt = frm if frm.startswith('/') else '/pc/js/' + frm.split('./', 1)[1]
                todo.append(tgt)
                names += [(tgt, x.strip().split(' as ')[0]) for x in what.split(',') if x.strip()]
        mods = {'/pc/' + f for f in [man.get('module', '')] + list((man.get('mounts') or {}).values())} if isinstance(man, dict) else set()
        check(55, "/pc/js/main.js and every module it imports are served as JavaScript (pcapp's own: %d; the page's: %d); every module the manifest names is one of them"
              % (sum(1 for u in seen if u.startswith('/pc/')), sum(1 for u in seen if not u.startswith('/pc/'))), not bad and mods and mods <= set(seen), (bad, sorted(mods - set(seen))))
        main = seen.get('/pc/js/main.js', b'').decode('utf-8')
        # (R7) the one app serves the builder's pause.js as it is: a New game warning (pause: false) doesn't pause Launch there either
        bp = seen.get('/static/js/build/pause.js', b'').decode('utf-8')
        check(49, "the one app: the pause.js pcapp's modules import (Launch's pause) leaves out a warning with pause: false",
              "plan.issues.filter(x => x.level === 'warn' && x.pause !== false)" in bp, bp[:200])
        check(55, "main.js exports version 2 (config.next takes ctx.next) and mount(point, element, ctx), with a module for each of the page's points",
              'export const version = 2;' in main and 'export function mount(point, element, ctx)' in main and all(f"'{x}'" in main for x in T55_POINTS), main[:120])
        def exported(u):
            txt = seen.get(u, b'').decode('utf-8')
            ex_ = set(re.findall(r'export\s+(?:async\s+)?(?:function|const|let|class)\s+(\w+)', txt))
            for grp in re.findall(r'export\s*\{([^}]*)\}', txt): ex_ |= {x.strip().split(' as ')[-1] for x in grp.split(',') if x.strip()}
            return ex_
        missing = [f'{u} {n}' for u, n in names if n not in exported(u)]
        check(55, 'every name the modules import is exported by its module (the page\'s api.js, store.js, dom.js, wording.js, log.js, router.js, platform.js; pcapp\'s own)', not missing, missing)

        # /api/pc/config: the builder's PC rows, read from the scratch sf3pc.ini (defaults where it has no key)
        keyed = [r for r in rows if r.get('pc_key')]
        st, c, _ct = req('/api/pc/config')
        check(55, "config: the builder's PC rows in its order (%d, %d with a key), the scratch sf3pc.ini beside the program, defaults where it has no key"
              % (len(rows), len(keyed)), st == 200 and c['installed'] and [r['key'] for r in c['rows']] == [r['key'] for r in rows]
              and os.path.normcase(c['files']['settings']) == os.path.normcase(ini) and c['values'].get('int_res') == 1
              and all(c['values'][r['key']] == r.get('d') for r in keyed if r['pc_key'] != 'video.scale'), (st, str(c)[:200]))

        def expect(r, v, now):
            """the ini text a write of V to row R makes, NOW the ini before it"""
            if r['t'] == 'slider': return t55_num(v / float(r.get('pc_scale') or 1))
            pv = r['pc_values'][int(v)]
            if not pv.startswith('@'): return pv
            k = pv[1:]
            if now.get(k): return now[k]
            src = next(x for x in rows if x.get('pc_key') == k)
            return t55_num(src['d'] / float(src.get('pc_scale') or 1))
        wrong = []
        # (17 Dec 2026) a row In development that has a key (pc_shape since SF3 Decomp 734f5033) is usable only with Developer Template
        # on (refused with it off: the check after this one), so it round-trips with the box on, as its users reach it
        indev = lambda r: r.get('status') == 'planned' or r.get('pc_later')
        for r in keyed:
            if indev(r): req('/api/settings', 'POST', {'show_developer': True}, tok)
            if r['t'] == 'toggle': vals = [not r['d'], r['d']]
            elif r['t'] == 'list': vals = [i for i in range(r['n']) if i != r['d']] + [r['d']]
            else:
                lo, hi, step = r['range'][:3]
                vals = [lo, hi, lo + step * ((hi - lo) // step // 2), r['d']]
            for v in vals:
                now = t55_ini(ini)
                st, w, _ct = req('/api/pc/config', 'POST', {r['pc_key']: v}, tok)
                got = t55_ini(ini).get(r['pc_key'])
                back = req('/api/pc/config')[1]['values'].get(r['key'])
                if st != 200 or got != expect(r, v, now) or back != v: wrong.append(f"{r['key']}={v}: {st} ini {got} (want {expect(r, v, now)}) back {back}")
            if indev(r): req('/api/settings', 'POST', {'show_developer': False}, tok)
        kept = t55_ini(ini)
        txt = open(ini, encoding='utf-8').read()
        check(55, 'config: every PC row with a key round-trips by its pc_key, each choice and a slider\'s ends and middle (the ini text by pc_values and pc_scale, the row\'s value read back; a row In development with Developer Template on)',
              not wrong, wrong[:4])
        check(55, 'config: every other line of the file is kept (a comment, keys pcapp has no row for, a key\'s own comment)',
              txt.startswith('# a scratch sf3pc.ini (finding 55)') and kept.get('window.width') == '1280' and kept.get('extra.keep') == 'me'
              and kept.get('video.sgl_enhanced') == '1' and re.search(r'^scale = \S+\s+# internal resolution, 1-8$', txt, re.M), txt[:300])
        if any(r.get('pc_key') == 'video.crt' for r in rows) and any(r.get('pc_key') == 'video.crt_level' for r in rows):
            steps = []
            for body in ({'video.crt': True}, {'video.crt_level': 70}, {'crt': False}, {'crt_str': 30}, {'crt': True}, {'video.crt': False, 'video.crt_level': 80},
                         {'video.crt': True, 'video.crt_level': 90}):
                st, w, _ct = req('/api/pc/config', 'POST', body, tok)
                g = t55_ini(ini)
                steps.append((st, g.get('video.crt'), g.get('video.crt_level')))
            want = [(200, '0.6', '0.6'), (200, '0.7', '0.7'), (200, '0', '0.7'), (200, '0', '0.3'), (200, '0.3', '0.3'), (200, '0', '0.8'), (200, '0.9', '0.9')]
            check(55, 'config "@key": CRT on writes the CRT Strength (pc_scale: 60 % is 0.6); a new strength while CRT is on moves CRT with it (F6 / F7), not while it is off; both in one request', steps == want, steps)
            open(ini, 'a', encoding='utf-8', newline='\n').write('')
            with open(ini, encoding='utf-8') as f: body_ = f.read()
            open(ini, 'w', encoding='utf-8', newline='\n').write(re.sub(r'(?m)^crt = 0\.9', 'crt = 0.0', body_))
            g = req('/api/pc/config')[1]
            check(55, 'config: an ini number is read by its value ("0.0" is CRT off)', g['values'].get('crt') is False and g['ini'].get('video.crt') == '0.0', g['ini'].get('video.crt'))
            req('/api/pc/config', 'POST', {'crt': False, 'crt_str': 60}, tok)

        # rows In development (status planned, or pc_later) and rows with no key in the program: refused, nothing written
        planned = [r for r in rows if r.get('status') == 'planned' or r.get('pc_later')]
        before = open(ini, encoding='utf-8').read()
        g = req('/api/pc/config')[1]
        why = {r['key']: (r['why'], r['usable']) for r in g['rows']}
        got = [(r['key'], req('/api/pc/config', 'POST', {r['key']: r.get('d') if r.get('d') is not None else 0}, tok)[:2]) for r in planned]
        check(55, 'config: the rows In development (%s) show so and are refused (409) with Developer Template off; the file is not touched' % ', '.join(r['key'] for r in planned),
              planned and all(why[r['key']] == ('planned', False) for r in planned) and all(x[1][0] == 409 and 'development' in x[1][1].get('error', '') for x in got)
              and open(ini, encoding='utf-8').read() == before, [(k, x[0]) for k, x in got])
        st, _s, _ct = req('/api/settings', 'POST', {'show_developer': True}, tok)
        g2 = req('/api/pc/config')[1]
        why2 = {r['key']: r['why'] for r in g2['rows']}
        got2 = [req('/api/pc/config', 'POST', {r['key']: r.get('d') if r.get('d') is not None else 0}, tok)[0] for r in planned if not r.get('pc_key')]
        req('/api/settings', 'POST', {'show_developer': False}, tok)
        nokey = [r for r in rows if not r.get('pc_key') and r not in planned]
        got3 = [req('/api/pc/config', 'POST', {r['key']: r.get('d') or 0}, tok)[0] for r in nokey]
        check(55, 'config: with Developer Template on they are usable unless the program has no key for them yet (refused still); a row with no key (%s) is never written'
              % ', '.join(r['key'] for r in nokey), st == 200 and g2['developer'] is True and all(why2[r['key']] == ('no_key' if not r.get('pc_key') else None) for r in planned)
              and got2 == [409] * len(got2) and got3 == [409] * len(nokey) and open(ini, encoding='utf-8').read() == before, (why2, got2, got3))
        st, q, _ct = req('/api/pc/quit', 'POST', {}, tok)
        try: p.wait(timeout=30); ended = True
        except subprocess.TimeoutExpired: ended = False
        check(55, "the one app's server ends (/api/pc/quit)", st == 200 and ended, f'{st} {ended}')
    finally:
        if p.poll() is None: p.kill(); p.wait()


def t56_preset_template(inst):
    """Enhanced restored (10 Dec 2026) as a preset of the Definitive ("preset_of"): pcapp's launch check takes a preset's
    install from its base (a Definitive install launches an Enhanced profile); Base Edition, a template of its own, is still
    refused there"""
    import types
    load(inst)
    core = importlib.import_module('pcapp.core')
    cat = types.SimpleNamespace(items={
        'definitive': {'kind': 'template', 'name': 'Definitive', 'scenarios': ['S1', 'S2', 'S3', 'PD']},
        'enhanced': {'kind': 'template', 'name': 'Enhanced', 'preset_of': 'definitive'},
        'base-edition': {'kind': 'template', 'name': 'Base', 'scenarios': ['S1', 'S2', 'S3', 'PD']}})
    keep = dict(L=dict(core.L), installed=core.installed, banks_template=core.banks_template, t=core.t, B=dict(core.B))
    try:
        core.B['catalog'] = types.SimpleNamespace(SLOT_NAMES={'S1': 'Scenario 1', 'S2': 'Scenario 2', 'S3': 'Scenario 3', 'PD': 'Premium Disc'})
        core.t = lambda k, **kw: k
        core.L['install'] = scratch('t56', 'install')
        core.installed = lambda: ['S1', 'S2', 'S3', 'PD']
        core.banks_template = lambda: 'definitive'
        r = {x: core.launch_reasons({'template': x}, cat) for x in ('definitive', 'enhanced', 'base-edition')}
        check(56, 'a banks install of the Definitive launches Definitive and Enhanced (its preset) profiles',
              r['definitive'] == [] and r['enhanced'] == [], str(r))
        check(56, 'and refuses Base Edition (a template of its own)', r['base-edition'] == ['launcher.msg.template_not_installed'], str(r))
        core.banks_template = lambda: None
        core.installed = lambda: ['S3']
        r2 = core.launch_reasons({'template': 'enhanced'}, cat)
        core.installed = lambda: ['S1', 'S2', 'S3', 'PD']
        r3 = core.launch_reasons({'template': 'enhanced'}, cat)
        check(56, "without banks, a preset needs its base's scenarios (Enhanced: the Definitive's four)",
              r2 == ['launcher.msg.needs_scenarios'] and r3 == [], f'{r2} {r3}')
        check(56, 'base_of: a preset gives its base, a template itself, an unknown id itself',
              (core.base_of(cat, 'enhanced'), core.base_of(cat, 'definitive'), core.base_of(cat, 'x')) == ('definitive', 'definitive', 'x'))
    finally:
        core.L.clear(); core.L.update(keep['L']); core.B.clear(); core.B.update(keep['B'])
        core.installed, core.banks_template, core.t = keep['installed'], keep['banks_template'], keep['t']


T57_BROWSERS = (('BraveSoftware', 'Brave-Browser', 'Application', 'brave.exe'), ('Google', 'Chrome', 'Application', 'chrome.exe'),
                ('Microsoft', 'Edge', 'Application', 'msedge.exe'))


def t57_browser():
    """a Chromium browser for the page's own parts (finding 57): SF3PC_TEST_BROWSER, else Brave, Chrome or Edge where Windows
    installs them; None when there is none"""
    cands = [os.environ.get('SF3PC_TEST_BROWSER')] + [os.path.join(os.environ[v], *p) for p in T57_BROWSERS
                                                       for v in ('ProgramFiles', 'ProgramFiles(x86)', 'LOCALAPPDATA') if os.environ.get(v)]
    return next((c for c in cands if c and os.path.isfile(c)), None)


class Cdp:
    """a headless Chromium browser with a scratch profile of its own, driven over the DevTools protocol (a websocket) with the
    standard library only: goto(url), js(expression) (awaited, its value), wait(expression), shot(png, clip), close() (ends
    the browser this started, by its process id)"""

    def __init__(self, exe, profile, width=1400, height=900):
        import socket, base64, urllib.parse, urllib.request
        os.makedirs(profile, exist_ok=True)
        self.s, self.buf, self.n = None, bytearray(), 0
        self.p = subprocess.Popen([exe, '--headless=new', '--remote-debugging-port=0', '--remote-allow-origins=*', f'--user-data-dir={profile}',
                                   '--no-first-run', '--no-default-browser-check', '--disable-extensions', '--disable-background-networking',
                                   '--disable-component-update', '--disable-sync', '--hide-scrollbars', '--disable-background-timer-throttling',
                                   '--disable-renderer-backgrounding', '--disable-backgrounding-occluded-windows', f'--window-size={width},{height}', 'about:blank'],
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            port, targets = None, []
            for _ in range(300):
                try:
                    port = int(open(os.path.join(profile, 'DevToolsActivePort'), encoding='ascii').read().split()[0])
                    targets = [x for x in json.loads(urllib.request.urlopen(f'http://127.0.0.1:{port}/json/list', timeout=10).read())
                               if x.get('type') == 'page' and x.get('webSocketDebuggerUrl')]
                except (OSError, ValueError, IndexError):
                    targets = []
                if targets: break
                time.sleep(0.1)
            if not targets: raise OSError('the browser gave no DevTools page')
            u = urllib.parse.urlparse(targets[0]['webSocketDebuggerUrl'])
            self.s = socket.create_connection((u.hostname, u.port), timeout=120)
            key = base64.b64encode(os.urandom(16)).decode()
            self.s.sendall((f'GET {u.path} HTTP/1.1\r\nHost: {u.hostname}:{u.port}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n'
                            f'Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n').encode())
            while b'\r\n\r\n' not in self.buf:
                d = self.s.recv(4096)
                if not d: raise OSError('the browser closed the DevTools connection')
                self.buf += d
            head, rest = bytes(self.buf).split(b'\r\n\r\n', 1)
            if b' 101 ' not in head.split(b'\r\n')[0] + b' ': raise OSError(head[:200])
            self.buf = bytearray(rest)
            self.call('Emulation.setDeviceMetricsOverride', width=width, height=height, deviceScaleFactor=1, mobile=False)
            self.call('Emulation.setFocusEmulationEnabled', enabled=True)       # (a page that counts as shown: its timers run at speed)
        except BaseException:
            self.close()
            raise

    def _read(self, n):
        while len(self.buf) < n:
            d = self.s.recv(1 << 20)
            if not d: raise OSError('the browser closed the DevTools connection')
            self.buf += d
        out = bytes(self.buf[:n])
        del self.buf[:n]
        return out

    def _send(self, data, op=1):
        n = len(data)
        hdr = bytes([0x80 | op]) + (bytes([0x80 | n]) if n < 126 else bytes([0x80 | 126]) + n.to_bytes(2, 'big') if n < 65536
                                    else bytes([0x80 | 127]) + n.to_bytes(8, 'big'))
        mask = os.urandom(4)
        self.s.sendall(hdr + mask + bytes(c ^ mask[i & 3] for i, c in enumerate(data)))

    def _message(self):
        msg = bytearray()
        while True:
            b0, b1 = self._read(2)
            ln = b1 & 0x7f
            if ln == 126: ln = int.from_bytes(self._read(2), 'big')
            elif ln == 127: ln = int.from_bytes(self._read(8), 'big')
            data = self._read(ln)
            op = b0 & 0x0f
            if op == 8: raise OSError('the browser closed the DevTools connection')
            if op == 9: self._send(data, 0xA); continue
            if op == 10: continue
            msg += data
            if b0 & 0x80: return bytes(msg)

    def call(self, method, **params):
        self.n += 1
        self._send(json.dumps({'id': self.n, 'method': method, 'params': params}).encode())
        while True:
            m = json.loads(self._message())
            if m.get('id') == self.n:
                if 'error' in m: raise RuntimeError(f"{method}: {m['error']}")
                return m.get('result') or {}

    def js(self, expr):
        r = self.call('Runtime.evaluate', expression=expr, awaitPromise=True, returnByValue=True)
        if r.get('exceptionDetails'):
            ex = r['exceptionDetails']
            raise RuntimeError(((ex.get('exception') or {}).get('description') or ex.get('text') or str(ex))[:400])
        return (r.get('result') or {}).get('value')

    def wait(self, expr, secs=30):
        """EXPR's value once it is truthy (None after SECS)"""
        for _ in range(int(secs * 10)):
            try:
                v = self.js(expr)
                if v: return v
            except RuntimeError:
                pass
            time.sleep(0.1)
        return None

    def goto(self, url):
        self.call('Page.navigate', url=url)
        time.sleep(0.2)
        return self.wait("document.readyState === 'complete'")

    def shot(self, path, clip=None):
        import base64
        kw = {'clip': dict(clip, scale=1)} if clip else {}
        open(path, 'wb').write(base64.b64decode(self.call('Page.captureScreenshot', format='png', **kw)['data']))

    def close(self):
        try:
            if self.s: self.s.close()
        except OSError:
            pass
        if self.p.poll() is None:
            if os.name == 'nt': subprocess.run(['taskkill', '/PID', str(self.p.pid), '/T', '/F'], capture_output=True)
            else: self.p.kill()
        try: self.p.wait(timeout=30)
        except subprocess.TimeoutExpired: pass


T57_ED_JS = '''(async () => {
  const { store } = await import('/static/js/store.js');
  const pt = await import('/static/js/pcpoints.js');
  return !!(store.catalog && pt.pcModule());
})()'''


def t57_choose(b, tpl, wait_plan=True):
    """the page's PC card TPL chosen (the page's own store.setTemplate(id, 'pc')), its PC plan read"""
    b.js("(async () => { const { store } = await import('/static/js/store.js'); store.setTemplate(%s, 'pc'); return store.platform; })()" % json.dumps(tpl))
    if wait_plan:
        b.wait("(async () => { const { store } = await import('/static/js/store.js'); const p = store.currentPlan(); return !!(p && p.template === %s && 'launch' in p); })()"
               % json.dumps(tpl))
    time.sleep(0.3)


T57_STEP_JS = '''(() => {
  const b = document.querySelector('.wiz-foot-right [data-pc=step-launch]');
  if (!b) return null;
  const r = b.getBoundingClientRect(), box = b.closest('.wiz-launch');
  return { text: b.textContent.trim(), disabled: b.disabled, w: Math.round(r.width), h: Math.round(r.height), icon: !!b.querySelector('svg'),
           title: b.title, update: b.dataset.update, shown: !!box && !box.hidden && r.width > 0,
           row: [...b.closest('.wiz-foot-right').children].filter(x => !x.hidden).map(x => x.classList.contains('wiz-launch') ? 'launch' : x.textContent.trim()) };
})()'''

# (R7, 15 Dec 2026; SF3 Decomp 53a58198 view.js) the wizard's Config step on a PC card: pcapp's config.next (contract version 2) in
# place of the wizard's Next; its pop-up's button and, once the copy is saved, where it goes
T57_CFGNEXT_JS = '''(() => {
  const r = document.querySelector('.wiz-foot-right'), c = r && r.querySelector('.wiz-cfgnext'), b = c && c.querySelector('[data-pc=config-next]');
  if (!b || c.hidden) return null;
  return { row: [...r.children].filter(x => !x.hidden).map(x => x.classList.contains('wiz-launch') ? 'launch' : x.classList.contains('wiz-cfgnext') ? 'pc:' + x.textContent.trim() : x.textContent.trim()) };
})()'''

# launch.js's launchState: its outputs for pcapp's state, the plan and a job running
T57_STATE_JS = '''(async () => {
  const L = await import('/pc/js/launch.js'); const s = L.launchState;
  return [s(null, null, false), s({ installed: false }, { can_build: true }, false), s({ installed: true, update: { needed: true } }, { can_build: true }, false),
          s({ installed: true }, { can_build: false, reasons: ['R1', 'R2'] }, false), s({ installed: true }, { can_build: true }, true)];
})()'''

# launch.js's launchFlow, its inputs (the point's ctx: the pause and the pop-up) and outputs (how it ended, the requests it made);
# the page's fetch answers /api/pc/launch and /api/pc/update here, so no game runs
T57_FLOW_JS = '''(async () => {
  const L = await import('/pc/js/launch.js'); const C = await import('/pc/js/common.js'); const { store } = await import('/static/js/store.js');
  const seen = [], answers = {}, orig = window.fetch;
  const json = x => new Response(JSON.stringify(x), { status: 200, headers: { 'Content-Type': 'application/json' } });
  window.fetch = async (u, o) => {
    const url = String(u), k = ['/api/pc/launch', '/api/pc/update'].find(x => url.includes(x));
    if (k && o && o.method === 'POST') { seen.push([k, JSON.parse(o.body || '{}')]); return json(answers[k]); }
    if (url.includes('/api/pc/state') && answers.state) { const j = await (await orig(u, o)).json(); return json(Object.assign(j, answers.state)); }
    return orig(u, o);
  };
  const out = {}, yes = async () => true, no = async () => false;
  let gave = null;
  const run = async () => {
    out.at = 'paused';
    out.paused = [await L.launchFlow({ clearToBuild: no }), seen.length];
    out.at = 'cancelled';
    out.cancelled = [await L.launchFlow({ clearToBuild: yes, confirmBuild: async p => { gave = p; return false; } }), seen.length, gave && gave.template, store.template];
    answers['/api/pc/launch'] = { ok: false, reasons: ['t57 refused'] };
    out.at = 'refused';
    out.refused = [await L.launchFlow({ clearToBuild: yes, confirmBuild: yes }), seen.splice(0)];
    answers['/api/pc/launch'] = { ok: true, job: { id: 't57-launch', status: 'done', title: 't57', result: { kind: 'launch' } } };
    out.at = 'started';
    out.started = [await L.launchFlow({ clearToBuild: yes, confirmBuild: yes }), seen.splice(0).map(x => x[0])];
    answers.state = { update: { needed: true, discs: { S3: { page: 'p', install: 'i' } }, translation: null } };
    out.at = 'state';
    await C.refreshState(true); await C.refreshState(true);          // (the first may be one already asked; the second is this state)
    out.at = 'update_failed';
    answers['/api/pc/update'] = { job: { id: 't57-upd1', status: 'failed', title: 't57', result: { kind: 'update' } } };
    out.update_failed = [await L.launchFlow({ clearToBuild: yes, confirmBuild: yes }), seen.splice(0).map(x => x[0])];
    answers['/api/pc/update'] = { job: { id: 't57-upd2', status: 'running', title: 't57', result: { kind: 'update' } } };
    out.at = 'busy';
    const first = L.launchFlow({ clearToBuild: yes, confirmBuild: yes });
    await new Promise(r => setTimeout(r, 400));
    out.busy = await L.launchFlow({ clearToBuild: yes, confirmBuild: yes });
    answers.state = null;
    out.at = 'updated';
    store.emit('job', { id: 't57-upd2', status: 'done', title: 't57', result: { kind: 'update' } });
    out.updated = [await first, seen.splice(0).map(x => x[0])];
    out.at = 'end';
  };
  try { await Promise.race([run(), new Promise(r => setTimeout(r, 45000))]); }
  finally { window.fetch = orig; }
  out.seen = seen.map(x => x[0]);
  await Promise.race([C.refreshState(true), new Promise(r => setTimeout(r, 5000))]);
  return out;
})()'''

# a click on the page's own step.launch: the page's warnings pause and confirm pop-up (its PC rows, confirm.rows), recorded
T57_CLICK_JS = '''(() => {
  window.__t57 = window.__t57 || [];
  if (!window.__t57orig) {
    window.__t57orig = window.fetch;
    window.fetch = async (u, o) => { if (String(u).includes('/api/pc/launch') && o && o.method === 'POST') window.__t57.push(JSON.parse(o.body || '{}')); return window.__t57orig(u, o); };
  }
  document.querySelector('[data-pc=step-launch]').click();
  return true;
})()'''

T57_DIALOG_JS = '''(() => {
  const c = document.querySelector('dialog.confirm-build[open]');
  if (c) return { kind: 'confirm', rows: [...c.querySelectorAll('[data-pc=confirm] dt')].map(x => x.textContent.trim()) };
  const p = document.querySelector('dialog.pause[open]');
  if (p) return { kind: 'pause', go: !!p.querySelector('.mfoot .btn-primary'), text: p.textContent.trim().slice(0, 300) };
  return null;
})()'''


def t57_confirm(b):
    """after a Launch click: the page's pause (an information-only one is carried on through) and then its confirm pop-up ->
    the pop-up's PC row names, or the pause's text when it can't be carried on through"""
    for _ in range(3):
        d = b.wait(T57_DIALOG_JS, 20)
        if not d: return None, 'no dialog'
        if d['kind'] == 'confirm': return d['rows'], ''
        if not d['go']: return None, d['text']
        b.js("document.querySelector('dialog.pause[open] .mfoot .btn-primary').click()")
        time.sleep(0.3)
    return None, 'the pause came back'


def t57_page(b, url, w, items, has_base, reason, http):
    """finding 57's checks in the one app's page (B a Cdp on it): step.launch on the steps, launchState and launchFlow, a
    click through the page's own pause and pop-up, Base on the Definitive install (the button, the Install tab, the
    install's template)"""
    page_step = b'step.launch' in (http('/static/js/build/view.js')[1] or b'')
    b.goto(url + '/#build/link')
    if not b.wait(T57_ED_JS, 60):
        check(57, 'page: the one app\'s page loads with the PC page modules', False)
        return
    t57_choose(b, 'definitive')
    # (15 Dec 2026, R5's "found, not fixed" (3); SF3Sync r6 1572d975) the Link step's Premium Disc field: on a PC card "Not installed yet"
    # (ui.link.pd_later_pc: the install adds the PD later), on the Saturn's card of the same edition "Needed by <edition>" as before
    if b'pd_later_pc' in (http('/static/js/build/link.js')[1] or b''):
        b.js("location.hash = '#build/link'")
        pd_js = '''(async () => {
          const W = await import('/static/js/wording.js'); const { store } = await import('/static/js/store.js');
          const i = document.querySelector('[data-k="disc:PD"]'), f = i && i.closest('.lf'), g = f && f.querySelector('.lf-label .badge');
          return g ? { tag: g.textContent.trim(), platform: store.platform, later: W.t('ui.link.pd_later_pc'),
                       needed: W.t('ui.link.needed_by_name', { name: (store.templateItem() || {}).name }) } : null; })()'''
        pd_pc = b.wait(pd_js, 20)
        b.js("(async () => { const { store } = await import('/static/js/store.js'); store.setTemplate('definitive', 'saturn'); })()")
        pd_sat = b.wait("(async () => { const x = await %s; return x && x.platform === 'saturn' ? x : null; })()" % pd_js.strip(), 20)
        # back on the PC card: the Saturn card's plan (store.refreshPlan, 120 ms after the switch) can go out after the switch with
        # platform 'pc' and the Saturn's selection, and its answer passes t57_choose's wait (template and launch) while the profile is still
        # being read (store.enterPc); the profile's own plan replaces it a moment later. Wait for the profile's selection, then the page's
        # own planNow for it, so the checks below read the PC's plan (15 Dec 2026, the final R6 run: the Link step's step.launch read
        # "6 of the chosen changes are planned" from that answer, the Review step's a moment later was right)
        t57_choose(b, 'definitive', wait_plan=False)
        b.wait("(async () => { const { store } = await import('/static/js/store.js'); if (store.platform !== 'pc' || store._pcLoading) return false;"
               " await store.planNow(); const p = store.currentPlan(); return !!(p && 'launch' in p); })()", 30)
        time.sleep(0.3)
        check(57, "page: the Link step's Premium Disc field: on the PC card \"Not installed yet\" (ui.link.pd_later_pc), on the Saturn's Definitive card \"Needed by\" it",
              pd_pc and pd_sat and pd_pc['platform'] == 'pc' and pd_pc['tag'] == pd_pc['later'] and pd_sat['tag'] == pd_sat['needed']
              and pd_sat['needed'] != pd_pc['later'], (pd_pc, pd_sat))
    else:
        check(57, "page: the Link step's Premium Disc field on PC (not checked: this export's link.js has no ui.link.pd_later_pc, SF3Sync r6 1572d975)", True)
    if b'discs_not_installed' in (http('/static/js/build/link.js')[1] or b''):
        # (R7, the owner's AC1 A; SF3 Decomp 03a7b964 link.js) the sentence above the discs by the PC install's state, redrawn when
        # pcapp's installed flag changes ('platforms'): before an install the builder's ui.link.discs_not_installed, after one this
        # app's launcher.over sentence. The state is flipped in the page (store.notePcState, as pcapp's state hook calls it) and put back
        b.js("location.hash = '#build/link'")
        time.sleep(0.3)
        lead = '''(async () => { const { store } = await import('/static/js/store.js'); %s
          const p = document.querySelector('.wiz-page[data-step=link] p.lead-s'); return p && !p.closest('[hidden]') ? p.textContent.trim() : null; })()'''
        ac_in = b.wait(lead % '', 20)
        # (read in the same task as the flip: link.js redraws at once on 'platforms', and the next /api/pc/ answer, which says
        # installed, puts the state back through api.js's state hook)
        ac_out = b.wait(lead % "store.notePcState({ installed: false });", 20)
        ac_back = b.wait(lead % "store.notePcState({ installed: true });", 20)
        own_w = dict(ln.rstrip('\n').split('\t', 1) for ln in open(os.path.join(HERE, '..', 'gui', 'text', 'wording.txt'), encoding='utf-8') if '\t' in ln)
        # (installed: this app's launcher.over sentence, which the page's t() puts in place of the builder's key)
        said_in, said_out = own_w.get('launcher.over.ui.link.the_builder_reads_the_game_from', '?'), w.get('ui.link.discs_not_installed', '?')
        check(57, "page: the Link step's sentence above the discs on the PC card (AC1 A): installed \"%s\"; not installed \"%s\"; "
                  "it changes with pcapp's state in the same page" % (said_in, said_out),
              said_in != said_out and said_in != '?' and said_out != '?'
              and all(x and x.startswith(y) for x, y in ((ac_in, said_in), (ac_out, said_out), (ac_back, said_in))), (ac_in, ac_out, ac_back))
    else:
        check(57, "page: the Link step's sentence by the PC install's state (not checked: this export's link.js has no ui.link.discs_not_installed, SF3 Decomp 03a7b964)", True)
    word = w.get('pcapp.step.launch')
    if page_step:
        s1 = b.wait(T57_STEP_JS, 20)
        b.js("location.hash = '#build/review'")
        time.sleep(0.5)
        s2 = b.wait(T57_STEP_JS, 20)
        check(57, "page: PC Definitive on its install: step.launch beside Previous / Next on the Link step and a middle step (Review): small (an icon and \"%s\"), enabled" % word,
              s1 and s2 and all(x['shown'] and x['text'] == word and x['icon'] and not x['disabled'] and x['h'] <= 40 and x['w'] <= 160
                                for x in (s1, s2))
              # (the parts shown: the first step hides its Previous; R7's config.next holder is hidden off the Config step)
              and s1['row'] == ['launch', w.get('ui.steps.next')] and s2['row'] == ['launch', w.get('ui.steps.previous'), w.get('ui.steps.next')], (s1, s2))
    else:
        check(57, 'page: step.launch (not checked: this page has no step.launch point; pcapp\'s side is checked above)', True)
    if b'config.next' in (http('/static/js/build/view.js')[1] or b''):
        # (R7) Config step: pcapp's Next stands in for the wizard's; its pop-up's button "Continue to Review", and the copy saved -> Review
        b.js("location.hash = '#build/config'")
        time.sleep(0.5)
        cn = b.wait(T57_CFGNEXT_JS, 20)
        b.js("document.querySelector('.wiz-cfgnext [data-pc=config-next]').click()")
        dlg = b.wait("(() => { const d = document.querySelector('dialog.modal.happy[open]'); const f = d && d.querySelector('.mfoot');"
                     " return f ? [...f.querySelectorAll('button')].map(x => x.textContent.trim()) : null; })()", 20)
        b.js("document.querySelector('dialog.modal.happy[open] form').requestSubmit()")
        went = b.wait("(() => location.hash === '#build/review' && !document.querySelector('dialog.modal.happy') ? location.hash : null)()", 20)
        check(57, "page: PC Definitive's Config step: pcapp's Next (config.next) in place of the wizard's (\"%s\"); its pop-up's button \"%s\"; the copy saved, on to Review"
              % (w.get('pcapp.next.next'), w.get('pcapp.next.go_review')),
              cn and cn['row'] == ['launch', w.get('ui.steps.previous'), 'pc:' + w.get('pcapp.next.next')]
              and dlg == [w.get('pcapp.next.keep'), w.get('pcapp.next.go_review')] and went == '#build/review', (cn, dlg, went))
    else:
        check(57, "page: the Config step's config.next (not checked: this export's view.js mounts no config.next, SF3 Decomp 53a58198)", True)
    st = b.js(T57_STATE_JS)
    want = [('loading', False, False, False, ''), ('install', False, False, False, w.get('pcapp.launch.install_first_text')),
            ('launch', True, True, False, ''), ('launch', False, False, False, 'R1'), ('launch', False, False, True, '')]
    got = [(x['show'], x['can'], x['update'], x['running'], x['reason']) for x in st or []]
    check(57, "launchState (both Launch buttons): loading, install first, can (with the update first), can't (the plan's first reason), a job running",
          got == want, got)
    fl = b.js(T57_FLOW_JS) or {}
    ref = fl.get('refused') or [None, []]
    sel = (ref[1][0][1] if ref[1] and ref[1][0][0] == '/api/pc/launch' else {}).get('selection') or {}
    check(57, "launchFlow (the one Launch flow): the pause not carried on -> paused, nothing asked; Back in the pop-up -> cancelled, nothing asked (the pop-up gets the page's plan)",
          fl.get('paused') == ['paused', 0] and fl.get('cancelled') == ['cancelled', 0, 'definitive', 'definitive'], fl)
    check(57, "launchFlow: Launch asked with the page's selection (template definitive): refused -> refused (pcapp's reason shown), ok -> started; an update first -> /api/pc/update, then Launch; the update failing -> no Launch; a second Launch while one runs -> busy",
          ref[0] == 'refused' and len(ref[1]) == 1 and sel.get('template') == 'definitive' and fl.get('started') == ['started', ['/api/pc/launch']]
          and fl.get('update_failed') == ['update_failed', ['/api/pc/update']] and fl.get('busy') == 'busy'
          and fl.get('updated') == ['started', ['/api/pc/update', '/api/pc/launch']], fl)
    if page_step:
        b.js("location.hash = '#build/review'")
        time.sleep(0.3)
        b.wait(T57_STEP_JS)
        b.js(T57_CLICK_JS)
        rows, why = t57_confirm(b)
        b.js("document.querySelector('dialog.confirm-build[open] [data-cb=back]') && document.querySelector('dialog.confirm-build[open] [data-cb=back]').click()")
        time.sleep(0.8)
        after_back = b.js('window.__t57.length')
        b.js(T57_CLICK_JS)
        rows2, why2 = t57_confirm(b)
        prev = (http('/api/job')[1] or {}).get('id')
        b.js("document.querySelector('dialog.confirm-build[open] [data-cb=go]') && document.querySelector('dialog.confirm-build[open] [data-cb=go]').click()")
        sent = b.wait('window.__t57.length && window.__t57', 20) or []
        for _ in range(300):              # (the Launch's job, at the server and then in the page, which follows it)
            j = http('/api/job')[1]
            if isinstance(j, dict) and j.get('id') != prev and j.get('status') != 'running': break
            time.sleep(0.1)
        b.wait("(async () => { const { store } = await import('/static/js/store.js'); return !!store.job && store.job.id === %s && store.job.status !== 'running'; })()"
               % json.dumps((j or {}).get('id')), 30)
        want_rows = [w.get('pcapp.confirm.target'), w.get('launcher.confirm.profile'), w.get('launcher.confirm.saves')]
        check(57, "page: a click on step.launch opens the page's own confirm pop-up with pcapp's PC rows (%s); Back asks nothing; Build there asks Launch once, with the page's selection"
              % ', '.join(str(x) for x in want_rows),
              rows and rows[:3] == want_rows and after_back == 0 and rows2 and len(sent) == 1 and (sent[0].get('selection') or {}).get('template') == 'definitive',
              (rows, why, after_back, why2, sent))
    if not has_base:
        check(57, 'page: Base on PC (not checked: this export has no base-edition template)', True)
        return
    # (the page's job, the Launch's: ended in the page too, as its log follows it)
    b.wait("(async () => { const { store } = await import('/static/js/store.js'); return !(store.job && store.job.status === 'running'); })()", 60)
    t57_choose(b, 'base-edition')
    if page_step:
        b.js("location.hash = '#build/link'")
        s3 = b.wait("(() => { const x = %s; return x && x.disabled ? x : null; })()" % T57_STEP_JS.strip(), 20)
        skips = b.js("(async () => { const { store } = await import('/static/js/store.js'); return typeof store.skipsStep === 'function' ? store.skipsStep('mods') : null; })()")
        check(57, "page: the Base card on a Definitive install: step.launch can't start, its tip pcapp's reason (install again for the Base Edition); Base keeps the Mods step (presets preselect, never hide a step: the owner, 11 Dec)",
              s3 and s3['title'] == reason('base-edition', 'definitive') and skips is not True,
              (s3, skips, b.js("(async () => { const { store } = await import('/static/js/store.js'); return [store.job, Date.now()]; })()"), http('/api/job')[1]))
    b.js("location.hash = '#install'")
    ins = b.wait('''(() => { const c = document.querySelector('[data-pc=edition-other]'), a = document.querySelector('[data-pc=install-again]');
                     return c && a ? { text: c.textContent.trim(), again: a.textContent.trim() } : null; })()''', 20)
    again = (w.get('pcapp.install.install_again') or '').replace('{edition}', items['base-edition']['name'])
    check(57, "page: the Install tab says the install is the Definitive Edition and the cards have Base chosen, and offers \"%s\"" % again,
          ins and ins['again'] == again and items['definitive']['name'] in ins['text'] and items['base-edition']['name'] in ins['text'], ins)
    b.js("document.querySelector('[data-pc=install-again]').click()")
    form = b.wait('''(() => { const e = document.querySelector('[data-pc=edition]'); return e && document.querySelector('[data-pc=install-again-back]') ? e.dataset.template : null; })()''', 20)
    bodies = b.js('''(async () => {
      const I = await import('/pc/js/install.js'); const { store } = await import('/static/js/store.js');
      const out = [I.installBody({ S3: 'x' }).template];
      for (const id of %s) { store.setTemplate(id, 'pc'); out.push(I.installBody({ S3: 'x' }).template); }
      return out;
    })()''' % json.dumps([x for x in ('enhanced', 'definitive') if x in items]))
    want_b = ['base-edition'] + ['definitive' for x in ('enhanced', 'definitive') if x in items]
    check(57, "page: Install again shows the new install's form for the Base Edition (Back to this install); the install's request carries the cards' edition: %s" % want_b,
          form == 'base-edition' and bodies == want_b, (form, bodies))
    t57_choose(b, 'definitive', wait_plan=False)


def t57_launch_editions(inst):
    """pcapp phase 3 (10 Dec 2026): OS1R (a), a small Launch on every step (the page's step.launch) through the one Launch flow (launch.js launchFlow); ED1 (a), Base on PC: each edition's profiles launch only on its own install, the Install tab's install carries the cards' edition (template) and setup says first when it can't make that edition's banks; the plan's switch_classes for the page's Config"""
    import re, types, inspect, urllib.request, urllib.error
    inst = os.path.abspath(inst)
    m = load(inst)
    banks = importlib.import_module('banks')
    setup_core = importlib.import_module('pcapp.setup_core')
    core = importlib.import_module('pcapp.core')
    F = fresh('t57')
    os.makedirs(F)

    # sf3install: --template, a record's edition, the banks step's inputs (the template only when it is not the Definitive)
    r = subprocess.run([sys.executable, '-I', '-B', os.path.join(inst, 'sf3install.py'), 'install', '--help'], capture_output=True, text=True,
                       encoding='utf-8', errors='replace', timeout=120)
    s0, s1, s2 = (m.step_sig(rec, 'banks') for rec in ({}, {'template': banks.TEMPLATE}, {'template': 'base-edition'}))
    src = open(os.path.join(inst, 'sf3install.py'), encoding='utf-8').read()
    params = {f: inspect.signature(getattr(banks, f)).parameters.get('template') for f in ('choose_build', 'run_preflight', 'run_builder')}
    check(57, "sf3install install --template ID: the edition the banks are built from (the Definitive, banks.TEMPLATE, without it); the banks step's inputs name it only when it is another, so an install made before keeps its banks",
          '--template' in r.stdout and banks.TEMPLATE == 'definitive' and m.edition({}) == 'definitive' and m.edition({'template': 'base-edition'}) == 'base-edition'
          and 'template' not in s0 and s0 == s1 and s2.get('template') == 'base-edition' and {k: v for k, v in s2.items() if k != 'template'} == s0
          and all(p is not None and p.default == banks.TEMPLATE for p in params.values())
          and 'LAYOUT_DIRS, edition(rec))' in src and 'template=edition(rec))' in src, (r.stdout[-200:], s0, s2, params))
    body = dict(folder=os.path.join(F, 'args'), discs={'S3': os.path.join(F, 'S3.cue')})
    a0, a1 = setup_core.install_args(body, None), setup_core.install_args(dict(body, template='base-edition'), None)
    check(57, "setup_core.install_args: the body's template is --template (pcapp's Install tab); none without it (setup's own window, as before)",
          '--template' not in a0 and a1[a1.index('--template') + 1] == 'base-edition', (a0, a1))

    # setup_core.edition_problem on a synthetic export folder: the template, then a layout record of its banks (by decomp/)
    R = os.path.join(F, 'bundle', 'sf3sync_src')
    tdir = os.path.join(R, 'tools', 'builder', 'catalog', 'templates')
    os.makedirs(tdir)
    open(os.path.join(R, 'tools', 'builder', 'discs.py'), 'w').write('# t57\n')
    json.dump({'id': 'base-edition'}, open(os.path.join(tdir, 'base-edition.json'), 'w', encoding='utf-8'))
    lay = banks.layout_dirs(R)[0]
    keep_root, keep_nb = os.environ.get('SF3SYNC_ROOT'), banks.ALLOW_NORMAL_BUILD
    try:
        os.environ['SF3SYNC_ROOT'], banks.ALLOW_NORMAL_BUILD = R, False
        e = [setup_core.edition_problem('definitive'), setup_core.edition_problem('base-edition'), setup_core.edition_problem('no-such-edition')]
        os.makedirs(lay)
        open(os.path.join(lay, 'layout-base-edition-0123456789ab-abcdefabcdef.json.gz'), 'wb').write(b'')
        e.append(setup_core.edition_problem('base-edition'))
        json.dump({'decomp_sha1': '9' * 40}, open(os.path.join(R, 'sf3pc_bundle.json'), 'w', encoding='utf-8'))
        e.append(setup_core.edition_problem('base-edition'))
    finally:
        banks.ALLOW_NORMAL_BUILD = keep_nb
        if keep_root is None: os.environ.pop('SF3SYNC_ROOT', None)
        else: os.environ['SF3SYNC_ROOT'] = keep_root
    kinds = [x and x[0] for x in e]
    check(57, "setup_core.edition_problem: the Definitive never; another edition needs its template in the export (no_template) and a layout record of its banks for the bundle's decomp/ (no_layout)",
          kinds == [None, 'no_layout', 'no_template', None, 'no_layout'] and lay in e[1][1]['folders'], e)

    # core.launch_reasons: each edition's profiles on each edition's install; pcapp's reason says what to do (the launcher's keeps its key)
    cat = types.SimpleNamespace(items={'definitive': {'kind': 'template', 'name': 'Definitive', 'scenarios': ['S1', 'S2', 'S3', 'PD']},
                                       'enhanced': {'kind': 'template', 'name': 'Enhanced', 'preset_of': 'definitive'},
                                       'base-edition': {'kind': 'template', 'name': 'Base', 'scenarios': ['S1', 'S2', 'S3', 'PD']}})
    keep = dict(L=dict(core.L), installed=core.installed, banks_template=core.banks_template, t=core.t)
    got = {}
    try:
        core.t = lambda k, **kw: (k, kw)
        core.installed = lambda: ['S1', 'S2', 'S3', 'PD']
        for app in (None, 'pcapp'):
            core.L.clear(); core.L.update(install=scratch('t57', 'unit install'))
            if app: core.L['app'] = app
            for bt in ('definitive', 'base-edition'):
                core.banks_template = lambda bt=bt: bt
                got[(app, bt)] = {x: core.launch_reasons({'template': x}, cat) for x in cat.items}
    finally:
        core.L.clear(); core.L.update(keep['L'])
        core.installed, core.banks_template, core.t = keep['installed'], keep['banks_template'], keep['t']
    ek = 'pcapp.msg.edition_not_installed'
    want = {('pcapp', 'definitive'): {'definitive': [], 'enhanced': [], 'base-edition': [(ek, dict(name='Base', banks='Definitive', edition='Base'))]},
            ('pcapp', 'base-edition'): {'base-edition': [], 'definitive': [(ek, dict(name='Definitive', banks='Base', edition='Definitive'))],
                                        'enhanced': [(ek, dict(name='Enhanced', banks='Base', edition='Definitive'))]}}
    check(57, "launch_reasons in pcapp: a Definitive install launches Definitive and Enhanced, not Base; a Base install launches Base, not Definitive or Enhanced; the reason names the edition to install again for",
          all(got[k] == v for k, v in want.items()), {k: got[k] for k in want})
    check(57, "...and the launcher's (no Install tab) keeps its own reason, naming setup", got[(None, 'definitive')]['base-edition'][0][0] == 'launcher.msg.template_not_installed'
          and got[(None, 'base-edition')]['definitive'][0][0] == 'launcher.msg.template_not_installed', got[(None, 'definitive')])

    # pcapp reads no `game` field of config_rows.json (now the Saturn's 0/1 in-game flag): its rows are the pc_only rows' pc_* fields
    pfiles = [os.path.join(inst, 'pcapp', n) for n in os.listdir(os.path.join(inst, 'pcapp')) if n.endswith('.py')]
    pfiles += [os.path.join(inst, 'pcapp', 'static', 'js', n) for n in os.listdir(os.path.join(inst, 'pcapp', 'static', 'js')) if n.endswith('.js')]
    game = [os.path.basename(f) for f in pfiles if re.search(r"""\[\s*['"]game['"]\s*\]|\.get\(\s*['"]game['"]|\b(?:r|row|x)\.game\b""", open(f, encoding='utf-8').read())]
    check(57, "nothing in pcapp reads config_rows.json's `game` (the Saturn's in-game flag, now 0/1)", not game, game)

    one = os.environ.get('SF3PC_TEST_ONEAPP')
    if not one:
        check(57, 'the one app (not checked: SF3PC_TEST_ONEAPP names no builder export)', True)
        return
    # synthetic installs (test data, no disc): a Definitive one and a Base one; the stand-in program lists its switches
    D, Bi, T = (os.path.join(F, x) for x in ('definitive install', 'base install', 'template'))
    for d in (D, Bi, T): t53_install(d)
    rb = record(Bi)
    rb['banks']['template'] = 'base-edition'
    json.dump(rb, open(os.path.join(Bi, 'sf3pc_install.json'), 'w', encoding='utf-8'))
    os.makedirs(os.path.join(F, 'prog'))
    prog, plist = os.path.join(F, 'prog', 'stub.cmd'), os.path.join(F, 'prog', 'list.json')
    stub = '@if "%~1"=="--list-switches" (type "%~dp0list.json" & exit /b 0)\n@echo stub program: %*\n@exit /b 0\n'     # (%~1: the install's path is quoted)
    open(prog, 'w', newline='\r\n').write(stub)
    standin = os.path.join(F, 'sf3install_standin.py')
    open(standin, 'w', encoding='utf-8', newline='\n').write(T53_STANDIN)
    data = os.path.join(F, 'data')
    os.makedirs(data)
    json.dump({'format': 1, 'install': D}, open(os.path.join(data, 'pcapp.json'), 'w', encoding='utf-8'))
    argf = os.path.join(F, 'args.txt')
    env = {k: v for k, v in os.environ.items() if not k.startswith('PYTHON')}
    env.update(APPDATA=os.path.join(F, 'appdata'), SF3PC_INSTALL_POINTER=os.path.join(F, 'no pointer', 'install.json'), SF3PC_PROGRAM=prog,
               SF3PC_T57_STANDIN=standin, SF3PC_T53_ARGS=argf, SF3PC_T53_TEMPLATE=T)
    p = subprocess.Popen([sys.executable, '-I', '-B', os.path.abspath(__file__), '--t53-oneapp', inst, one, data],
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env)
    url, early = None, []
    for _ in range(40):
        ln = p.stdout.readline()
        early.append(ln.rstrip('\n'))
        mm = re.match(r'URL (http://\S+)', ln)
        if mm: url = mm.group(1).rstrip('/'); break
        if not ln: break
    if not url:
        check(57, "the one app's server starts with SF3PC_INSTALLER and a synthetic install", False, ' | '.join(early)[-300:])
        p.kill(); p.wait()
        return
    threading.Thread(target=lambda: [early.append(x.rstrip('\n')) for x in p.stdout], daemon=True).start()

    def http(path, method='GET', body=None, tok=None):
        rq = urllib.request.Request(url + path, method=method, data=json.dumps(body or {}).encode() if method == 'POST' else None)
        if method == 'POST': rq.add_header('Content-Type', 'application/json')
        if tok: rq.add_header('X-SF3-Token', tok)
        try:
            with urllib.request.urlopen(rq, timeout=180) as rr: data_, st = rr.read(), rr.status
        except urllib.error.HTTPError as ex: data_, st = ex.read(), ex.code
        try: return st, json.loads(data_)
        except ValueError: return st, data_

    def wait_job():
        for _ in range(600):
            j = http('/api/job')[1]
            if not isinstance(j, dict) or j.get('status') != 'running': return j
            time.sleep(0.1)
        return None

    def last_args():
        try: return json.loads(open(argf, encoding='utf-8').read().splitlines()[-1])
        except (OSError, ValueError, IndexError): return []
    b = None
    try:
        st, page = http('/')
        mm = re.search(rb'<meta name="sf3-token" content="([^"]+)">', page if isinstance(page, bytes) else b'')
        tok = mm.group(1).decode() if mm else None
        st, s = http('/api/state')
        items = s['catalog']['items']
        has_base = (items.get('base-edition') or {}).get('kind') == 'template'
        eds = [x for x in ('definitive', 'enhanced', 'base-edition') if (items.get(x) or {}).get('kind') == 'template']
        w = http('/api/wording')[1]
        nm = lambda i: items[i].get('name') or i

        def reason(tpl, bt):
            return w[ek].replace('{name}', nm(tpl)).replace('{banks}', nm(bt)).replace('{edition}', nm(items[tpl].get('preset_of') or tpl))

        # pcapp's side of step.launch: the manifest and main.js mount it from launch.js; both Launch buttons run launchFlow, the one
        # place pcapp asks /api/pc/launch
        man = http('/pc/manifest.json')[1]
        mainjs, ljs = (http(u)[1].decode('utf-8') for u in ('/pc/js/main.js', '/pc/js/launch.js'))
        exp = set(re.findall(r'export\s+(?:async\s+)?function\s+(\w+)', ljs))
        alljs = ''.join(open(f, encoding='utf-8').read() for f in pfiles if f.endswith('.js'))
        check(57, "step.launch is served: the manifest's mount (js/launch.js), main.js's point (mountStepLaunch from ./launch.js), which launch.js exports with launchFlow and launchState",
              (man.get('mounts') or {}).get('step.launch') == 'js/launch.js' and "'step.launch': mountStepLaunch" in mainjs
              and re.search(r"import\s*\{[^}]*\bmountStepLaunch\b[^}]*\}\s*from\s*'\./launch\.js'", mainjs) and {'mountStepLaunch', 'launchFlow', 'launchState', 'mountLaunch'} <= exp,
              (man.get('mounts'), sorted(exp)))
        check(57, "one Launch flow: the last step's Launch and step.launch both call launchFlow(ctx); /api/pc/launch is asked in one place of pcapp's page modules",
              ljs.count('onclick: () => launchFlow(ctx)') == 2 and alljs.count("'/api/pc/launch'") == 1, (ljs.count('onclick: () => launchFlow(ctx)'), alljs.count("'/api/pc/launch'")))

        # the program's switch list (every switch of the catalog, a class each): the plan's classes and switch_classes
        names = sorted({x.split('=')[0] for it in items.values() for x in core.item_switches(it) if x} | {'SCENARIO_BANKS'})
        classes = {n: ('New game', 'On load', 'Live')[i % 3] for i, n in enumerate(names)}
        json.dump({'format': 'sf3pc-switches', 'version': 1, 'program': 'stub', 'count': len(names),
                   'switches': [{'name': n, 'default': 0, 'fixed': False, 'class': classes[n]} for n in names]}, open(plist, 'w', encoding='utf-8'))
        open(prog, 'w', newline='\r\n').write(stub + '@rem t57: the list is written\n')       # (pcapp reads a program's list once per file)
        sel = lambda tpl: dict(template=tpl, enabled=list(items[tpl].get('defaults') or []), settings={})
        plan = lambda tpl: http('/api/plan', 'POST', {'selection': sel(tpl), 'platform': 'pc'}, tok)[1]
        # each install's banks hold its edition's items (the plan with the Developer Template box on: setup's plan of the banks)
        http('/api/settings', 'POST', {'show_developer': True}, tok)
        for d, tpl in ((D, 'definitive'), (Bi, 'base-edition')):
            if tpl not in items: continue
            open(os.path.join(d, 'banks', 'switches.txt'), 'w', newline='\n').write('# t57\n' + '\n'.join(sorted(set(plan(tpl).get('switches') or []) | {'SCENARIO_BANKS'})) + '\n')
        http('/api/settings', 'POST', {'show_developer': False}, tok)
        pd = plan('definitive')
        cl = pd.get('classes') or {}
        order = ('New game', 'On load', 'Live')
        strict = {}
        for i in cl.get('items') or {}:
            ks = [order.index(classes[x]) for x in core.item_switches(items.get(i) or {}) if x in classes]
            strict[i] = order[min(ks)] if ks else None
        cfg = http('/static/js/build/config.js')[1]
        check(57, "the PC plan's classes (CONTRACT.md 4): switches = the program's classes by name, items = each item's strictest, free = On load and Live; switch_classes (the name the page's Config reads%s) the same map"
              % ('' if b'switch_classes' in (cfg if isinstance(cfg, bytes) else b'') else '; this page reads neither'),
              cl.get('switches') == classes and cl.get('items') and cl['items'] == strict and cl.get('free') == ['On load', 'Live'] and pd.get('switch_classes') == classes,
              (str(cl)[:200], pd.get('switch_classes') == classes))

        # each edition on each install: the plan's Launch, and /api/pc/launch itself
        def launches(where):
            out = {}
            for tpl in eds:
                pl = plan(tpl)
                stl, lr = http('/api/pc/launch', 'POST', {'selection': sel(tpl)}, tok)
                jd = (wait_job() or {}).get('status') if lr.get('ok') else None
                out[tpl] = (pl['launch']['ok'], pl['reasons'], stl, lr.get('ok') and jd == 'done', lr.get('reasons'))
            return out
        onD = launches(D)
        ok_d = onD['definitive'][0] and onD['definitive'][3] and all(reason(x, 'definitive') not in onD[x][1] for x in eds if x != 'base-edition')
        if 'enhanced' in onD: ok_d = ok_d and onD['enhanced'][0] and onD['enhanced'][3]
        if has_base: ok_d = ok_d and onD['base-edition'][0] is False and onD['base-edition'][3] is False and reason('base-edition', 'definitive') in onD['base-edition'][1] \
            and onD['base-edition'][4] and reason('base-edition', 'definitive') in onD['base-edition'][4]
        check(57, "a synthetic Definitive install: the Definitive%s profiles' plans allow Launch and Launch runs%s"
              % (' and Enhanced' if 'enhanced' in onD else '', '; a Base profile is refused (the plan and /api/pc/launch), with pcapp\'s reason' if has_base else ''), ok_d,
              {k: (v[0], v[3], [x for x in v[1] if 'install' in x.lower()][:2]) for k, v in onD.items()})
        if has_base:
            st, so = http('/api/pc/open-install', 'POST', {'folder': Bi}, tok)
            onB = launches(Bi)
            ok_b = st == 200 and onB['base-edition'][0] and onB['base-edition'][3] and all(
                onB[x][0] is False and onB[x][3] is False and reason(x, 'base-edition') in onB[x][1] for x in eds if x != 'base-edition')
            check(57, "a synthetic Base install: the Base profile (its defaults; the template hides no step: skip_steps %s) plans and launches; Definitive%s refused, each with the reason naming the Definitive Edition"
                  % (items['base-edition'].get('skip_steps'), ' and Enhanced' if 'enhanced' in onB else ''),
                  ok_b and not items['base-edition'].get('skip_steps'), {k: (v[0], v[3], v[1][:1]) for k, v in onB.items()})
            http('/api/pc/open-install', 'POST', {'folder': D}, tok)
        else:
            check(57, 'Base on PC (not checked: this export has no base-edition template)', True)

        # the page itself in a browser: step.launch, launchFlow, Base on a Definitive install, the Install tab
        exe = t57_browser()
        if not exe:
            check(57, 'the page in a browser (not checked: no Brave, Chrome or Edge found; SF3PC_TEST_BROWSER names one)', True)
        else:
            b = Cdp(exe, os.path.join(F, 'browser'))
            t57_page(b, url, w, items, has_base, reason, http)
            b.close()
            b = None

        # the Install tab's request: the edition of the cards' template (a preset's base); refused at once when setup can't make its banks
        e1, e2 = http('/api/pc/edition?template=' + ('enhanced' if 'enhanced' in items else 'definitive'))[1], http('/api/pc/edition?template=no-such-template')
        check(57, "/api/pc/edition: a preset gives its base (Enhanced: the Definitive), which this setup can make; not a template: 400",
              {k: e1.get(k) for k in ('template', 'name', 'problem')} == {'template': 'definitive', 'name': nm('definitive'), 'problem': ''}
              and e2[0] == 400, (e1, e2))
        # the Install tab's suggested portable folder follows the edition (11 Dec 2026, the lead's R1 check: Base chosen, 'Definitive' suggested)
        eb0 = http('/api/pc/edition?template=base-edition')[1] if has_base else None
        check(57, "/api/pc/edition: a portable install's suggested folder is named after the edition (%s)" % ', '.join(
                  os.path.basename(x['portable']) for x in (e1, eb0) if x),
              os.path.basename(e1.get('portable') or '') == 'Shining Force III ' + nm('definitive')
              and (not has_base or os.path.basename(eb0.get('portable') or '') == 'Shining Force III ' + nm('base-edition')), (e1, eb0))
        cue = {s: os.path.join(F, 'discs', s + '.cue') for s in ('S1', 'S2', 'S3')}
        st1, r1 = http('/api/pc/install', 'POST', {'folder': os.path.join(F, 'new one'), 'kind': 'portable', 'discs': {'S3': cue['S3']},
                                                   'template': 'base-edition' if has_base else 'definitive'}, tok)
        wait_job()
        a1 = last_args()
        st2, r2 = http('/api/pc/install', 'POST', {'folder': os.path.join(F, 'new two'), 'kind': 'portable', 'discs': cue,
                                                   'template': 'enhanced' if 'enhanced' in items else 'definitive'}, tok)
        wait_job()
        a2 = last_args()
        st4, r4 = http('/api/pc/install', 'POST', {'folder': os.path.join(F, 'new four'), 'kind': 'portable', 'discs': cue, 'template': 'no-such-template'}, tok)
        tv = lambda a: a[a.index('--template') + 1] if '--template' in a else None
        check(57, "/api/pc/install: sf3install install gets --template, the edition of the cards' template (%s; %s, with the banks: definitive); not a template: 400"
              % ('Base alone: base-edition' if has_base else 'Definitive alone', 'Enhanced' if 'enhanced' in items else 'Definitive'),
              st1 == 200 and tv(a1) == ('base-edition' if has_base else 'definitive') and '--pipeline' not in a1
              and st2 == 200 and tv(a2) == 'definitive' and '--pipeline' in a2 and st4 == 400, (st1, a1, st2, a2, st4, r4))
        if has_base:
            eb = http('/api/pc/edition?template=base-edition')[1]
            n0 = len(open(argf, encoding='utf-8').read().splitlines())
            st3, r3 = http('/api/pc/install', 'POST', {'folder': os.path.join(F, 'new three'), 'kind': 'portable', 'discs': cue, 'template': 'base-edition'}, tok)
            if st3 == 200: wait_job()
            n1 = len(open(argf, encoding='utf-8').read().splitlines())
            check(57, "a Base install with Scenarios 1-3 (its banks) from this setup: %s" % ('refused at once (409), with /api/pc/edition\'s reason, nothing run: ' + eb['problem'][:90]
                                                                                           if eb.get('problem') else 'started with --template base-edition'),
                  (st3 == 409 and r3.get('error') == eb['problem'] and n1 == n0) if eb.get('problem') else (st3 == 200 and tv(last_args()) == 'base-edition'), (st3, r3, eb))
        st, q = http('/api/pc/quit', 'POST', {}, tok)
        try: p.wait(timeout=30); ended = True
        except subprocess.TimeoutExpired: ended = False
        check(57, "the one app's server ends (/api/pc/quit)", st == 200 and ended, f'{st} {ended}')
    finally:
        if b: b.close()
        if p.poll() is None: p.kill(); p.wait()


# ---- (fd1, 11 Dec 2026) the front door: the bundle's exe and .cmd start the one app (front.py), not setup's own window ------
# the bundle's sf3install.py for a synthetic install: run as a program, finding 53's stand-in (sf3install_t53.py beside it); imported
# (pcapp's setup_core.installed_folder reads where the install pointer is), pointer_path as sf3install.py has it
T58_STANDIN = '''"""a stand-in for the bundle's sf3install.py (finding 58, a synthetic install): run as a program it runs finding 53's
stand-in (sf3install_t53.py beside it); imported, it has pointer_path only"""
import os, sys, runpy
def pointer_path(arg=None):
    if arg: return os.path.abspath(arg)
    if os.environ.get('SF3PC_INSTALL_POINTER'): return os.path.abspath(os.environ['SF3PC_INSTALL_POINTER'])
    return os.path.join(os.environ.get('APPDATA') or os.path.expanduser('~'), 'SF3Sync', 'SF3PC', 'install.json')
if __name__ == '__main__':
    runpy.run_path(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'sf3install_t53.py'), run_name='__main__')
'''
T58_REC = "import sys\nopen(sys.argv[1], 'a', encoding='utf-8').write(sys.argv[2] + chr(10))\n"     # (BROWSER's stand-in: the address it was asked to open)
# a builder server.py with the decomp's pgm5 options (the front door reads them from its source), which prints what it was given
T58_STUB_SERVER = '''"""a stand-in builder server (finding 58): its options as the decomp's pgm5 server names them"""
import sys, json
OPTIONS = ('--port', '--no-browser', '--open', '--platform', '--idle-exit')
print('STUB ARGV ' + json.dumps(sys.argv[1:]), flush=True)
'''
T58_STUB_PATHS = '''"""a stand-in for the builder's app_paths (finding 58): the settings file, save_settings merging keys"""
import os, json
DATA_DIR = os.environ['SF3SYNC_BUILDER_DATA']
SETTINGS_FILE = os.path.join(DATA_DIR, 'settings.json')
def save_settings(changes):
    try: s = json.load(open(SETTINGS_FILE, encoding='utf-8'))
    except (OSError, ValueError): s = {}
    s.update(changes)
    os.makedirs(DATA_DIR, exist_ok=True)
    json.dump(s, open(SETTINGS_FILE, 'w', encoding='utf-8'))
    return s
'''


def free_port():
    import socket
    with socket.socket() as k:
        k.bind(('127.0.0.1', 0))
        return k.getsockname()[1]


def t58_bundle(inst, one, F):
    """a bundle of this installer and the export ONE as release.py makes it (bundle.py build --whole-export; the trace: the
    release's own when it is on this machine, with a log naming every file of this installer), with the Python the release
    uses (release.py EMBED) when it is here, else this test's own Python (finding 51's way). -> (bundle, how, bundle.py's output)"""
    sys.path.insert(0, inst)
    try: import release
    finally: sys.path.remove(inst)
    tr, out = os.path.join(F, 'trace'), os.path.join(F, 'SF3PC-setup')
    real = os.path.isdir(release.EMBED) and os.path.isdir(release.TRACE)
    if real: shutil.copytree(release.TRACE, tr)
    else: os.makedirs(tr)
    emb = release.EMBED if real else os.path.join(F, 'embed')
    if not real:
        os.makedirs(emb)
        open(os.path.join(emb, 'LICENSE.txt'), 'w').write('stand-in licence\n')
        open(os.path.join(emb, 'python.exe'), 'wb').close()
    with open(os.path.join(tr, 'zz_t58_installer.txt'), 'w', encoding='utf-8') as f:
        for dp, dn, fn in os.walk(inst):
            dn[:] = [d for d in dn if d not in ('__pycache__', 'tests')]
            for n in fn:
                if not n.endswith('.pyc'): f.write('O\t' + os.path.join(dp, n) + '\n')
    r = subprocess.run([sys.executable, '-I', '-B', os.path.join(inst, 'bundle.py'), 'build', out, '--embed', emb, '--export', one, '--trace', tr,
                        '--whole-export'], capture_output=True, text=True, errors='replace')
    if r.returncode == 0 and not real:          # (this test's Python, its stdlib named by a ._pth: finding 51's way)
        py = os.path.join(out, 'python')
        shutil.rmtree(py); os.makedirs(py)
        base, v = sys.base_prefix, f'{sys.version_info[0]}{sys.version_info[1]}'
        for n in os.listdir(base):
            if n.lower() == 'python.exe' or (n.lower().endswith('.dll') and n.lower().startswith(('python', 'vcruntime'))):
                shutil.copyfile(os.path.join(base, n), os.path.join(py, n))
        with open(os.path.join(py, f'python{v}._pth'), 'w') as f:
            f.write(''.join(p + '\n' for p in (os.path.join(base, f'python{v}.zip'), os.path.join(base, 'DLLs'), os.path.join(base, 'Lib'), base,
                                               os.path.join(out, 'installer')) if os.path.exists(p)))
    return out, ('the release\'s embeddable Python and trace' if real else 'this test\'s own Python (no release Python here)'), (r.stdout + r.stderr)[-400:]


def t58_front_door(inst):
    """the front door (fd1, 11 Dec 2026): the bundle's sf3pc-launcher.exe and sf3pc-setup.cmd start the one app (installer/front.py: the builder's server with pcapp attached), whose first screen is the edition cards with PC preselected; the Install tab and the install API in that app; after an install the same exe opens the app ready to Launch when the saved platform is PC, and the home on Saturn when it is Saturn; a newer builder's --platform and --idle-exit; another setup's app on the port gives way; release.py's smoke installs through the app"""
    import re, urllib.request, urllib.error
    inst = os.path.abspath(inst)
    one = os.environ.get('SF3PC_TEST_ONEAPP')
    if not one or not os.path.isfile(os.path.join(one, 'tools', 'builder', 'server.py')):
        check(58, 'the front door (not checked: SF3PC_TEST_ONEAPP names no builder export)', True)
        return
    srv = open(os.path.join(one, 'tools', 'builder', 'server.py'), encoding='utf-8').read()
    if "'--open'" not in srv:
        check(58, "the front door (not checked: SF3PC_TEST_ONEAPP's server has no --open, the decomp's c4854df3)", True)
        return
    # the export's own server options (front.py passes only those): c4854df3 has --open; the decomp's pgm5 (3fd72625) --platform
    # and --idle-exit too. The first start's preselection is --platform pc with pgm5, a write of the builder's settings before it.
    pgm5 = all(f"'{o}'" in srv for o in ('--platform', '--idle-exit'))
    xfirst, xsaved = (' --platform pc --idle-exit 15', ' --idle-exit 15') if pgm5 else ('', '')
    opts_line = 'server options: --idle-exit --open --platform\n' if pgm5 else 'server options: --open\n'
    pre_line = 'saved platform: none yet: PC preselected (--platform pc)' if pgm5 else "saved platform: none yet: PC preselected (the builder's settings: it has no --platform)"
    F = fresh('t58')
    os.makedirs(F)
    out, how, blog = t58_bundle(inst, one, F)
    exe, cmd = os.path.join(out, 'sf3pc-launcher.exe'), os.path.join(out, 'sf3pc-setup.cmd')
    cmd_text = open(cmd, encoding='utf-8', errors='replace').read() if os.path.isfile(cmd) else ''
    name = os.path.basename(os.path.abspath(one))
    check(58, f'the bundle ({how}): sf3pc-setup.cmd and sf3pc-launcher.exe start installer\\front.py with SF3SYNC_ROOT = its export, never setup\'s own window (gui\\server.py)',
          os.path.isfile(exe) and os.path.isfile(os.path.join(out, 'installer', 'front.py')) and '"%~dp0installer\\front.py" %*' in cmd_text
          and f'sf3sync_src\\{name}"' in cmd_text and 'gui\\server.py' not in cmd_text and os.path.isfile(os.path.join(out, 'sf3sync_src', name, 'tools', 'builder', 'server.py')),
          cmd_text[-300:] + ' ' + blog)
    if not os.path.isfile(exe): return
    # the synthetic install: the bundle's sf3install.py is a stand-in (T58_STANDIN, finding 53's), its template a launcher install
    T = os.path.join(F, 'template')
    t53_install(T)
    open(os.path.join(out, 'installer', 'sf3install_t53.py'), 'w', encoding='utf-8', newline='\n').write(T53_STANDIN)
    open(os.path.join(out, 'installer', 'sf3install.py'), 'w', encoding='utf-8', newline='\n').write(T58_STANDIN)
    os.makedirs(os.path.join(F, 'prog'))
    prog = os.path.join(F, 'prog', 'stub.cmd')
    open(prog, 'w', newline='\r\n').write('@echo stub program: %*\n@exit /b 0\n')
    rec, recpy, argf = os.path.join(F, 'opened.txt'), os.path.join(F, 'rec.py'), os.path.join(F, 'args.txt')
    open(recpy, 'w', encoding='utf-8').write(T58_REC)
    appdata = os.path.join(F, 'appdata')
    data = os.path.join(appdata, 'SF3Sync', 'SF3PC', 'builder')
    env = {k: v for k, v in os.environ.items() if not k.startswith(('PYTHON', 'SF3'))}
    env.update(APPDATA=appdata, LOCALAPPDATA=os.path.join(F, 'localappdata'), SF3PC_LAUNCHER_QUIET='1', SF3PC_PROGRAM=prog,
               BROWSER=f'"{sys.executable}" -I -B "{recpy}" "{rec}" %s &', SF3PC_T53_TEMPLATE=T, SF3PC_T53_ARGS=argf)
    for d in ('appdata', 'localappdata'): os.makedirs(os.path.join(F, d), exist_ok=True)

    def opened(n, secs=60):
        """the Nth address the builder's start opened (http://localhost:PORT#... is the browser's http://localhost:PORT/#...)"""
        for _ in range(secs * 10):
            got = open(rec, encoding='utf-8').read().split() if os.path.isfile(rec) else []
            if len(got) >= n: return re.sub(r'^(http://[^/#]+)#', r'\1/#', got[n - 1])
            time.sleep(0.1)
        return None

    def call(port, path, method='GET', tok=None, body=None, timeout=60):
        rq = urllib.request.Request(f'http://127.0.0.1:{port}{path}', method=method, data=json.dumps(body or {}).encode() if method == 'POST' else None)
        if method == 'POST': rq.add_header('Content-Type', 'application/json')
        if tok: rq.add_header('X-SF3-Token', tok)
        try:
            with urllib.request.urlopen(rq, timeout=timeout) as r: st, b = r.status, r.read()
        except urllib.error.HTTPError as ex: st, b = ex.code, ex.read()
        except OSError: return 0, None
        try: return st, json.loads(b)
        except ValueError: return st, b

    def up(port, secs=60):
        for _ in range(secs * 10):
            st, page = call(port, '/', timeout=5)
            if st == 200: return re.search(rb'<meta name="sf3-token" content="([^"]+)">', page).group(1).decode()
            time.sleep(0.1)
        return None

    def quit_(port, p, tok):
        st, _ = call(port, '/api/pc/quit', 'POST', tok)
        try: return st, p.wait(timeout=60)
        except subprocess.TimeoutExpired: return st, None

    def log_text():
        f = os.path.join(out, 'logs', 'launcher.log')
        return open(f, encoding='mbcs', errors='replace').read() if os.path.isfile(f) else ''

    # (a) the .cmd: what it would start (--dry-run), then a whole start and its end
    r = subprocess.run([cmd, '--dry-run'], capture_output=True, text=True, errors='replace', env=env, cwd=F, timeout=120)
    o = r.stdout
    check(58, "(a) sf3pc-setup.cmd --dry-run: SF3SYNC_ROOT the bundle's export, SF3PC_INSTALLER its installer folder, the builder's data folder per user (APPDATA\\SF3Sync\\SF3PC\\builder), no install yet: the page #build/link",
          r.returncode == 0 and f'SF3SYNC_ROOT={os.path.join(out, "sf3sync_src", name)}' in o and f'SF3PC_INSTALLER={os.path.join(out, "installer")}' in o
          and f'SF3SYNC_BUILDER_DATA={data}' in o and 'page: #build/link' in o and 'install: none yet' in o, (r.returncode, o[-500:], r.stderr[-300:]))
    sf = os.path.join(data, 'settings.json')
    check(58, "(a) ...no saved platform yet: the dry run says PC is preselected (%s) and writes nothing" % ('--platform pc: this server has --platform and --idle-exit' if pgm5 else "through the builder's settings: this server has --open only"),
          opts_line in o and pre_line in o and not os.path.exists(data), o[-500:])
    # the server options a newer builder has (the decomp's pgm5: --platform for one start, --idle-exit): a stub server.py
    S = os.path.join(F, 'stub root')
    os.makedirs(os.path.join(S, 'tools', 'builder'))
    open(os.path.join(S, 'tools', 'builder', 'server.py'), 'w', encoding='utf-8').write(T58_STUB_SERVER)
    open(os.path.join(S, 'tools', 'builder', 'app_paths.py'), 'w', encoding='utf-8').write(T58_STUB_PATHS)
    sdata = os.path.join(F, 'stub data')
    def stub(*extra):
        r = subprocess.run([sys.executable, '-I', '-B', os.path.join(out, 'installer', 'front.py'), '--port', str(free_port()), '--no-browser', *extra],
                           capture_output=True, text=True, errors='replace', env=dict(env, SF3SYNC_ROOT=S, SF3SYNC_BUILDER_DATA=sdata), cwd=F, timeout=120)
        m = re.search(r'^STUB ARGV (.*)$', r.stdout, re.M)
        return (json.loads(m.group(1)) if m else None), r.stdout + r.stderr
    def opt(argv, k):
        return [argv[i + 1] for i, x in enumerate(argv or []) if x == k]
    a1, o1 = stub()
    w1 = os.path.exists(os.path.join(sdata, 'settings.json'))
    os.makedirs(sdata, exist_ok=True)
    json.dump({'platform': 'saturn'}, open(os.path.join(sdata, 'settings.json'), 'w', encoding='utf-8'))
    a2, o2 = stub('--idle-exit', '5')
    sp = json.load(open(os.path.join(sdata, 'settings.json'), encoding='utf-8')).get('platform')
    check(58, "a builder with --platform and --idle-exit (a stub server.py naming them): the first start preselects PC with --platform pc (that start only, settings.json not written) and always passes --idle-exit 15",
          a1 is not None and opt(a1, '--platform') == ['pc'] and opt(a1, '--idle-exit') == ['15'] and opt(a1, '--open') == ['#build/link'] and not w1
          and 'server options: --idle-exit --open --platform' in o1, (a1, w1, o1[-400:]))
    check(58, "...with a saved platform (Saturn) no --platform: the saved choice stays; the caller's own --idle-exit 5 is the only one",
          a2 is not None and opt(a2, '--platform') == [] and opt(a2, '--idle-exit') == ['5'] and opt(a2, '--open') == ['#build/link'] and sp == 'saturn', (a2, sp, o2[-400:]))
    port = free_port()
    p = subprocess.Popen([cmd, '--port', str(port), '--no-browser'], env=env, cwd=F, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors='replace')
    tok = up(port)
    st, s = call(port, '/api/state')
    pc = ((s or {}).get('platforms') or {}).get('pc') if st == 200 else {}
    q = quit_(port, p, tok) if tok else (0, None)
    text = p.stdout.read() if p.stdout and q[1] is not None else ''
    if p.poll() is None: subprocess.run(['taskkill', '/PID', str(p.pid), '/T', '/F'], capture_output=True)
    sj = json.load(open(sf, encoding='utf-8')) if os.path.isfile(sf) else {}
    check(58, "(a) sf3pc-setup.cmd starts the builder's own server with pcapp attached (platforms.pc available, nothing installed), its data folder the per-user one; Quit ends it with exit 0",
          bool(tok) and (pc or {}).get('available') is True and pc.get('installed') is False and (s.get('data_dir') or '') == data and q == (200, 0)
          and 'server: ' + os.path.join(out, 'sf3sync_src', name, 'tools', 'builder', 'server.py') in text, (tok, str(pc)[:200], (s or {}).get('data_dir'), q, text[-400:]))
    srvline = text.split('front door: server: ')[-1].split('\n')[0]
    if pgm5:
        check(58, "(a) the first start (no saved platform): PC preselected with --platform pc (the server's start_platform), --idle-exit 15; the builder's settings not written",
              'platform' not in sj and srvline.endswith(f'--port {port} --open #build/link --platform pc --idle-exit 15 --no-browser') and (s or {}).get('start_platform') == 'pc'
              and 'preselected in the builder' not in text, (sj, srvline, (s or {}).get('start_platform'), text[-400:]))
    else:
        check(58, "(a) the first start (no saved platform): PC preselected, written to the builder's settings as its `platform` (this server has no --platform); no --platform or --idle-exit passed to it",
              sj.get('platform') == 'pc' and "no saved platform yet: PC preselected in the builder's settings" in text
              and srvline.endswith(f'--port {port} --open #build/link --no-browser'), (sj.get('platform'), srvline, text[-400:]))
    # (a) the exe, as the owner starts it (a double click: no arguments but the test's own port): the builder's own start opens the page
    port = free_port()
    p = subprocess.Popen([exe, '--port', str(port)], env=env, cwd=F)
    b, p2, p4 = None, None, None
    shots = os.environ.get('SF3PC_T58_SHOTS')          # (a folder: the pictures of the first screen, the Install tab and the two reopenings)
    def shot(n):
        if b and shots:
            os.makedirs(shots, exist_ok=True)
            b.shot(os.path.join(shots, n))
    try:
        u1 = opened(1)
        tok = up(port)
        lg = log_text()
        check(58, "(a) sf3pc-launcher.exe starts the one app: the builder's server.py with --open #build/link (saved platform PC, no install), the app window opened at http://localhost:PORT/#build/link (the builder's own start, Python's webbrowser: BROWSER)",
              u1 == f'http://localhost:{port}/#build/link' and bool(tok) and f'--port {port} --open #build/link{xfirst if pgm5 else ""}\n' in lg
              and 'front door: install: none yet' in lg and ('front door: ' + pre_line if pgm5 else 'front door: saved platform: pc') in lg, (u1, tok, lg[-500:]))
        br = t57_browser()
        if br:
            b = Cdp(br, os.path.join(F, 'browser profile'), 1280, 860)
            b.goto(u1)
            ok = b.wait(T57_ED_JS, 60)
            time.sleep(1.0)
            first = b.js('''(() => ({hash: location.hash, step: document.querySelector('.wiz-step[aria-current=step]') && document.querySelector('.wiz-step[aria-current=step]').dataset.step,
              saturn: [...document.querySelectorAll('.tpl-sec[data-platform=saturn] .tile')].map(x => x.dataset.k),
              pc: [...document.querySelectorAll('.tpl-sec[data-platform=pc] .tile')].map(x => x.dataset.k), body: document.body.className}))()''') or {}
            plat = b.js("(async () => { const { store } = await import('/static/js/store.js'); return store.platform; })()")
            check(58, "(b) the first screen is the builder's home: the Link step's edition cards, a Saturn section (Base, Definitive, Enhanced) and a PC section (its Definitive card), pcapp attached; PC preselected",
                  bool(ok) and first.get('hash') == '#build/link' and first.get('step') == 'link'
                  and {'t:saturn:definitive', 't:saturn:enhanced'} <= set(first.get('saturn') or []) and 't:pc:definitive' in (first.get('pc') or [])
                  and 'pc-available' in (first.get('body') or '') and plat == 'pc', (first, plat))
            shot('1_first_screen.png')
            # (c) PC Definitive, Next: Config; Install is the wizard's fifth step (pcapp's tab.install), its old address #install opens it
            b.js("document.querySelector('[data-k=\"t:pc:definitive\"]').click()")
            b.wait("(async () => { const { store } = await import('/static/js/store.js'); return store.platform === 'pc'; })()", 20)
            time.sleep(0.5)
            b.js("document.querySelector('.wiz-foot-right .btn-primary').click()")
            nxt = b.wait("location.hash === '#build/config' && location.hash", 30)
            b.js("location.hash = '#install'")
            got = b.wait("location.hash === '#build/install' && !!document.querySelector('[data-mp=\"tab.install\"] [data-pc=install]') && location.hash", 30)
            steps = b.js("[...document.querySelectorAll('.wiz-steps li')].filter(x => !x.hidden).map(x => x.dataset.step)")
            check(58, "(c) the PC card's Next goes on to Config (nothing installed); Install is the fifth step, drawn by pcapp (tab.install: the Install button), and #install opens it",
                  nxt == '#build/config' and got == '#build/install' and steps == ['link', 'config', 'review', 'build', 'install'], (nxt, got, steps))
            time.sleep(1.0)
            shot('2_install_tab.png')
        else:
            check(58, '(b), (c) the page (not checked: no Brave, Chrome or Edge here; SF3PC_TEST_BROWSER)', True)
        # (c) the install through the app's own call (synthetic: the stand-in copies the template install)
        folder = os.path.join(F, 'Shining Force III Definitive Edition')
        st, r = call(port, '/api/pc/install', 'POST', tok, {'folder': folder, 'kind': 'portable', 'discs': {'S3': os.path.join(F, 'S3.cue')},
                                                         'template': 'definitive', 'shortcuts': []})
        j = {}
        for _ in range(600):
            _, j = call(port, '/api/job')
            if isinstance(j, dict) and j.get('status') != 'running': break
            time.sleep(0.1)
        args = [json.loads(x) for x in open(argf, encoding='utf-8')] if os.path.isfile(argf) else []
        a1 = next((x for x in args if x[:1] == ['install']), [])
        st2, s2 = call(port, '/api/pc/state')
        pj = json.load(open(os.path.join(data, 'pcapp.json'), encoding='utf-8')) if os.path.isfile(os.path.join(data, 'pcapp.json')) else {}
        check(58, "(c) the install API in that app (synthetic): /api/pc/install runs the bundle's sf3install install FOLDER --portable --template definitive as the app's job; it ends done, the app's install and pcapp.json's",
              st == 200 and j.get('status') == 'done' and (j.get('result') or {}).get('install') == folder and a1[1:2] == [folder] and '--portable' in a1
              and a1[a1.index('--template') + 1:][:1] == ['definitive'] and (s2.get('install') or {}).get('folder') == folder and pj.get('install') == folder,
              (st, str(r)[:200], j.get('status'), a1, pj))
        def leave():
            """the browser off the page before its app quits: a page left open would save its own platform to the next start's app"""
            if b:
                b.goto('about:blank')
                time.sleep(0.5)
        leave()
        q = quit_(port, p, tok)
        check(58, '(c) Quit ends the app and the exe with exit 0', q == (200, 0), q)

        def saved_as(platform):
            sj = json.load(open(sf, encoding='utf-8')) if os.path.isfile(sf) else {}
            json.dump(dict(sj, platform=platform), open(sf, 'w', encoding='utf-8'))

        def page_now():
            return b.js('''(async () => { const { store } = await import('/static/js/store.js'); const l = document.querySelector('[data-mp="build.launch"] [data-pc=launch]');
              return {hash: location.hash, platform: store.platform, launch: l ? l.textContent.trim() : null, installed: store.pcInstalled(),
                step: document.querySelector('.wiz-step[aria-current=step]') && document.querySelector('.wiz-step[aria-current=step]').dataset.step}; })()''') or {}
        # (d) an install, the saved platform Saturn (the player's last choice): the same exe opens on Saturn at the home, and keeps it
        saved_as('saturn')
        p2 = subprocess.Popen([exe, '--port', str(port)], env=env, cwd=F)
        u2 = opened(2)
        tok = up(port)
        lg = log_text().split('--- sf3pc-launcher')[-1]
        sj = json.load(open(sf, encoding='utf-8')) if os.path.isfile(sf) else {}
        check(58, "(d) an install and the saved platform Saturn: the same exe opens the home (#build/link), the saved platform kept (Saturn)",
              u2 == f'http://localhost:{port}/#build/link' and f'front door: install: {folder}; page: #build/link' in lg and 'front door: saved platform: saturn' in lg
              and sj.get('platform') == 'saturn' and 'preselected' not in lg and f'--port {port} --open #build/link{xsaved}\n' in lg, (u2, sj.get('platform'), lg[-600:]))
        if b:
            b.goto(u2)
            b.wait(T57_ED_JS, 60)
            time.sleep(1.5)
            pg = page_now()
            check(58, "(d) ...and the page is on Saturn at the Link step", pg.get('hash') == '#build/link' and pg.get('platform') == 'saturn' and pg.get('step') == 'link', pg)
            shot('3_saved_saturn_home.png')
        leave()
        q = quit_(port, p2, tok)
        # (d) an install, the saved platform PC: the same exe opens the app ready to Launch
        saved_as('pc')
        p4 = subprocess.Popen([exe, '--port', str(port)], env=env, cwd=F)
        u3 = opened(3)
        tok = up(port)
        lg = log_text().split('--- sf3pc-launcher')[-1]
        check(58, "(d) an install and the saved platform PC: the same exe opens the app at #build/build (the Launch step); Quit ended the Saturn start with 0",
              q == (200, 0) and u3 == f'http://localhost:{port}/#build/build' and f'front door: install: {folder}; page: #build/build' in lg
              and 'front door: saved platform: pc' in lg and f'--port {port} --open #build/build{xsaved}\n' in lg, (q, u3, lg[-600:]))
        if b:
            b.goto(u3)
            b.wait(T57_ED_JS, 60)
            b.wait("!!document.querySelector('[data-mp=\"build.launch\"] [data-pc=launch]')", 60)
            time.sleep(1.5)
            ready = page_now()
            check(58, "(d) the page opened there is on PC at the Build step, with pcapp's Launch in place of Build (build.launch) for the install",
                  ready.get('hash') == '#build/build' and ready.get('platform') == 'pc' and ready.get('step') == 'build' and ready.get('installed') is True
                  and bool(ready.get('launch')), ready)
            shot('4_saved_pc_launch.png')
        # an install and no saved platform (an install made at the first start: with --platform nothing is saved): PC is
        # preselected, so the start opens ready to Launch (the .cmd's dry run: nothing starts, nothing is written)
        sj = json.load(open(sf, encoding='utf-8')) if os.path.isfile(sf) else {}
        sj.pop('platform', None)
        json.dump(sj, open(sf, 'w', encoding='utf-8'))
        r = subprocess.run([cmd, '--dry-run'], capture_output=True, text=True, errors='replace', env=env, cwd=F, timeout=120)
        sj2 = json.load(open(sf, encoding='utf-8')) if os.path.isfile(sf) else {}
        check(58, "an install and no saved platform: PC is preselected and the start opens ready to Launch (#build/build); the dry run writes nothing",
              r.returncode == 0 and pre_line in r.stdout and f'install: {folder}; page: #build/build' in r.stdout and 'platform' not in sj2, (r.stdout[-400:], sj2.get('platform')))
        # another setup folder's front door on this port (this checkout's front.py, with this test's Python): the bundle's app,
        # idle, is asked to quit, and the new one takes the port
        e3 = dict(env, SF3SYNC_ROOT=one)
        p3 = subprocess.Popen([sys.executable, '-I', '-B', os.path.join(inst, 'front.py'), '--port', str(port), '--no-browser'], env=e3, cwd=F,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors='replace')
        try:
            ended = p4.wait(timeout=60)
        except subprocess.TimeoutExpired:
            ended = None
        tok3, s3 = None, {}
        for _ in range(600):
            st3, s3 = call(port, '/api/pc/state', timeout=5)
            if st3 == 200 and ((s3 or {}).get('data') or {}).get('installer') == inst: break
            time.sleep(0.1)
        tok3 = up(port)
        q3 = quit_(port, p3, tok3) if tok3 else (0, None)
        t3 = p3.stdout.read() if q3[1] is not None else ''
        check(58, "another setup folder's front door on the port: the running app (idle) is asked to quit (its exe ends 0) and the new one serves there (/api/pc/state data.installer)",
              ended == 0 and ((s3 or {}).get('data') or {}).get('installer') == inst and 'it quit' in t3 and q3 == (200, 0), (ended, ((s3 or {}).get('data') or {}).get('installer'), q3, t3[-400:]))
        if p3.poll() is None: subprocess.run(['taskkill', '/PID', str(p3.pid), '/T', '/F'], capture_output=True)
    finally:
        if b: b.close()
        for x in (p, p2, p4):
            if x and x.poll() is None: subprocess.run(['taskkill', '/PID', str(x.pid), '/T', '/F'], capture_output=True)
    # (e) release.py's smoke, its install through the app (app_install: the exe, /api/pc/install, /api/job, /api/pc/quit), synthetic
    sys.path.insert(0, inst)
    try: import release
    finally: sys.path.remove(inst)
    work = os.path.join(F, 'smoke')
    os.makedirs(work)
    keep = {k: os.environ.get(k) for k in ('SF3PC_T53_TEMPLATE', 'SF3PC_T53_ARGS')}
    os.environ.update(SF3PC_T53_TEMPLATE=T, SF3PC_T53_ARGS=argf)
    try:
        folder2 = os.path.join(work, 'install')
        ok, facts = release.app_install(out, work, folder2, {'S3': (os.path.join(F, 'S3.cue'), None)}, None, 'definitive', log=lambda *a: None)
    finally:
        for k, v in keep.items():
            if v is None: os.environ.pop(k, None)
            else: os.environ[k] = v
    a2 = [json.loads(x) for x in open(argf, encoding='utf-8')][-1]
    check(58, "(e) release.py's smoke installs through the app: the exe with no window, pcapp's /api/pc/install, the job done, the app's install, Quit with exit 0, the app's log kept",
          ok and facts.get('status') == 'done' and facts.get('install') == folder2 and facts.get('exe_exit') == 0 and a2[:2] == ['install', folder2]
          and os.path.isfile(os.path.join(work, 'launcher.log')) and os.path.isfile(os.path.join(work, 'install.log')), (ok, facts, a2))


# ---- (art1, 11 Dec 2026) the owner's art in a local setup: bundle.py --art, --public, the launcher's icon, front.py's copy ----

def pe_resources(path):
    """{resource type id: [each resource's bytes]} of a PE file, from its resource tree (type, name, language); {} with none"""
    b = open(path, 'rb').read()
    pe = struct.unpack_from('<I', b, 0x3c)[0]
    nsec, optsz = struct.unpack_from('<H', b, pe + 6)[0], struct.unpack_from('<H', b, pe + 20)[0]
    opt = pe + 24
    rva, _size = struct.unpack_from('<II', b, opt + (112 if struct.unpack_from('<H', b, opt)[0] == 0x20b else 96) + 2 * 8)
    if not rva: return {}
    secs = [struct.unpack_from('<IIII', b, opt + optsz + 40 * i + 8) for i in range(nsec)]      # (virtual size, address, raw size, raw offset)
    def off(r):
        for vs, va, rs, raw in secs:
            if va <= r < va + max(vs, rs): return raw + r - va
        raise ValueError(f'RVA {r:#x} in no section')
    base = off(rva)
    def entries(o):
        named, ids = struct.unpack_from('<HH', b, base + o + 12)
        return [struct.unpack_from('<II', b, base + o + 16 + 8 * i) for i in range(named + ids)]
    out = {}
    for tid, d1 in entries(0):
        for _n, d2 in (entries(d1 & 0x7fffffff) if d1 & 0x80000000 else []):
            for _l, d3 in (entries(d2 & 0x7fffffff) if d2 & 0x80000000 else []):
                drva, dsz = struct.unpack_from('<II', b, base + d3)
                out.setdefault(tid, []).append(b[off(drva):off(drva) + dsz])
    return out


def tiny_ico(bgr=(0xc0, 0x60, 0x20)):
    """a stand-in .ico made here (never the owner's): one 16x16 32-bit image -> (the file's bytes, the image's bytes)"""
    w = 16
    img = struct.pack('<IiiHHIIiiII', 40, w, 2 * w, 1, 32, 0, 0, 0, 0, 0, 0) + bytes(bgr + (255,)) * (w * w) + b'\0' * (4 * w)
    return struct.pack('<HHH', 0, 1, 1) + struct.pack('<BBBBHHII', w, w, 0, 0, 1, 32, len(img), 22) + img, img


def t59_art(inst):
    """the owner's art in a local setup (art1): bundle.py --art copies exactly its listed files and makes app-icon.ico the launcher's icon; --public refuses --art; front.py copies the setup's art into the builder's data folder (missing or differing files), leaves the player's own alone and never stops on a file it can't write"""
    import importlib.util, stat
    inst = os.path.abspath(inst)
    F = fresh('t59')
    def mod(name):
        spec = importlib.util.spec_from_file_location(f't59_{name}', os.path.join(inst, name + '.py'))
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
        return m
    bundle = mod('bundle')
    # (1) front.py's copy, as a unit: sync_art(setup's art, data folder's art)
    front = mod('front')
    src, dst = os.path.join(F, 'setup art'), os.path.join(F, 'data', 'art')
    os.makedirs(src); os.makedirs(dst)
    def put(p, data, mtime=None):
        with open(p, 'wb') as f: f.write(data)
        if mtime: os.utime(p, (mtime, mtime))
    old = time.time() - 86400
    for n, data in (('new_card.webp', b'new card'), ('diff_card.webp', b'setup AAA'), ('size.png', b'setup size'), ('same.ico', b'same bytes'),
                    ('synced.png', b'synced'), ('locked.png', b'setup locked'), ('readonly.png', b'setup readonly')):
        put(os.path.join(src, n), data)
    shutil.copy2(os.path.join(src, 'synced.png'), os.path.join(dst, 'synced.png'))            # (an earlier start's copy: its time kept)
    put(os.path.join(dst, 'diff_card.webp'), b'older BBB', old)          # (the same size, other bytes)
    put(os.path.join(dst, 'size.png'), b'older', old)
    put(os.path.join(dst, 'same.ico'), b'same bytes', old)                # (the same bytes, another time: left as it is)
    put(os.path.join(dst, 'mine.png'), b"the player's own", old)
    put(os.path.join(dst, 'locked.png'), b'older locked', old)
    put(os.path.join(dst, 'readonly.png'), b'older readonly', old)
    os.chmod(os.path.join(dst, 'readonly.png'), stat.S_IREAD)
    rd = lambda p: open(p, 'rb').read()
    with open(os.path.join(dst, 'locked.png'), 'rb'):                     # (held open: Python's open shares no delete, so it can't be replaced)
        try: line = front.sync_art(src, dst)
        except BaseException as ex: line = f'raised {type(ex).__name__}: {ex}'
    os.chmod(os.path.join(dst, 'readonly.png'), stat.S_IREAD | stat.S_IWRITE)
    left = sorted(os.listdir(dst))
    check(59, "(1) front.py's copy: a missing file is copied and a differing one (other bytes of the same size, another size) replaced, each with the setup's bytes and time",
          all(rd(os.path.join(dst, n)) == rd(os.path.join(src, n)) and abs(os.stat(os.path.join(dst, n)).st_mtime - os.stat(os.path.join(src, n)).st_mtime) < 1
              for n in ('new_card.webp', 'diff_card.webp', 'size.png')), line)
    check(59, "(1) ...the same bytes with another time, and an earlier start's copy, are left as they are; the player's own file is kept",
          rd(os.path.join(dst, 'same.ico')) == b'same bytes' and abs(os.stat(os.path.join(dst, 'same.ico')).st_mtime - old) < 1
          and rd(os.path.join(dst, 'mine.png')) == b"the player's own" and abs(os.stat(os.path.join(dst, 'mine.png')).st_mtime - old) < 1, line)
    check(59, "(1) ...a locked target and a read-only one are named in the one line, the rest still copied, nothing raised, no temporary file left",
          isinstance(line, str) and not line.startswith('raised') and 'locked.png' in line and 'readonly.png' in line and '2 not copied' in line
          and '3 copied' in line and '2 already there' in line and rd(os.path.join(dst, 'locked.png')) == b'older locked'
          and not [n for n in left if n.endswith('.tmp')], (line, left))
    put(os.path.join(src, 'new_card.webp'), b'newer card')
    dline = front.sync_art(src, dst, dry=True)
    nline = front.sync_art(os.path.join(F, 'no art'), os.path.join(F, 'no data', 'art'))
    check(59, "(1) ...--dry-run says what it would copy and writes nothing; a setup with no art says so and makes no folder",
          'would copy 3' in dline and 'new_card.webp' in dline and rd(os.path.join(dst, 'new_card.webp')) == b'new card'
          and 'has none' in nline and not os.path.exists(os.path.join(F, 'no data')), (dline, nline))
    # (1) the same in a start: a setup folder (this installer, an art folder beside it) and a stand-in builder server (finding 58's)
    fs = os.path.join(F, 'setup')
    shutil.copytree(inst, os.path.join(fs, 'installer'), ignore=shutil.ignore_patterns('tests', '__pycache__', '*.pyc'))
    shutil.copytree(src, os.path.join(fs, 'art'))
    S, sdata = os.path.join(F, 'stub root'), os.path.join(F, 'stub data')
    os.makedirs(os.path.join(S, 'tools', 'builder'))
    open(os.path.join(S, 'tools', 'builder', 'server.py'), 'w', encoding='utf-8').write(T58_STUB_SERVER)
    open(os.path.join(S, 'tools', 'builder', 'app_paths.py'), 'w', encoding='utf-8').write(T58_STUB_PATHS)
    os.makedirs(os.path.join(sdata, 'art'))
    put(os.path.join(sdata, 'art', 'mine.png'), b"the player's own")
    env = {k: v for k, v in os.environ.items() if not k.startswith(('PYTHON', 'SF3'))}
    env.update(SF3SYNC_ROOT=S, SF3SYNC_BUILDER_DATA=sdata, APPDATA=os.path.join(F, 'appdata'), BROWSER='none')
    r = subprocess.run([sys.executable, '-I', '-B', os.path.join(fs, 'installer', 'front.py'), '--port', str(free_port()), '--no-browser'],
                       capture_output=True, text=True, errors='replace', env=env, cwd=F, timeout=120)
    got = sorted(os.listdir(os.path.join(sdata, 'art')))
    check(59, "(1) a start of the setup's front.py copies its art folder into SF3SYNC_BUILDER_DATA's (one line), keeps the player's file, then starts the server",
          r.returncode == 0 and 'STUB ARGV' in r.stdout and got == sorted(os.listdir(src) + ['mine.png'])
          and len([ln for ln in r.stdout.splitlines() if ln.startswith('front door: art:')]) == 1 and '7 copied' in r.stdout, (r.returncode, got, (r.stdout + r.stderr)[-500:]))
    # (2) bundle.py build --art: a stand-in export, trace and Python (finding 51's way) and a stand-in art folder made here
    emb, exp, trace, art = (os.path.join(F, n) for n in ('embed', 'export', 'trace', 'art'))
    root = os.path.join(exp, 'exp59')
    for d in (emb, trace, art): os.makedirs(d)
    open(os.path.join(emb, 'LICENSE.txt'), 'w').write('stand-in licence\n')
    open(os.path.join(emb, 'python.exe'), 'wb').close()
    css, bsrv = os.path.join(root, 'tools', 'builder', 'static', 'css', 'builder.css'), os.path.join(root, 'tools', 'builder', 'server.py')
    os.makedirs(os.path.dirname(css)); open(css, 'w').close(); open(bsrv, 'w').close()
    with open(os.path.join(trace, '1.txt'), 'w', encoding='utf-8') as f:
        for p in (os.path.join(inst, 'sf3install.py'), os.path.join(inst, 'front.py'), bsrv, css): f.write('O\t' + p + '\n')
        f.write('X\tsys\n')
    ico, icon_img = tiny_ico()
    for n in bundle.ART_FILES: put(os.path.join(art, n), ico if n == bundle.ART_ICON else b'stand-in ' + n.encode())
    extra = ('base_src.webp', 'app-icon_src.png', 'make_crops.py', 'make_icon.py', 'README.txt', 'base.webp', 'definitive.webp')
    for n in extra: put(os.path.join(art, n), b'not for the bundle')
    def build(out, *more):
        return subprocess.run([sys.executable, '-I', '-B', os.path.join(inst, 'bundle.py'), 'build', out, '--embed', emb, '--export', root,
                               '--trace', trace, *more], capture_output=True, text=True, errors='replace')
    o1 = os.path.join(F, 'with art')
    r = build(o1, '--art', art)
    inart = sorted(os.listdir(os.path.join(o1, 'art'))) if os.path.isdir(os.path.join(o1, 'art')) else []
    man = open(os.path.join(o1, 'MANIFEST.txt'), encoding='utf-8').read() if os.path.isfile(os.path.join(o1, 'MANIFEST.txt')) else ''
    listed = sorted(ln.split('  ')[-1][4:] for ln in man.splitlines() if ln.split('  ')[-1].startswith('art/'))
    check(59, f'(2) bundle.py build --art: its art folder holds exactly the {len(bundle.ART_FILES)} listed files (cards, the Link painting, the icons), byte for byte; '
          'not the pages as given, the scripts, the README or the full-size pictures the page does not ask for',
          r.returncode == 0 and inart == sorted(bundle.ART_FILES) and all(rd(os.path.join(o1, 'art', n)) == rd(os.path.join(art, n)) for n in inart),
          (r.returncode, inart, (r.stdout + r.stderr)[-400:]))
    check(59, "(2) ...MANIFEST.txt lists each art file; the icon's work folder (OUT.work) is removed and nothing of it is in the bundle",
          listed == sorted(bundle.ART_FILES) and not os.path.exists(o1 + '.work') and not [ln for ln in man.splitlines() if '.rc' in ln or '_res.o' in ln], listed)
    o2 = os.path.join(F, 'public with art')
    r2 = build(o2, '--public', '--art', art)
    o3 = os.path.join(F, 'public')
    r3 = build(o3, '--public')
    check(59, '(2) --public refuses --art (exit not 0, says why, no bundle written); --public alone builds, with no art folder',
          r2.returncode != 0 and '--public' in r2.stderr and not (os.path.isdir(o2) and os.listdir(o2))
          and r3.returncode == 0 and not os.path.exists(os.path.join(o3, 'art')), (r2.returncode, r2.stderr[-300:], r3.returncode, (r3.stdout + r3.stderr)[-300:]))
    os.remove(os.path.join(art, 'link-bg.webp'))
    o4 = os.path.join(F, 'half art')
    r4 = build(o4, '--art', art)
    check(59, '(2) --art with a listed file missing stops the bundle and names the file', r4.returncode != 0 and 'link-bg.webp' in r4.stderr, (r4.returncode, r4.stderr[-300:]))
    # (3) the launcher's icon
    e1, e3 = os.path.join(o1, 'sf3pc-launcher.exe'), os.path.join(o3, 'sf3pc-launcher.exe')
    res1 = pe_resources(e1) if os.path.isfile(e1) else {}
    res3 = pe_resources(e3) if os.path.isfile(e3) else None
    check(59, "(3) built with --art, sf3pc-launcher.exe has an icon resource (RT_GROUP_ICON, and RT_ICON holding the art's app-icon.ico image byte for byte), still a 64-bit GUI program",
          bool(res1.get(14)) and res1.get(3) == [icon_img] and pe_header(e1) == (0x8664, 2), {k: [len(x) for x in v] for k, v in res1.items()})
    check(59, '(3) ...without --art it has no icon (no RT_ICON or RT_GROUP_ICON)', res3 is not None and 3 not in res3 and 14 not in res3, str(res3)[:200])
    e5 = os.path.join(F, 'again.exe')
    r5 = subprocess.run([sys.executable, '-I', '-B', os.path.join(inst, 'bundle.py'), 'exe', e5, '--export-name', 'exp59', '--icon', os.path.join(o1, 'art', 'app-icon.ico')],
                        capture_output=True, text=True, errors='replace')
    check(59, "(3) bundle.py exe --icon gives the same bytes as the bundle's (the same source, name and icon)",
          r5.returncode == 0 and os.path.isfile(e5) and os.path.isfile(e1) and rd(e5) == rd(e1), (r5.returncode, (r5.stdout + r5.stderr)[-300:]))


def t60_town_guide(inst):
    """(12 Dec 2026, R3) the install lays out the original scene files, so it appends the Scenario 1 Town Guide's places itself"""
    load(inst)
    import banks
    B = banks.SCENE_BASE
    d = bytearray(0x6A); struct.pack_into('>I', d, 0x60, B + 0x64); d[0x64:0x68] = b'\xff' * 4
    g = banks.guide_append(bytearray(d), [(0x961, 1184, 1224), (0x963, 1472, 624)], 'X1TEST.BIN')
    check(60, 'the places go at the end, 4-byte aligned, and the header names them',
          struct.unpack_from('>I', g, 0x60)[0] == B + 0x6C and
          bytes(g[0x6C:]) == struct.pack('>ihhhhihhhhi', 0x961, -1, -1, 1184, 1224, 0x963, -1, -1, 1472, 624, -1))
    check(60, '... with the rest of the file as it was', g[:0x60] == d[:0x60] and g[0x64:0x6A] == d[0x64:])
    for what, bad, rows in (('a file that has places already', g, 1), ('one too big with them', d, 2200)):
        try: banks.guide_append(bytearray(bad), [(0x961, 0, 0)] * rows, 'X1TEST.BIN'); ok = False
        except RuntimeError: ok = True
        check(60, f'{what} stops the step', ok)


def t61_font_pack(inst):
    """the font pack: the original Scenario 1 disc's banks (28-byte glyph records) give no font, and the PC's menu is written in an
    English one (R3's menu was broken pieces with a US Scenario 1 disc). SYNTHETIC banks"""
    import fontpack
    def font(marks): return b''.join(struct.pack('>H', 8) + (b'\x18\0' * 11 + b'\x3c\0' if 0x21 <= c <= 0x7E and (marks or c not in b'$@')
                                                              else b'\xff\0' * 12) for c in range(32, 256))
    s2, s1 = struct.pack('>I', 0x00200030) + bytes(0x2C) + font(True), struct.pack('>I', 0x00200024) + bytes(0x20) + bytes(224 * 28)
    check(61, 'an S2 / S3 bank gives its font', fontpack.bank_font(s2) == font(True))
    check(61, "the original S1 disc's bank gives none", fontpack.bank_font(s1) is None)
    check(61, 'the menu takes a font with $ and @, not a Japanese one', fontpack.has_latin(font(True)) and not fontpack.has_latin(font(False)))
    # the Japanese English letters (FT4): a ring of dots with a one-dot corner cut off
    ring = [[0] * 16 for _ in range(14)]
    for y in range(2, 9):
        for x in range(0, 7): ring[y][x] = int(x < 2 or x > 4 or y < 4 or y > 6)
    ring[2][0] = 0
    plain, smooth = (fontpack.jp_cover(ring, 8, 4, k) for k in (False, True))
    check(61, 'Japanese English plain: the dots themselves', all(abs(plain[y][x] - ring[y // 4][x // 4]) < 1e-9 for y in range(56) for x in range(64)))
    check(61, 'Japanese English smooth: the inside stays square and empty, the cut corner is a slope',
          all(smooth[y][x] < 1e-9 for y in range(16, 28) for x in range(8, 20)) and 0 < smooth[10][3] < 1 and smooth[8][0] == 0)
    check(61, 'Japanese English: a letter wider than its room is drawn narrower', max(x for r in fontpack.jp_cover(ring, 7, 4, False) for x, v in enumerate(r) if v > 0) == 23)


def t62_item_texts(inst):
    """Item descriptions as a live row: the builder's tables of every form become banks/itemtext.txt, and the launcher asks for setup only
    where an install has no such table"""
    load(inst)
    import ast, banks, profdata
    W = fresh('it62'); os.makedirs(W)
    check(62, 'a pipeline without the tables: none', banks.item_text_table(W) == (None, {}))
    one, two = 'D 12 0041 0042 = = =', 'N 3 0041 = 00080013 = 00080013'
    for s, ls in (('s1', [one]), ('s2', [two, one]), ('s3', [])):
        open(os.path.join(W, f'itemtext_{s}_alt.txt'), 'w', newline='\n').write('\n'.join([banks.ITEM_TEXT_HEAD] + ls) + '\n')
    open(os.path.join(W, 'itemtext_s1.log'), 'w').write('x')
    t, parts = banks.item_text_table(W)
    check(62, "the scenarios' tables become one, each text once", parts == {'S1': 1, 'S2': 2, 'S3': 0}
          and t == f'{banks.ITEM_TEXT_HEAD}\n{one}\n{two}\n'.encode(), t)
    open(os.path.join(W, 'itemtext_s2_alt.txt'), 'w').write('sf3-itemtext 2\n')
    try: banks.item_text_table(W); ok = False
    except RuntimeError: ok = True
    check(62, 'a table of another kind stops the step', ok)
    check(62, "the builder's runs make them", banks.builder_env('d', 't').get('SF3_ITEM_TEXT_ALT') == '1')
    # (17 Dec 2026) the data editor's edit sets (SF3 Decomp 5c3a1cb8): variables in the setup's environment don't reach the builder
    was_ = {k: os.environ.get(k) for k in banks.EDIT_SET_ENV}
    for k in banks.EDIT_SET_ENV: os.environ[k] = 'X:/sets/a'
    env_ = banks.builder_env('d', 't')
    for k, v in was_.items():
        if v is None: os.environ.pop(k, None)
        else: os.environ[k] = v
    check(62, "edit sets: SF3_SHOP_SETS and SF3_TABLE_SETS in the setup's environment are left out of the builder's runs (the PC applies none)",
          set(banks.EDIT_SET_ENV) == {'SF3_SHOP_SETS', 'SF3_TABLE_SETS'} and not any(k.upper() in banks.EDIT_SET_ENV for k in env_)
          and env_.get('SF3_ITEM_TEXT_ALT') == '1', sorted(k for k in env_ if k.startswith('SF3_')))
    src = open(os.path.join(os.path.abspath(inst), 'pcapp', 'core.py'), encoding='utf-8').read()
    ns = {}
    exec(compile(ast.Module(body=[n for n in ast.parse(src).body if isinstance(n, ast.FunctionDef) and n.name == 'setup_differs'],
                            type_ignores=[]), 'core.py', 'exec'), ns)
    sw = lambda *a: {x.split('=')[0]: x for x in a}
    dif, steps = ns['setup_differs'], {'POISON_ELEMENT', 'ROGAN_JOINS', 'BATTLE_PREP', 'GROWTH_RANDOMIZER', 'EFFECTS_FROM_C'}
    inst_ = sw('WEAPON_TEXT=2', 'POISON_ELEMENT')
    check(62, 'an install with the table: no setup for either row', dif(sw('POISON_ELEMENT'), inst_, steps, True) == []
          and dif(sw('WEAPON_TEXT=1', 'RESISTANCE_ICONS'), {}, steps, True) == [])
    check(62, 'an older install: setup for another form of the texts, and for icons it lacks',
          dif(sw('POISON_ELEMENT', 'WEAPON_TEXT=1', 'RESISTANCE_ICONS'), inst_, steps, False) == ['WEAPON_TEXT']
          and dif(sw('POISON_ELEMENT', 'WEAPON_TEXT=2'), inst_, steps, False) == []
          and dif(sw('RESISTANCE_ICONS'), {}, steps, False) == ['RESISTANCE_ICONS'] and dif({}, sw('RESISTANCE_ICONS'), steps, False) == [])
    check(62, 'the other switches as before', dif(sw('ROGAN_JOINS', 'GROWTH_RANDOMIZER', 'EFFECTS_FROM_C', 'BATTLE_PREP'), sw('POISON_ELEMENT'), steps, True)
          == ['BATTLE_PREP', 'POISON_ELEMENT'] and dif({}, sw('BATTLE_PREP', 'ROGAN_JOINS'), steps, True) == ['ROGAN_JOINS'])


def t63_stopped_update(inst):
    """an Update stopped part of the way is an unfinished install, not one "up to date" with its old data (R8's Update check, 17 Dec 2026)"""
    m = load(inst)
    stub(m)
    from pcapp import setup_core
    F = fresh('inst63')
    install(m, F, '--per-user', '--pointer', 'none', '--pipeline', discs=('S3', 'S1', 'S2'))
    r0 = record(F)
    check(63, '(set-up) a complete install with the pipeline and the banks', setup_core.existing(F).get('unfinished') == []
          and all((r0['steps'].get(k) or {}).get('state') == 'done' for k in ('pipeline:ports', 'banks', 'record')), sorted(r0['steps']))
    # a newer setup: its pipeline's tools differ (the ports and the banks are made again); the run ends right after the program step
    # (as a stop there does: the process is gone, the record is what was saved)
    m.pipeline_identity = lambda: dict(sf3sync_root='x', commit='c2', export=None, decomp_sha1='d', tools_sha1='t2')
    real_place = m.place_program

    class Stopped(BaseException): pass

    def place(folder, kind, exe_arg):
        real_place(folder, kind, exe_arg)
        raise Stopped()
    m.place_program = place
    try: run_main(m, ['upgrade', F])
    except Stopped: pass
    r1, e1 = record(F), setup_core.existing(F)
    check(63, 'stopped after the program step: the record is unfinished (an installer before R9 left it "done" with the ports and banks steps gone)',
          'record' in e1.get('unfinished', []) and 'pipeline:ports' not in r1['steps'] and 'banks' not in r1['steps'],
          f"unfinished {e1.get('unfinished')}, steps {sorted(r1['steps'])}, record {r1['steps'].get('record')}")
    # such a record written by an installer before R9 (the record's step "done", ended before identify's): unfinished too
    old = json.loads(json.dumps(r1))
    old['steps']['record'] = dict(state='done', ended='2026-12-01T10:00:00')
    old['steps']['identify']['ended'] = '2026-12-17T19:45:00'
    check(63, "an R8 installer's record of such a stop (identify ended after the record): unfinished", setup_core.unfinished_steps(old) == ['record'],
          setup_core.unfinished_steps(old))
    done_ = json.loads(json.dumps(r0))
    check(63, '...and a complete record is not', setup_core.unfinished_steps(done_) == [], setup_core.unfinished_steps(done_))
    m.place_program = real_place
    rc, out = run_main(m, ['upgrade', F])
    r2 = record(F)
    check(63, 'Update again finishes it: the ports and the banks made again, the record done, nothing unfinished',
          rc == 0 and setup_core.existing(F).get('unfinished') == [] and all((r2['steps'].get(k) or {}).get('state') == 'done'
                                                                            for k in ('pipeline:ports', 'banks', 'record')),
          f"rc {rc}, unfinished {setup_core.existing(F).get('unfinished')}, steps {[(k, (v or {}).get('state')) for k, v in r2['steps'].items()]}")
    app_src = open(os.path.join(os.path.abspath(inst), 'pcapp', 'app.py'), encoding='utf-8').read()
    check(63, "the app's Update offer reads the same check (an Update stopped in the app's own session: the install stays open there)",
          'setup_core.unfinished_steps(rec)' in app_src and "'unfinished': left" in app_src)


def t64_licence_files(inst):
    """(21 Dec 2026, the owner's GPL-3.0 for the SF3 Decomp project) release.py puts COPYING.txt (the GNU GPL version 3) and
    SOURCE.txt (both commits, the licences' reach) into every setup; (24 Dec 2026, the owner's GPL-3.0 for SF3PC too) no Apache
    LICENSE.txt: the GPL-3.0 covers both projects' own work"""
    sys.path.insert(0, inst)
    try: import release
    finally: sys.path.remove(inst)
    F = fresh('inst64')
    os.makedirs(F, exist_ok=True)
    release.licence_files(F, '697d89c7', sf3pc=('0123456789abcdef0123456789abcdef01234567', False))
    cp = open(os.path.join(F, 'COPYING.txt'), encoding='utf-8').read()
    src = open(os.path.join(F, 'SOURCE.txt'), encoding='utf-8').read()
    check(64, 'COPYING.txt is the GNU GPL version 3, and no LICENSE.txt (SF3PC\'s own work is under the GPL-3.0 too)',
          'GNU GENERAL PUBLIC LICENSE' in cp[:200] and 'Version 3, 29 June 2007' in cp[:200]
          and not os.path.exists(os.path.join(F, 'LICENSE.txt')), (cp[:60], sorted(os.listdir(F))))
    check(64, 'SOURCE.txt names both repositories with their commits, and the licences\' reach',
          'https://github.com/Laditude/sf3pc, commit 0123456789abcdef0123456789abcdef01234567\n' in src
          and 'https://github.com/Laditude/sf3-decomp, commit 697d89c7\n' in src and 'local changes' not in src
          and "covers the SF3PC and SF3 Decomp projects' own work, and\n  sf3pc64.exe as a whole." in src and 'Apache' not in src
          and 'No licence here covers the game' in src, src[:200])
    release.licence_files(F, '697d89c7', sf3pc=('0123456789abcdef0123456789abcdef01234567', True))
    check(64, 'a checkout with local changes is named so', 'commit 0123456789abcdef0123456789abcdef01234567 (with local changes'
          in open(os.path.join(F, 'SOURCE.txt'), encoding='utf-8').read())
    try:
        release.licence_files(F, 'export', sf3pc=('0123456789abcdef0123456789abcdef01234567', False))
        stopped = False
    except SystemExit:
        stopped = True
    check(64, 'an export whose commit is not known stops the release (--decomp-commit)', stopped)
    rs = open(os.path.join(inst, 'release.py'), encoding='utf-8').read()
    check(64, "release.py's bundle step writes them into the setup", 'licence_files(setup, decomp)' in rs)


T65_BUILD_PATHS = r"""
import os, sys, json
SETS = {'sh2': ('sh2eb-elf', 'sh2eb-elf-gcc.exe'), 'm68k': ('m68k-elf', 'm68k-elf-gcc.exe'), 'mingw': ('mingw64', 'libwinpthread-1.dll')}
def find(k):
    v = os.environ.get('T65_' + k.upper())
    if v: return v, 'variable'
    inst = os.environ.get('SF3PC_INSTALLER')
    if inst:
        d = os.path.join(os.path.dirname(inst), 'saturn_toolchain', SETS[k][0], 'bin')
        if os.path.isfile(os.path.join(d, SETS[k][1])): return d, 'install'
    return '<' + k + ': missing>', 'missing'
if os.environ.get('T65_FAIL'): sys.exit(3)
if sys.argv[1:2] == ['copy']:
    if '--from-this-pc' not in sys.argv: sys.exit(4)
    for k, (root, prog) in SETS.items():
        d = os.path.join(sys.argv[2], root, 'bin'); os.makedirs(d, exist_ok=True)
        open(os.path.join(d, prog), 'wb').write(b'stand-in ' + k.encode())
    print('3 files copied'); sys.exit(0)
print(json.dumps({k: dict(zip(('folder', 'from'), find(k))) for k in SETS}))
"""


def t65_saturn_images(inst):
    """(22 Dec 2026, the owner's A2: the setup builds Saturn images; SF3 Decomp fixed-paths-2) the compiler lookup asks the export's
    tools/build_paths.py; the setup's Python carries numpy (--site) and the whole package; release.py copies the toolchain"""
    sys.path.insert(0, inst)
    try:
        import banks, release, bundle
    finally: sys.path.remove(inst)
    F = fresh('inst65')
    keep = {k: os.environ.get(k) for k in ('SF3_SH2_TOOLCHAIN', 'SF3PC_INSTALLER', 'T65_SH2', 'T65_FAIL')}
    def env(**kv):
        for k in keep: os.environ.pop(k, None)
        os.environ.update(kv)
    def put(p, data=b''):
        os.makedirs(os.path.dirname(p), exist_ok=True)
        open(p, 'wb').write(data)
    try:
        # (1) banks.toolchain: an export with build_paths.py (a stand-in of its --json), and one before it (hybrid.py's old TC line)
        new, old = os.path.join(F, 'new export'), os.path.join(F, 'old export')
        put(os.path.join(new, 'tools', 'build_paths.py'), T65_BUILD_PATHS.encode())
        tc = os.path.join(F, 'tc', 'bin'); put(os.path.join(tc, 'sh2eb-elf-gcc.exe'))
        empty = os.path.join(F, 'empty', 'bin'); os.makedirs(empty)
        setup = os.path.join(F, 'setup'); os.makedirs(os.path.join(setup, 'installer'))
        stc = os.path.join(setup, 'saturn_toolchain', 'sh2eb-elf', 'bin'); put(os.path.join(stc, 'sh2eb-elf-gcc.exe'))
        env(T65_SH2=tc); a1 = banks.toolchain(new)
        env(); a2 = banks.toolchain(new)
        env(T65_SH2=empty); a3 = banks.toolchain(new)
        env(SF3PC_INSTALLER=os.path.join(setup, 'installer')); a4 = banks.toolchain(new)
        env(T65_FAIL='1', SF3_SH2_TOOLCHAIN=tc); a5 = banks.toolchain(new)
        put(os.path.join(old, 'tools', 'decomp', 'hybrid.py'), ("import os\nTC = os.environ.get('SF3_SH2_TOOLCHAIN') or r'" + tc + "'\n").encode())
        env(); a6 = banks.toolchain(old)
        env(SF3_SH2_TOOLCHAIN=stc); a7 = banks.toolchain(old)
        check(65, "banks.toolchain asks the export's tools/build_paths.py (--json): its sh2 folder when the compiler is there, None when it "
              "names none or a folder without it, the setup's saturn_toolchain through SF3PC_INSTALLER",
              a1 == tc and a2 is None and a3 is None and a4 == stc, (a1, a2, a3, a4))
        check(65, '...a build_paths.py that fails gives None (not the variable: the export\'s own answer is the one its build takes)', a5 is None, a5)
        check(65, '...an export before build_paths.py: hybrid.py\'s TC line, and SF3_SH2_TOOLCHAIN over it, as before', a6 == tc and a7 == stc, (a6, a7))
        # (2) bundle.py build --site --whole-python: a stand-in export, trace and package (finding 59's way)
        emb, exp, trace, site = (os.path.join(F, n) for n in ('embed', 'export', 'trace', 'site'))
        root = os.path.join(exp, 'exp65')
        for d in (emb, trace, root): os.makedirs(d)
        put(os.path.join(emb, 'LICENSE.txt'), b'stand-in licence\n'); put(os.path.join(emb, 'python.exe'))
        put(os.path.join(emb, '_unused.pyd')); put(os.path.join(emb, 'python314._pth'), b'python314.zip\n.\n')
        with open(os.path.join(trace, '1.txt'), 'w', encoding='utf-8') as f:
            f.write('O\t' + os.path.join(inst, 'sf3install.py') + '\nX\tsys\n')
        put(os.path.join(site, 'pkg', '__init__.py'), b'VERSION = 1\n'); put(os.path.join(site, 'pkg', 'sub', 'm.py'), b'')
        put(os.path.join(site, 'pkg', '__pycache__', '__init__.cpython-314.pyc'), b'bytecode')
        def build(out, *more):
            return subprocess.run([sys.executable, '-I', '-B', os.path.join(inst, 'bundle.py'), 'build', out, '--embed', emb, '--export', root,
                                   '--trace', trace, *more], capture_output=True, text=True, errors='replace')
        o1, o2 = os.path.join(F, 'with site'), os.path.join(F, 'plain')
        r1, r2 = build(o1, '--site', site, '--whole-python'), build(o2)
        rd = lambda p: open(p, encoding='utf-8', errors='replace').read() if os.path.isfile(p) else ''
        sp = os.path.join(o1, 'python', 'site-packages')
        have = sorted(os.path.relpath(os.path.join(dp, n), sp).replace('\\', '/') for dp, _, fn in os.walk(sp) for n in fn)
        pth1, pth2 = rd(os.path.join(o1, 'python', 'python314._pth')), rd(os.path.join(o2, 'python', 'python314._pth'))
        check(65, "bundle.py build --site: the packages in python\\site-packages (no __pycache__), named on python314._pth before the installer folder",
              r1.returncode == 0 and have == ['pkg/__init__.py', 'pkg/sub/m.py']
              and pth1.splitlines() == ['python314.zip', '.', 'site-packages', '..\\installer', 'import site']
              and 'python/site-packages/pkg/__init__.py' in rd(os.path.join(o1, 'MANIFEST.txt')), (r1.returncode, have, pth1, r1.stderr[-300:]))
        check(65, "...--whole-python keeps an extension module no traced process imported; without it the module is dropped and the ._pth is as before",
              os.path.isfile(os.path.join(o1, 'python', '_unused.pyd')) and r2.returncode == 0
              and not os.path.isfile(os.path.join(o2, 'python', '_unused.pyd')) and not os.path.isdir(os.path.join(o2, 'python', 'site-packages'))
              and pth2.splitlines() == ['python314.zip', '.', '..\\installer', 'import site'], (pth2, r2.stderr[-300:]))
        import marshal
        scb = open(os.path.join(o1, 'python', 'sitecustomize.pyc'), 'rb').read() if os.path.isfile(os.path.join(o1, 'python', 'sitecustomize.pyc')) else b''
        scn = marshal.loads(scb[16:]).co_filename if len(scb) > 16 else None
        check(65, "...python\\sitecustomize.pyc names no build folder: its code's file name is 'sitecustomize.py' (28 Dec 2026)",
              scn == 'sitecustomize.py' and os.path.abspath(o1).encode() not in scb and b'sitecustomize.tmp' not in scb, scn)
        # (3) release.site_check: the wheel tag and every file against the RECORD (pip's ../Scripts rows skipped)
        import base64, hashlib
        def wheel(d, tag, files, bad=None):
            di = os.path.join(d, 'pkg-1.0.dist-info')
            put(os.path.join(di, 'WHEEL'), f'Wheel-Version: 1.0\nTag: {tag}\n'.encode()); put(os.path.join(di, 'licenses', 'LICENSE.txt'), b'BSD\n')
            rows = []
            for rel, data in files.items():
                put(os.path.join(d, *rel.split('/')), data if rel != bad else data + b'!')
                rows.append(f'{rel},sha256={base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()},{len(data)}')
            rows += ['../Scripts/pkg.exe,sha256=AAAA,4', 'pkg-1.0.dist-info/RECORD,,']
            put(os.path.join(di, 'RECORD'), ('\n'.join(rows) + '\n').encode())
        good, bad, other = (os.path.join(F, n) for n in ('w good', 'w bad', 'w other'))
        fs = {'pkg/__init__.py': b'x = 1\n', 'pkg/core.pyd': b'\x00binary'}
        wheel(good, 'cp314-cp314-win_amd64', fs); wheel(bad, 'cp314-cp314-win_amd64', fs, bad='pkg/core.pyd'); wheel(other, 'cp313-cp313-win_amd64', fs)
        def sc(d):
            try: return release.site_check(d)
            except SystemExit as ex: return f'stopped: {ex}'
        g, b_, o = sc(good), sc(bad), sc(other)
        check(65, "release.site_check: a cp314 win_amd64 package whose files match its RECORD passes, with its licence file; a changed file "
              "or another Python's wheel stops the release, naming it",
              isinstance(g, list) and g[0][:2] == ('pkg', '1.0') and g[0][2].endswith('LICENSE.txt')
              and 'pkg/core.pyd' in str(b_) and 'cp313' in str(o), (g, b_, o))
        # (4) release.step_toolchain: the export's build_paths.py copy into SETUP\saturn_toolchain, then each set looked up as the setup will
        class A: pass
        a = A(); a.export, a.no_saturn_toolchain = new, False
        setup2 = os.path.join(F, 'setup2'); os.makedirs(os.path.join(setup2, 'installer'))
        put(os.path.join(new, 'tools', 'saturn_toolchain.json'), b'{}')
        env(SF3_SH2_TOOLCHAIN=tc)                    # (the release's own variables: not passed to the copy or the check)
        got = release.step_toolchain(a, F, setup2)
        a.no_saturn_toolchain = True
        none_ = release.step_toolchain(a, F, setup2)
        a.no_saturn_toolchain, a.export = False, old
        try: release.step_toolchain(a, F, setup2); stop = None
        except SystemExit as ex: stop = str(ex)
        check(65, "release.step_toolchain: the export's build_paths.py copy (--from-this-pc) fills SETUP\\saturn_toolchain and every set is then "
              "found there as the setup's builds look (SF3PC_INSTALLER, SF3_NO_DEV_TOOLCHAIN=1, no toolchain variable)",
              got == dict(files=3, bytes=sum(len(b'stand-in ' + k.encode()) for k in ('sh2', 'm68k', 'mingw')))
              and os.path.isfile(os.path.join(setup2, 'saturn_toolchain', 'sh2eb-elf', 'bin', 'sh2eb-elf-gcc.exe')), got)
        check(65, '...--no-saturn-toolchain copies nothing; an export with no toolchain list stops the release and names the option',
              none_ is None and stop and '--no-saturn-toolchain' in stop, (none_, stop))
        rs, fd = (open(os.path.join(inst, n), encoding='utf-8').read() for n in ('release.py', 'front.py'))
        check(65, "release.py's bundle step: --whole-python and --site, then the toolchain step; the smoke's app gets no toolchain variable; "
              "front.py sets SF3_NO_DEV_TOOLCHAIN=1",
              "'--whole-python', '--site', a.site]" in rs and 'step_toolchain(a, out, setup)' in rs and '+ TOOLCHAIN_VARS: env.pop(k, None)' in rs
              and "os.environ['SF3_NO_DEV_TOOLCHAIN'] = '1'" in fd)
    finally:
        env(**{k: v for k, v in keep.items() if v is not None})


def t66_toolchain_source(inst):
    """(22 Dec 2026, the lead's choice A of PC Native's source_offer_plan) the compilers' source beside the setup
    (toolchain_source.make), and the release check (toolchain_source.check, release.py --check)"""
    sys.path.insert(0, inst)
    try:
        import toolchain_source as ts
    finally: sys.path.remove(inst)
    import hashlib, tarfile, io, json, re
    F = fresh('inst66')
    def put(p, data=b''):
        os.makedirs(os.path.dirname(p), exist_ok=True)
        open(p, 'wb').write(data if isinstance(data, bytes) else data.encode())
    h256 = lambda b: hashlib.sha256(b).hexdigest()
    h1 = lambda b: hashlib.sha1(b).hexdigest()
    def tar_bytes(mode, members):
        bio = io.BytesIO()
        with tarfile.open(fileobj=bio, mode=mode) as t:
            for name, data, kind in members:
                ti = tarfile.TarInfo(name)
                if kind == 'dir': ti.type = tarfile.DIRTYPE; t.addfile(ti)
                elif kind == 'link': ti.type = tarfile.SYMTYPE; ti.linkname = '../x'; t.addfile(ti)
                else: ti.size = len(data); t.addfile(ti, io.BytesIO(data))
        return bio.getvalue()
    # a stand-in world: the export (manifest, build scripts), this PC's MSYS2 (DLLs, package records, licences), the archives
    def world(root, gmp_member=('gmp-6.3.0/COPYING.LESSERv3', b'GNU LESSER GENERAL PUBLIC LICENSE v3 (stand-in)\n', 'file'),
              extra_file=None, dll_bytes=None):
        exp, msys, src = (os.path.join(root, n) for n in ('export', 'msys64', 'downloads'))
        gcc, binu = b'gcc archive', b'binutils archive'
        put(os.path.join(src, 'm68k_src', 'gcc-1.0.tar.xz'), gcc); put(os.path.join(src, 'm68k_src', 'binutils-2.0.tar.xz'), binu)
        put(os.path.join(exp, 'tools', 'build_toolchain_sh2.sh'),
            f'GCC_SHA256={h256(gcc)}\nBINUTILS_SHA256={h256(binu)}\ntar xf "$SRC/binutils-2.0.tar.xz"\ntar xf "$SRC/gcc-1.0.tar.xz"\n')
        put(os.path.join(exp, 'tools', 'drv68k', 'build_toolchain.sh'), 'tar xf binutils-2.0.tar.xz\ntar xf gcc-1.0.tar.xz\n')
        put(os.path.join(exp, 'tools', 'build_paths.py'), f'THIS_PC = {{"sh2": r"{root}\\sh2\\bin", "m68k": "", "mingw": r"{msys}\\mingw64\\bin"}}\n')
        put(os.path.join(root, 'sh2', 'BUILD_INFO.txt'), 'binutils: /d/b/src/binutils-2.0/configure --prefix=/p/tc/sh2 --target=sh-elf\n'
            'gcc: D:/b/src/gcc-1.0/configure --prefix=/p/tc/sh2 --with-gmp=/mingw64\n')
        dlls = {'libgmp-10.dll': dll_bytes or b'gmp dll', 'libzstd.dll': b'zstd dll', 'libgcc_s_seh-1.dll': b'libgcc dll'}
        for n, b in dlls.items(): put(os.path.join(msys, 'mingw64', 'bin', n), b if n != 'libgmp-10.dll' else b'gmp dll')
        pk = {'gmp': ('mingw-w64-gmp', '6.3.0-2', ['LGPL3', 'GPL'], ['mingw64/bin/libgmp-10.dll']),
              'zstd': ('mingw-w64-zstd', '1.5.7-2', ['spdx:BSD-3-Clause OR GPL-2.0-or-later'], ['mingw64/bin/libzstd.dll', 'mingw64/share/licenses/',
                       'mingw64/share/licenses/zstd/', 'mingw64/share/licenses/zstd/LICENSE']),
              'libgcc': ('mingw-w64-gcc', '16.2.0-6', ['spdx:GPL-3.0-or-later WITH GCC-exception-3.1'], ['mingw64/bin/libgcc_s_seh-1.dll',
                         'mingw64/share/licenses/libgcc/COPYING.RUNTIME'])}
        put(os.path.join(msys, 'mingw64', 'share', 'licenses', 'zstd', 'LICENSE'), 'BSD License\nFor Zstandard (stand-in)\n')
        put(os.path.join(msys, 'mingw64', 'share', 'licenses', 'libgcc', 'COPYING.RUNTIME'), 'GCC RUNTIME LIBRARY EXCEPTION\n\nVersion 3.1, 31 March 2009\n')
        sums = ''
        for k, (base, ver, lic, files) in pk.items():
            d = os.path.join(msys, 'var', 'lib', 'pacman', 'local', f'mingw-w64-x86_64-{k}-{ver}')
            put(os.path.join(d, 'desc'), f'%NAME%\nmingw-w64-x86_64-{k}\n\n%VERSION%\n{ver}\n\n%BASE%\n{base}\n\n%LICENSE%\n' + '\n'.join(lic) + '\n\n')
            put(os.path.join(d, 'files'), '%FILES%\n' + '\n'.join(files) + '\n')
            inner = [(f'{base}/PKGBUILD', b'pkgname=x\n', 'file')]
            if k == 'gmp': inner.append((f'{base}/gmp-6.3.0.tar.xz', tar_bytes('w:xz', [('gmp-6.3.0', b'', 'dir'), gmp_member]), 'file'))
            arc = tar_bytes('w:zst', inner)
            put(os.path.join(src, 'msys2_src', f'{base}-{ver}.src.tar.zst'), arc); put(os.path.join(src, 'msys2_src', f'{base}-{ver}.src.tar.zst.sig'), b'sig')
            sums += f'{h256(arc)} *{base}-{ver}.src.tar.zst\n'
        put(os.path.join(src, 'msys2_src', 'SHA256SUMS.txt'), sums)
        man = {'sets': {'sh2': {'root': 'sh2eb-elf', 'bin': 'bin', 'files': [['bin/sh2eb-elf-gcc.exe', 1, 'x'], ['bin/sh2eb-elf-as.exe', 1, 'x'],
               ['lib/bfd-plugins/libdep.dll', 1, 'x'], ['libexec/gcc/sh-elf/1.0/libgmp-10.dll', 7, h1(dll_bytes or b'gmp dll')]]},
               'm68k': {'root': 'm68k-elf', 'bin': 'bin', 'files': [['lib/gcc/m68k-elf/1.0/libgcc.a', 1, 'x'], ['m68k-elf/bin/ld.exe', 1, 'x']]
                        + ([extra_file] if extra_file else [])},
               'mingw': {'root': 'mingw64', 'bin': 'bin', 'files': [['bin/libzstd.dll', 8, h1(b'zstd dll')], ['bin/libgcc_s_seh-1.dll', 10, h1(b'libgcc dll')]]}}}
        put(os.path.join(exp, 'tools', 'saturn_toolchain.json'), json.dumps(man))
        setup = os.path.join(root, 'out', 'SF3PC-setup')
        put(os.path.join(setup, 'SOURCE.txt'), 'SOURCE\nThe source code of the programs in this folder: (stand-in)\n')
        put(os.path.join(setup, 'NOTICE.txt'), 'Third-party components of this package (the Python licence text first, then one section for each of:\n'
            '  - Expat\n)\n\nPython licence (stand-in)\n')
        put(os.path.join(setup, 'saturn_toolchain', 'sh2eb-elf', 'bin', 'sh2eb-elf-gcc.exe'), b'x')
        return dict(exp=exp, msys=msys, src=src, setup=setup, dest=os.path.join(root, 'out', ts.FOLDER),
                    mingw=os.path.join(msys, 'mingw64', 'bin'), sh2=os.path.join(root, 'sh2', 'bin'))
    ok_sig = lambda sig, f: 'F' * 40
    def mk(w, verify=ok_sig):
        try: return ts.make(w['exp'], w['setup'], w['dest'], w['src'], w['mingw'], w['sh2'], 'aaaa1111', 'bbbb2222', verify=verify, log=lambda *a: None)
        except ts.Stop as ex: return f'stopped: {ex}'
    rd = lambda p: open(p, encoding='utf-8', errors='replace').read() if os.path.isfile(p) else ''
    # (1) a complete world: the folder, its README and sums, the setup's three sections
    w = world(os.path.join(F, 'good'))
    r = mk(w)
    have = sorted(os.listdir(w['dest'])) if os.path.isdir(w['dest']) else []
    arcs = ['binutils-2.0.tar.xz', 'gcc-1.0.tar.xz', 'mingw-w64-gcc-16.2.0-6.src.tar.zst', 'mingw-w64-gmp-6.3.0-2.src.tar.zst', 'mingw-w64-zstd-1.5.7-2.src.tar.zst']
    want = sorted(arcs + [a + '.sig' for a in arcs if a.startswith('mingw')] + ['BUILD_INFO.txt', 'README.txt', 'SHA256SUMS.txt'])
    readme, notice, source = rd(os.path.join(w['dest'], 'README.txt')), rd(os.path.join(w['setup'], 'NOTICE.txt')), rd(os.path.join(w['setup'], 'SOURCE.txt'))
    same = all(open(os.path.join(w['dest'], a), 'rb').read() == open(os.path.join(w['src'], 'm68k_src' if a.endswith('.xz') else 'msys2_src', a), 'rb').read()
               for a in arcs)
    check(66, 'toolchain_source.make: the folder beside the setup holds the GNU archives the build scripts pin, the MSYS2 source package and .sig of '
          'every shipped DLL (byte for byte), BUILD_INFO.txt, README.txt and SHA256SUMS.txt', isinstance(r, dict) and have == want and same, (r, have))
    rows = ['sh2eb-elf/bin/sh2eb-elf-gcc.exe', 'sh2eb-elf/bin/sh2eb-elf-as.exe', 'sh2eb-elf/lib/bfd-plugins/libdep.dll',
            'sh2eb-elf/libexec/gcc/sh-elf/1.0/libgmp-10.dll', 'm68k-elf/lib/gcc/m68k-elf/1.0/libgcc.a', 'm68k-elf/m68k-elf/bin/ld.exe',
            'mingw64/bin/libzstd.dll', 'mingw64/bin/libgcc_s_seh-1.dll']
    pairs = [('sh2eb-elf-gcc.exe', 'gcc-1.0.tar.xz'), ('sh2eb-elf-as.exe', 'binutils-2.0.tar.xz'), ('libdep.dll', 'binutils-2.0.tar.xz'),
             ('libgmp-10.dll', 'mingw-w64-gmp-6.3.0-2.src.tar.zst'), ('libgcc.a', 'gcc-1.0.tar.xz'), ('bin/ld.exe', 'binutils-2.0.tar.xz'),
             ('libzstd.dll', 'mingw-w64-zstd-1.5.7-2.src.tar.zst'), ('libgcc_s_seh-1.dll', 'mingw-w64-gcc-16.2.0-6.src.tar.zst')]
    cover = all(re.search(re.escape(f) + r'\s+' + re.escape(a) + r'\s+\S', readme) and re.search(re.escape(f) + r'\s+' + re.escape(a), notice)
                for f, a in pairs) and all(f in readme and f in notice for f in rows)
    check(66, '...README.txt and NOTICE.txt say which shipped file comes from which archive under which licence, for every file of the toolchain list',
          cover and 'GPL-3.0-or-later WITH GCC-exception-3.1' in readme and 'LGPL3, GPL' in readme, readme[-1500:])
    check(66, "...NOTICE.txt: an index line and a section with each package's licence text (installed ones, and gmp's read from its upstream "
          "archive inside the source package); the GCC Runtime Library Exception named for libgcc.a",
          'Saturn compilers (saturn_toolchain)' in notice.split(')\n\n')[0] and 'GNU LESSER GENERAL PUBLIC LICENSE v3 (stand-in)' in notice
          and 'For Zstandard (stand-in)' in notice and 'Version 3.1, 31 March 2009' in notice and 'libgcc.a too' in notice, notice[-800:])
    tsec = rd(os.path.join(w['setup'], 'saturn_toolchain', 'SOURCE.txt'))
    check(66, '...SOURCE.txt gets the section (each archive with its SHA-256; the folder beside the setup), and saturn_toolchain\\SOURCE.txt the same',
          ts.TITLE in source and all(a in source for a in arcs) and tsec.strip() and tsec.strip() in source
          and h256(b'gcc archive') in source, source[-600:])
    bi = rd(os.path.join(w['dest'], 'BUILD_INFO.txt'))
    check(66, "...BUILD_INFO.txt: this PC's folders replaced (--prefix=<prefix>, <build>/src/...), nothing else changed",
          '--prefix=<prefix>' in bi and '<build>/src/gcc-1.0/configure' in bi and '<build>/src/binutils-2.0/configure' in bi
          and '--with-gmp=/mingw64' in bi and not ts.leaks(bi, user=''), bi)
    c0 = ts.check(w['setup'], user='')
    check(66, 'toolchain_source.check (the release check) passes that setup', c0 == [], c0)
    # (2) the release check fails on a gap
    import shutil as _sh
    w2 = world(os.path.join(F, 'check')); mk(w2)
    d2 = w2['dest']
    p = os.path.join(d2, 'gcc-1.0.tar.xz'); b = open(p, 'rb').read(); open(p, 'wb').write(b + b'!')
    c1 = ts.check(w2['setup'], user=''); open(p, 'wb').write(b)
    os.rename(os.path.join(d2, 'mingw-w64-zstd-1.5.7-2.src.tar.zst'), os.path.join(F, 'moved'))
    c2 = ts.check(w2['setup'], user=''); os.rename(os.path.join(F, 'moved'), os.path.join(d2, 'mingw-w64-zstd-1.5.7-2.src.tar.zst'))
    put(os.path.join(d2, 'extra.txt'), 'x'); c3 = ts.check(w2['setup'], user=''); os.remove(os.path.join(d2, 'extra.txt'))
    tp = os.path.join(w2['setup'], 'saturn_toolchain', 'SOURCE.txt'); t0 = rd(tp); put(tp, 'other'); c4 = ts.check(w2['setup'], user=''); put(tp, t0)
    check(66, '...it fails, naming the file, when an archive is not the file SHA256SUMS.txt names, is missing, when a file is not listed, '
          'or when saturn_toolchain\\SOURCE.txt is not the same section',
          any('gcc-1.0.tar.xz: not the file' in x for x in c1) and any('zstd' in x and 'not in the folder' in x for x in c2)
          and any('extra.txt: not in' in x for x in c3) and any('not the same section' in x for x in c4), (c1, c2, c3, c4))
    rp = os.path.join(d2, 'README.txt'); r0 = rd(rp)
    def resum():
        files = sorted(n for n in os.listdir(d2) if n != 'SHA256SUMS.txt')
        put(os.path.join(d2, 'SHA256SUMS.txt'), ''.join(f'{h256(open(os.path.join(d2, n), "rb").read())} *{n}\n' for n in files))
    put(rp, r0 + 'built in C:\\Users\\someone\\x by someone@example.org\n'); resum()
    c5 = ts.check(w2['setup'], user='someone')
    put(rp, r0); resum()
    _sh.move(d2, d2 + '.away'); c6 = ts.check(w2['setup'], user=''); _sh.move(d2 + '.away', d2)
    check(66, "...a README.txt that names a drive path, a Users folder, an e-mail address or this PC's user name fails the leak check "
          "(sums or not); the folder missing beside the setup fails", sum(1 for x in c5 if 'README.txt' in x) >= 4
          and c6 and 'not beside' in c6[0], (c5, c6))
    rs = subprocess.run([sys.executable, '-I', '-B', os.path.join(inst, 'release.py'), '--check', w2['setup']], capture_output=True, text=True, errors='replace')
    _sh.move(d2, d2 + '.away')
    rf = subprocess.run([sys.executable, '-I', '-B', os.path.join(inst, 'release.py'), '--check', w2['setup']], capture_output=True, text=True, errors='replace')
    _sh.move(d2 + '.away', d2)
    check(66, 'release.py --check SETUP: the release check alone (exit 0 with the folder, a failure naming it without)',
          rs.returncode == 0 and 'PASS' in rs.stdout and rf.returncode != 0 and ts.FOLDER in rf.stdout + rf.stderr, (rs.stdout[-300:], rf.stderr[-300:]))
    # (3) make() stops on a gap, before writing anything
    stops = {}
    w3 = world(os.path.join(F, 'gap_dll'), dll_bytes=b'another gmp'); stops['dll'] = mk(w3)
    w4 = world(os.path.join(F, 'gap_unknown'), extra_file=['bin/strange.exe', 1, 'x']); stops['unknown'] = mk(w4)
    w5 = world(os.path.join(F, 'gap_pin')); put(os.path.join(w5['src'], 'm68k_src', 'gcc-1.0.tar.xz'), b'changed'); stops['pin'] = mk(w5)
    w6 = world(os.path.join(F, 'gap_sums')); put(os.path.join(w6['src'], 'msys2_src', 'mingw-w64-zstd-1.5.7-2.src.tar.zst'), b'changed'); stops['sums'] = mk(w6)
    def bad_sig(sig, f): raise ts.Stop(f'{os.path.basename(sig)}: the signature does not verify')
    w7 = world(os.path.join(F, 'gap_sig')); stops['sig'] = mk(w7, bad_sig)
    w8 = world(os.path.join(F, 'gap_link'), gmp_member=('gmp-6.3.0/COPYING.LESSERv3', b'', 'link')); stops['link'] = mk(w8)
    w9 = world(os.path.join(F, 'gap_big'), gmp_member=('gmp-6.3.0/COPYING.LESSERv3', b'x' * (ts.MEMBER_CAP + 1), 'file')); stops['big'] = mk(w9)
    w10 = world(os.path.join(F, 'gap_path'), gmp_member=('gmp-6.3.0/sub/COPYING.LESSERv3', b'x', 'file')); stops['path'] = mk(w10)
    written = [w for w in (w3, w4, w5, w6, w7, w8, w9, w10) if os.path.exists(w['dest'])]
    check(66, "toolchain_source.make stops, naming it, when a shipped DLL is not this PC's MSYS2 file, a file has no known source, a GNU archive is "
          "not the scripts' pin, an MSYS2 archive is not its downloaded sum, a signature fails; it writes no folder then",
          'not the same file' in str(stops['dll']) and 'strange.exe' in str(stops['unknown']) and "build scripts' " in str(stops['pin'])
          and 'zstd' in str(stops['sums']) and 'signature' in str(stops['sig']) and not written, (stops, written))
    check(66, "...a licence text inside an upstream archive is read only as a plain file of a fixed name at the archive's top, with a byte cap "
          "(a link, an oversized member or one in a sub folder stops it)",
          'not a plain file' in str(stops['link']) and ('more than' in str(stops['big']) or 'not a plain file' in str(stops['big']))
          and 'not in the archive' in str(stops['path']), (stops['link'], stops['big'], stops['path']))
    lk = ts.leaks('see https://ftp.gnu.org/gnu/gcc/ and https://repo.msys2.org/mingw/sources/ --with-gmp=/mingw64', user='')
    lk2 = ts.leaks('--prefix=/p/sf3 and P:\\x and D:/y and a@b.org', user='')
    check(66, 'toolchain_source.leaks: web addresses and /mingw64 are fine; drive paths in both forms and e-mail addresses are found',
          lk == [] and len(lk2) == 3, (lk, lk2))
    rsrc = open(os.path.join(inst, 'release.py'), encoding='utf-8').read()
    check(66, "release.py: the bundle step writes the source after the toolchain, the release check runs after it and before a smoke",
          'step_toolchain_source(a, out, setup, sf3pc, decomp)' in rsrc and 'release_check(setup)' in rsrc
          and rsrc.index('release_check(setup)                        #') < rsrc.index('i, r = smoke(a, out, setup)'))


def t68_record_replace(inst):
    """(23 Dec 2026, the owner's R8 -> R9 Update: "Updating the install stopped with code 1", save_record's os.replace refused with
    PermissionError, WinError 5, a second after the first save in identify) the install record held open by another process for a
    moment (Python's open(): no delete sharing, as the window's page reads it while it polls): a plain replace is refused, save_record
    waits for the reader (shared.replace_retry); the window reads the record whole, then parses it (shared.read_json), and a read that
    fails is read again on the next call"""
    m = load(inst)
    F = fresh('t68')
    os.makedirs(F)
    rec = {'format': m.FORMAT, 'kind': 'portable', 'note': 'x' * 300000}
    m.save_record(F, rec)
    p = os.path.join(F, m.RECORD)
    check(68, 'a record saved and read back (shared.read_json)', m.load_record(F) == rec)
    held = open(p, 'rb')
    try:
        open(p + '.x', 'w').close()
        try: os.replace(p + '.x', p); plain = 'replaced'
        except PermissionError: plain = 'refused'
    finally:
        held.close()
        if os.path.exists(p + '.x'): os.remove(p + '.x')
    check(68, 'the owner\'s failure: while another process has the record open, a plain os.replace onto it is refused', plain == 'refused', plain)
    held = open(p, 'rb')
    timer = threading.Timer(1.2, held.close)
    rec2 = dict(rec, note='y')
    t0 = time.time()
    timer.start()
    try:
        m.save_record(F, rec2); saved = 'saved'
    except PermissionError as ex:
        saved = f'PermissionError {ex}'
    finally:
        timer.join(); held.close()
    took = time.time() - t0
    check(68, 'save_record with the record held open for 1.2 s: saved once the reader closes it, within the retry time', saved == 'saved'
          and m.load_record(F) == rec2 and 1.0 <= took < 4.5 and not os.path.exists(p + '.part'), f'{saved}, {took:.1f} s')
    core = importlib.import_module('pcapp.core')
    keep, real, calls = dict(core.L), core.shared.read_json, []
    def once(path):
        calls.append(path)
        if len(calls) == 1: raise PermissionError(13, 'Access is denied', path)
        return real(path)
    try:
        for k in ('rsig', 'rec'): core.L.pop(k, None)
        core.L['install'] = F
        core.shared.read_json = once
        a, b = core.record(), core.record()
    finally:
        core.shared.read_json = real
        core.L.clear(); core.L.update(keep)
    check(68, 'the window: a record read that fails gives {} once and is read again on the next call (before: {} until the file changed)',
          a == {} and (b or {}).get('note') == 'y' and len(calls) == 2, f'{len(calls)} reads')
    src = open(os.path.join(inst, 'sf3install.py'), encoding='utf-8').read()
    csrc = open(os.path.join(inst, 'pcapp', 'core.py'), encoding='utf-8').read()
    ssrc = open(os.path.join(inst, 'pcapp', 'setup_core.py'), encoding='utf-8').read()
    part_plain = [ln.strip() for ln in src.splitlines() if 'os.replace(' in ln and '.part' in ln]
    check(68, "the installer's .part saves use replace_retry (the program's copy_atomic keeps its own \"close SF3PC\" refusal); the "
              "record is read with shared.read_json by the installer, the window's setup check and its state",
          part_plain == ["os.replace(dst + '.part', dst)"] and 'replace_retry = shared.replace_retry' in src and 'r = shared.read_json(p)' in src
          and "L['rec'], L['rsig'] = shared.read_json(p), sig" in csrc and 'rec = shared.read_json(p)' in ssrc
          and 'def write_json(path, obj)' in csrc and csrc.count('shared.replace_retry(tmp, path)') == 3, str(part_plain))


def t70_no_audio(inst):
    """(26 Dec 2026, a player's R9 install that stopped at the banks step: "directory root, entry CDDA2: an entry at 375713 names no
    file the install keeps") Scenario 3 linked as its Track 1 .bin has no audio track: the audio track's entry (CDDA2) is empty at
    the data track's end and the banks are made; the .cue linked later is a change (its audio tracks), so S3's files step, the
    banks and the builder's image are made again, also for a record from before; a kept image without S3's audio track is built again"""
    m = load(inst)
    import discid, banks, hashlib
    F = fresh('t70')
    os.makedirs(F)
    # (a) the audio tracks an image has: a .cue's AUDIO tracks with their file's SHA-1; a plain image none
    t1, t2 = os.path.join(F, 'S3 (Track 1).bin'), os.path.join(F, 'S3 (Track 2).bin')
    open(t1, 'wb').write(bytes(2352 * 4))
    open(t2, 'wb').write(b'\x01' * 2352 * 3)
    cue, one = os.path.join(F, 'S3.cue'), os.path.join(F, 'one.cue')
    open(cue, 'w').write('FILE "S3 (Track 1).bin" BINARY\n  TRACK 01 MODE1/2352\n    INDEX 01 00:00:00\n'
                         'FILE "S3 (Track 2).bin" BINARY\n  TRACK 02 AUDIO\n    INDEX 00 00:00:00\n    INDEX 01 00:02:00\n')
    open(one, 'w').write('FILE "S3 (Track 1).bin" BINARY\n  TRACK 01 MODE1/2352\n    INDEX 01 00:00:00\n  TRACK 02 AUDIO\n'
                         '    INDEX 01 00:00:02\n')
    sha = lambda p: hashlib.sha1(open(p, 'rb').read()).hexdigest()
    tr = lambda c: [dict(n=n, mode=md, file=os.path.basename(f), sha1=sha(f)) for n, md, f in discid.tracks_of(c)]
    got = (discid.cue_audio(cue, tr(cue)), discid.cue_audio(one, tr(one)), discid.cue_audio(t1, tr(t1)), discid.cue_audio(os.path.join(F, 'x.iso'), []))
    check(70, "discid.cue_audio: a .cue's audio tracks with their file's SHA-1 (also one file with both tracks); a plain .bin or .iso none",
          got == ([[2, sha(t2)]], [[2, sha(t1)]], [], []), got)
    rec_new = dict(path=cue, audio=[[2, 'a']])
    rec_bin = dict(path=t1, tracks=[dict(n=1, mode='MODE1', sha1='t')])
    rec_cue = dict(path=cue, tracks=[dict(n=1, mode='MODE1/2352', sha1='t'), dict(n=2, mode='AUDIO', sha1='a')])
    check(70, "audio_of: the recorded audio tracks; a record from before: none for a plain image, a .cue's AUDIO files",
          m.audio_of(rec_new) == [[2, 'a']] and m.audio_of(rec_bin) == [] and m.audio_of(rec_cue) == [[2, 'a']] and m.audio_of(None) == [])
    # (b) the new place of CDDA2
    aud = [(2, 500, 650, '../S3/_disc/track02.bin', 0, 150)]
    try: banks.audio_entry(375713, 1818096, None, aud, 500); stale = ''
    except RuntimeError as ex: stale = str(ex)
    check(70, "banks.audio_entry: CDDA2 in S3's audio track when the install has one; without: empty at the data track's end (with or "
          "without the image's track 2); S3's audio track with an image that has none stops with a reason",
          banks.audio_entry(375713, 1818096, 375713, aud, 500) == (650, 1818096) and banks.audio_entry(375713, 1818096, None, [], 500) == (500, 0)
          and banks.audio_entry(375713, 1818096, 375713, [], 500) == (500, 0) and 'run the install again' in stale, stale)
    # (c) a kept builder's image without the audio track S3's folder has: its stamp goes
    G = os.path.join(F, 'inst')
    out = os.path.join(G, 'pipeline', 'banks')
    os.makedirs(out)
    os.makedirs(os.path.join(G, 'S3'))
    open(os.path.join(out, 'img.bin'), 'wb').write(bytes(2352 * 4))
    open(os.path.join(out, 'img_a.bin'), 'wb').write(bytes(2352 * 2))
    open(os.path.join(out, 'img.sf3sync.json'), 'w').write('{}')
    one_t = 'FILE "img.bin" BINARY\n  TRACK 01 MODE1/2352\n    INDEX 01 00:00:00\n'
    two_t = one_t + 'FILE "img_a.bin" BINARY\n  TRACK 02 AUDIO\n    INDEX 01 00:00:00\n'
    lay = os.path.join(G, 'S3', 'layout.txt')
    stamp = os.path.join(out, banks.STAMP)
    res = []
    for cue_text, s3_audio in ((one_t, True), (two_t, True), (one_t, False)):
        open(os.path.join(out, 'img.cue'), 'w').write(cue_text)
        open(lay, 'w').write('SF3PC-DISC 1\nDATA 1 MODE1/2352 0 4\n' + ('AUDIO 2 4 6 _disc/track02.bin\n' if s3_audio else '') + 'LEADOUT 6\n')
        open(stamp, 'w').write('{}')
        res.append((banks.kept_audio_stale(G, m.cue_tracks), os.path.isfile(stamp)))
    check(70, "banks.kept_audio_stale: an image with one track and S3's folder with its audio track: the stamp goes (the builder runs "
          "again); an image with the audio track, or S3 without one: kept", res == [(True, False), (False, True), (False, True)], res)
    # (d) an install: S3 linked as its .bin, then its .cue at another place (the same content): S3's files step and the banks again
    stub(m)
    plain = discid.identify

    def ident(path, cache=None, with_files=False):
        r = plain(path, cache, with_files)
        if os.path.basename(path).split('.')[0] == 'S3': r['audio'] = [[2, 'aS3']] if path.lower().endswith('.cue') else []
        return r
    discid.identify = ident
    nb, step_banks = [], m.step_banks

    def counted(folder, rec, discs):
        nb.append(1)
        return step_banks(folder, rec, discs)
    m.step_banks = counted
    H = fresh('t70i')

    def go(s3):
        return run_main(m, ['install', H, '--disc', f'S3={img(s3)}', '--disc', f'S1={img("S1.img")}', '--disc', f'S2={img("S2.img")}',
                            '--per-user', '--pointer', 'none', '--pipeline'])
    go('S3.bin')
    f0, b0 = COUNT.get('files', 0), len(nb)
    os.makedirs(os.path.join(H, 'pipeline', 'banks'), exist_ok=True)
    hs = os.path.join(H, 'pipeline', 'banks', banks.STAMP)
    open(hs, 'w').write('{}')
    rc, said = go('S3.cue')
    check(70, "S3's .cue after its .bin (the same content): its audio tracks are a change: S3's files step and the banks run again, the "
          "builder's kept image is dropped; nothing else", COUNT.get('files', 0) == f0 + 1 and len(nb) == b0 + 1 and not os.path.isfile(hs)
          and "audio tracks are not the record's (0 before, 1 now)" in said and 'nothing else is redone' in said,
          f'files +{COUNT.get("files", 0) - f0}, banks +{len(nb) - b0}, stamp {os.path.isfile(hs)}; ' + said[-300:])
    f1, b1 = COUNT.get('files', 0), len(nb)
    go('S3.cue')
    r = record(H)
    check(70, "the same .cue again: nothing runs again; the record holds S3's audio tracks", COUNT.get('files', 0) == f1 and len(nb) == b1
          and r['sources']['S3'].get('audio') == [[2, 'aS3']], f'files +{COUNT.get("files", 0) - f1}, banks +{len(nb) - b1}, {r["sources"]["S3"].get("audio")}')
    # a record from before (R9's: no `audio`), made from the .bin: the .cue runs them again too
    r['discs']['S3'] = r['sources']['S3']['path'] = img('S3.bin')
    r['sources']['S3'].pop('audio', None)
    json.dump(r, open(os.path.join(H, 'sf3pc_install.json'), 'w', encoding='utf-8'))
    f2, b2 = COUNT.get('files', 0), len(nb)
    go('S3.cue')
    check(70, "a record from before (no audio tracks recorded) made from S3's .bin, then the .cue: S3's files step and the banks again",
          COUNT.get('files', 0) == f2 + 1 and len(nb) == b2 + 1, f'files +{COUNT.get("files", 0) - f2}, banks +{len(nb) - b2}')
    # (the player's own steps) R9 run again with the .cue redid nothing but recorded the .cue as S3's source (its tracks with the
    # audio track); S3's folder stayed the .bin's (no AUDIO line in its layout): the folder counts
    r = record(H)
    r['sources']['S3'].pop('audio', None)
    r['discs']['S3'] = r['sources']['S3']['path'] = img('S3.cue')
    r['sources']['S3']['tracks'] = [dict(n=1, mode='MODE1/2352', sha1='tS3'), dict(n=2, mode='AUDIO', sha1='aS3')]
    json.dump(r, open(os.path.join(H, 'sf3pc_install.json'), 'w', encoding='utf-8'))
    lay = os.path.join(H, 'S3', 'layout.txt')
    open(lay, 'w').write('SF3PC-DISC 1\nDATA 1 MODE1/2352 0 4\nSYSTEM 1 _disc/system.bin\nLEADOUT 4\n')
    f3, b3 = COUNT.get('files', 0), len(nb)
    rc, said = go('S3.cue')
    check(70, "R9 run again with the .cue (the record's S3 source the .cue with its audio track, S3's folder the .bin's: no AUDIO "
          "line in its layout), then the fix with the .cue: S3's files step and the banks again",
          COUNT.get('files', 0) == f3 + 1 and len(nb) == b3 + 1 and "the install's S3 folder has 0" in said,
          f'files +{COUNT.get("files", 0) - f3}, banks +{len(nb) - b3}; ' + said[-240:])
    open(lay, 'w').write('SF3PC-DISC 1\nDATA 1 MODE1/2352 0 4\nSYSTEM 1 _disc/system.bin\nAUDIO 2 4 7 _disc/track02.bin\nLEADOUT 7\n')
    r = record(H)                       # (as the files step records what it wrote: the folder's hash check keeps it)
    if 'S3/layout.txt' in r.get('files', {}):
        r['files']['S3/layout.txt'] = dict(r['files']['S3/layout.txt'], size=os.path.getsize(lay), sha1=hashlib.sha1(open(lay, 'rb').read()).hexdigest())
    json.dump(r, open(os.path.join(H, 'sf3pc_install.json'), 'w', encoding='utf-8'))
    f4, b4 = COUNT.get('files', 0), len(nb)
    go('S3.cue')
    check(70, "S3's folder with its audio track (an AUDIO line in its layout) and the .cue again: nothing runs again",
          COUNT.get('files', 0) == f4 and len(nb) == b4, f'files +{COUNT.get("files", 0) - f4}, banks +{len(nb) - b4}')
    bsrc = open(os.path.join(inst, 'banks.py'), encoding='utf-8').read()
    ssrc = open(os.path.join(inst, 'sf3install.py'), encoding='utf-8').read()
    dsrc = open(os.path.join(inst, 'discid.py'), encoding='utf-8').read()
    check(70, "compose places CDDA2 by audio_entry; the banks step checks the kept image before the builder; identify records the audio tracks",
          'if old_lba >= ndata: return audio_entry(old_lba, old_size, t2, audio, data_end)' in bsrc
          and 0 < ssrc.find('banks.kept_audio_stale(folder, cue_tracks)') < ssrc.find('cue, recp, how = banks.run_builder(')
          and "r['audio'] = cue_audio(path, r['tracks'])" in dsrc)


def t71_disc_types(inst):
    """(26 Dec 2026, the owner's request) a disc image is taken as its .cue or as an .iso only: the file window lists those two; a
    typed path to another type is refused at once, naming the .cue beside a .bin that names it; a saved link to a .bin moves to
    that .cue, else setup's slot asks for a new file; the PC's Install refuses one; a moved link is the install's disc (no Update)"""
    load(inst)
    from pcapp import setup_core, dialogs, app, words
    srv = importlib.import_module('server')
    F = fresh('t71')
    os.makedirs(F)
    b1, b2, lone = os.path.join(F, 'S3 (Track 1).bin'), os.path.join(F, 'S3 (Track 2).bin'), os.path.join(F, 'lone.bin')
    for p in (b1, b2, lone): open(p, 'wb').write(bytes(2352))
    cue, other = os.path.join(F, 'S3.cue'), os.path.join(F, 'a_other.cue')
    open(cue, 'w').write('FILE "S3 (Track 1).bin" BINARY\n  TRACK 01 MODE1/2352\n    INDEX 01 00:00:00\n'
                         'FILE "S3 (Track 2).bin" BINARY\n  TRACK 02 AUDIO\n    INDEX 01 00:00:00\n')
    open(other, 'w').write('FILE other.bin BINARY\n  TRACK 01 MODE1/2352\n    INDEX 01 00:00:00\n')
    iso, img = os.path.join(F, 'S3.iso'), os.path.join(F, 'S3.img')
    open(iso, 'wb').write(bytes(2048))
    open(img, 'wb').write(bytes(2352))
    # (a) the file window: *.cue and *.iso, no all-files row
    seen = {}
    real = dialogs.subprocess.run

    def fake(cmd, **k):
        seen['filter'] = (k.get('env') or {}).get('SF3_PICK_FILTER')
        return type('R', (), dict(returncode=0, stdout=b'', stderr=b''))()
    dialogs.subprocess.run = fake
    try: dialogs.pick('disc')
    finally: dialogs.subprocess.run = real
    flt = seen.get('filter') or ''
    check(71, "the disc file window lists *.cue and *.iso only, with no all-files row", flt.endswith('|*.cue;*.iso') and flt.count('|') == 1, flt)
    # (b) the plain message
    R = {n: setup_core.disc_refusal(p) for n, p in (('cue', cue), ('iso', iso), ('CUE', os.path.join(F, 'UP.CUE')), ('none', ''),
                                                    ('b1', b1), ('b2', b2), ('lone', lone), ('img', img), ('chd', os.path.join(F, 'gone.chd')))}
    check(71, "disc_refusal: none for a .cue or .iso (any case, or no path); a .bin: the .cue in its folder that names it (a .cue "
          "naming another file passed over); a .bin with none, an .img, a typed .chd: the plain message",
          not R['cue'] and not R['iso'] and not R['CUE'] and not R['none']
          and R['b1'] == words.t('msg.disc_type_cue', name='S3 (Track 1).bin', cue='S3.cue') and "S3.cue" in R['b2']
          and R['lone'] == words.t('msg.disc_type', name='lone.bin') and 'S3.img' in R['img'] and 'gone.chd' in R['chd']
          and '{' not in R['b1'] + R['lone'] and R['b1'] != 'msg.disc_type_cue', R)
    check(71, "cue_file_names: quoted and unquoted FILE lines", setup_core.cue_file_names(cue) == ['S3 (Track 1).bin', 'S3 (Track 2).bin']
          and setup_core.cue_file_names(other) == ['other.bin'] and setup_core.cue_file_names(os.path.join(F, 'no.cue')) == [])
    # (c) setup's page server: refused at once, no identify run
    out = srv.api('/api/scan', {'file': b1}, {})
    gone = srv.api('/api/scan', {'file': os.path.join(F, 'gone.cue')}, {})
    check(71, "setup's /api/scan: a typed .bin refused at once (no job), naming the .cue; a .cue that isn't there: not found as before",
          out.get('started') is False and 'job' not in out and 'S3.cue' in (out.get('refused') or '') and gone.get('missing') is True, (out, gone))
    # (d) saved links: a .bin moves to its .cue, one without is left out (the slot asks for a new file)
    check(71, "saved_disc: a .cue or .iso as it is; a .bin: the .cue that names it; a .bin with none: ''",
          setup_core.saved_disc(b1) == cue and setup_core.saved_disc(b2) == cue and setup_core.saved_disc(lone) == ''
          and setup_core.saved_disc(cue) == cue and setup_core.saved_disc(iso) == iso and setup_core.saved_disc('') == '')
    G = os.path.join(F, 'inst')
    os.makedirs(G)
    with open(os.path.join(G, setup_core.RECORD), 'w', encoding='utf-8') as f:
        json.dump({'discs': {'S3': b1, 'S1': lone, 'S2': cue}, 'linked': {'S3': b1}, 'steps': {}}, f)
    e = setup_core.existing(G)
    check(71, "existing: the record's links as the page takes them (page_discs, page_linked) and the one left out (dropped); its "
          "discs as recorded", e.get('page_discs') == {'S3': cue, 'S1': '', 'S2': cue} and e.get('page_linked') == {'S3': cue}
          and e.get('dropped') == {'S1': 'lone.bin'} and e.get('discs') == {'S3': b1, 'S1': lone, 'S2': cue}, e)
    # (e) pcapp: Install and Update refuse one; /api/pc/identify refuses at once; a moved link is the install's disc
    try: setup_core.refuse_disc_types({'discs': {'S3': cue}, 'linked': {'S3': b1}}); e1 = ''
    except RuntimeError as ex: e1 = str(ex)
    try: setup_core.refuse_disc_types({'discs': {'S3': cue, 'S1': iso}, 'linked': {'S3': iso}}); e2 = ''
    except RuntimeError as ex: e2 = 'refused: ' + str(ex)
    ident = app.r_identify(None, {'file': img}, {})
    check(71, "pcapp: an Install or Update body with a .bin is refused with the plain message, .cue and .iso pass; /api/pc/identify "
          "refuses an .img at once", 'S3.cue' in e1 and not e2 and ident.get('started') is False and 'S3.img' in (ident.get('refused') or ''),
          (e1, e2, ident))
    check(71, "same_disc: the same path, or the .cue beside the install's .bin that names it; not a .cue naming another file",
          app.same_disc(cue, b1) and app.same_disc(b1, b1) and not app.same_disc(other, b1) and not app.same_disc(cue, lone)
          and not app.same_disc(cue, ''))

    class Paths:
        def __init__(self, discs): self.s = {'discs': dict(discs), 'other': 1}; self.saved = []
        def load_settings(self): return json.loads(json.dumps(self.s))
        def save_settings(self, ch): self.saved.append(ch); self.s.update(ch); return self.s
    P = Paths({'S3': b1, 'S1': lone, 'S2': iso, 'PD': ''})
    moved = app.migrate_saved_discs(P)
    Q = Paths({'S3': cue})
    check(71, "migrate_saved_discs: the Builder's saved .bin link moves to its .cue; one with none stays (for the Saturn side); "
          "nothing saved when nothing moves", moved == {'S3': [b1, cue]} and P.s['discs'] == {'S3': cue, 'S1': lone, 'S2': iso, 'PD': ''}
          and len(P.saved) == 1 and app.migrate_saved_discs(Q) == {} and Q.saved == [], (moved, P.s, Q.saved))
    st = {'settings': {'discs': {'S3': cue, 'S1': lone, 'S2': ''}}}
    dt = app.disc_types(st)
    check(71, "disc_types: the page's discs the PC does not take, with the plain message (the Link step's PC detail)",
          list(dt) == ['S1'] and dt['S1'] == words.t('msg.disc_type', name='lone.bin'), dt)
    import types as _types
    had = app.B.get('discs', None)
    try:
        app.B['discs'] = _types.SimpleNamespace(identify=lambda path, chosen=False: None)    # (SF3 Decomp 3b439765's Builder)
        dt_new = app.disc_types(st)
        app.B['discs'] = _types.SimpleNamespace(identify=lambda path: None)                  # (an older Builder)
        dt_old = app.disc_types(st)
    finally:
        if had is None: app.B.pop('discs', None)
        else: app.B['discs'] = had
    check(71, "disc_types: nothing when the Builder refuses the type on its own card (identify's CHOSEN: one message); "
          "an older Builder's card gets the PC's", dt_new == {} and dt_old == dt, (dt_new, dt_old))
    import inspect
    rsrc = inspect.getsource(app.r_state)
    check(71, "/api/pc/state (the state the page's modules read, common.js refreshState) and the state hook both carry "
          "disc_types and disc_moved", "'disc_types': disc_types(), 'disc_moved': L.get('disc_moved') or {}" in rsrc
          and "'disc_types': disc_types(st), 'disc_moved': L.get('disc_moved') or {}" in inspect.getsource(app.state_hook), rsrc[-400:])
    usrc = inspect.getsource(app.update_offer)
    check(71, "update_offer: no Update for a page's disc that is the install's (same_disc) or that the PC does not take",
          'not same_disc(path, have.get(slot))' in usrc and 'not setup_core.disc_refusal(path)' in usrc
          and 'setup_core.refuse_disc_types(b)' in inspect.getsource(app.r_install) and 'setup_core.refuse_disc_types(b)' in inspect.getsource(app.r_update))
    # (f) the texts and the pages
    gui = os.path.join(inst, 'gui')
    wx = {r[0].strip(): r[2] for r in words.read_xlsx(os.path.join(gui, 'text', 'wording.xlsx'))}
    mirror = dict(ln.rstrip('\r\n').split('\t', 1) for ln in open(os.path.join(gui, 'text', 'wording.txt'), encoding='utf-8') if '\t' in ln)
    keys = ('msg.disc_type', 'msg.disc_type_cue', 'ui.discs.wrong_type', 'ui.discs.saved_dropped', 'pcapp.disc.refused', 'pcapp.disc.moved')
    named = ('ui.discs.intro', 'ui.discs.path_placeholder', 'msg.dialog.disc_images')
    check(71, "the wording: the new keys in wording.xlsx and its mirror alike; the disc texts name .cue and .iso, not .bin",
          all(k in wx and wx[k] == mirror.get(k) for k in keys + named) and all('.bin' not in wx[k] and '.iso' in wx[k] for k in named),
          [(k, wx.get(k)) for k in named])
    js = open(os.path.join(gui, 'static', 'app.js'), encoding='utf-8').read()
    dj = open(os.path.join(inst, 'pcapp', 'static', 'js', 'disc.js'), encoding='utf-8').read()
    check(71, "the pages: setup's identify takes a refusal and its card shows it; Carry on takes the record's links as the page "
          "takes them and opens the discs step when one was left out; the Link step's PC detail shows a refusal and a moved link",
          "else if (r.refused) info = { refused: r.refused };" in js and "if (info.refused) return out(['bad', t('ui.discs.wrong_type')]" in js
          and 'e.page_discs || e.discs' in js and 'goStep(Object.keys(S.dropped).length ? 0 : 2);' in js
          and "t('ui.discs.saved_dropped'" in js and 'st.disc_types && st.disc_types[slot]' in dj and "t('pcapp.disc.moved'" in dj)


def t72_change_discs(inst):
    """(26 Dec 2026, the lead: A) the builder's check refused a new install's discs, nothing built: the record keeps what the tries
    made, setup's "Change the discs" removes only that (nothing of the tries is left, the player's own files stay); a run whose
    check passes drops the note; a folder that holds an install gets the plain refusal; the pages: the button only then"""
    m = load(inst)
    stub(m)
    from pcapp import setup_core
    m.step_banks = lambda folder, rec, discs: None
    old_hook = os.environ.get('SF3PC_TEST_STEPS')
    os.environ['SF3PC_TEST_STEPS'] = 'preflight=fail'
    try:
        args = ('--per-user', '--pointer', 'none', '--pipeline')
        F = fresh('t72')
        os.makedirs(os.path.join(F, 'saves'))
        open(os.path.join(F, 'saves', 'mine.sav'), 'wb').write(b'x')        # (the player's own file: allowed in a new install's folder)
        rc, out = install(m, F, *args, discs=('S3', 'S1', 'S2'))
        made = (json.load(open(os.path.join(F, m.RECORD), encoding='utf-8')).get('refused_new') or {}).get('made')
        check(72, 'a refused new install: exit 2, "@json" says so, the record notes what the try made (not the player\'s saves)',
              rc == 2 and '"preflight_refused": true' in out and '"new_install": true' in out and isinstance(made, list)
              and m.RECORD in made and 'logs' in made and 'saves' not in made, (rc, made, out[-300:]))
        rc2, out2 = install(m, F, *args, discs=('S3', 'S1', 'S2'))
        made2 = json.load(open(os.path.join(F, m.RECORD), encoding='utf-8'))['refused_new']['made']
        check(72, 'Try again, refused again: still a new install, the first try\'s names kept', rc2 == 2 and '"new_install": true' in out2
              and set(made2) >= set(made) and 'saves' not in made2, (rc2, made2))
        r = setup_core.forget_refused(F)
        left = sorted(os.listdir(F))
        check(72, 'Change the discs: what the tries made is removed, the player\'s saves stay, the preflight log\'s text comes back',
              left == ['saves'] and os.path.isfile(os.path.join(F, 'saves', 'mine.sav')) and 'test hook' in r['log']
              and m.RECORD in r['removed'], (left, r['removed'], r['log'][-200:]))
        try: setup_core.forget_refused(F); e1 = ''
        except RuntimeError as ex: e1 = str(ex)
        check(72, '... once more: nothing to remove, refused in words', 'nothing was removed' in e1, e1)
        H = fresh('t72c')
        install(m, H, *args, discs=('S3', 'S1', 'S2'))
        rc3, out3 = install(m, H, *(args + ('--no-preflight',)), discs=('S3', 'S1', 'S2'))
        rec3 = json.load(open(os.path.join(H, m.RECORD), encoding='utf-8'))
        try: setup_core.forget_refused(H); e2 = ''
        except RuntimeError as ex: e2 = str(ex)
        check(72, 'a run after the refusal whose check passes (here: none) drops the note; Change the discs then removes nothing',
              rc3 == 0 and 'refused_new' not in rec3 and 'nothing was removed' in e2 and os.path.isfile(os.path.join(H, m.RECORD)), (rc3, e2, out3[-200:]))
        G = fresh('t72d')
        rc5, _ = install(m, G, '--per-user', '--pointer', 'none', discs=('S3',))          # (an S3-only install: no banks)
        rc4, out4 = install(m, G, *args, discs=('S3', 'S1', 'S2'))
        n_before = sorted(os.listdir(G))
        try: setup_core.forget_refused(G); e3 = ''
        except RuntimeError as ex: e3 = str(ex)
        check(72, 'a folder that holds an install, refused by the check: the plain refusal (new_install false), nothing removed',
              rc5 == 0 and rc4 == 2 and '"new_install": false' in out4 and 'nothing was removed' in e3 and sorted(os.listdir(G)) == n_before, (rc5, rc4, e3, out4[-200:]))
    finally:
        if old_hook is None: os.environ.pop('SF3PC_TEST_STEPS', None)
        else: os.environ['SF3PC_TEST_STEPS'] = old_hook
    js = open(os.path.join(inst, 'gui', 'static', 'app.js'), encoding='utf-8').read()
    srv = open(os.path.join(inst, 'gui', 'server.py'), encoding='utf-8').read()
    check(72, "the pages: the button only when the check refused a new install's discs; back to the discs with the choices kept, "
          "the step buttons as before a run; the tries before keep their lines and log; /api/forget refused while a run goes on",
          "R.refused = !!(j.facts && j.facts.preflight_refused && j.facts.new_install);" in js and "R.refused ? h('button'" in js
          and "t('ui.run.change_discs')" in js and "S.run = null; S.result = null; S.started = false;" in js
          and "S.earlier.push(" in js and "cause: { ...R.cause, log: '' }, log: kept.log || ''" in js and "t('ui.run.before_change'" in js and "refused: false" in js
          and "if path == '/api/forget':" in srv and "setup_core.forget_refused(body.get('folder', ''))" in srv
          and "'/api/launcher', '/api/forget') + GET_API" in srv)


def t73_hq_rows(inst):
    """(26 Dec 2026, SF3 Decomp O208, 483f8d50) a Scenario 3 headquarters scene file whose own copy of X022's field rows the space
    pass moved with the sheets keeps its scene unit (banks.rows_only): only the rows' entries may differ from S3's own bytes"""
    m = load(inst)
    import banks
    # SYNTHETIC: an X022 whose 60 rows are (character k, file 0x200 + k) and entries k x 16 + t; a scene file with a counting
    # pattern and a copy of 12 of the rows at 0x1A00 (the pass moves entries in place: the same size)
    at = banks.X022_ROWS_AT
    x022 = bytearray(at + 60 * 28 + 64)
    for k in range(60):
        struct.pack_into('>hH', x022, at + 28 * k, k, 0x200 + k)
        for t in range(6): struct.pack_into('>HH', x022, at + 28 * k + 4 + 4 * t, k * 16 + t, 0x40 + t)
    x022 = bytes(x022)
    orig = bytearray((k * 5 + 1) & 0xFF for k in range(0x3000))
    orig[0x1A00:0x1A00 + 12 * 28] = x022[at + 28 * 20:at + 28 * 32]
    orig = bytes(orig)
    moved = bytearray(orig)
    for k in range(12): struct.pack_into('>H', moved, 0x1A00 + 28 * k + 4 + 16, 0x0D00 + k)      # (tier 2, variant 0: the sector)
    moved = bytes(moved)
    check(73, "the rows' sectors moved, nothing else: the scene keeps its unit", banks.rows_only(orig, moved, x022)
          and banks.s3_scene_unit('X1FNKA6.BIN', moved, orig, x022) == 's3sc_x1fnka6')
    size = bytearray(moved); struct.pack_into('>H', size, 0x1A00 + 28 * 2 + 6, 0x41)
    one = bytearray(moved); one[0x0400] ^= 1
    check(73, "a size halfword changed, or one more byte outside the rows: no unit, and the setup log's line names the scene",
          not banks.rows_only(orig, bytes(size), x022) and banks.s3_scene_unit('X1FNKA6.BIN', bytes(one), orig, x022) is None
          and banks.s3_scene_unit('X022.BIN', moved, orig, x022) is None and banks.no_c_line([]) is None
          and 'X1FNKA6.BIN' in (banks.no_c_line(['X1FNKA6.BIN']) or '') and 'without their C' in banks.no_c_line(['X1FNKA6.BIN']))
    other = bytearray(moved); other[0x0400] ^= 1
    pair = bytearray(moved); struct.pack_into('>H', pair, 0x1A00 + 28 * 3 + 2, 0x2FF)
    lone = bytearray(orig); lone[0x2800:0x2800 + 4 * 28] = x022[at + 28 * 5:at + 28 * 9]
    lone2 = bytearray(lone); struct.pack_into('>H', lone2, 0x2800 + 28 * 3 + 20, 0x0E00)
    check(73, "a change outside the rows, a row's pair changed, four rows (not a table), the same bytes, another size: not one",
          not banks.rows_only(orig, bytes(other), x022) and not banks.rows_only(orig, bytes(pair), x022)
          and not banks.rows_only(bytes(lone), bytes(lone2), x022) and not banks.rows_only(orig, orig, x022)
          and not banks.rows_only(orig, moved + b'\0', x022) and not banks.rows_only(orig, moved, x022[:at]))
    src = open(os.path.join(inst, 'banks.py'), encoding='utf-8').read()
    check(73, "compose: a root S3 scene file (X1) of S3's size whose bytes pass rows_only against S3's X022.BIN is laid out with its "
          "unit s3sc_<name>, so its UNIT row has this file's CRC",
          "and (unit := s3_scene_unit(name, data, open(os.path.join(s3_dir, name), 'rb').read(), s3_x022()))):" in src
          and "if not dpath and name in s3 and name.upper().startswith('X1'): noc.append(name)" in src
          and "if no_c_line(noc): say(no_c_line(noc))" in src and "open(os.path.join(s3_dir, 'X022.BIN'), 'rb').read()" in src)
    # SYNTHETIC: the builder's compile of the same scene: other bytes, its table at 0x2200 with the moved sectors (compose's
    # 'new/S3' branch keeps S3's own bytes for such a file; hq_rows_taken puts the image's sectors into them)
    built = bytearray((k * 7 + 3) & 0xFF for k in range(0x2C00))
    built[0x2200:0x2200 + 12 * 28] = moved[0x1A00:0x1A00 + 12 * 28]
    built = bytes(built)
    got = banks.hq_rows_taken(orig, built, x022)
    check(73, "a built file (other bytes, its table elsewhere, sectors moved): S3's own bytes with its sectors, and the unit",
          got == moved and banks.s3_scene_unit('X1ASPI_H.BIN', got, orig, x022) == 's3sc_x1aspi_h'
          and banks.x022_tables(orig, x022) == [(0x1A00, 12)] and banks.x022_tables(built, x022) == [(0x2200, 12)])
    bsize = bytearray(built); struct.pack_into('>H', bsize, 0x2200 + 28 * 4 + 10, 0x77)
    bpair = bytearray(built); struct.pack_into('>H', bpair, 0x2200 + 28 * 1 + 2, 0x2FF)
    bshort = bytearray(built); bshort[0x2200 + 11 * 28:0x2200 + 12 * 28] = bytes(28)
    btwo = bytearray(built); btwo[0x0400:0x0400 + 5 * 28] = x022[at + 28 * 40:at + 28 * 45]
    bsame = bytearray(built); bsame[0x2200:0x2200 + 12 * 28] = orig[0x1A00:0x1A00 + 12 * 28]
    check(73, "nothing taken from a built file whose table has another size halfword, another pair, fewer rows, a second table, "
          "or the same sectors; such a file's rows differ, so the setup log's line names it",
          all(banks.hq_rows_taken(orig, bytes(b), x022) is None for b in (bsize, bpair, bshort, btwo, bsame, b'', orig))
          and banks.x022_rows_bytes(bytes(bsize), x022) != banks.x022_rows_bytes(orig, x022)
          and banks.x022_rows_bytes(bytes(bsame), x022) == banks.x022_rows_bytes(orig, x022)
          and banks.rows_kept_line([]) is None and 'X1ASPI_H.BIN' in (banks.rows_kept_line(['X1ASPI_H.BIN']) or ''))
    check(73, "compose: an S3 scene file the builder compiled (X1, root) gets the image's sectors in S3's own bytes, its unit and "
          "UNIT row; a built file whose rows differ more is named",
          "taken = hq_rows_taken(mine, built, s3_x022())" in src
          and "if taken and (unit := s3_scene_unit(name, taken, mine, s3_x022())): src = put(dpath, name, taken)" in src
          and "elif x022_rows_bytes(built, s3_x022()) != x022_rows_bytes(mine, s3_x022()): hqx.append(name)" in src
          and "if rows_kept_line(hqx): say(rows_kept_line(hqx))" in src)


TESTS = {1: t1_saves, 2: t2_folder, 3: t3_sectors, 4: t4_encoding, 5: t5_dropped, 6: t6_upgrade, 7: t7_reidentify, 11: t11_stamp,
         13: t13_oserror, 15: t15_kind, 16: t16_program, 17: t17_unit_table,
         8: t8, 9: t9_lock, 12: t12_cue, 14: t14_long, 18: t18_upgrade_banks, 20: t20_relative, 21: t21_dialog_lock, 22: t22_same_disc,
         23: t23_cleanups, 24: t24_pointer, 26: t26_shortcut, 27: t27_preflight, 28: t28_directory_room, 29: t29_dir_tables,
         30: t30_relink_back, 31: t31_patch_folder, 32: t32_patch_plan, 33: t33_files_from_folder, 34: t34_trv_patch, 35: t35_patch_env, 36: t36_trv_english,
         37: t37_launcher, 41: t41_launcher_direct, 47: t47_profile_data, 48: t48_renames, 49: t49_new_game, 50: t50_review_fixes,
         51: t51_launcher_exe, 52: t52_moved_install, 53: t53_pcapp, 54: t54_translation_update, 55: t55_page_modules, 56: t56_preset_template,
         57: t57_launch_editions, 58: t58_front_door, 59: t59_art, 60: t60_town_guide, 61: t61_font_pack, 62: t62_item_texts,
         63: t63_stopped_update, 64: t64_licence_files, 65: t65_saturn_images, 66: t66_toolchain_source,
         68: t68_record_replace,
         70: t70_no_audio,
         71: t71_disc_types,
         72: t72_change_discs,
         73: t73_hq_rows,
         99: t25_leftovers}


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
    if sys.argv[1:2] == ['--t53-child']:                 # (finding 53: one builder export's process)
        try: t53_child(*sys.argv[2:5], sys.argv[5] or None)
        finally: shutil.rmtree(SCRATCH, ignore_errors=True)
        os._exit(0)                                       # (the builder's threads: the job runner's are daemons)
    if sys.argv[1:2] == ['--t53-oneapp']:                # (finding 53: the one app's server)
        try: t53_oneapp_child(*sys.argv[2:5])
        finally: shutil.rmtree(SCRATCH, ignore_errors=True)
        sys.exit(0)
    main()
