"""The program's side of the launcher (docs/INSTALL.md "The launcher"): --list-switches and sf3pc.ini's [run] opts, checked
on a built sf3pc64.exe and an install folder (headless, a few frames each):

    python -I p0/tests/runopts_check.py EXE INSTALL [--out DIR] [--banks NAME]

1. --list-switches: JSON (format sf3pc-switches), every switch once, its default an integer, fixed a bool, its class Live,
   On load or New game; no disc needed;
2. sf3pc.ini's [run] opts naming a switches file (one switch of the list, at its default): the start says the file was taken
   and how many switches it set, as --opts would set them;
3. [run] opts naming a file that isn't there: the start says so and goes on with the install's own switches (exit 0);
4. a --opts FILE on the command line: the ini's [run] opts is not read;
5. no [run] opts: nothing is said about it;
6. --update-ini (launcher phase 3): an existing sf3pc.ini gets the keys it lacks with their defaults and comments, at the
   end of their sections, every line it had kept; a second run adds nothing;
7. [run] banks, started with no disc (the install from --install-pointer): a folder with no layout.txt refuses the start
   (exit 1, said); empty: the install's own banks; with --banks NAME (a profile's own data folder in INSTALL, made by
   tools/installer/profdata.py) the start opens it in place of the install's banks/ and runs;
8. [saves] folder (no disc, no game: --import-saves of an empty cartridge image, which says the folder it imported into):
   a relative folder is the ini's folder's, not the working folder's (the program is started from another folder); a
   full path is kept; --saves DIR wins over the ini.
Every run gets its own --config FILE and --saves DIR (8: its own folder) under OUT, so nothing is written beside the
program or into the install. Exit 0 when every check passes.
"""
import os, sys, json, argparse, subprocess

CLASSES = ('Live', 'On load', 'New game')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('exe')
    ap.add_argument('install')
    ap.add_argument('--out', default=os.path.join(os.environ.get('TMP') or '.', 'runopts_check'))
    ap.add_argument('--banks', help="a profile's own data folder in INSTALL (banks-<profile>) to start through [run] banks")
    a = ap.parse_args()
    out = os.path.abspath(a.out)
    os.makedirs(out, exist_ok=True)
    bad = []

    def check(what, ok, detail=''):
        print(('PASS  ' if ok else 'FAIL  ') + what + ('' if ok else f'  [{detail}]'))
        if not ok: bad.append(what)

    r = subprocess.run([a.exe, '--list-switches'], capture_output=True, timeout=60)
    try:
        d = json.loads(r.stdout.decode('utf-8'))
    except ValueError as e:
        d = {}
        check('--list-switches prints JSON', False, str(e))
    sw = d.get('switches') or []
    names = [x.get('name') for x in sw]
    check('--list-switches: exit 0, format sf3pc-switches, count = the list', r.returncode == 0 and d.get('format') == 'sf3pc-switches'
          and d.get('count') == len(sw) > 0, f'{r.returncode} {d.get("format")} {d.get("count")} {len(sw)}')
    check('every switch once, with an integer default, fixed true or false, and a class',
          len(set(names)) == len(names) and all(isinstance(x.get('default'), int) and isinstance(x.get('fixed'), bool)
                                                and x.get('class') in CLASSES for x in sw),
          str([x for x in sw if x.get('class') not in CLASSES][:3]))
    pick = next((x for x in sw if not x['fixed']), None)

    def run(name, ini_text, extra=(), disc=True):
        cfg = os.path.join(out, name + '.ini')
        with open(cfg, 'w', encoding='utf-8', newline='\n') as f: f.write(ini_text)
        args = [a.exe] + ([a.install] if disc else []) + ['--headless', '--frames', '30', '--config', cfg, '--saves', os.path.join(out, 'saves')] + list(extra)
        p = subprocess.run(args, capture_output=True, timeout=600)
        return p.returncode, (p.stdout + p.stderr).decode('utf-8', 'replace')

    if pick:
        f = os.path.join(out, 'profile.txt')
        with open(f, 'w', encoding='utf-8', newline='\n') as fh: fh.write(f'# test\n{pick["name"]}={pick["default"]}\n')
        rc, log = run('given', f'[run]\nopts = {f}\n')
        check("[run] opts: the file's switches set before the game starts, said on the log", rc == 0
              and "switches from sf3pc.ini's [run] opts (the last profile): " + f + ': 1 set' in log, log[-400:])
        rc, log = run('relative', '[run]\nopts = profile.txt\n')
        check("[run] opts: a relative path is the ini's folder's", rc == 0 and ': 1 set' in log and 'profile.txt' in log, log[-400:])
        rc, log = run('cmdline', f'[run]\nopts = {f}\n', ['--opts', f])
        check('a --opts FILE on the command line: [run] opts is not read', rc == 0 and "[run] opts" not in log, log[-400:])
    missing = os.path.join(out, 'not_there.txt')
    rc, log = run('missing', f'[run]\nopts = {missing}\n')
    check("[run] opts naming no file: said, and the start goes on with the install's switches", rc == 0
          and f"sf3pc.ini's [run] opts: {missing} cannot be read: the install's own switches are used" in log, log[-400:])
    rc, log = run('none', '[run]\npacing = 1\n')
    check('no [run] opts: nothing about it', rc == 0 and '[run] opts' not in log, log[-400:])
    # 6. --update-ini
    cfg = os.path.join(out, 'update.ini')
    head = '# my own settings\n[video]\nscale = 3               # mine\n'
    with open(cfg, 'w', encoding='utf-8', newline='\n') as f: f.write(head + '\n[run]\npacing = 0\n')
    r = subprocess.run([a.exe, '--update-ini', '--config', cfg], capture_output=True, timeout=60)
    txt = open(cfg, encoding='utf-8').read()
    lines = txt.split('\n')
    at = lambda key: next((i for i, x in enumerate(lines) if x.startswith(key + ' ')), -1)
    check('--update-ini: the missing keys added (exit 0, said), the file\'s own lines and values kept', r.returncode == 0
          and b'added' in r.stdout and txt.startswith(head) and 'pacing = 0' in lines and 'pacing = 1' not in txt
          and at('cartridge') > 0 and at('banks') > 0, txt[:600])
    check('--update-ini: a missing key goes into its own section with its comment; a missing section at the end',
          '[saves]' in lines and lines.index('[run]') < at('banks') < lines.index('[saves]') and lines.index('[video]') < at('vsync') < lines.index('[run]')
          and lines.index('[saves]') > lines.index('[run]') and '# ' in lines[at('banks')], txt[:800])
    r2 = subprocess.run([a.exe, '--update-ini', '--config', cfg], capture_output=True, timeout=60)
    check('--update-ini a second time: nothing added, the file unchanged', r2.returncode == 0 and open(cfg, encoding='utf-8').read() == txt
          and b'added' not in r2.stdout, r2.stdout.decode('utf-8', 'replace')[-300:])
    # 7. [run] banks (no disc given: the install from a pointer)
    ptr = os.path.join(out, 'pointer.json')
    with open(ptr, 'w', encoding='utf-8') as f: json.dump({'format': 1, 'install': os.path.abspath(a.install)}, f)
    rc, log = run('banks_missing', '[run]\nbanks = banks-not-there\n', ['--install-pointer', ptr], disc=False)
    check("[run] banks naming a folder with no layout.txt: the start is refused (exit 1), said", rc == 1
          and "sf3pc.ini's [run] banks: " in log and 'has no layout.txt' in log, log[-400:])
    rc, log = run('banks_empty', '[run]\nbanks =\n', ['--install-pointer', ptr], disc=False)
    check("[run] banks empty: the install's own banks, nothing said about it", rc == 0 and '[run] banks' not in log, log[-400:])
    if a.banks:
        rc, log = run('banks_given', f'[run]\nbanks = {a.banks}\n', ['--install-pointer', ptr], disc=False)
        check(f"[run] banks = {a.banks}: the start opens that folder and runs", rc == 0
              and "the last profile's own data from sf3pc.ini's [run] banks: " in log and a.banks in log, log[-400:])
    # 8. [saves] folder: an empty cartridge image imported (nothing written), the folder taken said on the log
    img = os.path.join(out, 'empty.bcr')
    r = subprocess.run([a.exe, '--export-saves', img, '--format', 'bcr', '--saves', os.path.join(out, 'empty_saves')],
                       capture_output=True, timeout=60)
    check('an empty cartridge image for the [saves] checks (--export-saves)', r.returncode == 0 and os.path.isfile(img),
          (r.stdout + r.stderr).decode('utf-8', 'replace')[-300:])
    other = os.path.join(out, 'elsewhere')
    os.makedirs(other, exist_ok=True)

    def imported_into(name, ini_text, extra=()):
        cfg = os.path.join(out, name + '.ini')
        with open(cfg, 'w', encoding='utf-8', newline='\n') as f: f.write(ini_text)
        p = subprocess.run([a.exe, '--import-saves', img, '--config', cfg] + list(extra), capture_output=True, timeout=60, cwd=other)
        log = (p.stdout + p.stderr).decode('utf-8', 'replace')
        got = next((x.split(' imported into ', 1)[1].strip() for x in log.splitlines() if ' imported into ' in x), None)
        return p.returncode, got, log

    same = lambda x, y: x is not None and os.path.normcase(os.path.normpath(x)) == os.path.normcase(os.path.normpath(y))
    rc, got, log = imported_into('saves_rel', '[saves]\nfolder = rel_saves\n')
    check("[saves] folder: a relative folder is the ini's folder's (the program started from another folder)", rc == 0
          and same(got, os.path.join(out, 'rel_saves')), log[-400:])
    full = os.path.join(out, 'full_saves')
    rc, got, log = imported_into('saves_full', f'[saves]\nfolder = {full}\n')
    check('[saves] folder: a full path is kept', rc == 0 and same(got, full), log[-400:])
    rc, got, log = imported_into('saves_cl', '[saves]\nfolder = rel_saves\n', ['--saves', os.path.join(out, 'cl_saves')])
    check('--saves DIR wins over [saves] folder', rc == 0 and same(got, os.path.join(out, 'cl_saves')), log[-400:])
    print('runopts_check:', 'PASS' if not bad else f'FAIL ({len(bad)})')
    sys.exit(1 if bad else 0)


if __name__ == '__main__':
    main()
