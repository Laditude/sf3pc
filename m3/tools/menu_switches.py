"""(11 Dec 2026, the lead; the owner: "the ingame Escape config should, at this point, contain settings for every active switch
that can be adjusted within gameplay safely, and prompting the player to save and reload if the changes require a reload")
The Escape menu's switch table: every switch of class Live or On load (m3/tools/rt_classes.json) with the name, the page (the
Builder catalog's folder: its category's second part, e.g. "Quality of life", "Bug fixes") and the value names its catalog item
gives (setting_switches: a setting's choices and their wording). Read from the SF3Sync tree the program is built from
(SF3SYNC_ROOT: tools/builder's catalog and wording), written to gen/menu_switches_gen.h by m3/build.py's frontend_gen.
Left out: switches the PC replaces or that are not the player's (CONFIG_PAGE: the PC's own options; STRIP_DEBUG and DEBUG_PAD1:
the retail debug code; FILM_PICK: the films' internal pick; CAMERA_MEMORY: part of Auto Orientate Angle, whose own row is
CFG_START_AUTO_ORIENT). A CFG_START_ switch (12 Dec 2026) is a Config page row's value the program reads while playing
(SF3Sync's config_page.h CFG_V_*): its page is the row's section there, its name the row's item's. The menu itself drops a switch the build keeps fixed and offers a
film switch only where the install placed its film (the build's value is on).
(18 Dec 2026, the owner's DC-PC "A)") The same header holds the Difficulty page's words (Menu > Game > Difficulty, Difficulty
Config): the Saturn page's rows, value names and help lines as SF3Sync's decomp/include/config_page_text.h has them (CFGT_DC_*,
made from the Builder's wording by tools/builder/config_text.py), in the Saturn page's row order; an export without them gives
none (the menu then has no Difficulty page). Where each row's value lives is the program's own (frontend.cpp DC_ROWS).
    python -I m3/tools/menu_switches.py ROOT [OUT.h]     prints the table (or writes it)"""
import json, os, re, sys

HERE = os.path.dirname(os.path.abspath(__file__))
SKIP = {'CONFIG_PAGE', 'STRIP_DEBUG', 'DEBUG_PAD1', 'FILM_PICK', 'CAMERA_MEMORY'}
PAGE_ORDER = ['Quality of life', 'Graphics', 'Camera/Sky', 'Text/Windows', 'Battle', 'Speed', 'Films', 'Unification', 'Config menu', 'Framework', 'Bug fixes']


def table(root):
    """[(switch, class, label, page, [(value, name)], needs)] in page order, then the label's (needs: a Config row's own item's
    switch, '' for none: with it off the row does nothing, so the menu leaves it out)"""
    cls = json.load(open(os.path.join(HERE, 'rt_classes.json'), encoding='utf-8'))['classes']
    sys.path.insert(0, os.path.join(root, 'tools', 'builder'))
    try:
        import catalog, wording
        cat, W = catalog.load(), wording.load()
    finally:
        sys.path.pop(0)
    by, needs = {}, {}
    for i, m in sorted(cat.items.items(), key=lambda kv: (kv[1].get('kind') != 'mod', kv[0])):
        if m.get('kind') != 'mod': continue
        sw = list(m.get('switches', [])) + list(m.get('options', []))
        src = m.get('source') or {}
        if src.get('type') == 'decomp-option' and src.get('item'): sw.insert(0, src['item'])
        vals = {}
        for sid, ss in (m.get('setting_switches') or {}).items():
            names = []
            for choice, v in (ss.get('values') or {}).items():
                if isinstance(v, int): names.append((v, W.get(f'item.{i}.setting.{sid}.choice.{choice}', choice)))
            if names: vals[ss['switch']] = sorted(set(names))
            sw.append(ss['switch'])
        cat_path = m.get('category') or []
        page = cat_path[1] if len(cat_path) > 1 else (cat_path[0] if cat_path else 'Other')
        for s in sw:
            if s in by: continue
            label = m.get('name') or s
            if s in vals and len(sw) > 1 and s != sw[0]:        # a second switch of one item: its setting's label
                sid = next(k for k, ss in m['setting_switches'].items() if ss['switch'] == s)
                label = f"{label}: {W.get(f'item.{i}.setting.{sid}.label', sid)}"
            by[s] = (label, page, vals.get(s, []))
    for r in (getattr(cat, 'config', None) or {}).get('rows', []):
        s, m = r.get('start_switch'), cat.items.get(r.get('item') or r.get('gate'))
        if not s or s in by or not m: continue
        k = f"ui.config.row.{r['key']}"
        if r['t'] == 'list': vals = [(n, W.get(f'{k}.choice.{n}', str(n))) for n in range(r['n'])]
        elif r['t'] == 'slider': vals = [(n, str(n)) for n in range(r['range'][0], r['range'][1] + 1, r['range'][2])]
        else: vals = []
        needs[s] = (m.get('switches') or [''])[0]
        by[s] = (W.get(k + '.label') or m.get('name') or s, W.get(f"ui.config.cat.{r['cat']}", r['cat']), vals)
    out = []
    for s, c in cls.items():
        if c[0] not in ('Live', 'On load') or s in SKIP: continue
        if s in by: label, page, vals = by[s]
        elif s.startswith('FILM_LOGO_S'): label, page, vals = f'Scenario {s[-1]} Sega logo film', 'Films', []
        elif s.startswith('FIX_'): label, page, vals = s[4:].replace('_', ' ').capitalize(), 'Bug fixes', []
        else: label, page, vals = s.replace('_', ' ').capitalize(), 'Other', []
        out.append((s, c[0], label, page, vals, needs.get(s, '')))
    rank = {p: k for k, p in enumerate(PAGE_ORDER)}
    out.sort(key=lambda r: (rank.get(r[3], len(PAGE_ORDER)), r[3], r[2].lower()))
    return out


# the Difficulty page's rows in the Saturn page's order (SF3Sync x018.c OPX_DCFG)
DCFG_KEYS = ('AI', 'ALL', 'HP', 'MP', 'ATK', 'DEF', 'AGI', 'LUCK', 'MOVE', 'HPREG', 'MPREG')


def dcfg(root):
    """the Difficulty page's words from ROOT's decomp/include/config_page_text.h: [(label, help line, [value names])] in DCFG_KEYS'
    order, or [] when the export has none of them (or not all)"""
    p = os.path.join(root, 'decomp', 'include', 'config_page_text.h')
    if not os.path.isfile(p): return []
    text = open(p, encoding='utf-8').read()
    out = []
    for k in DCFG_KEYS:
        m = re.search(r'^#define CFGT_DC_' + k + r'\s+((?:"(?:[^"\\]|\\.)*"\s*)+)$', text, re.M)
        if not m: return []
        words = ''.join(re.findall(r'"((?:[^"\\]|\\.)*)"', m.group(1))).replace('\\0', '\0').replace('\\"', '"')
        parts = words.split('\0')
        if parts and parts[-1] == '': parts.pop()
        if len(parts) < 3: return []
        out.append((parts[0], parts[1], parts[2:]))
    return out


def c_str(s):
    return '"' + s.replace('\\', '\\\\').replace('"', '\\"') + '"'


def dcfg_header(rows):
    """the Difficulty page's words as C (an empty table: DCFG_ROW_COUNT 0)"""
    h = ['// the Difficulty page (DC-PC A): label, help line and value names of each row, from SF3Sync\'s config_page_text.h (CFGT_DC_*)',
         'struct DcfgWords { const char *label, *help; const char *const *names; int n; };']
    for k, (label, hlp, names) in enumerate(rows):
        h.append(f'static const char *const DCFG_NAMES_{k}[] = {{' + ', '.join(c_str(n) for n in names) + '};')
    h.append('static const DcfgWords DCFG_WORDS[] = {')
    for k, (label, hlp, names) in enumerate(rows):
        h.append(f'    {{{c_str(label)}, {c_str(hlp)}, DCFG_NAMES_{k}, {len(names)}}},')
    h += ['    {0, 0, 0, 0},', '};', f'static const int DCFG_ROW_COUNT = {len(rows)};']
    return h


def header(rows, dc=()):
    h = ['// generated by m3/build.py (m3/tools/menu_switches.py) from rt_classes.json and the SF3Sync catalog: the Escape menu\'s switches',
         '#pragma once', 'struct MenuSwitch { const char *name, *cls, *label, *page, *values, *needs; };',
         '// values: "V=name|V=name" (empty: Off/On, or the number)', 'static const MenuSwitch MENU_SWITCH_TABLE[] = {']
    for s, c, label, page, vals, need in rows:
        v = '|'.join(f'{n}={t}' for n, t in vals)
        h.append(f'    {{{c_str(s)}, {c_str(c)}, {c_str(label)}, {c_str(page)}, {c_str(v)}, {c_str(need)}}},')
    h += ['    {0, 0, 0, 0, 0, 0},   // (the end: an empty table is still an array)', '};', f'static const int MENU_SWITCH_COUNT = {len(rows)};']
    h += dcfg_header(list(dc))
    return '\n'.join(h) + '\n'


def write(root, path):
    rows = table(root)
    open(path, 'w', encoding='utf-8', newline='\n').write(header(rows, dcfg(root)))
    return len(rows)


if __name__ == '__main__':
    rows = table(sys.argv[1])
    if len(sys.argv) > 2: open(sys.argv[2], 'w', encoding='utf-8', newline='\n').write(header(rows, dcfg(sys.argv[1])))
    for r in rows: print(f'{r[3]:16} {r[1]:8} {r[0]:24} {r[2]}  {r[4] if r[4] else ""}')
