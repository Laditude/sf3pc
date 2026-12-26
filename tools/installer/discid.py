"""The player's discs for the installer (P7, docs/INSTALL.md "Disc identification"): what each image is, by its header
and by hash.

Two layers, the first SF3Sync's own:
- the header (the system area's product code, version and title): SF3Sync's tools/builder/discs.py `identify`, the
  builder's identification, imported read-only from SF3SYNC_ROOT (the slot S1/S2/S3/PD, original or the SF3 Translation
  Project's image, the translation's version, the builder's verdict: ok, other-version, unknown ...);
- the hashes: the SHA-1 of every track file (track 1's is SF3Sync's `workdisc.disc_sha1`, the key the builder's
  from-disc folders are named by) and the content SHA-1 (the system area and every file of the data track: the same for
  a raw 2352-byte image and a 2048-byte one of the same disc). known_discs.json lists the dumps the project has seen; an
  image is recognised by its track 1 (the same dump) or by its content (another dump of the same disc).

    python -I tools/installer/discid.py IMAGE [IMAGE ...]           what each image is
    python -I tools/installer/discid.py --add IMAGE [IMAGE ...]     (development) add the images to known_discs.json

SF3SYNC_ROOT names the SF3Sync tree (a checkout or a read-only export); nothing is written there.
"""
import os, sys, json, struct, hashlib, argparse, locale

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
KNOWN = os.path.join(HERE, 'known_discs.json')
BLOCK = 1 << 24


def sf3sync_root():
    r = os.environ.get('SF3SYNC_ROOT')
    if not r or not os.path.isfile(os.path.join(r, 'tools', 'builder', 'discs.py')):
        raise SystemExit('SF3SYNC_ROOT must name the SF3Sync tree (tools/builder/discs.py), a checkout or an export')
    return os.path.abspath(r)


def sf3sync_import(*names):
    """SF3Sync's modules, read-only (no bytecode written into its tree)"""
    root = sf3sync_root()
    for d in ('tools/builder', 'tools/disc', 'tools/text', 'tools'):
        p = os.path.join(root, d)
        if p not in sys.path: sys.path.insert(0, p)
    import importlib
    return [importlib.import_module(n) for n in names]


def sha1_file(path):
    h = hashlib.sha1()
    with open(path, 'rb') as f:
        for b in iter(lambda: f.read(BLOCK), b''): h.update(b)
    return h.hexdigest()


def read_cue(path):
    """a .cue's lines: UTF-8 (with or without a byte order mark), else the system's code page (a cue written by an older
    program names its files in it), else Windows-1252; never an error for a character"""
    raw = open(path, 'rb').read()
    for enc in ('utf-8-sig', locale.getpreferredencoding(False), 'cp1252'):
        try: return raw.decode(enc).splitlines()
        except (UnicodeDecodeError, LookupError): pass
    return raw.decode('utf-8', 'replace').splitlines()


def tracks_of(path):
    """[(track number, mode, file)] of a .cue, one entry per image file (its first track: the `tracks` hashed are the
    files, the cue's own tracks are sf3install.cue_tracks'), else the image"""
    if not path.lower().endswith('.cue'):
        return [(1, 'MODE1', os.path.abspath(path))]
    base, out, cur = os.path.dirname(os.path.abspath(path)), [], None
    for ln in read_cue(path):
        w = ln.strip().split()
        if not w: continue
        if w[0] == 'FILE':
            q = ln.split('"')
            cur = os.path.join(base, q[1] if len(q) >= 3 else w[1])
        elif w[0] == 'TRACK' and cur:
            out.append((int(w[1]), w[2], cur))
            cur = None
    return out


def missing_in_cue(path):
    """the files a .cue names that are not there, as plain words ('' when all are)"""
    gone = [os.path.basename(f) for _, _, f in tracks_of(path) if not os.path.isfile(f)]
    if not gone: return ''
    return (f'{os.path.basename(path)} names {", ".join(chr(34) + g + chr(34) for g in gone)}, which '
            f'{"is" if len(gone) == 1 else "are"} not in {os.path.dirname(os.path.abspath(path))}: keep the image files beside the .cue '
            f'(and under the names it gives)')


def cue_audio(path, tracks):
    """(26 Dec 2026, a player's R9 install: Scenario 3 linked as its Track 1 .bin) the image's audio tracks: [[track number, the
    SHA-1 of the file that holds it (TRACKS: identify's, by file name)]] for every AUDIO track of a .cue; a plain image (.bin,
    .iso) has none. The content SHA-1 is the data track's alone: the same disc with and without its audio tracks is told apart
    by this (sf3install.audio_of)"""
    if not path.lower().endswith('.cue'): return []
    sha = {t['file']: t['sha1'] for t in tracks}
    out, cur = [], None
    for ln in read_cue(path):
        w = ln.strip().split()
        if not w: continue
        if w[0] == 'FILE':
            q = ln.split('"')
            cur = os.path.basename(q[1] if len(q) >= 3 else w[1])
        elif w[0] == 'TRACK' and len(w) > 2 and w[2].upper() == 'AUDIO':
            out.append([int(w[1]), sha.get(cur)])
    return out


def content(track1):
    """(content SHA-1, files): the system area (sectors 0-15) and every file of the data track's file system, each as
    'dirindex name size sha1'; the same for any dump format of the same disc. Files: [{name, lba, size, dirindex, sha1}]"""
    (iso,) = sf3sync_import('iso')
    i = iso.Iso(track1)
    h = hashlib.sha1(i.sector(0, 16))
    files = []
    for e in i.walk():
        s = hashlib.sha1(i.read(e['lba'], e['size'])).hexdigest()
        files.append(dict(e, sha1=s))
        h.update(f'{e["dirindex"]} {e["name"]} {e["size"]} {s}\n'.encode())
    i.f.close()
    return h.hexdigest(), files


def load_known():
    try: return json.load(open(KNOWN, encoding='utf-8'))
    except OSError: return {'format': 1, 'discs': []}


def recognise(tracks, content_sha1, known=None):
    """(the known entry, how: 'dump' (track 1's SHA-1) or 'content'), or (None, None)"""
    known = known or load_known()
    t1 = tracks[0]['sha1'] if tracks else None
    for k in known['discs']:
        if t1 and k['tracks'] and k['tracks'][0]['sha1'] == t1: return k, 'dump'
    for k in known['discs']:
        if content_sha1 and k.get('content_sha1') == content_sha1: return k, 'content'
    return None, None


def identify(path, cache=None, with_files=False):
    """the image at PATH: SF3Sync's header identity (`header`: state, slot, product, version, title, translated,
    translation_version, message), the tracks' sizes and SHA-1s, the content SHA-1, and `known` (the known_discs.json
    entry it matches, `how`). CACHE: {path: an earlier result}, reused while every track file's size and time are the
    same (an install's record keeps it, so a resumed install doesn't hash the discs again)"""
    (discs,) = sf3sync_import('discs')
    path = os.path.abspath(path)
    tr = tracks_of(path)
    if path.lower().endswith('.cue') and (why := missing_in_cue(path)):
        return dict(path=path, stamp=[None], header=dict(state='missing', message=why, slot=None), tracks=[], content_sha1=None, known=None, how=None)
    stamp = [[os.path.getsize(f), int(os.path.getmtime(f))] if os.path.isfile(f) else None for _, _, f in tr]
    old = (cache or {}).get(path)
    if old and old.get('stamp') == stamp and (old.get('files') or not with_files):
        return old
    h = discs.identify(path)
    header = {k: h.get(k) for k in ('state', 'message', 'slot', 'product', 'version', 'date', 'area', 'title',
                                    'translated', 'translation_version', 'region', 'game')}
    r = dict(path=path, stamp=stamp, header=header, tracks=[], content_sha1=None, known=None, how=None)
    if h['state'] in ('missing', 'unreadable', 'unsupported', 'not-saturn') or None in stamp:
        return r
    r['tracks'] = [dict(n=n, mode=m, file=os.path.basename(f), size=os.path.getsize(f), sha1=sha1_file(f)) for n, m, f in tr]
    r['audio'] = cue_audio(path, r['tracks'])
    r['content_sha1'], files = content(tr[0][2])
    r['file_count'] = len(files)
    if with_files: r['files'] = files
    k, how = recognise(r['tracks'], r['content_sha1'])
    if k: r.update(known=k['id'], how=how, known_name=k['name'], use=k.get('use'))
    return r


def describe(r):
    h = r['header']
    head = f'{h.get("state")}: {h.get("product")} {h.get("version")} "{h.get("title")}" slot {h.get("slot")}' + \
           (f', translation {h.get("translation_version")}' if h.get('translated') else '')
    if r.get('known'):
        how = 'the same dump (track 1 SHA-1)' if r['how'] == 'dump' else 'the same content (another dump format)'
        return f'recognised: {r.get("known_name") or r["known"]} [{r["known"]}], by {how}; header {head}'
    if r['tracks']:
        return f'not in known_discs.json (track 1 {r["tracks"][0]["sha1"][:12]}, content {r["content_sha1"][:12]}); header {head}'
    return f'not identified: {h.get("message")}'


def add_known(paths, ids):
    known = load_known()
    for p, kid in zip(paths, ids):
        r = identify(p)
        h = r['header']
        if not r['tracks']: raise SystemExit(f'{p}: {h.get("message")}')
        e = dict(id=kid, name=os.path.splitext(os.path.basename(p))[0], slot=h['slot'],
                 kind='translation' if h['translated'] else 'original', product=h['product'], version=h['version'],
                 region=h['region'], title=h['title'], translation_version=h['translation_version'],
                 builder_state=h['state'], tracks=[{k: t[k] for k in ('n', 'mode', 'size', 'sha1')} for t in r['tracks']],
                 content_sha1=r['content_sha1'], files=r['file_count'])
        e['use'] = ('install' if e['kind'] == 'original' and h['state'] == 'ok' else
                    'translation' if e['kind'] == 'translation' and h['state'] == 'ok' else 'not used')
        known['discs'] = [k for k in known['discs'] if k['id'] != kid] + [e]
        print(f'{kid}: {e["name"]} ({e["use"]})')
    known['discs'].sort(key=lambda k: (k['kind'], k['slot'] or '', k['id']))
    with open(KNOWN, 'w', encoding='utf-8', newline='\n') as f:
        json.dump(known, f, indent=1)
        f.write('\n')


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('images', nargs='+')
    ap.add_argument('--add', action='store_true', help='add the images to known_discs.json (IMAGE=ID pairs)')
    a = ap.parse_args()
    if a.add:
        pairs = [x.rsplit('=', 1) for x in a.images]
        add_known([p for p, _ in pairs], [i for _, i in pairs])
        return
    for p in a.images:
        print(p)
        print('  ' + describe(identify(p)))


if __name__ == '__main__':
    main()
