"""The program's side of the launcher (docs/INSTALL.md "The launcher"): --list-switches and sf3pc.ini's [run] opts, checked
on a built sf3pc64.exe and an install folder (headless, a few frames each):

    python -I p0/tests/runopts_check.py EXE INSTALL [--out DIR]

1. --list-switches: JSON (format sf3pc-switches), every switch once, its default an integer, fixed a bool, its class Live,
   On load or New game; no disc needed;
2. sf3pc.ini's [run] opts naming a switches file (one switch of the list, at its default): the start says the file was taken
   and how many switches it set, as --opts would set them;
3. [run] opts naming a file that isn't there: the start says so and goes on with the install's own switches (exit 0);
4. a --opts FILE on the command line: the ini's [run] opts is not read;
5. no [run] opts: nothing is said about it.
Every run gets its own --config FILE and --saves DIR under OUT, so nothing is written beside the program or into the
install. Exit 0 when every check passes.
"""
import os, sys, json, argparse, subprocess

CLASSES = ('Live', 'On load', 'New game')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('exe')
    ap.add_argument('install')
    ap.add_argument('--out', default=os.path.join(os.environ.get('TMP') or '.', 'runopts_check'))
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

    def run(name, ini_text, extra=()):
        cfg = os.path.join(out, name + '.ini')
        with open(cfg, 'w', encoding='utf-8', newline='\n') as f: f.write(ini_text)
        args = [a.exe, a.install, '--headless', '--frames', '30', '--config', cfg, '--saves', os.path.join(out, 'saves')] + list(extra)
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
    print('runopts_check:', 'PASS' if not bad else f'FAIL ({len(bad)})')
    sys.exit(1 if bad else 0)


if __name__ == '__main__':
    main()
