"""The launcher (docs/INSTALL.md "The launcher"; DECISIONS.md 9 Dec 2026, round 18): the setup window's pages for an
installed game, Play, Profiles and Mods. The Mods page is the SF3Sync builder's Build tab itself.

    python -I tools/installer/gui/server.py launcher --install DIR [--data DIR] [--no-open] [--port N] [--program EXE] [--export ROOT]

Reuse, not copies. The page's files are the builder's own (SF3SYNC_ROOT/tools/builder/static, read only, served as they are
at /static/...): its stylesheet, its store, its api.js, its wizard (js/build/view.js) and every step module. Where the PC must
differ, one module is served at that module's own path from gui/launcher/overrides/ (OVERRIDES: the Test-play step shows
the last launch), and some of the builder's words are replaced through the wording (the installer's wording keys
launcher.over.<builder key>: "Build" reads "Launch"). The Build button itself is the builder's: its call, /api/build, is
Launch here. The launcher's own shell (the app bar's Play, Profiles and Mods, the Play and Profiles pages) is gui/launcher/
(/launcher/...).

The server answers the builder page's calls (static/js/api.js) by calling the builder's own Python from SF3SYNC_ROOT, read
only and in this process: its catalog (server.get_catalog), its plan (catalog.plan), its wording (wording.load), its job
runner (jobs.Runner, for the game's run) and its settings file (app_paths, in this launcher's data folder). What differs is
the plan's input: the discs and the translation folder are the install's (its record), never images read again, and the
plan's answer gets a PC layer (pc_layer): the Saturn-only parts (the RAM, cartridge, save, disc and code space budgets, the
hardware verdict, the target's notes) are kept aside under `saturn`, and `can_build`/`reasons` say whether the profile can
be launched on this install. The calls that only make or test Saturn images answer 409 with the reason.

A profile is a file in DATA/profiles (DATA: INSTALL/launcher unless --data names another folder): its name, its saves folder
and the builder's own selection (the page's settings.selection: the template, the mods on per template, their settings) as
the builder keeps it. The last profile used is DATA/launcher.json's. Launch writes the profile's switches to
DATA/launch/<profile>.txt (the program's --opts preset format, switches.cpp) and starts the install's program with
--opts that file and --saves the profile's folder (when it is not the install's usual one).
"""
import os, re, sys, json, time, secrets, threading, importlib.util

HERE = os.path.dirname(os.path.abspath(__file__))
STATIC = os.path.join(HERE, 'launcher')
OVER_DIR = os.path.join(STATIC, 'overrides')
# the builder modules the launcher serves its own version of (path under the builder's static/): the only code overrides
OVERRIDES = ('js/build/playstep.js',)
# what of the builder's static tree is served (its stylesheet, icon and modules; nothing else of SF3SYNC_ROOT)
BUILDER_DIRS = ('js/', 'css/', 'img/')
OVER_PREFIX = 'launcher.over.'     # a wording key launcher.over.<builder key>: the PC's text for that builder key
SLOTS = ('S1', 'S2', 'S3', 'PD')
# the plan's limits that are the Saturn's budgets (the RAM, the 4 MB cartridge, the save devices, the disc image, the disc's
# directory table); the others (characters, specials, spells, items) are the engine's own and stay
SATURN_LIMITS = ('ram', 'cart', 'save', 'save_where', 'disc', 'files')
# the plan's issues that are about a Saturn target, by their technical line (catalog.plan's own words)
SATURN_TECH = ('target_notes:', 'files:', 'japanese text + changed build + target', 'a cartridge-only mod + target none',
               'a 4MB-only mod + target none', 'an Extension step that needs the 4 MB cartridge')
# ... and those with no technical line, by their words (the builder's wording keys): the films' room on the disc, a budget over
SATURN_TEXT = ('msg.plan.films_compacted', 'msg.plan.films_still_over', 'msg.plan.this_build_needs_more_spare_memory',
               'msg.plan.the_save_v_bytes_doesn_t', 'msg.plan.the_save_v_bytes_doesn_t_2', 'msg.plan.the_save_v_bytes_doesn_t_3')
OVER_LIMIT = 'msg.plan.label_v_is_more_than_the'    # (a limit over its maximum: the Saturn's when its label is a Saturn limit's)
PC_TARGET = 'emulator'             # what the PC is to the plan: the 4 MB RAM cartridge and the backup cartridge at once
TEST_ARGS = 'SF3PC_LAUNCH_TEST_ARGS'   # (tests only, never set in real use) extra program arguments, e.g. "--headless --frames 300"

L = {}                              # install, data, host (the server module), builder modules, record cache, token
B = {}                              # the builder's modules: server, catalog, recipes, discs, wording, app_paths, jobs
LOCK = threading.RLock()


# ------------------------------------------------------------------ the builder's own Python

def load_builder(root, data):
    """the builder's modules from ROOT/tools/builder, read only (no bytecode), with its data folder DATA (its settings.json,
    the player's mods/ and art/). Its server module is loaded under another name (this folder has a server.py too)"""
    os.environ['SF3SYNC_BUILDER_DATA'] = data              # (app_paths reads it once, at its import)
    os.environ['SF3_NO_DEV_DISCS'] = '1'                   # (no developer's disc list or Patches folder: only the install's)
    sys.dont_write_bytecode = True
    bdir = os.path.join(root, 'tools', 'builder')
    if bdir not in sys.path: sys.path.insert(0, bdir)
    spec = importlib.util.spec_from_file_location('sf3sync_builder_server', os.path.join(bdir, 'server.py'))
    srv = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(srv)
    import catalog, recipes, discs, wording, app_paths, jobs
    B.update(server=srv, catalog=catalog, recipes=recipes, discs=discs, wording=wording, app_paths=app_paths, jobs=jobs)
    return B


def t(key, **kw):
    return L['host'].t(key, **kw)


# ------------------------------------------------------------------ the install

def record():
    """the install record (sf3pc_install.json), read again when it changes"""
    p = os.path.join(L['install'], 'sf3pc_install.json')
    try: sig = (os.path.getmtime(p), os.path.getsize(p))
    except OSError: return {}
    if L.get('rsig') != sig:
        try: L['rec'] = json.load(open(p, encoding='utf-8'))
        except (OSError, ValueError): L['rec'] = {}
        L['rsig'] = sig
    return L['rec']


def installed():
    """the scenarios this install runs: S3 (its own folder), S1 and S2 (their banks)"""
    return [s for s, v in (record().get('scenarios') or {}).items() if str((v or {}).get('state', '')).startswith('runs')]


def banks_template():
    return (record().get('banks') or {}).get('template')


def portable():
    return record().get('kind', 'portable') != 'per-user'


def run_folder():
    """the folder the program opens: the install's banks/ when the banks step made one, else its S3/"""
    b = os.path.join(L['install'], 'banks')
    return b if os.path.isfile(os.path.join(b, 'layout.txt')) else os.path.join(L['install'], 'S3')


def install_switches():
    """the switches the program sets from the install before the command line's: the run folder's layout.txt OPTS file
    (switches.cpp's preset format). [] when there is none (an S3 install of a disc: options.h's defaults)"""
    d = run_folder()
    try:
        lines = open(os.path.join(d, 'layout.txt'), encoding='utf-8', errors='replace').read().splitlines()
    except OSError:
        return []
    f = next((ln[5:].strip() for ln in lines if ln.startswith('OPTS ')), None)
    if not f: return []
    out = []
    try:
        for ln in open(os.path.join(d, f), encoding='utf-8', errors='replace'):
            ln = ln.split('#', 1)[0].strip()
            if ln: out.append(ln[4:] if ln.startswith('OPT_') else ln)
    except OSError:
        return []
    return out


def program():
    """the program Launch starts: a portable install's own sf3pc64.exe, else the setup's"""
    own = os.path.join(L['install'], 'sf3pc64.exe')
    if portable() and os.path.isfile(own): return own
    return L['host'].program()


def usual_saves():
    """where the program keeps saves when it is given none: a portable install's saves/, else the per-user folder"""
    return os.path.join(L['install'], 'saves') if portable() else L['host'].default_saves()


def disc_report():
    """{slot: the builder's disc identity} from the install record: each scenario's recorded header (the translation's
    image linked to it when that is where its English text came from), never the image read again. A scenario the install
    has no files for (the PD today) is not linked for the plan, so no mod that needs it is on"""
    rec, have = record(), set(installed())
    src = rec.get('sources') or {}
    out = {}
    for s in SLOTS:
        e = src.get('linked:' + s) if ((src.get('linked:' + s) or {}).get('header') or {}).get('translated') else src.get(s)
        if not e or s not in have:
            out[s] = {'path': (e or {}).get('path') or '', 'state': 'missing', 'slot': None,
                      'message': t('launcher.msg.not_installed') if not e else t('launcher.msg.recognised_not_installed'),
                      'installed': False}
            out[s]['summary'] = out[s]['message']
            continue
        r = dict(e.get('header') or {}, path=e.get('path') or '', installed=True)
        r['summary'] = B['discs'].summary(r) if r.get('state') else ''
        out[s] = r
    return out


def patch_report():
    """the translation's Patches folder as the install recorded it (its items' names), not read again"""
    tr = (record().get('sources') or {}).get('translation') or {}
    items = sorted(tr.get('items') or {})
    ok = tr.get('state') == 'ok' and bool(items)
    return {'path': tr.get('path') or '', 'state': 'ok' if ok else 'missing', 'items': items,
            'message': t('launcher.msg.patch_from_install', count=len(items)) if ok else (tr.get('message') or t('launcher.msg.no_patch_folder'))}


# ------------------------------------------------------------------ profiles

def pdir():
    return os.path.join(L['data'], 'profiles')


def slug(name):
    s = re.sub(r'[^a-z0-9]+', '-', (name or '').lower()).strip('-')[:40]
    return s or 'profile'


def write_json(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8', newline='\n') as f: json.dump(obj, f, indent=1)
    os.replace(tmp, path)


def profiles():
    out = []
    try: names = sorted(os.listdir(pdir()))
    except OSError: names = []
    for n in names:
        if not n.endswith('.json'): continue
        try: p = json.load(open(os.path.join(pdir(), n), encoding='utf-8'))
        except (OSError, ValueError): continue
        if isinstance(p, dict) and p.get('format') == 'sf3pc-profile':
            out.append(dict(p, id=n[:-5]))
    return out


def get_profile(pid):
    try: p = json.load(open(os.path.join(pdir(), pid + '.json'), encoding='utf-8'))
    except (OSError, ValueError): return None
    return dict(p, id=pid) if isinstance(p, dict) and p.get('format') == 'sf3pc-profile' else None


def save_profile(p):
    p = dict(p, format='sf3pc-profile', version=1, updated=time.strftime('%Y-%m-%dT%H:%M:%S'))
    pid = p.pop('id')
    write_json(os.path.join(pdir(), pid + '.json'), p)
    return dict(p, id=pid)


def new_id(name):
    base, have = slug(name), {p['id'] for p in profiles()}
    pid, n = base, 2
    while pid in have: pid, n = f'{base}-{n}', n + 1
    return pid


def new_saves(pid):
    """a new profile's own saves folder: beside the install's usual one, named after the profile"""
    u = usual_saves()
    return os.path.join(os.path.dirname(u), os.path.basename(u) + '-' + pid)


def current():
    """the last profile used; the first time, one made from the builder's saved selection (none: the default template),
    with the install's usual saves folder, so the saves the player has keep working"""
    with LOCK:
        try: last = json.load(open(os.path.join(L['data'], 'launcher.json'), encoding='utf-8')).get('profile')
        except (OSError, ValueError, AttributeError): last = None
        p = get_profile(last) if last else None
        if p: return p
        ps = profiles()
        if ps: p = ps[0]
        else:
            sel = B['app_paths'].load_settings().get('selection') or {}
            p = save_profile(dict(id=new_id(t('launcher.profile.default_name')), name=t('launcher.profile.default_name'),
                                  saves=usual_saves(), selection=sel))
        use(p['id'])
        return p


def use(pid):
    write_json(os.path.join(L['data'], 'launcher.json'), {'format': 1, 'profile': pid})


def share(p):
    """a profile as a file to share: the builder's selection file (its Export Selection: format sf3sync-selection, which
    the builder's Import Selection reads too) with the profile's name; never the saves folder (this machine's)"""
    sel = p.get('selection') or {}
    tpl = sel.get('template')
    by = lambda k: (sel.get(k) or {}).get(tpl)
    return {'format': 'sf3sync-selection', 'version': 1, 'template': tpl, 'enabled': list(by('enabled_by_template') or []),
            'disabled': list(by('disabled_by_template') or []), 'settings': sel.get('settings') or {},
            'target': by('target_by_template'), 'save_target': by('save_target_by_template'), 'profile': {'name': p.get('name')}}


def unshare(obj):
    """a shared file (the builder's selection file, with or without a profile name) as the builder keeps a selection"""
    if not isinstance(obj, dict) or obj.get('format') != 'sf3sync-selection' or not isinstance(obj.get('enabled'), list):
        raise RuntimeError(t('launcher.msg.not_a_profile_file'))
    tpl = obj.get('template')
    return {'template': tpl, 'enabled_by_template': {tpl: [x for x in obj['enabled'] if isinstance(x, str)]},
            'defaults_seen_by_template': {tpl: list((B['server'].get_catalog().items.get(tpl) or {}).get('defaults') or [])},
            'disabled_by_template': {tpl: [x for x in obj.get('disabled') or [] if isinstance(x, str)]},
            'settings': obj.get('settings') if isinstance(obj.get('settings'), dict) else {}}


def profile_api(body):
    """the Profiles page: use, new (a copy of one), rename, saves (its folder), delete (the file only, never its saves),
    import (a shared file as a new profile), share (the file to save)"""
    a, pid = body.get('action'), body.get('id')
    p = get_profile(pid) if pid else current()
    if a == 'new':
        name = (body.get('name') or '').strip() or t('launcher.profile.new_name')
        q = save_profile(dict(id=new_id(name), name=name, saves=None, selection=dict((p or current()).get('selection') or {})))
        q['saves'] = new_saves(q['id'])
        q = save_profile(q)
        use(q['id'])
        return q
    if a == 'import':
        name = (body.get('name') or (body.get('file') or {}).get('profile', {}).get('name') or t('launcher.profile.new_name')).strip()
        q = save_profile(dict(id=new_id(name), name=name, saves=None, selection=unshare(body.get('file'))))
        q['saves'] = new_saves(q['id'])
        return save_profile(q)
    if not p: raise RuntimeError(t('launcher.msg.no_such_profile'))
    if a == 'use':
        use(p['id']); return p
    if a == 'rename':
        name = (body.get('name') or '').strip()
        if not name: raise RuntimeError(t('launcher.msg.name_empty'))
        return save_profile(dict(p, name=name))
    if a == 'saves':
        folder = L['host'].absdir(body.get('saves'))
        return save_profile(dict(p, saves=folder))
    if a == 'share':
        return share(p)
    if a == 'delete':
        if len(profiles()) < 2: raise RuntimeError(t('launcher.msg.last_profile'))
        os.remove(os.path.join(pdir(), p['id'] + '.json'))
        if current()['id'] == p['id']: use(profiles()[0]['id'])
        return {'deleted': p['id']}
    raise RuntimeError(t('launcher.msg.unknown_action'))


# ------------------------------------------------------------------ the builder's settings, with the profile's in them

def settings():
    """the builder's settings (its settings.json in the launcher's data folder) with the profile in them: the selection is
    the profile's, the output folder its saves folder, the discs and the translation folder the install's"""
    s = B['app_paths'].load_settings()
    p = current()
    s['selection'] = p.get('selection') or {}
    s['output_dir'] = p.get('saves') or usual_saves()
    s['discs'] = {k: v['path'] for k, v in disc_report().items() if v.get('installed')}
    s['patch_folder'] = patch_report()['path']
    return s


def save_settings(changes):
    """the page's changes: the selection and the output folder (the saves folder) go to the profile; the discs and the
    translation folder are the install's (refused: setup changes them); the rest is the builder's own settings file"""
    if 'discs' in changes or 'patch_folder' in changes: raise RuntimeError(t('launcher.msg.discs_are_setup'))
    p = current()
    if 'selection' in changes and isinstance(changes['selection'], dict): p = save_profile(dict(p, selection=changes['selection']))
    if 'output_dir' in changes: p = save_profile(dict(p, saves=L['host'].absdir(changes['output_dir'])))
    rest = {k: v for k, v in changes.items() if k in B['app_paths'].DEFAULTS and k not in ('selection', 'output_dir')}
    if rest: B['app_paths'].save_settings(rest)
    return settings()


# ------------------------------------------------------------------ the plan, with its PC layer

def pc_settings():
    """the item settings every PC plan takes (banks.pc_settings: each film item's form at original; the PC has no disc to fit)"""
    import banks
    out = {}
    for st in banks.pc_settings(L['root']):
        k, _, v = st.partition('=')
        item, _, sid = k.partition('.')
        out.setdefault(item, {})[sid] = v
    return out


def saturn_only_items(cat):
    """{item: reason} for the items that turn on a switch only the Saturn has (banks.SATURN_ONLY: the RAM cartridge's read cache)"""
    import banks
    return {i: t('launcher.msg.saturn_only_item', switches=', '.join(sorted(banks.SATURN_ONLY & set(m.get('switches') or []))))
            for i, m in cat.items.items() if banks.SATURN_ONLY & set(m.get('switches') or [])}


def plan_env(s=None):
    s = s or settings()
    rc = B['recipes']
    return {'discs': disc_report(), 'patch': patch_report(), 'output_dir': s.get('output_dir'),
            'recipes': {k: (lambda result: []) for k in rc.RECIPES},     # (the recipes' checks are the Saturn build's)
            'layouts': rc.layouts(), 'recipe_discs': rc.recipe_discs(),
            # (setup builds an install's banks with the builder's --force: its planned items are in the install, so a profile
            # may have them on; the plan lists them, as information on PC: pc_layer)
            'include_planned': True}


def plan(selection, s=None):
    """the builder's plan of SELECTION for this install (catalog.plan, the install's discs), then the PC layer"""
    cat = B['server'].get_catalog()
    sel = dict(selection or {})
    away = saturn_only_items(cat)
    sel['enabled'] = [i for i in sel.get('enabled') or [] if i not in away]
    sets = {k: dict(v) for k, v in (sel.get('settings') or {}).items() if isinstance(v, dict)}
    for item, vals in pc_settings().items(): sets.setdefault(item, {}).update(vals)
    sel['settings'] = sets
    tpl = cat.items.get(sel.get('template')) or {}
    if PC_TARGET in (tpl.get('targets') or []): sel['target'] = PC_TARGET
    p = B['catalog'].plan(cat, sel, plan_env(s))
    return pc_layer(p, cat, away)


def text_re(key, **fixed):
    """a regular expression for the builder's text of KEY with any {field} (the ones in FIXED filled in)"""
    raw = B['wording'].load().get(key) or ''
    for k, v in fixed.items(): raw = raw.replace('{' + k + '}', str(v))
    return re.compile('^' + '.*?'.join(re.escape(x) for x in re.split(r'\{\w+\}', raw)) + '$', re.S) if raw else None


def saturn_texts(p):
    labels = [x.get('label') for x in p.get('limits') or [] if x.get('id') in SATURN_LIMITS and x.get('label')]
    return [r for r in [text_re(k) for k in SATURN_TEXT] + [text_re(OVER_LIMIT, label=lab) for lab in labels] if r]


def saturn_issue(x, texts=()):
    f = x.get('fix') or {}
    return bool(x.get('codespace') or f.get('target') or f.get('save_target') or (x.get('tech') or '').startswith(SATURN_TECH)
                or any(r.match(x.get('text') or '') for r in texts))


def launch_reasons(p, cat):
    """why the profile can't be launched on this install (the PC's own check): the template's scenario files must be the
    install's (the banks' template on a banks install; Scenario 3's own on an S3 install)"""
    tpl = cat.items.get(p.get('template')) or {}
    name, have, bt = tpl.get('name') or p.get('template'), set(installed()), banks_template()
    if bt:
        if p.get('template') != bt:
            return [t('launcher.msg.template_not_installed', name=name, banks=(cat.items.get(bt) or {}).get('name') or bt)]
        return []
    need = set(tpl.get('scenarios') or tpl.get('discs') or ['S3'])
    if not need <= have:
        return [t('launcher.msg.needs_scenarios', name=name, slots=', '.join(B['catalog'].SLOT_NAMES[x] for x in sorted(need - have)))]
    return []


def pc_layer(p, cat, away):
    """the builder's plan as the PC sees it: the Saturn's budgets and verdicts kept aside (p['saturn']); its reasons less the
    image's (the discs: the install has them; the output folder), plus the install's own check"""
    texts = saturn_texts(p)
    sat_issues = [x for x in p.get('issues') or [] if saturn_issue(x, texts)]
    p['saturn'] = {'can_build': p.get('can_build'), 'reasons': p.get('reasons'), 'hardware': p.get('hardware'),
                   'code_space': p.get('code_space'), 'limits': [x for x in p.get('limits') or [] if x.get('id') in SATURN_LIMITS],
                   'issues': sat_issues, 'info': p.get('info'), 'target': p.get('target'), 'save_target': p.get('save_target')}
    drop = {x['text'] for x in sat_issues}
    drop |= {f'{d["name"]}: {d["why"]}' for d in p.get('discs') or [] if not d.get('ok')}
    drop.add(B['wording'].t('msg.plan.choose_a_folder_for_the_finished'))
    p['issues'] = [x for x in p.get('issues') or [] if not saturn_issue(x, texts)]
    p['limits'] = [x for x in p.get('limits') or [] if x.get('id') not in SATURN_LIMITS]
    p['hardware'] = None
    p['code_space'] = None
    p['info'] = []
    p['output_name'], p['output_exists'] = None, False      # (the image's name: none on PC)
    p['unavailable'] = dict(p.get('unavailable') or {}, **away)
    have = set(installed())
    for d in p.get('discs') or []:
        d['ok'] = d['slot'] in have
        if not d['ok']: d['why'] = t('launcher.msg.not_installed')
    for x in p['issues']:
        if (x.get('tech') or '').startswith('include_planned:'): x['level'] = 'info'
    # the switches setup's banks step makes files for (catalog.BUILD_STEP_SWITCHES): a profile that differs from the install
    # there would run without those files; the plan says so (a warning: Launch pauses on it, as the builder's Build does)
    want = {x.split('=')[0]: x for x in p.get('switches') or []}
    inst = {x.split('=')[0]: x for x in install_switches()}
    for sw in sorted(B['catalog'].BUILD_STEP_SWITCHES):
        if want.get(sw) != inst.get(sw):
            who = next((i for i in p.get('on') or [] if sw in (cat.items[i].get('switches') or [])), None) \
                or next((i for i, m in cat.items.items() if sw in (m.get('switches') or [])), None)
            p['issues'].append({'level': 'warn', 'item': who, 'tech': f'pc: {sw} profile {want.get(sw) or "off"}, install {inst.get(sw) or "off"}',
                                'text': t('launcher.msg.needs_setup_step', name=(cat.items.get(who) or {}).get('name') or sw,
                                          state=t('launcher.msg.on') if sw in inst else t('launcher.msg.off'))})
    reasons = [r for r in p.get('reasons') or [] if r not in drop] + launch_reasons(p, cat)
    p['reasons'] = list(dict.fromkeys(reasons))
    p['can_build'] = not p['reasons']
    p['launch'] = {'ok': p['can_build'], 'reasons': p['reasons']}
    return p


# ------------------------------------------------------------------ Launch

def option_defaults():
    """options.h's default of each switch (#ifndef OPT_X / #define OPT_X V), the value a switch the profile turns off goes back to"""
    out = {}
    try: txt = open(os.path.join(L['root'], 'decomp', 'include', 'options.h'), encoding='utf-8', errors='replace').read()
    except OSError: return out
    for name, v in re.findall(r'#ifndef\s+OPT_(\w+)[^\n]*\n(?:\s*(?:/?\*|//)[^\n]*\n)*\s*#define\s+OPT_\1\s+(\S+)', txt):
        try: out[name] = int(v, 0)
        except ValueError: out[name] = 0
    return out


def known_switches():
    """the switch names the program knows (options.h's, and the builder defines it has as switches: banks.PC_BUILDER_SWITCHES);
    None when options.h isn't there to say. A name it doesn't know stops its start (switches.cpp); the program can't list
    its own yet (a --list-switches would: a next phase)"""
    import banks
    d = option_defaults()
    return (set(d) | set(banks.PC_BUILDER_SWITCHES)) if d else None


def base_switches():
    """the switches of the install's banks template as setup planned it (its defaults, the films' original forms): with the
    install's own list they tell its layout's switches (the recipe's: SCENARIO_BANKS, CAMPAIGN_SELECT ...) from the template's"""
    bt = banks_template()
    if not bt: return set()
    cat = B['server'].get_catalog()
    tm = cat.items.get(bt) or {}
    pb = plan({'template': bt, 'enabled': list(dict.fromkeys(tm.get('defaults') or [])), 'disabled': []})
    return {x.split('=')[0] for x in pb.get('switches') or []}


def launch_switches(p):
    """(on, off, layout, fixed, unknown): the profile's switches the program takes; the install's switches this profile
    doesn't have (back to options.h's value); the install's layout switches (kept as the install has them); the plan's
    switches left out because the program keeps them fixed (banks.PC_FIXED, banks.SATURN_ONLY, banks.PC_LEFT_OUT), and
    those it doesn't know (a build step's: catalog.BUILD_STEP_SWITCHES, which no C reads)"""
    import banks
    fixed_names = banks.PC_FIXED | banks.SATURN_ONLY | banks.PC_LEFT_OUT
    known = known_switches()
    name = lambda x: x.split('=')[0]
    want = list(p.get('switches') or [])
    fixed = [x for x in want if name(x) in fixed_names]
    unknown = [x for x in want if known is not None and name(x) not in known and name(x) not in fixed_names]
    on = [x for x in want if x not in fixed and x not in unknown]
    inst = install_switches()
    base = base_switches()
    layout = [x for x in inst if name(x) not in base]
    names_on = {name(x) for x in on}
    dflt = option_defaults()
    off = [f'{n}={dflt.get(n, 0)}' for n in dict.fromkeys(name(x) for x in inst)
           if n not in names_on and n in base and n not in fixed_names and (known is None or n in known)]
    return on, off, layout, fixed, unknown


def write_switches(prof, p, on, off, layout, fixed, unknown):
    path = os.path.join(L['data'], 'launch', prof['id'] + '.txt')
    lines = [f'# SF3PC launcher: profile "{prof.get("name")}", template {p.get("template")}, {time.strftime("%Y-%m-%d %H:%M:%S")}',
             "# the program sets the install's own switches first (its layout.txt OPTS file), then this file (--opts)",
             f'# kept as the install has them (its layout): {", ".join(layout) or "none"}',
             f'# left out (the program keeps them fixed): {", ".join(fixed) or "none"}',
             f'# left out (no C reads them: a build step\'s, setup\'s to make): {", ".join(unknown) or "none"}',
             '# on: the plan\'s switches'] + on + ["# off: the install's switches this profile doesn't have (options.h's value)"] + off
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8', newline='\n') as f: f.write('\n'.join(lines) + '\n')
    return path


def launch(body):
    """plans the profile's selection, writes its switches file and starts the program as the builder's job (its output in
    the log pane). {ok, job, command} or {ok: false, reasons}"""
    prof = current()
    sel = body.get('selection') if isinstance(body.get('selection'), dict) else None
    if sel is None:                 # (a call without the page's selection: the profile's, as the page would make it)
        s, cat = prof.get('selection') or {}, B['server'].get_catalog()
        tpl = s.get('template') if (cat.items.get(s.get('template')) or {}).get('kind') == 'template' else (cat.default_template() or {}).get('id')
        ebt = s.get('enabled_by_template') or {}
        sel = {'template': tpl, 'enabled': list(ebt[tpl] if tpl in ebt else (cat.items.get(tpl) or {}).get('defaults') or []),
               'disabled': list((s.get('disabled_by_template') or {}).get(tpl) or []), 'settings': s.get('settings') or {}}
    p = plan(sel)
    if not p['can_build']: return {'ok': False, 'reasons': p['reasons']}
    exe = program()
    if not exe or not os.path.isfile(exe): return {'ok': False, 'reasons': [t('msg.no_program')]}
    on, off, layout, fixed, unknown = launch_switches(p)
    path = write_switches(prof, p, on, off, layout, fixed, unknown)
    # (the install folder is named even to a portable install's own program, which would take its own folder without it:
    # an SF3PC_INSTALL_POINTER in the environment would win over that; main.cpp install_from_pointer)
    args = [exe, L['install'], '--opts', path]
    saves = prof.get('saves') or usual_saves()
    if os.path.normcase(os.path.abspath(saves)) != os.path.normcase(os.path.abspath(usual_saves())): args += ['--saves', saves]
    args += [x for x in os.environ.get(TEST_ARGS, '').split() if x]
    cwd = os.path.dirname(exe)                     # (as setup's shortcut starts it: the program's folder)

    def run(job):
        job.say(t('launcher.log.starting', name=prof.get('name'), on=len(on), off=len(off)))
        job.say(' '.join(f'"{a}"' if ' ' in a else a for a in args), 'out')
        job.result = {'profile': prof['id'], 'switches': path, 'folder': saves}     # (folder: the log's Show button opens it)
        rc = job.run(args, cwd=cwd)
        if rc: raise B['jobs'].Failed(t('launcher.log.ended_with', rc=rc))
        job.say(t('launcher.log.ended'), 'ok')
    job = B['server'].RUNNER.start(t('launcher.log.title', name=prof.get('name')), run)
    if job is None: return {'ok': False, 'reasons': [t('launcher.msg.running')]}
    return {'ok': True, 'job': job.snapshot(), 'command': args, 'switches': path}


# ------------------------------------------------------------------ the page's calls

def wording():
    """the builder's words, with the PC's for the builder keys the installer's file overrides (launcher.over.<key>), and the
    launcher's own (launcher.*)"""
    w = dict(B['wording'].load())
    for k, v in L['host'].wording().items():
        if k.startswith(OVER_PREFIX): w[k[len(OVER_PREFIX):]] = v
        elif k.startswith('launcher.'): w[k] = v
    return w


def overridden_keys():
    return sorted(k[len(OVER_PREFIX):] for k in L['host'].wording() if k.startswith(OVER_PREFIX))


def state():
    srv = B['server']
    s = settings()
    p = current()
    cat = srv.get_catalog().public()
    # the target the PC plans for (the plan's PC_TARGET) is named as the PC: the confirmation's "Runs on", the Review's "Limits"
    cat['targets'] = dict(cat['targets'], **{PC_TARGET: dict(cat['targets'][PC_TARGET], name=t('launcher.pc.target_name'),
                                                               text=t('launcher.pc.target_text'))})
    return {'version': B['app_paths'].VERSION, 'from_repo': bool(B['app_paths'].REPO), 'catalog': cat,
            'settings': s, 'defaults': {'discs': {}, 'patch_folder': ''}, 'data_dir': L['data'], 'user_mods': B['app_paths'].USER_MODS,
            'recipes': [], 'art': srv.art_names(), 'job': srv.RUNNER.snapshot(),
            'pc': {'install': L['install'], 'profile': p, 'profiles': profiles(), 'program': program(), 'portable': portable(),
                   'usual_saves': usual_saves(), 'installed': installed(), 'banks_template': banks_template(),
                   'overrides': list(OVERRIDES), 'overridden_wording': overridden_keys()}}


# the builder's calls that make or test Saturn images (the Build, Test-play, Discs, Patch, Settings tabs): not the launcher's
SATURN_ONLY_CALLS = {'/api/play': 'play', '/api/bootcheck': 'bootcheck', '/api/builds': 'builds',
                     '/api/emulator': 'emulator', '/api/emulator/detect': 'emulator', '/api/scenes': 'scenes',
                     '/api/tools': 'tools', '/api/launch': 'tools', '/api/rename': 'rename'}
# the builder's calls that change the discs or the translation folder: on PC they are the install's (setup changes them)
SETUP_CALLS = ('/api/disc', '/api/scan', '/api/patchfolder')
GET_API = ('/api/state', '/api/wording', '/api/discs', '/api/job', '/api/ping', '/api/pc/profiles',
           '/api/builds', '/api/emulator', '/api/scenes', '/api/tools')
NO_AUTH = ('/api/wording',)


def api(path, body, query):
    if path in SATURN_ONLY_CALLS:
        raise RuntimeError(t('launcher.msg.saturn_only_call', what=t('launcher.call.' + SATURN_ONLY_CALLS[path])))
    if path in SETUP_CALLS: raise RuntimeError(t('launcher.msg.discs_are_setup'))
    if path == '/api/wording': return wording()
    if path == '/api/ping': return {}
    if path == '/api/state': return state()
    if path == '/api/discs': return {'discs': disc_report(), 'patch': patch_report()}
    if path == '/api/plan': return plan(body.get('selection') or {})
    if path == '/api/settings': return save_settings(body)
    if path == '/api/job':
        return B['server'].RUNNER.snapshot(int(query.get('since', ['0'])[0])) or {'status': 'none'}
    if path == '/api/job/cancel':
        j = B['server'].RUNNER.job
        if j: j.cancel()
        return {'ok': True}
    if path == '/api/pick':
        paths = L['host'].pick(body.get('kind', 'folder'), body.get('start', ''), body.get('title', ''))
        return {'path': paths[0] if paths else ''}
    if path == '/api/reveal':
        p = L['host'].absdir(body.get('path') or '')
        folder = p if os.path.isdir(p) else os.path.dirname(p)
        if not os.path.isdir(folder): return {'ok': False, 'message': t('launcher.msg.folder_not_there')}
        if os.name == 'nt': os.startfile(folder)
        return {'ok': True}
    if path == '/api/pc/profiles': return {'profiles': profiles(), 'current': current()['id']}
    if path == '/api/pc/profile': return profile_api(body)
    if path in ('/api/build', '/api/pc/launch'): return launch(body)      # (the builder's Build button: Launch)
    if path == '/api/quit':
        if B['server'].RUNNER.busy(): raise RuntimeError(t('launcher.msg.running'))
        threading.Timer(0.3, L['server'].shutdown).start()
        return {}
    raise KeyError(path)


def static_file(p):
    """(the file, its type) for a GET outside /api: / (the launcher's page), /launcher/... (its own files), /static/... (the
    builder's tree, or an override), /art/... (the data folder's art, as the builder serves it); None when there is none"""
    host = L['host']
    if p.startswith('/launcher/'):
        rel = p[len('/launcher/'):]
        f = host.safe_join(STATIC, rel) if not rel.startswith('overrides/') else None
    elif p.startswith('/static/'):
        rel = p[len('/static/'):]
        if rel in OVERRIDES: f = host.safe_join(OVER_DIR, rel)
        elif rel.startswith(BUILDER_DIRS): f = host.safe_join(os.path.join(L['root'], 'tools', 'builder', 'static'), rel)
        else: f = None
    elif p.startswith('/art/'):
        n = p[len('/art/'):]
        f = os.path.join(B['app_paths'].DATA_DIR, 'art', n) if n in B['server'].art_names() else None
    else:
        return None
    if not f or not os.path.isfile(f): return None
    ct = {'.css': 'text/css', '.js': 'text/javascript', '.svg': 'image/svg+xml', '.html': 'text/html', '.webp': 'image/webp',
          '.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg'}.get(os.path.splitext(f)[1].lower(), 'application/octet-stream')
    return f, ct


def init(host, install, data=None, root=None):
    L.update(host=host, install=os.path.abspath(install), root=os.path.abspath(root or os.environ['SF3SYNC_ROOT']),
             token=secrets.token_hex(16))
    L['data'] = os.path.abspath(data) if data else os.path.join(L['install'], 'launcher')
    if not os.path.isfile(os.path.join(L['install'], 'sf3pc_install.json')):
        raise SystemExit(t('launcher.msg.not_an_install', folder=L['install']))
    load_builder(L['root'], L['data'])
    return L
