"""The installer's wording (gui/text/wording.xlsx, the builder's file format: sheet "Wording", Key | Where | Text | Notes;
wording.txt beside it is its readable mirror), read with the standard library only (the bundle's Python has no openpyxl).

Moved here from gui/server.py (pcapp, phase 1): setup's window, the launcher and pcapp read the same file through it.
"""
import os, re, threading

HERE = os.path.dirname(os.path.abspath(__file__))
TEXT = os.path.join(os.path.dirname(HERE), 'gui', 'text')
XLSX = os.path.join(TEXT, 'wording.xlsx')
_cache = {'sig': None, 'map': {}}
_lock = threading.Lock()


def _col(ref):
    n = 0
    for c in re.match(r'[A-Z]+', ref).group(0): n = n * 26 + ord(c) - 64
    return n - 1


def read_xlsx(path):
    """[(key, where, text, notes)] of the Wording sheet, standard library only (the bundle's python has no openpyxl)"""
    import zipfile
    import xml.etree.ElementTree as ET
    ns = {'m': 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}
    z = zipfile.ZipFile(path)
    try:
        shared = []
        if 'xl/sharedStrings.xml' in z.namelist():
            for si in ET.fromstring(z.read('xl/sharedStrings.xml')).findall('m:si', ns):
                shared.append(''.join(t.text or '' for t in si.iter('{%s}t' % ns['m'])))
        rows = []
        for row in ET.fromstring(z.read('xl/worksheets/sheet1.xml')).iter('{%s}row' % ns['m']):
            if int(row.get('r', '0')) < 2: continue
            cells = [None] * 4
            for c in row.findall('m:c', ns):
                i = _col(c.get('r'))
                if i > 3: continue
                v = c.find('m:v', ns)
                if c.get('t') == 'inlineStr': val = ''.join(x.text or '' for x in c.iter('{%s}t' % ns['m']))
                elif v is None: val = None
                elif c.get('t') == 's': val = shared[int(v.text)]
                else: val = v.text
                cells[i] = val
            if cells[0] is None or not str(cells[0]).strip(): continue
            rows.append(tuple(('' if x is None else x.replace('\r\n', '\n')) for x in cells))
        return rows
    finally:
        z.close()


def wording():
    """{key: text}; the sheet, read again when its time changes"""
    sig = (os.path.getmtime(XLSX), os.path.getsize(XLSX))
    with _lock:
        if _cache['sig'] != sig:
            _cache['map'], _cache['sig'] = {r[0].strip(): r[2] for r in read_xlsx(XLSX)}, sig
        return _cache['map']


def t(key, **kw):
    s = wording().get(key, key)
    for k, v in kw.items(): s = s.replace('{' + k + '}', str(v))
    return s
