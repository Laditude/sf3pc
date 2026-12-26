"""The scenario layer as a unit of the generic program (P6, docs/PC_NATIVE.md section 21): what m3/build.py needs to
compile SF3Sync's scenario layer (decomp/s3/banks.c, the unit ov_banks) into the one program that runs every install,
with SCENARIO_BANKS a runtime switch like the others.

On the Saturn the layer is a file linked at BANK_LAYER_ADDR and every other build names its entry points and its
campaign block by the addresses of that link (banks_map.h, BANKSYM_*, written by banks_build.py `layer`), and the ids it
needs (the bank files', the Campaign select's, the films') are -D flags of each build. On the PC:
- the entry points are PC function addresses the build gives (a block of the unit's own PC function range: always
  callable, whatever is loaded), the campaign block is in the unit's C-defined data (the PC data region, its first
  block): the build writes its own banks_map.h with them before the other units are compiled (ov_banks first);
- the ids are the platform's variables (sf3_pc_id_<NAME>, the defaults the headers give), set at the start from the
  install's layout (p0/src/cdfile.cpp, `ID NAME VALUE` lines), so one program serves any install;
- the directory table's place (BANK_DIR_ON_CART: the RAM cartridge's 0x22400000, which the PC always maps; BANK_DIR_HIGH
  for its size, 1,536 entries, as the all-in-one's 1ST) and the all-in-one's directory handling (BANK_ALL: a directory per
  bank) are the PC's own build choices: every install has a directory per bank. None does anything while SCENARIO_BANKS
  is off (the original discs). (R9.1, 26 Dec 2026) Until R9 the table was in work RAM-L from 0x0020B800 (BANK_DIR_HIGH
  alone): an install of the original Japanese S3 boots onto the game's CD error screen, as 1ST's boot load of its
  X5SAMPLE.BIN (64,236 bytes, to 0x0020FAEC) writes over the table, and a Japanese S2's or S1's longer text banks do
  the same at a scene's load. banks.h's rule (the original Japanese banks reach 0xFFD0: the cartridge) holds for every
  install the one program runs, so the program takes the cartridge's place always.
- SF3X's cartridge addresses the scenario files' original data still names (the loader thunks 0x02431200 + 8 x (8 x
  source + routine), S1's field functions at 0x02718000+) are aliases of the layer's functions (units_reg.cpp's
  pc_image_alias), as banks_build.py's link_scenes rewrites them in a Saturn image.
"""
import os, re, ast, json

# the builder's -D ids the generic program takes from the install instead (expressions only in the C: no #if)
ID_MACROS = ['BANK_FILE_S3', 'BANK_FILE_S1', 'BANK_FILE_S2', 'BANK_FILE_PD', 'CAMPSEL_FILE', 'SPEC_BLOCK_FILE',
             'MON_BANK_FILE', 'FILM_OPEN_N', 'FILM_OPEN_ID0', 'FILM_OPEN_ID1', 'FILM_OPEN_ID2', 'FILM_LOGO_N',
             'FILM_LOGO_ID0', 'FILM_LOGO_ID1', 'FILM_LOGO_ID2', 'BPREP_FILE', 'EMBLEM_FILE']
# (30 Nov 2026) an #if on one of them reads the install's variable as 0: SF3Sync c591bf24's `#if BANK_FILE_S1` (S2, PD) made
# every bank port set the -1 trap and a banked install hung at boot. SF3Sync's rule since d9c877af: such an #if names
# PLATFORM_PC too. The generic program's build stops on one that does not (m3/build.py source, id_ifs)
ID_IF = re.compile(r'^[ \t]*#[ \t]*(?:el)?if\b(?![^\n]*PLATFORM_PC)[^\n]*\b(?:' + '|'.join(ID_MACROS) + r')\b', re.M)


def id_ifs(text):
    """the #if / #elif lines of a C text that test an install id without PLATFORM_PC"""
    return [m.group(0).strip() for m in ID_IF.finditer(text)]


# where each one's default is (#ifndef NAME / #define NAME value)
ID_HOMES = ['decomp/s3/banks.c', 'decomp/include/campsel.h', 'decomp/include/registry_specials.h',
            'decomp/include/registry_monsters.h', 'decomp/include/options.h', 'decomp/include/battle_prep.h',
            'decomp/include/sync_emblem.h']
# the ids whose home came later: {NAME: (home, default)}, the default taken when an older SF3Sync checkout lacks the home
ID_LATER = {'EMBLEM_FILE': ('decomp/include/sync_emblem.h', 0)}
# the build's own choices for the generic program: a directory per bank (the all-in-one's), GFS's table on the RAM
# cartridge (0x22400000, p0/src/addrplan.h; the PC has no cartridge set-up, 1st.c's CART_BOOT_CALL is the Saturn's), its
# size BANK_DIR_HIGH's (1,536 entries)
FIXED_DEFINES = ['-DBANK_ALL=1', '-DBANK_DIR_HIGH=1', '-DBANK_DIR_ON_CART=1']
# the layer's entry points' block in its unit's PC function range (ir_m3 numbers the unit's other PC functions from the
# range's start)
STUB_OFFSET = 0x8000
PCFN_WINDOW = 0x10000                      # a unit's window of PC function addresses (build.py PCFN_STEP)
SF3X_ROUTINES = ('file_load_cb', 'file_load_whole_cb', 'file_load', 'file_load_part', 'file_load_wait',
                 'file_load_part_wait', 'force_list', 'voice_play')
SF3X_SOURCES = {'s2': 0, 's1': 1, 'pd': 2}                  # banks.h BANK_THUNK_S2 / _S1 / _PD (SF3X's source numbers)
S1_CART = {0x02718000: 'bank_s1_x008_stat_pair', 0x02718098: 'bank_s1_x008_tex_free', 0x027180E0: 'bank_s1_x022_join',
           0x02718428: 'bank_s1_x022_obj_lit', 0x027191D4: 'bank_s1_zero'}     # banks.h, without OPT_SCENARIO_BANKS


def id_defaults(root):
    """{NAME: default} of ID_MACROS from SF3Sync's headers"""
    out = {}
    for h in ID_HOMES:
        p = os.path.join(root, *h.split('/'))
        if not os.path.exists(p): continue
        t = open(p, encoding='utf-8', errors='replace').read()
        for n in ID_MACROS:
            m = re.search(r'#ifndef\s+%s\s*\n\s*#define\s+%s\s+([^\s/]+)' % (n, n), t)
            if m and n not in out: out[n] = int(m.group(1), 0)
    for n, (h, v) in ID_LATER.items():           # (an SF3Sync checkout from before the header: nothing names the id)
        if n not in out and not os.path.exists(os.path.join(root, *h.split('/'))): out[n] = v
    missing = [n for n in ID_MACROS if n not in out]
    if missing: raise SystemExit(f'pc_layer: no default for {", ".join(missing)} in the headers')
    return out


def buffer_bytes(root):
    """the all-in-one's resident buffer (banks_build.py BUFFER_BYTES, its layer's -DBANK_BUFFER_BYTES)"""
    t = open(os.path.join(root, 'tools', 'decomp', 'banks_build.py'), encoding='utf-8').read()
    m = re.search(r'^BUFFER_BYTES\s*=\s*([0-9 *x]+)', t, re.M)
    return int(eval(m.group(1), {})) if m else 6144


# the split battles' continuation record (split.h, OPT_SPLIT_BATTLE; version 2 since the Synchronology's phase 3): its code is
# X039's (x039_split_begin / _resume / _cut, pinned at 0x060C59FC / 0x060C5DF0 / 0x060C64A8 and called by address from
# X007), an ordinary unit of the generic program. The record's Saturn home (0x060C6D4C) is X039's reserved tail of the
# *relinked* layout only: the PC runs X039 in its own layout (the original's, whose code and data cover that range), so
# the record and the second waiting place (SPLIT_TMP_ADDR; the Saturn's is the slave stack's unused depth) take PC
# ranges: the last MB of units.py's block area (dispatch.cpp maps it), the record first, the second place 512 KB above (the record's room).
# The save carries the record (su_cont, save_unified.h SU_CONT_REC = SPLIT_REC_ADDR) and, since the decomp's wfw1 (22 Dec 2026, the
# owner's WX3 A), the waterfall's restart copy (split.h SPLIT_RST_ADDR = SPLIT_TMP_ADDR + SPLIT_REC_MAX, 0x1CF80640 here: SU_RST_REC,
# SU_RST_BYTES); the second place's own record (SPLIT_TMP) isn't saved
SPLIT_REC_ADDR = 0x1CF00000
SPLIT_TMP_ADDR = 0x1CF80000         # (was +0x1000: the record has 512 KB now)


def check_split_record(root):
    """the record and its arming byte (split.h: SPLIT_REC_MAX + 1) must end before SPLIT_TMP_ADDR (a build error, not a
    silent overlap; the room is 0x80000 bytes); the game's split.h is read, a root without it (no split battles) has nothing to check"""
    p = os.path.join(root, 'decomp', 'include', 'split.h')
    if not os.path.exists(p): return
    m = re.search(r'^#define\s+SPLIT_REC_MAX\s+(\d+)', open(p, encoding='utf-8', errors='replace').read(), re.M)
    if not m: raise SystemExit(f'pc_layer: {p} has no SPLIT_REC_MAX (the split record guard cannot check its size)')
    need, room = int(m.group(1)) + 1, SPLIT_TMP_ADDR - SPLIT_REC_ADDR
    if need >= room:
        raise SystemExit(f"pc_layer: the split battles' record ({need} bytes with its arming byte) does not fit before "
                         f'SPLIT_TMP_ADDR ({room} bytes: the record size must be < 0x80000)')


# (18 Dec 2026, PSN1 A) the snow ground's table (SF3Sync decomp/include/snow_ground.h SNOW_TAB_AT, read by 1ST's s1st_snow_load): the
# Saturn's place (0x0602076C) is a reservation of the *relinked* 1ST only; the PC runs 1ST in the original's layout, whose code fills that
# room, so the table takes the platform's page p0/src/addrplan.h PC_SNOWTAB_AT, which p0/src/snowtab.cpp fills from the install's
# banks/snow_table.bin (a header without the #ifndef ignores the -D: the Saturn's place, no snow ground there)
SNOW_TAB_PC, SNOW_TAB_ROOM = 0x22FF0C00, 0x400


def check_snow_table(root):
    """the table (snow_ground.h: SNOW_TAB_HEAD + SNOW_TAB_ENTRY x SNOW_TAB_N) must fit the PC's page (a build error, not an overlap)
    -> whether the header takes the PC's place (its `#ifndef SNOW_TAB_AT`: SF3Sync's PSN1 A change; an older header defines it
    unconditionally and has no snow ground on the PC, so no -D then); a root without the header has nothing to check"""
    p = os.path.join(root, 'decomp', 'include', 'snow_ground.h')
    if not os.path.exists(p): return False
    t = open(p, encoding='utf-8', errors='replace').read()
    if not re.search(r'^#ifndef\s+SNOW_TAB_AT\b', t, re.M): return False
    v = [re.search(r'^#define\s+%s\s+(\d+)' % k, t, re.M) for k in ('SNOW_TAB_N', 'SNOW_TAB_HEAD', 'SNOW_TAB_ENTRY')]
    if not all(v): raise SystemExit(f'pc_layer: {p} has no SNOW_TAB_N / SNOW_TAB_HEAD / SNOW_TAB_ENTRY (the snow table guard cannot check its size)')
    n, head, ent = (int(m.group(1)) for m in v)
    ap = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'p0', 'src', 'addrplan.h'), encoding='utf-8').read()
    pa = [re.search(r'^#define\s+%s\s+(0x[0-9A-Fa-f]+)u' % k, ap, re.M) for k in ('PC_SNOWTAB_AT', 'PC_SNOWTAB_SIZE')]
    if not all(pa) or (int(pa[0].group(1), 16), int(pa[1].group(1), 16)) != (SNOW_TAB_PC, SNOW_TAB_ROOM):
        raise SystemExit('pc_layer: SNOW_TAB_PC / SNOW_TAB_ROOM are not p0/src/addrplan.h PC_SNOWTAB_AT / PC_SNOWTAB_SIZE')
    if head + ent * n > SNOW_TAB_ROOM:
        raise SystemExit(f"pc_layer: the snow ground's table ({head + ent * n} bytes) does not fit the PC's page (PC_SNOWTAB_AT, {SNOW_TAB_ROOM} bytes)")
    return True


# (R9.1, 26 Dec 2026) GFS's bank directory table must not be in the text banks' area: they load to 0x00200000 and the original
# Japanese ones reach 0x0020FFFC (banks.h). Until R9 the generic program had it at 0x0020B800 (BANK_DIR_HIGH alone), and an
# install of the original Japanese S3 stopped at its start on the game's CD error screen. The build stops on it now
TEXT_AREA = (0x00200000, 0x00210000)


def check_dir_place(root):
    """the table's place in the generic program: banks.h's BANK_DIR_CART (with -DBANK_DIR_ON_CART=1 in FIXED_DEFINES),
    inside p0/src/addrplan.h's cartridge, with its entries in cart_map.h's 64 KB; never the text area"""
    if '-DBANK_DIR_ON_CART=1' not in FIXED_DEFINES:
        raise SystemExit("pc_layer: GFS's bank directory table would be in work RAM-L (banks.h BANK_DIR_RAML, inside the text "
                         "banks' area 0x00200000-0x0020FFFF, where the original Japanese banks load): the generic program needs "
                         "-DBANK_DIR_ON_CART=1 (R9.1)")
    bh = open(os.path.join(root, 'decomp', 'include', 'banks.h'), encoding='utf-8').read()
    m = re.search(r'^#define\s+BANK_DIR_CART\s+(0x[0-9A-Fa-f]+)', bh, re.M)
    ap = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'p0', 'src', 'addrplan.h'), encoding='utf-8').read()
    c = re.search(r'^#define\s+PC_CART_AT\s+(0x[0-9A-Fa-f]+)u', ap, re.M)
    if not m or not c:
        raise SystemExit('pc_layer: banks.h BANK_DIR_CART or p0/src/addrplan.h PC_CART_AT not found')
    at, cart = int(m.group(1), 16), int(c.group(1), 16)
    ent = 1536 if '-DBANK_DIR_HIGH=1' in FIXED_DEFINES else 1621
    if not (cart <= at and at + 12 * ent <= cart + 0x10000) or TEXT_AREA[0] <= (at & 0x0FFFFFFF) < TEXT_AREA[1]:
        raise SystemExit(f"pc_layer: GFS's bank directory table at 0x{at:08X} ({ent} entries) is not in the cartridge's first "
                         f"64 KB (PC_CART_AT 0x{cart:08X}, addrplan.h)")
    return at


def generic_defines(root):
    """the -D flags every unit of the generic program gets"""
    check_split_record(root)
    check_dir_place(root)
    snow = [f'-DSNOW_TAB_AT=0x{SNOW_TAB_PC:08X}'] if check_snow_table(root) else []
    return FIXED_DEFINES + [f'-DBANK_BUFFER_BYTES={buffer_bytes(root)}'] + [f'-D{n}=sf3_pc_id_{n}' for n in ID_MACROS] + [
        f'-DSPLIT_REC_ADDR=0x{SPLIT_REC_ADDR:08X}', f'-DSPLIT_TMP_ADDR=0x{SPLIT_TMP_ADDR:08X}'] + snow


def stubs(root):
    """the layer's entry points other builds name (banks_build.py STUBS less RETIRED)"""
    t = open(os.path.join(root, 'tools', 'decomp', 'banks_build.py'), encoding='utf-8').read()
    m = re.search(r'^STUBS = (.*?)\n(?=RETIRED)', t, re.M | re.S)
    names = eval(compile(ast.parse(re.sub(r'#[^\n]*', '', m.group(1)), mode='eval'), 'STUBS', 'eval'), {})
    r = re.search(r'^RETIRED = \{(.*?)\}', t, re.M | re.S)
    retired = set(re.findall(r"'(\w+)'", r.group(1))) if r else set()
    return [n for n in names if n not in retired]


ALIAS = re.compile(r'^@([\w.$-]+) = (?:[\w()]+ )*?alias [^,]+, ptr @([\w.$-]+)\s*$')


def expand_aliases(ll):
    """(30 Nov 2026, wide ids export 10b6a097) the layer's absent bank ports are C function aliases of one shared trap
    (banks.c BANK_PORT_ABSENT: `@bank_s1_file_load_cb = alias i32 (...), ptr @bank_absent`); the IR tools see functions
    only as definitions, so each alias becomes a one-call definition of its own (the trap takes no arguments and
    returns -1, so passing none changes nothing). Rewrites the .ll file in place; returns how many."""
    out, n = [], 0
    for ln in open(ll, encoding='utf-8').read().split('\n'):
        m = ALIAS.match(ln)
        if m:
            out += [f'define dso_local i32 @{m.group(1)}() {{', f'  %r = call i32 @{m.group(2)}()', '  ret i32 %r', '}']
            n += 1
        else:
            out.append(ln)
    if n: open(ll, 'w', encoding='utf-8', newline='\n').write('\n'.join(out))
    return n


def layer_map(module_cls, ll_lines, data_base, pcfn_base, root, gen_inc):
    """banks_map.h for the generic program (GEN_INC/banks_map.h) and ov_banks's layout (pcfn_at): every entry point at
    a PC address of the unit's range, the campaign block where the unit's data puts it. -> (layout, {name: address})"""
    mod = module_cls(ll_lines)
    fns = {}
    for k, n in enumerate(stubs(root)):
        if n not in mod.fns: raise SystemExit(f'pc_layer: the layer defines no {n}')
        fns[n] = pcfn_base + STUB_OFFSET + 4 * k
        if STUB_OFFSET + 4 * k + 4 > PCFN_WINDOW: raise SystemExit(f'pc_layer: the layer entry points pass its PC function window (0x{PCFN_WINDOW:X})')
    if 'bank_campaign' not in mod.places: raise SystemExit('pc_layer: the layer has no bank_campaign')
    camp = data_base + mod.places['bank_campaign'][0]
    os.makedirs(gen_inc, exist_ok=True)
    lines = ['/* written by SF3PC m3/build.py (m3/tools/pc_layer.py): the scenario layer\'s entry points and campaign block in',
             ' * the generic program (PC function addresses, the PC data region), in place of banks_build.py `layer`\'s map */']
    lines += [f'#define BANKSYM_{n} 0x{a:08X}' for n, a in fns.items()]
    lines.append(f'#define BANKSYM_bank_campaign 0x{camp:08X}')
    text = '\n'.join(lines) + '\n'
    p = os.path.join(gen_inc, 'banks_map.h')
    if not os.path.exists(p) or open(p, encoding='utf-8').read() != text:
        open(p, 'w', encoding='utf-8', newline='\n').write(text)
    return dict(pcfn_at=fns), dict(fns, bank_campaign=camp)


def aliases(syms):
    """[(SF3X's address, the layer's PC address)]: the cartridge thunks and S1's field functions"""
    out = []
    for s, src in SF3X_SOURCES.items():
        for r, n in enumerate(SF3X_ROUTINES):
            name = 'bank_force_list' if n == 'force_list' else f'bank_{s}_{n}'
            if name in syms: out.append((0x02431200 + 8 * (8 * src + r), syms[name]))
    out += [(a, syms[n]) for a, n in S1_CART.items() if n in syms]
    return sorted(out)


# the overlays a scene calls at their base (campsel.h CAMPSEL_OPEN, the Bestiary's slot): their entry function there, in
# the unit's dispatch table (the file's own first words are a jump to the Saturn link's entry, which the PC lacks)
# (12 Dec 2026: and the battle preparation screen's, which X002 calls: battle_prep.h BPREP_ENTRY; 13 Dec 2026: the
# Synchronology's switch emblem, which X002 calls at a switch: sync_emblem.h EMBLEM_ENTRY)
OVERLAY_ENTRIES = {'ov_campsel': ('cs_main', 0x06078000), 'ov_bestiary': ('bst_main', 0x06078000), 'ov_bprep': ('bprep_main', 0x06078000),
                   'ov_emblem': ('emb_main', 0x06078000)}


# the generic program's changes to a unit's C (a copy; SF3Sync's decomp is never written): (file, old, new, why)
PREP = [('banks.c', 'static const u16 bank_file_ids[BANK_COUNT] = { BANK_FILE_S3, BANK_FILE_S1, BANK_FILE_S2, BANK_FILE_PD };',
         '#define bank_file_ids ((const u16[BANK_COUNT]){ BANK_FILE_S3, BANK_FILE_S1, BANK_FILE_S2, BANK_FILE_PD })',
         'the bank files\' ids are the install\'s (sf3_pc_id_BANK_FILE_*), not constants')]


# (2 Dec 2026, bankguard) the scenario bank file's head (banks.h BankFile) as this export has it: the program checks the
# install's bank files against it before the game runs (p0/src/cdfile.cpp bank_guard). SF3Sync 6543ea0e (1 Dec) grew the head
# from 76 to 84 bytes (dirtab_at, dirtab_n: the bank's directory table baked into the file's end); BANK_MAGIC and the version
# stayed, so a file of the other head is told only by those two words
SCALARS = {'u8': 1, 's8': 1, 'u16': 2, 's16': 2, 'u32': 4, 's32': 4}


def _struct_body(text, name):
    """the body of `typedef struct { ... } NAME;` (comments removed), or None"""
    m = re.search(r'\}\s*' + name + r'\s*;', text)
    if not m: return None
    depth, i = 0, m.start()
    while i >= 0:
        if text[i] == '}': depth += 1
        elif text[i] == '{':
            depth -= 1
            if not depth: return text[i + 1:m.start()]
        i -= 1
    return None


def struct_layout(text, name, _seen=()):
    """-> ({field: offset}, size, alignment) of a typedef'd struct of plain fields (SCALARS, arrays of a literal length,
    other such structs); SystemExit on anything else (a conditional inside it, an unknown type)"""
    body = _struct_body(text, name)
    if body is None: raise SystemExit(f'pc_layer: no typedef struct {name} in banks.h')
    if '#' in body: raise SystemExit(f'pc_layer: {name} has a preprocessor line inside: its layout is not read here')
    off, align, fields = 0, 1, {}
    for decl in (d.strip() for d in body.split(';')):
        if not decl: continue
        m = re.match(r'^(\w+)\s+(.+)$', decl)
        if not m: raise SystemExit(f'pc_layer: {name}: a field this parser does not read: {decl!r}')
        t, names = m.group(1), m.group(2)
        if t in SCALARS: sz = al = SCALARS[t]
        elif t not in _seen: _, sz, al = struct_layout(text, t, _seen + (name,))
        else: raise SystemExit(f'pc_layer: {name}: a struct of itself')
        for n in (x.strip() for x in names.split(',')):
            a = re.match(r'^(\w+)(?:\s*\[\s*(\d+)\s*\])?$', n)
            if not a: raise SystemExit(f'pc_layer: {name}: a field this parser does not read: {n!r}')
            off = (off + al - 1) // al * al
            fields[a.group(1)] = off
            off += sz * int(a.group(2) or 1)
            align = max(align, al)
    return fields, (off + align - 1) // align * align, align


def bank_head(root):
    """(head bytes, dirtab_at's offset or None) of BankFile in ROOT's decomp/include/banks.h"""
    p = os.path.join(root, 'decomp', 'include', 'banks.h')
    t = open(p, encoding='utf-8', errors='replace').read()
    t = re.sub(r'/\*.*?\*/', ' ', t, flags=re.S)
    t = re.sub(r'//[^\n]*', ' ', t)
    f, size, _ = struct_layout(t, 'BankFile')
    if f.get('magic') != 0: raise SystemExit('pc_layer: BankFile does not start with its magic')
    if 'dirtab_at' in f and f.get('dirtab_n') != f['dirtab_at'] + 4:
        raise SystemExit('pc_layer: BankFile: dirtab_n does not follow dirtab_at (the bank guard reads them as a pair)')
    return size, f.get('dirtab_at')


def bank_format_cpp(root):
    """bankfmt.cpp: the head this program's bank files must have (m3/build.py writes it at every link, from the build's
    export)"""
    head, dt = bank_head(root)
    return '\n'.join([
        '// generated by m3/build.py from the export\'s decomp/include/banks.h (m3/tools/pc_layer.py bank_head): the scenario',
        '// bank files\' head this program reads (p0/src/cdfile.cpp bank_guard checks an install\'s against it)',
        'extern "C" {',
        f'extern const int sf3_pc_bank_head = {head};          // sizeof(BankFile)',
        f'extern const int sf3_pc_bank_dirtab = {dt if dt is not None else -1};        // offsetof(BankFile, dirtab_at); -1: the head has none',
        '}']) + '\n'


def opts_lines(root):
    """sf3_opts.h's and opts.cpp's lines for the ids: (declarations, definitions with the table and the setter)"""
    d = id_defaults(root)
    h = [f'extern int sf3_pc_id_{n};' for n in ID_MACROS]
    c = [f'int sf3_pc_id_{n} = {d[n]};' for n in ID_MACROS]
    c += ['struct Sf3Id { const char *name; int *v; int def; };',
          'extern const Sf3Id sf3_pc_id_table[] = {'] + [f'    {{"{n}", &sf3_pc_id_{n}, {d[n]}}},' for n in ID_MACROS]
    c += ['};', f'extern const int sf3_pc_id_count = {len(ID_MACROS)};',
          'int sf3_pc_id_set(const char *name, int v) {',
          '    for (int i = 0; i < sf3_pc_id_count; i++)',
          '        if (!__builtin_strcmp(sf3_pc_id_table[i].name, name)) { *sf3_pc_id_table[i].v = v; return 1; }',
          '    return 0;', '}']
    return h, c
