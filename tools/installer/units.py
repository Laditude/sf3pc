"""The program's units, as the installer needs to know them (docs/INSTALL.md "Translated discs"): which of a disc's files
hold bytes a unit of the program's C stands for, and where.

The program (p0/src/dispatch.cpp) runs a unit's C in place of a file's code only while the file's bytes at the unit's
place are the ones the unit stands for (the CRC-32 the build recorded of the original disc's bytes). A translated
release's files differ in a few units (the translation patcher's changes to four engine modules of Scenario 3); those
units would run as the patcher's SH-2 code. The installer names them in the disc's layout instead: a `UNIT name lba
offset size crc` row with the CRC of the translated file's own bytes makes the unit eligible, so its C runs and the
patcher's bytes are never executed (the same row an install's banks use, p0/src/cdfile.cpp layout 2).

The unit table is a build's units.json reduced to what this needs (name, disc, file, offset, size, CRC-32 of the
original bytes), for the units that stand for a disc's own files (Scenario 3's modules, scene files, effect blocks and
1ST; S1's and S2's units stand for the pipeline's port outputs, not for disc files):

    python -I tools/installer/units.py export BUILD_DIR [--out tools/installer/units_table.json]
    python -I tools/installer/units.py check [--table FILE] [--build BUILD_DIR]      the committed table against a build
"""
import os, sys, json, zlib, hashlib, argparse

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
TABLE = os.path.join(HERE, 'units_table.json')
DISCS = ('S3',)                                  # the discs whose units stand for the disc's own files


def from_build(build):
    """the table of a program build folder (m3/build.py: build_info.json names the units folder)"""
    info = json.load(open(os.path.join(build, 'build_info.json'), encoding='utf-8'))
    units = json.load(open(os.path.join(info['units_dir'], 'units.json'), encoding='utf-8'))['units']
    return [dict(name=u['name'], disc=u['disc'], file=u['file'], offset=u['offset'], size=u['size'], crc=u['crc'])
            for u in units if u.get('disc') in DISCS and u.get('file') and u.get('size')]


def load(path=None, build=None):
    """(rows, sha1 of the table as JSON, where from)"""
    if build:
        rows, src = from_build(build), os.path.abspath(build)
    else:
        path = path or TABLE
        try:
            doc = json.load(open(path, encoding='utf-8'))
        except OSError:
            return [], None, None
        rows, src = doc['units'], os.path.abspath(path)
    return rows, hashlib.sha1(json.dumps(rows, sort_keys=True).encode()).hexdigest(), src


def patched(slot, dest, files, rows):
    """the units of SLOT whose file is in the folder DEST with other bytes than the unit stands for.
    FILES: {name: {lba, size, ...}} (the disc's files as written). -> [dict(unit, file, lba, offset, size, unit_crc,
    file_crc)] for the units whose range the file holds whole (a row for each); `short`: [(unit, file)] those it doesn't"""
    out, short, cache = [], [], {}
    for u in rows:
        if u['disc'] != slot or u['file'] not in files: continue
        if u['file'] not in cache:
            with open(os.path.join(dest, u['file']), 'rb') as f: cache[u['file']] = f.read()
        blk = cache[u['file']][u['offset']:u['offset'] + u['size']]
        if len(blk) != u['size']:
            short.append((u['name'], u['file']))
            continue
        c = zlib.crc32(blk)
        if c != u['crc']:
            out.append(dict(unit=u['name'], file=u['file'], lba=files[u['file']]['lba'], offset=u['offset'], size=u['size'],
                            unit_crc=u['crc'], file_crc=c))
    return out, short


def layout_lines(files, patched_rows):
    """the layout lines (layout 2) a disc folder with patched units needs beyond layout 1's: `FILE lba size name` for every
    file (a layout 2 places only the extents it lists), then a UNIT row for each patched unit"""
    lines = [f'FILE {f["lba"]} {f["size"]} {n}' for n, f in sorted(files.items(), key=lambda kv: kv[1]['lba']) if f['size']]
    lines += [f'UNIT {r["unit"]} {r["lba"]} {r["offset"]} {r["size"]} {r["file_crc"]:08X}' for r in patched_rows]
    return lines


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    sub = ap.add_subparsers(dest='cmd', required=True)
    p = sub.add_parser('export')
    p.add_argument('build')
    p.add_argument('--out', default=TABLE)
    p = sub.add_parser('check')
    p.add_argument('--table')
    p.add_argument('--build', required=True)
    a = ap.parse_args()
    if a.cmd == 'export':
        rows = from_build(a.build)
        doc = dict(format=1, note='the program units that stand for a disc\'s own files: CRC-32 of the original disc\'s bytes '
                                  '(tools/installer/units.py export BUILD)', units=rows)
        with open(a.out, 'w', encoding='utf-8', newline='\n') as f:
            json.dump(doc, f, indent=0, sort_keys=True)
            f.write('\n')
        print(f'{a.out}: {len(rows)} units')
        return 0
    rows, _, _ = load(a.table)
    cur = from_build(a.build)
    key = lambda r: r['name']
    same = sorted(rows, key=key) == sorted(cur, key=key)
    print(f'the table: {len(rows)} units; the build: {len(cur)}; ' + ('equal' if same else 'DIFFERENT (export again)'))
    return 0 if same else 1


if __name__ == '__main__':
    sys.exit(main())
