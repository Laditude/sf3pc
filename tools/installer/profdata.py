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
"""
import os, re, sys, json, time, zlib, shutil, hashlib, importlib.util

FOLDER = 'banks-'                  # INSTALL/banks-<profile id>
STAMP = 'sf3pc_profile_data.json'  # what a profile's folder was made from (make): its inputs, so a changed one is made again
GROWTH = ('GROWTH_RANDOMIZER', 'GROWTH_METHOD', 'GROWTH_LEVEL_CAP', 'GROWTH_PROMO_CAP', 'GROWTH_SCOPE')
# build-step switches whose files the PC never takes (banks.compose: EFFECT.BIN is S3's own, the program's units are the effects)
NO_PC_DATA = {'EFFECTS_FROM_C'}
# the units whose module holds the class rows the Growth Randomizer rewrites, by the module's name in growth_randomizer.MODULES
GROWTH_UNITS = {'s3_x033': 'X033.BIN', 's3_x031': 'X031.BIN', 's3_x046': 'X046.BIN'}
SECONDS = 2                        # about how long make takes (measured: under a second on the release smoke install)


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


def need(switches):
    """what of a plan's SWITCHES needs a profile's own data: {growth: ...} or None (the install's banks as they are)"""
    g = growth(switches)
    return {'growth': g} if g else None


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


def tool_sha(root):
    """the export's growth_randomizer.py (what the data is made with): its SHA-1, or None"""
    try: return hashlib.sha1(open(os.path.join(root, 'tools', 'builder', 'growth_randomizer.py'), 'rb').read()).hexdigest()
    except OSError: return None


def stamp_for(install, nd, root, data_dir):
    """the inputs of a profile's data: what it needs, the install's layout (setup may have made banks/ again) and the tool"""
    try: lay = hashlib.sha1(open(os.path.join(install, 'banks', 'layout.txt'), 'rb').read()).hexdigest()
    except OSError: lay = None
    return {'format': 1, 'need': nd, 'install_layout': lay, 'tool': tool_sha(root), 'data': os.path.abspath(data_dir)}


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


def estimate(install):
    """(seconds, bytes) a profile's folder takes: the class rows' module files it holds of its own and its layout"""
    p = os.path.join(install, 'banks', 'layout.txt')
    try: lines, files, units = read_layout(p)
    except (OSError, RuntimeError): return SECONDS, 0
    srcs = {files[lba][1]: files[lba][0] for _, u, lba in units if u in GROWTH_UNITS and lba in files}
    return SECONDS, sum(srcs.values()) + os.path.getsize(p) + 4096


def growth_module(root):
    """the export's tools/builder/growth_randomizer.py, read only (no bytecode written)"""
    spec = importlib.util.spec_from_file_location('sf3sync_growth_randomizer', os.path.join(root, 'tools', 'builder', 'growth_randomizer.py'))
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
    own, crc, nbytes = {}, {}, 0                     # (install src -> the profile's path; lba -> new CRC)
    g = nd.get('growth')
    if g:
        gr = growth_module(root)
        for _, unit, lba in units:
            name = GROWTH_UNITS.get(unit)
            if not name or lba not in files: continue
            size, src = files[lba]
            if src not in own:
                data = bytearray(open(os.path.join(bdir, *src.split('/')), 'rb').read())
                rep = gr.apply_to_module(name, data, g['seed'], g['method'], g['level_cap'], g['promo_cap'], scope=g['scope'])
                if rep is None:
                    shutil.rmtree(part, ignore_errors=True)
                    raise RuntimeError(f'{src}: no class rows at {name}\'s place: the Growth Randomizer can\'t be applied to this install')
                rel = own_name(src)
                p = os.path.join(part, *rel.split('/'))
                os.makedirs(os.path.dirname(p), exist_ok=True)
                with open(p, 'wb') as f: f.write(data)
                own[src] = (rel, zlib.crc32(bytes(data)))
                nbytes += len(data)
                say(f'  {rel}: Growth Randomizer, seed {g["seed"]}: {rep.get("curves")} curves, {rep.get("promos")} promotion rows')
            crc[lba] = own[src][1]
    out = []
    for ln in lines:
        w = ln.split()
        if w and w[0] == 'FILE' and len(w) >= 4:
            src = ' '.join(w[3:])
            src = own[src][0] if src in own else src if src.startswith('../') else '../banks/' + src
            ln = f'FILE {w[1]} {w[2]} {src}'
        elif w and w[0] in ('SYSTEM',) and len(w) >= 3 and not w[2].startswith('../'):
            ln = f'{w[0]} {w[1]} ../banks/{" ".join(w[2:])}'
        elif w and w[0] == 'OPTS' and len(w) >= 2 and not w[1].startswith('../'):
            ln = f'OPTS ../banks/{" ".join(w[1:])}'          # (the install's own switches: the launcher's file is applied over them)
        elif w and w[0] == 'UNIT' and len(w) == 6 and int(w[2]) in crc:
            ln = f'UNIT {w[1]} {w[2]} {w[3]} {w[4]} {crc[int(w[2])]:08X}'
        elif ln.startswith('# An install\'s banks'):
            ln = (f'# A launcher profile\'s own data ({FOLDER}{pid}): written by tools/installer/profdata.py from the install\'s '
                  'banks/layout.txt; the program reads it (p0/src/cdfile.cpp)')
        out.append(ln)
    with open(os.path.join(part, 'layout.txt'), 'w', encoding='ascii', newline='\n') as f: f.write('\n'.join(out) + '\n')
    st = dict(stamp_for(install, nd, root, data_dir), profile=pid, files=sorted(r for r, _ in own.values()), bytes=nbytes,
              made=time.strftime('%Y-%m-%dT%H:%M:%S'))
    with open(os.path.join(part, STAMP), 'w', encoding='utf-8', newline='\n') as f: json.dump(st, f, indent=1)
    remove(install, pid, part=False)
    os.replace(part, d)
    return {'folder': d, 'files': len(own), 'bytes': nbytes + os.path.getsize(os.path.join(d, 'layout.txt')),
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
