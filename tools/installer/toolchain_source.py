"""The Saturn compilers' complete source beside a setup (22 Dec 2026; the lead's choice A of PC Native's source_offer_plan).

A setup's saturn_toolchain folder (release.py step_toolchain) holds GCC and binutils for the SH-2 and the 68000, built here from
the GNU release archives by SF3 Decomp's tools/build_toolchain_sh2.sh and tools/drv68k/build_toolchain.sh, and DLLs from MSYS2's
mingw64 packages. Their licences (the GNU GPL version 3, the LGPL) ask for the corresponding source with the programs. make()
writes the folder SF3PC-toolchain-source beside the setup folder (it goes wherever the setup goes) and the setup's notices:

    SF3PC-toolchain-source/  the GNU archives the build scripts name (their SHA-256 equal to the scripts' pins); MSYS2's source
                             package of every package a shipped DLL comes from, with its .sig (checked with gpgv against MSYS2's
                             keyring, its key not in msys2-revoked); BUILD_INFO.txt (the SH-2 set's build record, this PC's folders
                             replaced by <prefix> and <build>); README.txt (which shipped file comes from which archive under which
                             licence, and how to build it again); SHA256SUMS.txt (every other file of the folder)
    SF3PC-setup/SOURCE.txt   + a section naming the archives and their SHA-256 (saturn_toolchain/SOURCE.txt: the same section)
    SF3PC-setup/NOTICE.txt   + a section: the same file table, and every licence text besides the GPL (COPYING.txt)

Archives are copied byte for byte (never repacked) and each copy is hashed again. A shipped file whose source is not known stops
make(): the GNU programs by their names, a DLL by the MSYS2 package that owns this PC's file of that name and SHA-1 (MSYS2's
local package records, var/lib/pacman/local). A package's licence texts are the files it installs under mingw64/share/licenses;
for a package that installs none, the text is read from its source package's upstream archive (INNER_LICENCE): one member of a
fixed name, read into memory with a byte cap, never unpacked to disc.

check(SETUP) is the release check (release.py runs it after make(), before a smoke test, and on its own with --check SETUP):
the folder is beside SETUP, SHA256SUMS.txt lists every other file and each one matches, every archive SOURCE.txt names is there
with that hash, saturn_toolchain/SOURCE.txt carries the same section, and no text file names a drive path, a Users folder, an
e-mail address or this PC's user name (leaks()).

Where this PC keeps the archives: --toolchain-src SRC (release.py) holds m68k_src/ (the GNU archives) and msys2_src/ (MSYS2's
source packages, their .sig and the SHA256SUMS.txt they were checked against when downloaded); default: the downloads folder
beside the msys64 folder of the export's build_paths.py THIS_PC['mingw'].
"""
import os, re, io, sys, json, hashlib, tarfile, tempfile, subprocess, importlib.util

FOLDER = 'SF3PC-toolchain-source'
SUMS, README, BUILD_INFO, SOURCE = 'SHA256SUMS.txt', 'README.txt', 'BUILD_INFO.txt', 'SOURCE.txt'
TITLE = 'THE SATURN COMPILERS (saturn_toolchain)'
END = 'END OF THE SATURN COMPILERS SECTION'
GNU_SUB, MSYS2_SUB = 'm68k_src', 'msys2_src'
SCRIPTS = ('tools/build_toolchain_sh2.sh', 'tools/drv68k/build_toolchain.sh')   # (in the export; the first pins the archives' SHA-256)
SETS_ROOT = 'saturn_toolchain'
# the GNU programs a set ships, by name: binutils' and GCC's
BINUTILS = re.compile(r'(^|/)(([a-z0-9]+-elf-)?(as|ld|nm|objcopy|objdump)\.exe|lib/bfd-plugins/libdep\.dll)$')
GCC = re.compile(r'(^|/)([a-z0-9]+-elf-gcc\.exe|cc1\.exe|collect2\.exe|lto1\.exe|lto-wrapper\.exe|liblto_plugin\.dll|libgcc\.a)$')
GPL3 = 'GPL-3.0-or-later'
# a package that installs no licence text: the member of its upstream archive that holds it (read with a cap, never unpacked)
INNER_LICENCE = {'mingw-w64-gmp': 'COPYING.LESSERv3', 'mingw-w64-mpfr': 'COPYING.LESSER', 'mingw-w64-mpc': 'COPYING.LESSER',
                 'mingw-w64-isl': 'LICENSE'}
INNER_CAP, MEMBER_CAP = 64 << 20, 256 << 10           # an upstream archive inside a source package; one licence text
URLS = ('https://ftp.gnu.org/gnu/gcc/', 'https://ftp.gnu.org/gnu/binutils/', 'https://repo.msys2.org/mingw/sources/')


class Stop(Exception):
    """make() or a helper found a gap: the message names it"""


def sha256(p):
    h = hashlib.sha256()
    with open(p, 'rb') as f:
        for b in iter(lambda: f.read(1 << 20), b''): h.update(b)
    return h.hexdigest()


def sha1(p):
    h = hashlib.sha1()
    with open(p, 'rb') as f:
        for b in iter(lambda: f.read(1 << 20), b''): h.update(b)
    return h.hexdigest()


# ---- this PC's folders

def this_pc(export):
    """the export's tools/build_paths.py THIS_PC ({'sh2': .., 'm68k': .., 'mingw': MSYS2's mingw64\\bin}), imported, not run as a build"""
    p = os.path.join(export, 'tools', 'build_paths.py')
    spec = importlib.util.spec_from_file_location('_tcs_build_paths', p)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return dict(m.THIS_PC)


def msys_root(mingw_bin):
    """MSYS2's folder from its mingw64\\bin"""
    return os.path.dirname(os.path.dirname(os.path.abspath(mingw_bin)))


def default_src(mingw_bin):
    return os.path.join(os.path.dirname(msys_root(mingw_bin)), 'downloads')


def packages(msys):
    """MSYS2's local package records -> {name: dict(name, version, base, licence [..], files [..])}"""
    db = os.path.join(msys, 'var', 'lib', 'pacman', 'local')
    if not os.path.isdir(db): raise Stop(f"MSYS2's package records are not here: {db}")
    out = {}
    for d in sorted(os.listdir(db)):
        desc, files = os.path.join(db, d, 'desc'), os.path.join(db, d, 'files')
        if not (os.path.isfile(desc) and os.path.isfile(files)): continue
        rec, key = {}, None
        for ln in open(desc, encoding='utf-8', errors='replace').read().splitlines():
            if ln.startswith('%') and ln.endswith('%'): key = ln.strip('%'); rec[key] = []
            elif ln and key: rec[key].append(ln)
        fl = [ln for ln in open(files, encoding='utf-8', errors='replace').read().splitlines() if ln and not ln.startswith('%')]
        name = (rec.get('NAME') or [''])[0]
        if name: out[name] = dict(name=name, version=(rec.get('VERSION') or [''])[0], base=(rec.get('BASE') or [name])[0],
                                  licence=rec.get('LICENSE') or [], files=fl)
    return out


# ---- reading inside an archive (one member, a fixed name, a cap; nothing written to disc)

def _member(t, top, name, cap):
    want = f'{top}/{name}'
    for m in t:
        if m.name != want: continue
        parts = m.name.split('/')
        if (len(parts) != 2 or any(x in ('', '.', '..') or ':' in x or '\\' in x for x in parts) or not m.isfile()
                or m.size > cap):
            raise Stop(f'{want}: not a plain file of at most {cap:,} bytes')
        f = t.extractfile(m)
        data = f.read(cap + 1)
        if len(data) > cap: raise Stop(f'{want}: more than {cap:,} bytes')
        return data
    raise Stop(f'{want}: not in the archive')


def inner_text(archive, base, name):
    """the text of NAME at the top of the upstream archive inside MSYS2's source package ARCHIVE (BASE/<upstream>.tar.xz|gz)"""
    with tarfile.open(archive, 'r:zst') as t:
        inner = [m for m in t.getmembers() if re.fullmatch(re.escape(base) + r'/[A-Za-z0-9._+-]+\.tar\.(xz|gz|bz2)', m.name)]
        if len(inner) != 1: raise Stop(f'{os.path.basename(archive)}: {len(inner)} upstream archives at its top, not 1')
        m = inner[0]
        if not m.isfile() or m.size > INNER_CAP: raise Stop(f'{m.name}: not a plain file of at most {INNER_CAP:,} bytes')
        blob = t.extractfile(m).read(INNER_CAP + 1)
    top = re.sub(r'\.tar\.(xz|gz|bz2)$', '', m.name.split('/')[-1])
    with tarfile.open(fileobj=io.BytesIO(blob), mode='r:*') as t2:
        return _member(t2, top, name, MEMBER_CAP).decode('utf-8', errors='replace'), m.name.split('/')[-1]


# ---- signatures

def dearmor(text):
    """OpenPGP ASCII armour (one or more PUBLIC KEY BLOCKs, as MSYS2's msys2.gpg) -> the binary keys"""
    import base64
    out, body, inside, hdr = b'', [], False, False
    for ln in text.splitlines():
        s = ln.strip()
        if s.startswith('-----BEGIN PGP PUBLIC KEY BLOCK'): inside, hdr, body = True, True, []; continue
        if s.startswith('-----END PGP PUBLIC KEY BLOCK'):
            out += base64.b64decode(''.join(body)); inside = False; continue
        if not inside: continue
        if hdr:
            if not s: hdr = False
            elif ':' not in s: hdr = False; body.append(s)        # (no header lines: the data starts at once)
            continue
        if s.startswith('='): continue                            # (the armour's CRC line)
        body.append(s)
    if not out: raise Stop('the keyring holds no public key block')
    return out


def gpgv_check(msys):
    """-> verify(sig, file): MSYS2's gpgv with MSYS2's keyring; the key that signed must not be in msys2-revoked -> fingerprint"""
    gpgv = os.path.join(msys, 'usr', 'bin', 'gpgv.exe')
    kr = os.path.join(msys, 'usr', 'share', 'pacman', 'keyrings')
    ring, revoked = os.path.join(kr, 'msys2.gpg'), os.path.join(kr, 'msys2-revoked')
    for p in (gpgv, ring):
        if not os.path.isfile(p): raise Stop(f'not here: {p}')
    gone = set(re.findall(r'[0-9A-F]{40}', open(revoked, encoding='ascii', errors='replace').read().upper())) if os.path.isfile(revoked) else set()
    keys = dearmor(open(ring, encoding='ascii', errors='replace').read())
    def verify(sig, f):
        # gpgv reads a binary keyring only, and takes 'P:/..' as a URL: the keys go into the run's own home, named ./ring.gpg
        with tempfile.TemporaryDirectory() as home:
            with open(os.path.join(home, 'ring.gpg'), 'wb') as k: k.write(keys)
            r = subprocess.run([gpgv, '--homedir', home.replace('\\', '/'), '--status-fd', '1', '--keyring', './ring.gpg',
                                sig.replace('\\', '/'), f.replace('\\', '/')], cwd=home, capture_output=True, text=True, errors='replace',
                               timeout=600)
        fpr = re.search(r'^\[GNUPG:\] VALIDSIG ([0-9A-F]{40})', r.stdout, re.M)
        if r.returncode or not fpr or '[GNUPG:] GOODSIG' not in r.stdout:
            raise Stop(f'{os.path.basename(sig)}: the signature does not verify (gpgv exit {r.returncode})')
        if fpr.group(1) in gone: raise Stop(f'{os.path.basename(sig)}: signed by a revoked key {fpr.group(1)}')
        return fpr.group(1)
    return verify


# ---- leaks

def leaks(text, user=None):
    """what TEXT must not name: drive paths (C:\\.. and MSYS /c/..), Users folders, e-mail addresses, this PC's user name"""
    pats = [(r'(?<![A-Za-z])[A-Za-z]:[\\/]', 'a drive path'), (r'(?:^|[\s"\'=(,])/[A-Za-z]/', 'a drive path (MSYS form)'),
            (r'[\\/]Users[\\/]', 'a Users folder'), (r'[\w.+-]+@[\w-]+(?:\.[\w-]+)+', 'an e-mail address')]
    user = user if user is not None else (os.environ.get('USERNAME') or os.environ.get('USER') or '')
    if len(user) >= 3: pats.append((re.escape(user), "this PC's user name"))
    return [f'{what}: {m.group(0)!r}' for p, what in pats for m in [re.search(p, text, re.I)] if m]


def neutral(text):
    """BUILD_INFO.txt for the folder: --prefix=PATH -> --prefix=<prefix>; another path -> <build>/src/.. (from its src/ on), else <path>"""
    text = re.sub(r'--prefix=\S+', '--prefix=<prefix>', text)
    def sub(m):
        p = m.group(0).replace('\\', '/')
        i = p.find('/src/')
        return '<build>' + p[i:] if i >= 0 else '<path>'
    return re.sub(r'(?:(?<![A-Za-z<])[A-Za-z]:[\\/]|(?<![\w<>/])/[A-Za-z]/)[^\s"\']*', sub, text)


# ---- the plan: which shipped file comes from which archive under which licence

def gnu_archives(export):
    """the export's build scripts -> {'gcc': (archive, sha256), 'binutils': (..)}: the names both scripts unpack, the SH-2 script's pins"""
    txt = [open(os.path.join(export, *s.split('/')), encoding='utf-8', errors='replace').read() for s in SCRIPTS]
    out = {}
    for k in ('gcc', 'binutils'):
        names = [set(re.findall(r'\b(' + k + r'-[0-9][0-9.]*\.tar\.xz)\b', t)) for t in txt]
        if not all(len(n) == 1 for n in names) or names[0] != names[1]:
            raise Stop(f'the build scripts do not name one and the same {k} archive: {names}')
        pin = re.search(r'^' + k.upper() + r'_SHA256=([0-9a-f]{64})\s*$', txt[0], re.M)
        if not pin: raise Stop(f'{SCRIPTS[0]}: no {k.upper()}_SHA256 pin')
        out[k] = (names[0].pop(), pin.group(1))
    return out


def plan(export, mingw_bin, src, verify):
    """-> dict(rows [(shipped path, archive, licence)], archives {name: (path, sha256, what)}, texts [(title, text)], fprs set)"""
    man = json.load(open(os.path.join(export, 'tools', 'saturn_toolchain.json'), encoding='utf-8'))
    gnu = gnu_archives(export)
    msys = msys_root(mingw_bin)
    pk = packages(msys)
    owner = {}                                            # mingw64/bin/NAME -> package
    for p in pk.values():
        for f in p['files']:
            if f.startswith('mingw64/bin/'): owner[f[len('mingw64/bin/'):]] = p
    archives, rows, need = {}, [], {}
    for k, (name, pin) in gnu.items():
        p = os.path.join(src, GNU_SUB, name)
        if not os.path.isfile(p): raise Stop(f'the {k} archive is not here: {p}')
        got = sha256(p)
        if got != pin: raise Stop(f'{name}: SHA-256 {got}, not the build scripts\' {pin}')
        ver = name[len(k) + 1:-len('.tar.xz')]
        archives[name] = (p, got, ('GCC ' if k == 'gcc' else 'GNU binutils ') + ver + ", the GNU project's release archive")
    for sk, s in man['sets'].items():
        for rel, size, want in s['files']:
            shipped = f"{s['root']}/{rel}"
            if BINUTILS.search(rel): rows.append((shipped, gnu['binutils'][0], GPL3)); continue
            if GCC.search(rel):
                rows.append((shipped, gnu['gcc'][0], GPL3 + (' WITH GCC-exception-3.1' if rel.endswith('libgcc.a') else ''))); continue
            name = rel.split('/')[-1]
            if not name.lower().endswith('.dll'): raise Stop(f'{shipped}: no known source (not a GNU program, not a DLL)')
            here = os.path.join(mingw_bin, name)
            if not os.path.isfile(here) or sha1(here) != want:
                raise Stop(f"{shipped}: not the same file as this PC's MSYS2 {name}, so its package is not known")
            p = owner.get(name)
            if not p: raise Stop(f'{shipped}: no MSYS2 package owns mingw64/bin/{name}')
            arc = f"{p['base']}-{p['version']}.src.tar.zst"
            need[arc] = p
            rows.append((shipped, arc, ', '.join(x.replace('spdx:', '') for x in p['licence'] if not x.startswith('documentation:'))
                         + f" (MSYS2's record of {p['name']} {p['version']})"))
    # MSYS2's source packages: the downloaded sums, the signature, and the package's licence texts
    sums_p = os.path.join(src, MSYS2_SUB, SUMS)
    if not os.path.isfile(sums_p): raise Stop(f'not here: {sums_p}')
    sums = {n.lstrip('*'): h for h, n in (ln.split(None, 1) for ln in open(sums_p, encoding='utf-8').read().splitlines() if ln.strip())}
    texts, fprs, lic_seen = [], set(), set()
    gpl = None
    for arc, p in sorted(need.items()):
        a, sig = os.path.join(src, MSYS2_SUB, arc), os.path.join(src, MSYS2_SUB, arc + '.sig')
        for x in (a, sig):
            if not os.path.isfile(x): raise Stop(f'not here: {x}')
        got = sha256(a)
        if sums.get(arc) != got: raise Stop(f'{arc}: SHA-256 {got}, not the one in {SUMS} ({sums.get(arc)})')
        fprs.add(verify(sig, a))
        archives[arc] = (a, got, f"MSYS2's source package {p['base']} {p['version']} (it builds {p['name']}): the upstream archive, MSYS2's "
                                 "patches and its PKGBUILD")
        archives[arc + '.sig'] = (sig, sha256(sig), f"MSYS2's signature of {arc}")
        lic = [f for f in p['files'] if f.startswith('mingw64/share/licenses/') and not f.endswith('/')]
        if lic:
            for f in lic:
                t = open(os.path.join(msys, *f.split('/')), encoding='utf-8', errors='replace').read()
                if 'GNU GENERAL PUBLIC LICENSE' in t[:400] and 'Version 3' in t[:400]:
                    texts.append((f"{p['name']} {p['version']}: {f.split('/', 3)[3]}", 'The GNU General Public License version 3: COPYING.txt in this folder.\n'))
                else:
                    texts.append((f"{p['name']} {p['version']}: {f.split('/', 3)[3]}", t))
        elif p['base'] in INNER_LICENCE:
            t, up = inner_text(a, p['base'], INNER_LICENCE[p['base']])
            texts.append((f"{p['name']} {p['version']}: {INNER_LICENCE[p['base']]} (from {up} in {arc})", t))
        else:
            raise Stop(f"{p['name']}: installs no licence text and has no INNER_LICENCE entry")
    rle = [t for t in texts if t[0].endswith('COPYING.RUNTIME') and 'Version 3.1' in t[1][:600]]
    if any('GCC-exception-3.1' in r[2] for r in rows) and not rle:
        raise Stop('a shipped file is under the GCC Runtime Library Exception 3.1, but no shipped package carries its text')
    return dict(rows=rows, archives=archives, texts=texts, fprs=fprs, rle=rle[0][0] if rle else None)


# ---- writing

def _write(p, s):
    with open(p, 'w', encoding='utf-8', newline='\r\n') as f: f.write(s)


def _table(rows):
    w = max(len(r[0]) for r in rows) + 2
    v = max(len(r[1]) for r in rows) + 2
    return ''.join(f'  {r[0]:<{w}}{r[1]:<{v}}{r[2]}\n' for r in rows)


def source_section(pl, decomp):
    arcs = sorted(n for n in pl['archives'] if not n.endswith('.sig'))
    return (f'{TITLE}\n'
            'The programs in saturn_toolchain are free software: GCC and GNU binutils (the GNU General Public License version 3,\n'
            'COPYING.txt) and libraries from MSYS2 (their licences: NOTICE.txt). Their complete corresponding source comes with\n'
            f'this setup, in the folder {FOLDER} beside this setup\'s folder. Its {README} says which archive is the\n'
            'source of which file, and how the programs were built:\n'
            + ''.join(f'  {n}  SHA-256 {pl["archives"][n][1]}\n' for n in arcs) +
            f'The GNU programs were built by {SCRIPTS[0]} and {SCRIPTS[1]} of the SF3 Decomp commit {decomp}\n'
            '(sf3sync_src in this setup). Their projects publish the same archives: ' + ', '.join(URLS) + '\n'
            f'{END}\n')


def make(export, setup, dest, src, mingw_bin, sh2_bin, sf3pc, decomp, verify=None, log=print):
    """writes DEST (the folder beside SETUP) and SETUP's sections; SH2_BIN: the SH-2 set's program folder on this PC (its
    BUILD_INFO.txt is one folder up); -> dict(files, bytes, archives, fprs, rows)"""
    if os.path.exists(dest): raise Stop(f'{dest} exists: choose another OUT, or remove it')
    if os.path.normcase(os.path.dirname(os.path.abspath(dest))) != os.path.normcase(os.path.dirname(os.path.abspath(setup))):
        raise Stop(f'{dest} is not beside {setup}')
    verify = verify or gpgv_check(msys_root(mingw_bin))
    pl = plan(export, mingw_bin, src, verify)
    os.makedirs(dest)
    for n, (p, h, _) in sorted(pl['archives'].items()):
        d = os.path.join(dest, n)
        with open(p, 'rb') as fi, open(d, 'wb') as fo:
            for b in iter(lambda: fi.read(1 << 20), b''): fo.write(b)
        if sha256(d) != h: raise Stop(f'{n}: the copy is not the file')
    bi = os.path.join(os.path.dirname(os.path.abspath(sh2_bin)), BUILD_INFO)
    if not os.path.isfile(bi): raise Stop(f"the SH-2 set's build record is not here: {bi}")
    _write(os.path.join(dest, BUILD_INFO), neutral(open(bi, encoding='utf-8', errors='replace').read()).replace('\r\n', '\n'))
    arcs = sorted(n for n in pl['archives'] if not n.endswith('.sig'))
    _write(os.path.join(dest, README),
           f'{FOLDER}\n\n'
           'The complete corresponding source of the programs in the saturn_toolchain folder of an SF3PC setup\n'
           f'(SF3PC commit {sf3pc}, SF3 Decomp commit {decomp}). It comes with that setup and goes wherever it goes.\n\n'
           f'The archives ({SUMS}: the SHA-256 of every file in this folder):\n'
           + ''.join(f'  {n}\n    {pl["archives"][n][2]}\n' for n in arcs) +
           '\nWhich file of saturn_toolchain comes from which archive, under which licence:\n' + _table(pl['rows']) +
           '\nHow the GNU programs were built: SF3 Decomp\'s ' + SCRIPTS[0] + ' (SH-2) and ' + SCRIPTS[1] + ' (68000), in the\n'
           f'setup\'s sf3sync_src folder and at https://github.com/Laditude/sf3-decomp (commit {decomp}). They unpack the two GNU\n'
           f'archives as they are (no patches) and record their configure lines. {BUILD_INFO} is the SH-2 set\'s build record,\n'
           'with this computer\'s folders replaced by <prefix> (the install folder) and <build> (the build folder).\n\n'
           'The MSYS2 source packages hold the upstream archive, MSYS2\'s patches and the PKGBUILD that MSYS2\'s makepkg-mingw builds\n'
           'the package from. Each .sig is MSYS2\'s signature; it verifies with MSYS2\'s keyring (the msys2-keyring package), key\n'
           + ', '.join(sorted(pl['fprs'])) + '.\n\nThe licence texts: NOTICE.txt and COPYING.txt in the setup folder.\n')
    files = sorted(n for n in os.listdir(dest))
    _write(os.path.join(dest, SUMS), ''.join(f'{sha256(os.path.join(dest, n))} *{n}\n' for n in files))
    # the setup's own files: SOURCE.txt (and saturn_toolchain/SOURCE.txt), NOTICE.txt
    sec = source_section(pl, decomp)
    sp = os.path.join(setup, SOURCE)
    old = open(sp, encoding='utf-8').read() if os.path.isfile(sp) else ''
    if TITLE in old: raise Stop(f'{sp} has the section already')
    _write(sp, old.rstrip('\n') + '\n\n' + sec)
    tdir = os.path.join(setup, SETS_ROOT)
    if os.path.isdir(tdir): _write(os.path.join(tdir, SOURCE), sec)
    np_ = os.path.join(setup, 'NOTICE.txt')
    notice = open(np_, encoding='utf-8', newline='').read() if os.path.isfile(np_) else ''
    head = 'Saturn compilers (saturn_toolchain): GCC, GNU binutils and MSYS2 libraries; their source: ' + FOLDER
    m = re.search(r'\n\)\n', notice[:20000]) if notice.startswith('Third-party components') else None
    if m: notice = notice[:m.start()] + f'\n  - {head}' + notice[m.start():]
    body = ('The saturn_toolchain folder: which file comes from which source archive, under which licence (GPL-3.0: COPYING.txt;\n'
            f'the archives: {FOLDER}, beside this setup\'s folder):\n' + _table(pl['rows'])
            + (f'The GCC Runtime Library Exception 3.1 (libgcc.a too): the text under "{pl["rle"]}" below.\n' if pl['rle'] else ''))
    for t, x in pl['texts']:
        body += '\n' + '-' * 78 + '\n' + t + '\n' + '-' * 78 + '\n' + x
    nl = '\r\n' if '\r\n' in notice else '\n'
    notice = notice.rstrip() + nl + nl + '=' * 78 + nl + head + nl + '=' * 78 + nl + body.replace('\n', nl)
    with open(np_, 'w', encoding='utf-8', newline='') as f: f.write(notice)
    n = os.listdir(dest)
    size = sum(os.path.getsize(os.path.join(dest, x)) for x in n)
    log(f'{FOLDER}: {len(n)} files, {size:,} bytes ({len(arcs)} archives); {len(pl["rows"])} shipped files mapped; keys {sorted(pl["fprs"])}')
    return dict(files=len(n), bytes=size, archives=arcs, fprs=sorted(pl['fprs']), rows=len(pl['rows']))


# ---- the release check

def check(setup, user=None):
    """-> [problem, ..] (empty: fine). A setup without saturn_toolchain needs no folder and must have no section."""
    setup = os.path.abspath(setup)
    bad = []
    sp = os.path.join(setup, SOURCE)
    src_txt = open(sp, encoding='utf-8', errors='replace').read() if os.path.isfile(sp) else ''
    has_tc = os.path.isdir(os.path.join(setup, SETS_ROOT))
    if not has_tc:
        return [f'{SOURCE} has the Saturn compilers section, but the setup has no {SETS_ROOT}'] if TITLE in src_txt else []
    dest = os.path.join(os.path.dirname(setup), FOLDER)
    if not os.path.isdir(dest): return [f'{FOLDER} is not beside {os.path.basename(setup)}']
    if TITLE not in src_txt or END not in src_txt: bad.append(f'{SOURCE} has no Saturn compilers section')
    sec = src_txt[src_txt.find(TITLE):src_txt.find(END) + len(END)] if TITLE in src_txt and END in src_txt else ''
    tp = os.path.join(setup, SETS_ROOT, SOURCE)
    tsec = open(tp, encoding='utf-8', errors='replace').read().strip() if os.path.isfile(tp) else ''
    if not sec or tsec != sec.strip(): bad.append(f'{SETS_ROOT}\\{SOURCE} is not the same section as {SOURCE}')
    sums = {}
    p = os.path.join(dest, SUMS)
    if not os.path.isfile(p): bad.append(f'{FOLDER} has no {SUMS}')
    else:
        for ln in open(p, encoding='utf-8', errors='replace').read().splitlines():
            if ln.strip():
                h, _, n = ln.partition(' ')
                sums[n.lstrip('*').strip()] = h.strip()
    have = set(os.listdir(dest)) - {SUMS}
    for n in sorted(have - set(sums)): bad.append(f'{FOLDER}\\{n}: not in {SUMS}')
    for n in sorted(set(sums) - have): bad.append(f'{FOLDER}\\{n}: in {SUMS}, not in the folder')
    for n in sorted(have & set(sums)):
        if sha256(os.path.join(dest, n)) != sums[n]: bad.append(f'{FOLDER}\\{n}: not the file {SUMS} names')
    for n in (README, BUILD_INFO):
        if n not in have: bad.append(f'{FOLDER} has no {n}')
    for n, h in re.findall(r'^  (\S+)  SHA-256 ([0-9a-f]{64})$', sec, re.M):
        if sums.get(n) != h: bad.append(f'{SOURCE} names {n} (SHA-256 {h[:12]}..), which {FOLDER} does not hold')
    texts = [(f'{FOLDER}\\{n}', os.path.join(dest, n)) for n in (README, BUILD_INFO, SUMS)] + [(SOURCE, sp), (f'{SETS_ROOT}\\{SOURCE}', tp)]
    for label, f in texts:
        if os.path.isfile(f):
            t = open(f, encoding='utf-8', errors='replace').read()
            if label == SOURCE: t = sec
            bad += [f'{label}: {x}' for x in leaks(t, user)]
    return bad


if __name__ == '__main__':
    b = check(sys.argv[1])
    print('\n'.join(b) or 'PASS')
    sys.exit(1 if b else 0)
