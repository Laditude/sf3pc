"""The id kinds and what is known about where each id lives: the checker's seeds.

Every entry names its source in SF3Sync's docs (at the export's commit); the checker finds the rest in the code and
reports those as "found in code". Addresses are S3 V1.001's (the engine the four discs' content runs on). Nothing here
is game data: offsets, addresses, counts and names only.
"""

KINDS = ('items', 'spells', 'classes', 'characters', 'battles', 'faces', 'shops', 'monsters', 'specials',
         'combat_models', 'sprite_sheets', 'portrait_slots')

# the derived keys: the last kinds, values computed from or indexed by an id (see DERIVED below); `--kinds derived` is these three
DERIVED_KINDS = KINDS[9:]

KIND_TEXT = {
    'items': 'item ids (9-bit item word: id 0-0x1FF, 0x4000 cracked; S3 300 used)',
    'spells': 'spell ids (one byte; S3 74, PD 77)',
    'classes': 'class ids (record +0x78 of a character: the byte a monster uses for its monster id)',
    'characters': 'character and battle-unit ids (0-59 characters, 60 the leader alias, 127 the scratch record, '
                  '0x80-0xBB enemies)',
    'battles': 'battle ids (game state +0x18; won flags 0x380 + id; 128 ids, & 0x7F)',
    'faces': 'face and portrait ids (X022 face table 0-299: c + 60 x tier for characters, NPC faces 180 up; '
             'FACE64M monster slots 0x80 | slot)',
    'shops': 'shop ids (X023: list = shop % 100, +20 from 100)',
    'monsters': 'monster type ids (record +0x78 of a unit 0x80 and up; placement slot +0 s16)',
    'specials': 'special ids (one byte: record +0x38-+0x43, +0xAE)',
    'combat_models': 'derived key: the combat model (battle polygon model) value: a character: unit x 16 + tier x 4 + slot, '
                     'a monster: 0x2000 | model; its pack = value / 16',
    'sprite_sheets': 'derived key: the map sprite id / sheet number: a character: its own id (60 rows searched by it), '
                     'a monster: 200 + alias(monster id)',
    'portrait_slots': 'derived key: the portrait slot of a character: the face id c + 60 x tier, the FACE64 file c / 20 '
                      'and offset index c x 4 + file x 256 + tier, the FACE32 entry 4 c + tier',
}

# ------------------------------------------------------------------------------------------------- regions (structures)
# region -> (description, element size)
REGIONS = {
    'REC': ('unit record', 0xB0),
    'ITEM': ('item row (X002)', 24),
    'SPELL': ('spell row (X002)', 20),
    'GS': ('game state', 0x1A0),
    'CLASSROW': ('class row (X033)', 0x7B),
    'STARTROW': ('start row (X033)', 32),
    'MONROW': ('monster stats row (X019)', 0x4C),
    'PROMO': ('second-promotion row (X024)', 4),
    'SPFX': ('special effect descriptor (X013 table E)', 4),
    'WSPELL': ('weapon-spell row (X002)', 5),
    'FACE': ('face row (X022)', 12),
}

# absolute arrays: (base, stride, count, region, the kind its element number is, source[, 'indexed': only as base + n x
# stride, the base itself is not an element])
ARRAYS = [
    (0x06033BE0, 0xB0, 60, 'REC', 'characters', 'SAVE_FORMAT.md 2; REGISTRY_SITES.md 2.4 (characters 0-59)'),
    (0x060312A0, 0xB0, 60, 'REC', None, 'WIDE_MONSTER_IDS.md 1.1 (units 0x80-0xBB = 0x0602BAA0 + 0xB0 x id)'),
    (0x0602BAA0, 0xB0, 0xBC, 'REC', 'characters', 'WIDE_MONSTER_IDS.md 1.1 (MON_REC(id): the id 0x80 up)', 'indexed'),
    (0x06030EF0, 0xB0, 1, 'REC', None, 'X002 (unit 127, the scratch record)'),
    (0x0602D54C, 24, 300, 'ITEM', 'items', 'REGISTRY_SITES.md 1.3; DATA_TABLES.md items'),
    (0x0602F16C, 20, 0x4A, 'SPELL', 'spells', 'ENGINE_NOTES.md (spell ids past 0x49); DATA_TABLES.md spells'),
    (0x0602F734, 5, 64, 'WSPELL', None, 'DATA_TABLES.md weapon_spells (row = item modifier kind 17)'),
    (0x06079030, 0x7B, 142, 'CLASSROW', None, 'DATA_TABLES.md character_classes (X033; searched by character, class)'),
    (0x0604D7F4, 0x7B, 142, 'CLASSROW', None, 'EXTENDED_SPECIALS.md 1.1 (X031 copy)'),
    (0x0607D4E6, 32, 59, 'STARTROW', 'characters', 'DATA_TABLES.md characters (X033 start rows)'),
    (0x060A0EB0, 0x4C, 212, 'MONROW', 'monsters', 'WIDE_MONSTER_IDS.md 2 #1; DATA_TABLES.md monsters (X019)'),
    (0x06030C50, 0x1A0, 1, 'GS', None, 'REGISTRY_SITES.md 2.4 (the game state follows the friendship at 0x06030C50)'),
    (0x0028E1F4, 4, 64, 'PROMO', None, 'DATA_TABLES.md promotions (X024, 0xFF ends)'),
    (0x06087B0C, 4, 216, 'SPFX', None, 'EXTENDED_SPECIALS.md 2 table E'),
    (0x060765B0, 12, 300, 'FACE', 'faces', 'EXTENSION_LIMITS.md portraits; REGISTRY_SITES.md 2.4 (dialogue faces)'),
]

# pointer variables: address -> (region of what it points at, the kind its element number is)
POINTERS = {
    0x0602A054: ('GS', None, 'the game state pointer (GS)'),
    0x060A0000: ('MONROW', 'monsters', "X019's first word: the stats rows (WIDE_MONSTER_IDS.md 2 #1)"),
}

# ------------------------------------------------------------------------------------------------- fields holding ids
# (region, offset, width, count, stride, kind, what, source)
FIELDS = [
    ('REC', 0x24, 1, 3, 2, 'spells', 'spell slot', 'SAVE_FORMAT.md 2'),
    ('REC', 0x2A, 1, 1, 0, 'spells', 'weapon spell id', 'SAVE_FORMAT.md 2'),
    ('REC', 0x2C, 2, 6, 2, 'items', 'item word (& 0x1FF the id)', 'SAVE_FORMAT.md 2'),
    ('REC', 0x38, 1, 12, 1, 'specials', 'special slot', 'EXTENDED_SPECIALS.md 1.1'),
    ('REC', 0x47, 1, 1, 0, 'characters', 'escorted unit (S2 guest 32; monsters: reinforcement bits)',
     'SAVE_FORMAT.md 2'),
    ('REC', 0x4A, 2, 1, 0, 'items', "drop item word", 'DATA_TABLES.md monsters (+0x3A copied to +0x4A)'),
    ('REC', 0x72, 2, 1, 0, 'monsters', 'wide monster id (OPT_WIDE_MONSTER_IDS)', 'WIDE_MONSTER_IDS.md 3.3'),
    ('REC', 0x78, 1, 1, 0, 'classes', 'class (units 0x80 up: the monster type)', 'SAVE_FORMAT.md 2'),
    ('REC', 0x78, 1, 1, 0, 'monsters', 'monster type (characters: the class)', 'WIDE_MONSTER_IDS.md 1.1'),
    ('REC', 0x7F, 1, 1, 0, 'specials', 'special high bits (OPT_EXTENDED_SPECIALS)', 'EXTENDED_SPECIALS.md 3.1'),
    ('REC', 0xAE, 1, 1, 0, 'specials', "the weapon's special", 'EXTENDED_SPECIALS.md 1.1'),
    ('REC', 0xAF, 1, 1, 0, 'characters', 'last unit to hit it', 'SAVE_FORMAT.md 2'),
    ('ITEM', 0x0F, 1, 4, 2, 'specials', 'modifier value (a special when the kind byte before it is 18: packed meaning)', 'EXTENDED_SPECIALS.md 1.1 (item rows +14-+21)'),
    ('ITEM', 0x16, 1, 1, 0, 'spells', 'use spell', 'DATA_TABLES.md items use_spell'),
    ('WSPELL', 0x00, 1, 1, 0, 'spells', 'the spell cast on a hit', 'DATA_TABLES.md weapon_spells'),
    ('CLASSROW', 0x00, 1, 1, 0, 'characters', 'the character of the row', 'DATA_TABLES.md character_classes'),
    ('CLASSROW', 0x01, 1, 1, 0, 'classes', 'the class of the row', 'DATA_TABLES.md character_classes'),
    ('CLASSROW', 0x2B, 1, 12, 3, 'spells', 'learned spell', 'DATA_TABLES.md character_classes'),
    ('CLASSROW', 0x4E, 1, 12, 1, 'specials', 'special (slot x level)', 'EXTENDED_SPECIALS.md 1.1'),
    ('STARTROW', 0x00, 1, 1, 0, 'characters', 'the character (-1 ends)', 'DATA_TABLES.md characters'),
    ('STARTROW', 0x01, 1, 1, 0, 'classes', 'start class', 'DATA_TABLES.md characters'),
    ('STARTROW', 0x04, 2, 6, 2, 'items', 'start item words', 'DATA_TABLES.md characters'),
    ('MONROW', 0x14, 1, 3, 2, 'spells', 'spell slots', 'DATA_TABLES.md monsters'),
    ('MONROW', 0x1A, 1, 1, 0, 'spells', 'weapon spell', 'DATA_TABLES.md monsters'),
    ('MONROW', 0x1C, 2, 6, 2, 'items', 'item words', 'DATA_TABLES.md monsters'),
    ('MONROW', 0x28, 1, 12, 1, 'specials', 'specials (monsters use 1-4)', 'DATA_TABLES.md monsters'),
    ('MONROW', 0x3A, 2, 1, 0, 'items', 'drop item word', 'DATA_TABLES.md monsters'),
    ('PROMO', 0x00, 1, 1, 0, 'characters', 'character (0xFF ends)', 'DATA_TABLES.md promotions'),
    ('PROMO', 0x01, 1, 2, 1, 'classes', 'from class, to class', 'DATA_TABLES.md promotions'),
    ('SPFX', 0x00, 2, 1, 0, 'specials', 'the special (linear search of the full u16)', 'EXTENDED_SPECIALS.md 2 table E'),
    ('GS', 0x18, 2, 1, 0, 'battles', 'the battle id (s16)', 'EXTENSION_LIMITS.md battles; read as *(s16 *)(GS + 24)'),
    ('GS', 0x100, 1, 1, 0, 'characters', 'the leader', 'scene C comments (GSP +0x100 the leader)'),
]

# absolute addresses holding an id (address, width, kind, what, source)
GLOBALS = [
    (0x06087EB4, 2, 'specials', "X013's current special (the critical's)", 'EXTENDED_SPECIALS.md 1.1 (carriers)'),
    (0x06087EB6, 2, 'specials', "X013's current special (the counter's)", 'EXTENDED_SPECIALS.md 1.1 (carriers)'),
    (0x0609D142, 2, 'specials', "X014's special shown (side 0)", 'EXTENDED_SPECIALS.md 1.1 (carriers)'),
    (0x0609D0BA, 2, 'specials', "X014's special shown (side 1)", 'EXTENDED_SPECIALS.md 1.1 (carriers)'),
    (0x0607E4D8, 4, 'shops', "X023's SHOP: the current shop id", 'x023.c SHOP (EXTENSION_LIMITS.md shops)'),
]

# tables indexed by an id (base address, entry size, entries, kind, what, module, source)
INDEXED = [
    (0x0602D54C, 24, 300, 'items', 'item rows', 'X002', 'REGISTRY_SITES.md 1.3'),
    (0x06036520, 1, 300, 'items', 'byte-counter index (rare items)', 'RAM', 'REGISTRY_SITES.md 1.3'),
    (0x060311A0, 1, 256, 'items', 'depot (nibbles by id / 2; byte counters 150-255)', 'RAM', 'REGISTRY_SITES.md 1.3'),
    (0x06030DF0, 1, 256, 'items', 'deals (nibbles by id / 2; byte counters 150-255)', 'RAM', 'REGISTRY_SITES.md 1.3'),
    (0x0606BAAC, 4, 300, 'items', 'item icon offsets', 'X011', 'REGISTRY_SITES.md 1.3'),
    (0x0606A124, 4, 300, 'items', 'item icon offsets (copy)', 'X021', 'REGISTRY_SITES.md 1.3 (file 0x2124)'),
    (0x0607D758, 4, 300, 'items', 'item icon offsets (copy)', 'X026', 'REGISTRY_SITES.md 1.3'),
    (0x060905B4, 4, 300, 'items', 'item icon offsets (copy)', 'X032', 'REGISTRY_SITES.md 1.3'),
    (0x0602F16C, 20, 0x4A, 'spells', 'spell rows', 'X002', 'ENGINE_NOTES.md (spell ids past 0x49)'),
    (0x0606B980, 4, 75, 'spells', 'spell menu icon offsets', 'X011', 'ENGINE_NOTES.md (spell ids past 0x49)'),
    (0x06069FF8, 4, 75, 'spells', 'spell menu icon offsets', 'X021', 'ENGINE_NOTES.md (spell ids past 0x49)'),
    (0x0607D62C, 4, 75, 'spells', 'spell menu icon offsets', 'X026', 'ENGINE_NOTES.md (spell ids past 0x49)'),
    (0x06090488, 4, 75, 'spells', 'spell menu icon offsets', 'X032', 'ENGINE_NOTES.md (spell ids past 0x49)'),
    (0x0609B0D0, 2, 74, 'spells', 'combat effect slots ((id & 0xFF) % 74)', 'X014', 'ENGINE_NOTES.md'),
    (0x06086D18, 4, 256, 'specials', 'table A: trigger, power', 'X013', 'EXTENDED_SPECIALS.md 2'),
    (0x060A0EB0, 0x4C, 212, 'monsters', 'stats rows', 'X019', 'WIDE_MONSTER_IDS.md 2 #1'),
    (0x060304E0, 1, 1770, 'characters', 'friendship triangle ((b-1)b/2 + a)', 'RAM', 'REGISTRY_SITES.md 2.4'),
    (0x0608736C, 1, 1770, 'characters', 'pair growth rates (triangle)', 'X013', 'REGISTRY_SITES.md 2.4'),
    (0x06087278, 2, 60, 'characters', 'support types', 'X013', 'REGISTRY_SITES.md 2.4'),
    (0x0609AA00, 12, 59, 'characters', 'combat models', 'X014', 'REGISTRY_SITES.md 2.4'),
    (0x0607E304, 12, 59, 'characters', 'menu models', 'X044', 'REGISTRY_SITES.md 2.4'),
    (0x0605D840, 4, 60, 'characters', 'loaded sprite sets', 'X007', 'REGISTRY_SITES.md 2.4'),
    (0x060B2000, 1, 120, 'characters', 'snapshot (60 + 60: k > 59 ? k + 68 : k)', 'X013', 'REGISTRY_SITES.md 2.2'),
    (0x060765B0, 12, 300, 'faces', 'dialogue faces (c + 60 x tier; NPCs 180 up)', 'X022', 'REGISTRY_SITES.md 2.4'),
    (0x0608D8C8, 4, 256, 'faces', 'FACE64 portraits [file][64][4 tiers]', 'X017', 'REGISTRY_SITES.md 2.4'),
    (0x0605B374, 4, 256, 'faces', 'FACE64 portraits (copy)', 'X008', 'REGISTRY_SITES.md 2.4'),
    (0x06079894, 4, 211, 'faces', 'FACE64 portraits (copy)', 'X025', 'REGISTRY_SITES.md 2.4'),
    (0x0607EDC0, 4, 256, 'faces', 'FACE32 faces [64][4]', 'X026', 'REGISTRY_SITES.md 2.4'),
    (0x06097844, 4, 256, 'faces', 'FACE32 faces [64][4] (copy)', 'X032', 'REGISTRY_SITES.md 2.4'),
    (0x0607AF70, 4, 41, 'shops', 'shop lists (shop % 100, +20 from 100)', 'X023', 'EXTENSION_LIMITS.md shops'),
    (0x0607D718, 4, 41, 'shops', 'shop item lists', 'X023', 'EXTENSIONS.md 2 (shops)'),
]

# tables whose entries are ids (base, entry size, entries, field offset, field width, kind, what, module, source)
HOLDING = [
    (0x0607EAD0, 2, 312, 0, 2, 'items', 'DEALS: the listed deals', 'X023', 'REGISTRY_SITES.md 1.3'),
    (0x0607E880, 2, 312, 0, 2, 'items', 'DEALS (copy)', 'X027', 'REGISTRY_SITES.md 1.3'),
    (0x0607F750, 2, 301, 0, 2, 'items', 'DEPOT_KINDS', 'X026', 'REGISTRY_SITES.md 1.3'),
    (0x0602D544, 1, 8, 0, 1, 'characters', 'hero list (0xFF ends)', 'X002', 'DATA_TABLES.md hero_list'),
    (0x06041824, 2, 15, 0, 1, 'monsters', 'map sprite alias pairs {id, sprite} (0xFF ends; S3 14 pairs)', 'X005',
     'WIDE_MONSTER_IDS.md 2 #3'),
    (0x0609CED0, 2, 15, 0, 1, 'monsters', 'combat model alias pairs (0xFF ends)', 'X014', 'WIDE_MONSTER_IDS.md 2 #5'),
    (0x0605D6D4, 2, 32, 0, 1, 'monsters', 'battle music by monster pairs (0xFF ends)', 'X007', 'WIDE_MONSTER_IDS.md 2 #8'),
    (0x0608E8C8, 2, 50, 0, 2, 'monsters', 'portrait groups per FACE64M slot (999 ends a group)', 'X017',
     'WIDE_MONSTER_IDS.md 2 #9'),
    (0x0605C374, 2, 50, 0, 2, 'monsters', 'portrait groups (copy)', 'X008', 'WIDE_MONSTER_IDS.md 2 #9'),
    (0x06086C98, 1, 108, 0, 1, 'monsters', 'creature category lists (BONUS_LIST, 0 ends)', 'X013', 'WIDE_MONSTER_IDS.md 2 #10'),
    (0x06087128, 1, 12, 0, 1, 'monsters', 'death1 list (0 ends; size unproven)', 'X013', 'WIDE_MONSTER_IDS.md 2 #11'),
    (0x060871C8, 1, 20, 0, 1, 'monsters', 'ban list (0 ends; size unproven)', 'X013', 'WIDE_MONSTER_IDS.md 2 #11'),
    (0x0608711C, 1, 192, 0, 1, 'specials', 'table B: 16 status lists (0 ends)', 'X013', 'EXTENDED_SPECIALS.md 2'),
    (0x06087B0C, 4, 216, 0, 2, 'specials', 'table E: effect descriptors {u16 id, u16 desc}', 'X013', 'EXTENDED_SPECIALS.md 2'),
    (0x0609ACC4, 4, 122, 2, 1, 'specials', 'attack animations {s16 unit, u8 special, u8 anim}', 'X014', 'EXTENDED_SPECIALS.md 2'),
    (0x0609ACC4, 4, 122, 0, 2, 'characters', 'attack animations {s16 unit, ...}', 'X014', 'EXTENDED_SPECIALS.md 2'),
    (0x060A0660, 6, 321, 2, 2, 'specials', 'action voices {s16 voice, s16 action (& 0xFFF), clip}', 'X045',
     'EXTENDED_SPECIALS.md 2'),
    (0x0609AECA, 2, 24, 0, 2, 'characters', 'miss kind list', 'X014', 'REGISTRY_SITES.md 2.4'),
    (0x0605D714, 1, 9, 0, 1, 'characters', 'unit sounds', 'X007', 'REGISTRY_SITES.md 2.4'),
]

# ------------------------------------------------------------------------------------------------- functions
# seeds by Saturn address: params {index: kind}, the return value's kind or region, out-array params {index: kind}.
# name is for the reports only (the C's own name wins when the address is in C).
FUNCS = {
    0x0602A3F8: dict(name='x002_record', params={0: 'characters'}, ret_region='REC'),
    0x0602A46C: dict(name='x002_record_save', params={0: 'characters'}),
    0x0602A494: dict(name='x002_record_load', params={0: 'characters'}),
    0x0602A6D0: dict(name='x002_force_join', params={0: 'characters'}),
    0x0602A730: dict(name='x002_reserve_leave', params={0: 'characters'}),
    0x0602A784: dict(name='x002_reserve_enter', params={0: 'characters'}),
    0x0602A7C8: dict(name='x002_force_group', params={0: 'characters'}),
    0x0602A7F8: dict(name='x002_eff_level', params={0: 'characters'}),
    0x0602A958: dict(name='x002_side0_monsters', out={0: 'characters'}),
    0x0602A9AC: dict(name='x002_members', out={1: 'characters'}),
    0x0602AB00: dict(name='x002_recompute', params={0: 'characters'}),
    0x0602B044: dict(name='x002_class_tier', params={0: 'characters'}),
    0x0602B074: dict(name='x002_friend_points', params={0: 'characters', 1: 'characters'}),
    0x0602B0F0: dict(name='x002_friend_add', params={0: 'characters', 1: 'characters'}),
    0x0602B14C: dict(name='x002_friend_set', params={0: 'characters', 1: 'characters'}),
    0x0602B788: dict(name='x002_leader', ret='characters'),
    0x0602B79C: dict(name='x002_weapon_slot', params={0: 'characters'}),
    0x0602B918: dict(name='x002_portrait', params={0: 'characters'}, ret='faces', derived_ret='portrait_slots'),
    0x0602BC48: dict(name='x002_item_row', params={0: 'items'}, ret_region='ITEM'),
    0x0602BC60: dict(name='x002_item_listed', params={0: 'characters'}),
    0x0602BC84: dict(name='x002_can_equip', params={0: 'characters', 1: 'items'}),
    0x0602BD6C: dict(name='x002_item_add', params={0: 'characters', 1: 'items'}),
    0x0602BDA4: dict(name='x002_item_give', params={0: 'items'}),
    0x0602BE40: dict(name='x002_equip_slot', params={0: 'items'}),
    0x0602BE80: dict(name='x002_equip', params={0: 'characters'}),
    0x0602BF18: dict(name='x002_item_remove', params={0: 'characters'}),
    0x0602BF84: dict(name='x002_item_crack', params={0: 'characters'}),
    0x0602BFB4: dict(name='x002_item_repair', params={0: 'characters'}),
    0x0602BFE4: dict(name='x002_item_spell_type', params={0: 'items'}),
    0x0602C008: dict(name='x002_skill_entry', params={0: 'characters'}),
    0x0602C060: dict(name='x002_skill_add', params={0: 'characters'}),
    0x0602C140: dict(name='x002_count', params={1: 'items'}),
    0x0602C1A0: dict(name='x002_count_set', params={1: 'items'}),
    0x0602C220: dict(name='x002_deal_add', params={0: 'items'}),
    0x0602C270: dict(name='x002_deal_count', params={0: 'items'}),
    0x0602C2C4: dict(name='x002_deal_take', params={0: 'items'}),
    0x0602C2F8: dict(name='x002_depot_add', params={0: 'items'}),
    0x0602C32C: dict(name='x002_depot_count', params={0: 'items'}),
    0x0602C38C: dict(name='x002_depot_take', params={0: 'items'}),
    0x0602C3C0: dict(name='x002_spell_row', params={0: 'spells'}, ret_region='SPELL'),
    0x0602C3E0: dict(name='x002_spell_learn', params={0: 'characters', 1: 'spells'}),
    0x0602C450: dict(name='x002_hp_add', params={0: 'characters'}),
    0x0602C4A0: dict(name='x002_mp_add', params={0: 'characters'}),
    0x0602C4F4: dict(name='x002_max_hp_add', params={0: 'characters'}),
    0x0602C53C: dict(name='x002_max_mp_add', params={0: 'characters'}),
    0x0602C584: dict(name='x002_attack_add', params={0: 'characters'}),
    0x0602C5CC: dict(name='x002_defence_add', params={0: 'characters'}),
    0x0602C614: dict(name='x002_agility_add', params={0: 'characters'}),
    0x0602C65C: dict(name='x002_move_add', params={0: 'characters'}),
    0x0602C6A4: dict(name='x002_stat18_add', params={0: 'characters'}),
    0x060413FC: dict(name='x005_monster_alias', params={0: 'monsters'}, derived_ret='sprite_sheets'),
    0x0605AEF8: dict(name='x008_portrait_of', params={0: 'characters'}, derived_ret='portrait_slots'),
    0x0607534C: dict(name='x012_monster_init', params={0: 'characters', 1: 'monsters'}),
    0x06070D08: dict(name='x022_portrait_open', params={0: 'characters'}),
    0x06070E24: dict(name='x022_portrait_set', params={0: 'characters'}),
    0x06070E54: dict(name='x022_say_keep', params={0: 'characters'}),
    0x0607101C: dict(name='x022_say', params={0: 'characters'}),
    0x06071040: dict(name='x022_say_face', params={0: 'characters', 2: 'faces'}),
    0x06071060: dict(name='x022_say_face_keep', params={0: 'characters', 2: 'faces'}),
    0x06071270: dict(name='x022_say_at', params={0: 'faces'}),
    0x06071290: dict(name='x022_say_at_keep', params={0: 'faces'}),
    0x0607919C: dict(name='x023_shop', params={0: 'shops'}),
    0x06078594: dict(name='x033_class_row', params={0: 'characters', 1: 'classes'}, ret_region='CLASSROW'),
    0x0604CD58: dict(name='x031_class_row', params={0: 'characters', 1: 'classes'}, ret_region='CLASSROW'),
    0x060785CC: dict(name='x033_set_class', params={0: 'characters', 1: 'classes'}),
    0x06078E0C: dict(name='x033_weapon_skill', params={0: 'characters'}),
    0x06082608: dict(name='x013_in_list', params={0: 'specials'}),
    0x060839D4: dict(name='x013_specials', params={0: 'characters'}, out={2: 'specials'}),
    0x06083AAC: dict(name='x013_special_side', params={1: 'specials'}),
    0x06098F28: dict(name='x014_effect_slot', params={0: ('spells', 'specials')}),
    0x06098F98: dict(name='x014_effect_slot_is38', params={0: ('spells', 'specials')}),
    0x0607CF78: dict(name='x044_effect_slot', params={0: ('spells', 'specials')}),
    0x0607CFE8: dict(name='x044_effect_slot_is38', params={0: ('spells', 'specials')}),
    0x06098D50: dict(name='x014_attack_anim', params={1: 'specials'}),
    0x0607CDA0: dict(name='x044_attack_anim', params={1: 'specials'}),
    0x060869CC: dict(name='x013_special_fx', params={0: 'specials'}),
    0x0608D60C: dict(name='x017_face_file', params={0: 'faces'}, derived_ret='portrait_slots'),
    0x06099DE0: dict(name='x014_monster_model', params={0: 'monsters'}, derived_ret='combat_models'),
    # ---- derived keys (DERIVED below): functions that compute one from an id (derived_ret) or take one (params)
    # combat models: X014's, and X044's copies of the same code (ENGINE_NOTES.md 'Combat models'; REGISTRY_SITES.md 2.4)
    0x06098AC8: dict(name='x014_model_of_unit', derived_ret='combat_models'),
    0x0607CB18: dict(name='x044_model_of_unit', derived_ret='combat_models'),
    0x06098B90: dict(name='x014_pack_of', params={0: 'combat_models'}, derived_ret='combat_models'),
    0x0607CBE0: dict(name='x044_pack_of', params={0: 'combat_models'}, derived_ret='combat_models'),
    0x06098BB4: dict(name='x014_weapon_pose', params={0: 'combat_models'}),
    0x0607CC04: dict(name='x044_weapon_pose', params={0: 'combat_models'}),
    0x06098C24: dict(name='x014_pack', params={0: 'combat_models'}),
    0x0607CC74: dict(name='x044_pack', params={0: 'combat_models'}),
    0x06098C58: dict(name='x014_pack_entry', params={0: 'combat_models'}),
    0x0607CCA8: dict(name='x044_pack_entry', params={0: 'combat_models'}),
    0x06098CC4: dict(name='x014_model_file', params={0: 'combat_models'}),
    0x0607CD14: dict(name='x044_model_file', params={0: 'combat_models'}),
    0x06094854: dict(name='x014_preload', params={0: 'combat_models'}),
    # sprite sheets: X005's registry is keyed by the sprite id (a character's own id; a monster's 200 + its sheet)
    0x0603D158: dict(name='x005_dir_entry', params={0: 'sprite_sheets'}),
    0x0603CB08: dict(name='x005_instance_new', params={0: 'sprite_sheets'}),
    # portrait slots: the portrait number a draw takes is the character's id (0x80 | n a FACE64M slot)
    0x0605AEC4: dict(name='x008_face_file', params={0: 'portrait_slots'}, derived_ret='portrait_slots'),
    0x06078A7C: dict(name='x025_face_file', params={0: 'portrait_slots'}, derived_ret='portrait_slots'),
    0x0608D690: dict(name='x017_face_draw', params={2: 'portrait_slots'}),
    0x0605AF48: dict(name='x008_portrait', params={2: 'portrait_slots'}),
    0x06078AA0: dict(name='x025_portrait', params={2: 'portrait_slots'}),
}

def seed_derived_rets(seed):
    """The derived keys a seeded function returns (a kind or a tuple of kinds)."""
    k = (seed or {}).get('derived_ret')
    return () if k is None else ((k,) if isinstance(k, str) else tuple(k))


def seed_kinds(seed, i):
    """The kinds a seeded function's parameter i takes (a kind or a tuple of kinds)."""
    if not seed:
        return ()
    k = seed.get('params', {}).get(i)
    if k is None:
        return ()
    return (k,) if isinstance(k, str) else tuple(k)


# the message-argument pair: X003 export 23 (0x06036914) -> x003_arg_set(value, type) at 0x060397F8; x003_arg_take(type)
# returns the value. Types (x003_expand's codes 18-25): 1 a unit, 2 an item, 3 a class, 4 a spell, 7 a special.
TEXT_ARG_SET = (0x060397F8, 0x06036914)
TEXT_ARG_SET_NAMES = ('msg_arg_set', 'x003_msg_arg_set', 'x003_arg_set')
TEXT_ARG_TAKE = (0x06039824,)
TEXT_ARG_TYPES = {1: 'characters', 2: 'items', 3: 'classes', 4: 'spells', 7: 'specials'}

# addresses that hold no id of any kind: nothing is learnt for them and no site is listed for a store to them.
# 0x06023B04 (0x06023AF0 + 0x14) is the message counter: a scene stores the id of the message to show there and
# calls X022 18/19 `say`, which auto-increments it (SCENE_API.md 63, 90, 119; ENGINE_NOTES.md ~6677). Its values are
# message numbers, which the checker had taken for item ids by learning the store as an id place (a local that reaches
# parameter 0 of a data address mistaken for the function x002_item_data + 0x9E5).
NOT_ID_ADDRS = {
    0x06023B04: 'the message counter (message ids, not item ids)',
}

# message bases: a name or description is message base + id (X003's expander and the name draws)
TEXT_BASES = {
    'items': {0x51C: 'item name', 0x3A6: 'item description'},
    'spells': {0x4D2: 'spell name'},
    'classes': {0x19F: 'class name'},
    'monsters': {0x648: 'monster name'},
    'specials': {0x71B: 'special name'},
    'characters': {0x13A: 'character name'},
}

# text codes inside the X5 banks' messages that carry or name an id (x003_expand, x003.c's comment at 0x060398B4)
TEXT_CODES = {
    'characters': [('16', "the leader's name"), ('17', "a unit's name: the next code is the unit id (an id inside the "
                                                       'text data)'), ('18', 'argument type 1: a unit (a monster: '
                                                                             'message 0x648 + its +0x78)')],
    'monsters': [('18', 'argument type 1 for a unit 0x80 up: message 0x648 + record +0x78')],
    'classes': [('19', 'argument type 3: message 0x19F + class')],
    'items': [('20', 'argument type 2: message 0x51C + (id & 0x1FF)')],
    'spells': [('21 (0x15)', 'argument type 4: message 0x4D2 + (id & 0x7F): the mask caps spells at 0x7F')],
    'specials': [('24', 'argument type 7: message 0x71B + id')],
}

# flag numbers made from an id: (kind, base, what)
FLAG_BASES = [('battles', 0x380, 'won flag 0x380 + battle (& 0x7F)')]
FLAG_FUNCS = (0x0602A4BC, 0x0602A4FC, 0x0602A530, 0x0602A568, 0x0602A090, 0x0602A09C, 0x0602A0A8)

# constants worth naming in comparisons: kind -> {value: meaning}
NOTABLE = {
    'classes': {0x1F: 'tier 1 from 32 (> 31)', 0x20: 'tier 1 from 0x20 (promotion + 0x20)', 0x47: 'tier 2 (> 71)',
                0x48: 'tier 2 from 0x48', 0x40: 'S1/S2 tier 2 from 0x40'},
    'characters': {59: 'last character id', 60: 'leader alias / end of round mark', 0x3B: 'last character id',
                   0x7F: 'scratch record 127 / enemy boundary', 0x80: 'enemies from 0x80', 127: 'enemy boundary',
                   0xBB: 'last enemy unit'},
    'monsters': {91: 'placement token: guest', 95: 'placement token: side 9 / dead marker', 0xB7: 'X019 Ally Dragon',
                 0xBC: 'X019 Monster'},
    'items': {0x1FF: 'item id mask', 0x12B: 'last S3 item (299)', 300: 'S3 item count', 299: 'last S3 item'},
    'spells': {0x7F: 'text code mask', 0x49: 'last S3 spell', 74: 'X014 effect slots'},
    'specials': {0xFF: 'one byte', 1: 'Critical Hit', 2: 'Counter'},
    'battles': {0x7F: 'battle id mask', 0x380: 'won flags'},
    'faces': {0x80: 'FACE64M slot flag', 999: 'portrait group end', 120: 'NPC faces from', 180: 'NPC faces from'},
    'shops': {100: 'shop % 100', 20: '+20 from 100'},
    'combat_models': {0x1FFF: "last pack model (a character's); above it a model has its own file",
                      0x2000: 'monster models from 0x2000', 0x1CAD: 'file = model - 0x1CAD (0x353 + m)',
                      0xD2: 'S3 monster models (0x353-0x424)', 0x203F: 'miss kind 2 model', 0x2041: 'miss kind 2 model',
                      0x203B: 'miss kind 2 model', 0x2070: 'redirected to a character model (0x2F4)',
                      0x2080: 'redirected (0x2A4)', 0x209C: 'redirected (0x384)', 0x20A7: 'redirected (0x324)',
                      16: 'model / 16 = pack'},
    'sprite_sheets': {59: 'last character sprite id', 60: 'room NPC sprites from', 0xC7: 'last room NPC sprite',
                      200: 'monster sprites from 200 + sheet', 0xC8: 'monster sprites from 0xC8', 192: 'sheet table rows',
                      455: 'sprite id ceiling (200 + 255)', 28: 'sprite row size'},
    'portrait_slots': {59: 'last character', 60: 'face id stride (c + 60 x tier)', 20: 'FACE64 file = c / 20',
                       3: 'FACE64D cap', 0x80: 'FACE64M slot flag', 0x800: 'portrait id: 0x800 | n is n',
                       0x1000: 'KAO file 0xD1 portrait', 0x4000: 'sprite portrait (OPT_SPRITE_PORTRAITS)',
                       256: 'FACE64 file stride (64 x 4)'},
}

# masks that cut an id: kind -> {mask: meaning}
MASKS = {
    'items': {0x1FF: '9-bit item id (the word keeps 0x4000 cracked and flags above)', 0xFF: 'item id cut to a byte'},
    'spells': {0x7F: 'text code 0x15 / 7 bits', 0xFF: 'byte'},
    'battles': {0x7F: 'won flags / rounds table (128 ids)'},
    'faces': {0x7F: 'FACE64M slot (7 bits under the 0x80 flag)'},
    'characters': {0x7F: 'unit number without the enemy bit', 0x3F: '64-wide tables'},
    'specials': {0xFF: 'byte', 0x8000: 'X014 special flag'},
    'monsters': {0xFF: 'byte'},
    'classes': {0xFF: 'byte', 0x1F: 'class within a tier'},
    'combat_models': {0x1FFF: 'model without the 0x2000 flag', 0xF: 'sub-model within a pack (model & 15)'},
    'sprite_sheets': {0xFFF: 'monster id / sprite key without the 0x1000 bit', 0xFF: 'byte'},
    'portrait_slots': {0x7F: 'FACE64M slot (7 bits)', 0xFFF: 'KAO portrait number', 0x7FF: '0x800 | n portrait id'},
}

# ------------------------------------------------------------------------------------------------- derived keys
# A derived key is not an id: it is computed from an id (arithmetic, a table lookup, or the id reused as it is) or is
# the index of a table keyed by one, so it has to be widened or remapped when its source id widens. Each is a kind of
# its own (sites, storage map, summary as for any kind) with `frm` = the id kinds it derives from. The checker follows
# the value from the seeded functions (FUNCS: `derived_ret` = it returns the key, `params` = it takes the key) and
# reports the accesses to the tables in DERIVED_TABLES.
DERIVED = {
    'combat_models': dict(
        frm=('characters', 'monsters', 'classes'),
        how=("a character's unit number x 16 + class tier x 4 + weapon slot (X014 x014_model_of_unit 0x06098AC8, "
             "X044 0x0607CB18: unit 0-59, tier from the class, slot 0-3); a monster's 0x2000 | x014_monster_model "
             "(its type through the pairs at 0x0609CED0, else the type itself); the pack of a model below 0x2000 is "
             "value / 16 (0x06098C24: 12 B records at 0x0609AA00), a model from 0x2000 is the file value - 0x1CAD"),
        source='ENGINE_NOTES.md "Combat models" (X014 0x06099DE0, 0x06098CC4, 0x06098AC8); REGISTRY_SITES.md 2.4 '
               '(combat models 12 x 59); WIDE_MONSTER_IDS.md 2 #5; DATA_TABLES.md combat_model_row',
        limits="the character range ends at 0x1FFF: 1,024 characters x 16 = 0x4000 runs into the 0x2000 | monster "
               "models and the 16-bit model fields (the combat unit's +70: s16)"),
    'sprite_sheets': dict(
        frm=('characters', 'monsters'),
        how=("a character's sprite id is its own id (0-59; the sheet rows of X007 0x0605C650, X022 0x06075EE0 and X008 "
             "0x0605B0F4 are 28 B rows found by it, the loaded sets SHEETS_CHAR at 0x0605D840 are indexed by it); a "
             "monster's sheet = X005 x005_monster_alias(type) (pairs at 0x06041824) and its sprite id 200 + sheet "
             "(tables 0x0605CCE0 / 0x0605CFE0 by the sheet)"),
        source='REGISTRY_SITES.md 2.4 (battle, cutscene, field-walk sprites, loaded sprite sets) and 3 (sprite ids: 59 '
               'and below a character, room NPCs from 60, monsters from 0xC8); WIDE_MONSTER_IDS.md 2 #3, #4; '
               'ENGINE_NOTES.md "Character sprite sets", "Monster map sprite id = 0xC8 + X005 alias"',
        limits="sprite ids 60-0xC7 are the room NPCs' and 0xC8 up the monsters': characters past 59 collide with them"),
    'portrait_slots': dict(
        frm=('characters',),
        how=("the dialogue face id = character id + 60 x class tier (X002 x002_portrait 0x0602B918; X022's face table "
             "0x060765B0 by it); the status portrait's FACE64 file = c / 20 (at most 3; X017 0x0608D60C, X008 "
             "0x0605AEC4, X025 0x06078A7C) and its offset FACE_OFF[c x 4 + file x 256 + tier] (X017 0x0608D8C8, copies "
             "X008 0x0605B374, X025 0x06079894); the FACE32 entry 4 c + tier (X026 0x0607EDC0, X032 0x06097844)"),
        source='ENGINE_NOTES.md "Portrait files", "Characters and portraits" (portraits), "Portrait id (export 67)"; '
               'DATA_TABLES.md dialogue_faces, portrait_slots; REGISTRY_SITES.md 2.4; EXTENSION_LIMITS.md portraits',
        limits="60 x tier is a stride of 60: past 59 characters a face id collides with the next tier's; the FACE64 "
               "tables are 64 rows per file"),
}

# tables keyed by, or holding, a derived key: every access to one is a site of the key (a code access through the
# address). (base, entry size, entries, kind, what, module, source). Reported by Walker.derived_table_sites; the storage map.
DERIVED_TABLES = [
    (0x0609AA00, 12, 60, 'combat_models', 'pack records {file, entry size, entries mask} by model / 16', 'X014',
     'REGISTRY_SITES.md 2.4; x014.c x014_pack'),
    (0x0607E304, 12, 60, 'combat_models', 'pack records (X044 copy)', 'X044', 'REGISTRY_SITES.md 2.4; x044.c x044_pack'),
    (0x0609A9E0, 6, 6, 'combat_models', 'weapon poses {pack, item, pose}', 'X014', 'x014.c x014_weapon_pose'),
    (0x0609CED0, 2, 15, 'combat_models', 'monster type -> model byte pairs (0xFF ends): the model at +1', 'X014',
     'WIDE_MONSTER_IDS.md 2 #5'),
    (0x0609AEAC, 6, 5, 'combat_models', 'model parameter rows {key = model or unit, a, b, value}', 'X014',
     'x014.c x014_model_param'),
    (0x0609AEFC, 2, 52, 'combat_models', 'monster models listed (miss kind 1; -1 ends)', 'X014', 'x014.c x014_miss_kind'),
    (0x0609AF64, 8, 45, 'combat_models', 'model scales {key = model or unit, scale} (-1 ends)', 'X014',
     'x014.c x014_model_scale_of'),
    (0x0605C650, 28, 60, 'sprite_sheets', 'battle sprite rows {character, file, per tier {sector, size / 16} x 2}', 'X007',
     'REGISTRY_SITES.md 2.4 (battle sprites)'),
    (0x06075EE0, 28, 60, 'sprite_sheets', 'cutscene / field sprite rows (CBF)', 'X022', 'REGISTRY_SITES.md 2.4'),
    (0x0605B0F4, 28, 3, 'sprite_sheets', 'field-walk sprite rows (the leaders)', 'X008', 'REGISTRY_SITES.md 2.4'),
    (0x0605D840, 4, 60, 'sprite_sheets', 'loaded sprite sets by character id', 'X007', 'REGISTRY_SITES.md 2.4'),
    (0x0605D930, 4, 16, 'sprite_sheets', 'loaded sprite sets of the monsters', 'X007', 'REGISTRY_SITES.md 2.4'),
    (0x0605CCE0, 4, 192, 'sprite_sheets', 'monster HUD figure rows by sheet', 'X007', 'WIDE_MONSTER_IDS.md 2 #4'),
    (0x0605CFE0, 4, 192, 'sprite_sheets', 'monster map sprite rows by sheet', 'X007', 'WIDE_MONSTER_IDS.md 2 #4'),
    (0x06042AF0, 2, 1024, 'sprite_sheets', 'sprite directory: sprite id (0-1023) -> slot', 'X005', 'x005.c DIR_IDS'),
    (0x06041824, 2, 15, 'sprite_sheets', 'monster type -> sprite sheet byte pairs (0xFF ends): the sheet at +1', 'X005',
     'WIDE_MONSTER_IDS.md 2 #3'),
    (0x0608D8C8, 4, 256, 'portrait_slots', 'FACE64 offsets [file][64][4 tiers]', 'X017', 'REGISTRY_SITES.md 2.4'),
    (0x0605B374, 4, 256, 'portrait_slots', 'FACE64 offsets (copy)', 'X008', 'REGISTRY_SITES.md 2.4'),
    (0x06079894, 4, 211, 'portrait_slots', 'FACE64 offsets (copy)', 'X025', 'REGISTRY_SITES.md 2.4'),
    (0x0607EDC0, 4, 256, 'portrait_slots', 'FACE32 offsets [64][4 tiers]', 'X026', 'REGISTRY_SITES.md 2.4'),
    (0x06097844, 4, 256, 'portrait_slots', 'FACE32 offsets [64][4] (copy)', 'X032', 'REGISTRY_SITES.md 2.4'),
    (0x060765B0, 12, 300, 'portrait_slots', 'dialogue face table by face id (c + 60 x tier)', 'X022',
     'EXTENSION_LIMITS.md portraits; REGISTRY_SITES.md 2.4'),
    (0x0602D3B0, 6, 66, 'portrait_slots', 'NPC face list {sprite key, portrait, portrait} (-1 ends; up to the hero list)',
     'X002', 'ENGINE_NOTES.md "Actor -> portrait"; DATA_TABLES.md'),
]

# ------------------------------------------------------------------------------------------------- disc data formats
# (kind, file or area, offset or place, width, what, source)
DATA_FORMATS = [
    ('items', 'X002.BIN (S1/S2/S3/PD)', 'item rows 0x0602D54C (file 0x354C) + 24 x id', '-', 'the id is the row index (300 rows; ends at the spell rows)', 'REGISTRY_SITES.md 1.3'),
    ('items', 'X033.BIN / X031.BIN', 'start rows 0x0607D4E6 + 32 x n: +4..+14', 'u16 x 6', 'start equipment and items (item words)', 'DATA_TABLES.md characters'),
    ('items', 'X019.BIN', 'stats rows +0x1C..+0x26, +0x3A', 'u16', 'monster equipment and drop (item words)', 'DATA_TABLES.md monsters'),
    ('items', 'X023.BIN / X027.BIN', 'DEALS 0x0607EAD0 / 0x0607E880; shop lists (0x0607D718)', 'u16', 'deals lists and shop lists', 'REGISTRY_SITES.md 1.3'),
    ('items', 'X026.BIN', 'DEPOT_KINDS 0x0607F750', 'u16', 'the depot list', 'REGISTRY_SITES.md 1.3'),
    ('items', 'X011/X021/X026/X032.BIN', 'icon offsets (300 x 4)', 'u32', 'indexed by the id', 'REGISTRY_SITES.md 1.3'),
    ('items', 'ITEM_CG.DAT (PD BOTAN_CG.DAT)', 'icon by offset table', '-', 'icons indexed through the offset tables', 'DATA_FORMATS.md 4.13'),
    ('items', 'X5*.BIN text banks', 'messages 0x51C + id (names), 0x3A6 + id (descriptions); marks 0x6000 / 0x6200', '-', 'names and descriptions', 'REGISTRY_SITES.md 1.3; EXTENSION_LIMITS.md text'),
    ('items', 'scene files X1*.BIN', 'chests and gifts: immediates in the scene code and tables', '-', 'scene-local ids (REGISTRY_SITES.md 1.5)', 'REGISTRY_SITES.md 1.5'),
    ('items', 'saves', 'record +0x2C..+0x37 (u16 x 6), depot and deals 256 B each', 'u16 / nibble', 'SAVE_FORMAT.md 2, 11', 'SAVE_FORMAT.md'),
    ('spells', 'X002.BIN', 'spell rows 0x0602F16C (file 0x516C) + 20 x id; weapon-spell rows 0x0602F734 + 5 x n (+0 spell)', 'u8', 'the id is the row index (74 rows)', 'ENGINE_NOTES.md'),
    ('spells', 'X002.BIN', 'item rows +22 (use spell)', 'u8', 'the spell an item casts', 'DATA_TABLES.md items'),
    ('spells', 'X033.BIN / X031.BIN', 'class rows +0x2B + 3 x k (12 learn entries)', 'u8', 'spells learned', 'DATA_TABLES.md character_classes'),
    ('spells', 'X019.BIN', 'stats rows +0x14, +0x16, +0x18, +0x1A', 'u8', 'monster spells', 'DATA_TABLES.md monsters'),
    ('spells', 'X011/X021/X026/X032.BIN', 'menu icon offsets (75 x 4)', 'u32', 'indexed by the id', 'ENGINE_NOTES.md'),
    ('spells', 'X014.BIN', 'effect slots 0x0609B0D0 (74 x s16)', 's16', '(id & 0xFF) % 74', 'ENGINE_NOTES.md'),
    ('spells', 'EFFECT.BIN', 'one block per effect slot', '-', 'the effect code', 'EXTENSION_LIMITS.md effects'),
    ('spells', 'X5*.BIN text banks', 'messages 0x4D2 + id; text code 0x15 (id & 0x7F)', '-', 'names', 'ENGINE_NOTES.md'),
    ('classes', 'X033.BIN / X031.BIN / X046.BIN', 'class rows +1 (0x06079030 + 123 x n)', 'u8', 'the row is found by (character, class)', 'DATA_TABLES.md character_classes'),
    ('classes', 'X033.BIN / X031.BIN', 'start rows +1', 'u8', 'start class', 'DATA_TABLES.md characters'),
    ('classes', 'X024.BIN', 'second-promotion rows 0x0028E1F4 + 4 x n: +1 from, +2 to', 'u8', 'church decision', 'DATA_TABLES.md promotions'),
    ('classes', 'X5*.BIN text banks', 'messages 0x19F + class (S1 0x19C)', '-', 'class names', 'DATA_TABLES.md classes'),
    ('classes', 'saves', 'record +0x78', 'u8', 'shared with the monster id', 'SAVE_FORMAT.md 2'),
    ('characters', 'X033.BIN / X031.BIN', 'start rows +0; class rows +0', 'u8', 'per-character rows', 'DATA_TABLES.md'),
    ('characters', 'X024.BIN', 'promotion rows +0', 'u8', '', 'DATA_TABLES.md promotions'),
    ('characters', 'X002.BIN', 'hero list 0x0602D544 (0xFF ends)', 'u8', '', 'DATA_TABLES.md hero_list'),
    ('characters', 'X013.BIN', 'support types 0x06087278 (2 x 60), pair rates 0x0608736C (triangle)', '-', 'indexed by the id', 'REGISTRY_SITES.md 2.4'),
    ('characters', 'X014.BIN / X044.BIN', 'combat models 0x0609AA00, menu models 0x0607E304 (12 x 59); miss kind 0x0609AECA', '-', '', 'REGISTRY_SITES.md 2.4'),
    ('characters', 'X007/X022/X008.BIN, X1ASPI_H, X1KANSHO', 'sprite rows (28 x 60, searched)', '-', '', 'REGISTRY_SITES.md 2.4'),
    ('characters', 'scene files X1*.BIN', 'placement slot +12 (a guest), speaker ids in say calls, member lists', 'u8 / s16', '', 'BATTLE_TABLES.md 1; REGISTRY_SITES.md 2.3'),
    ('characters', 'X5*.BIN text banks', 'messages 0x13A + id; text code 17 carries a unit id', '-', 'names', 'x003.c (x003_expand)'),
    ('characters', 'saves', 'force nibbles (flags 0x000-0x0EF), records 60 x 0xB0, friendship triangle', '-', '', 'SAVE_FORMAT.md'),
    ('battles', 'scene files X1*.BIN', "the scene row's battle byte; battle headers", 'u8 (unproven)', '', 'EXTENSION_LIMITS.md battles'),
    ('battles', 'saves', 'won flags 0x380-0x3FF; rounds table game state +0x120', 'bit / u8', '& 0x7F', 'EXTENSION_LIMITS.md battles'),
    ('battles', '_MBANK.BIN (built)', '128 slots of 8 KB, slot = battle id', '-', 'the monster bank', 'EXTENSION_LIMITS.md monsters'),
    ('faces', 'X022.BIN', 'face table 0x060765B0 (300 x 12)', '-', 'indexed by the face id', 'EXTENSION_LIMITS.md portraits'),
    ('faces', 'X017/X008/X025.BIN', 'FACE64 tables', 'u32', '[file][64][4]', 'REGISTRY_SITES.md 2.4'),
    ('faces', 'X026/X032.BIN', 'FACE32 tables', 'u32', '[64][4]', 'REGISTRY_SITES.md 2.4'),
    ('faces', 'X017/X008.BIN (S1 X032)', 'FACE64M groups (s16, 999 ends)', 's16', 'monster portrait slots 0x80 | slot', 'WIDE_MONSTER_IDS.md 2 #9'),
    ('faces', 'KAO*.BIN, FACE32*.DAT, FACE64*.DAT', 'portrait files', '-', 'by face / slot', 'DATA_FORMATS.md 4.8'),
    ('shops', 'X023.BIN (per bank)', 'shop lists 0x0607AF70 (41), item lists 0x0607D718', '-', 'shop % 100, +20 from 100', 'EXTENSION_LIMITS.md shops'),
    ('shops', 'scene files X1*.BIN', 'the shop id passed to X023 (an immediate)', '-', '', 'DATA_TABLES.md shop_calls'),
    ('monsters', 'X019.BIN', 'stats rows 0x060A0EB0 + 76 x id', '-', 'the id is the row index', 'WIDE_MONSTER_IDS.md 2'),
    ('monsters', 'scene files X1*.BIN', 'placement slot +0 (s16), X019 placement rows +10 (s16)', 's16', 'tokens 91, 95, 0xB7, 0xBC reserved', 'WIDE_MONSTER_IDS.md 1.1'),
    ('monsters', 'X005/X014/X007.BIN', 'alias pairs, model alias pairs, battle music pairs', 'u8 pairs, 0xFF ends', '', 'WIDE_MONSTER_IDS.md 2'),
    ('monsters', 'X013.BIN', 'category and death/ban lists', 'u8, 0 ends', '', 'WIDE_MONSTER_IDS.md 2'),
    ('monsters', 'X5*.BIN text banks', 'messages 0x648 + id', '-', 'names', 'WIDE_MONSTER_IDS.md 2'),
    ('monsters', 'saves', 'monster records record +0x78 (60 x 0xB0 verbatim)', 'u8', '', 'WIDE_MONSTER_IDS.md 1.1'),
    ('specials', 'X033.BIN / X031.BIN', 'class rows +0x4E..+0x59', 'u8', '', 'EXTENDED_SPECIALS.md 1.1'),
    ('specials', 'X019.BIN', 'stats rows +0x28..+0x33', 'u8', '', 'EXTENDED_SPECIALS.md 1.1'),
    ('specials', 'X002.BIN', 'item rows +14..+21 modifier kind 18', 's8 value', '', 'EXTENDED_SPECIALS.md 1.1'),
    ('specials', 'X013.BIN', 'table A 0x06086D18, lists 0x0608711C, table E 0x06087B0C', 'u8 / u16', '', 'EXTENDED_SPECIALS.md 2'),
    ('specials', 'X014.BIN / X044.BIN', 'attack animations 0x0609ACC4 (X044 0x0607E5C8) +2', 'u8', '', 'EXTENDED_SPECIALS.md 2'),
    ('specials', 'X045.BIN', 'action voices 0x060A0660 (codes 0x3DD-0x3E5)', 's16', '', 'EXTENDED_SPECIALS.md 2'),
    ('specials', 'X5*.BIN text banks', 'messages 0x71B + id (0x81B the weapon types follow)', '-', 'names', 'EXTENDED_SPECIALS.md 2'),
    ('combat_models', 'X014.BIN / X044.BIN', 'pack records 0x0609AA00 / 0x0607E304 (12 x 59); weapon poses 0x0609A9E0; model parameters 0x0609AEAC; scales 0x0609AF64', 's16 / s32', 'keyed by model / 16, the model, or the unit', 'REGISTRY_SITES.md 2.4; ENGINE_NOTES.md'),
    ('combat_models', 'X014.BIN', 'monster -> model pairs 0x0609CED0; models listed 0x0609AEFC', 'u8 pairs / s16', 'the model value (0x2000 | m)', 'WIDE_MONSTER_IDS.md 2 #5'),
    ('combat_models', 'X8PC*.BIN, battle unit', 'model packs by character; the battle unit +70', 's16', 'the model of a unit in a battle', 'ENGINE_NOTES.md'),
    ('combat_models', 'X045.BIN', 'action and special tables: unit = 0x2000 + a monster id or combat model', 's16', '', 'DATA_TABLES.md'),
    ('sprite_sheets', 'X007.BIN / X022.BIN / X008.BIN', 'sprite rows 0x0605C650 / 0x06075EE0 (28 x 60), 0x0605B0F4 (28 x 3)', 's16 + 2 x 4 x u16', 'searched by the character id', 'REGISTRY_SITES.md 2.4'),
    ('sprite_sheets', 'X1ASPI_H, X1KANSHO scene files', 'HQ sprite rows (60 x 28)', '-', 'searched', 'REGISTRY_SITES.md 2.4'),
    ('sprite_sheets', 'X007.BIN', 'monster sheet tables 0x0605CCE0 / 0x0605CFE0 (192 x 4); loaded sets 0x0605D840 (4 x 60)', 'u16 x 2 / u32', 'by sheet / by character', 'WIDE_MONSTER_IDS.md 2 #4; REGISTRY_SITES.md 2.4'),
    ('sprite_sheets', 'X005.BIN', 'monster -> sprite alias pairs 0x06041824 (0xFF ends)', 'u8 pairs', 'the sheet', 'WIDE_MONSTER_IDS.md 2 #3'),
    ('sprite_sheets', '*.CHR (CBP/CBF/CBW, ENEMY*)', 'a set registers under its sprite id (first u16 of each entry)', 'u16', 'the id the set is looked up by', 'ENGINE_NOTES.md "Character sprite sets"'),
    ('portrait_slots', 'X017/X008/X025.BIN', 'FACE64 offsets 0x0608D8C8 / 0x0605B374 / 0x06079894 (file x 64 x 4)', 'u32', 'c x 4 + file x 256 + tier', 'REGISTRY_SITES.md 2.4'),
    ('portrait_slots', 'X026/X032.BIN', 'FACE32 offsets 0x0607EDC0 / 0x06097844 (64 x 4)', 's32', '4 c + tier', 'REGISTRY_SITES.md 2.4'),
    ('portrait_slots', 'X022.BIN', 'dialogue face table 0x060765B0 (300 x 12)', '-', 'c + 60 x tier', 'EXTENSION_LIMITS.md portraits'),
    ('portrait_slots', 'X002.BIN', 'NPC face list 0x0602D3B0 {sprite key, portrait, portrait}', 's16', 'sprite id -> portrait', 'ENGINE_NOTES.md'),
    ('portrait_slots', 'FACE64A-D.DAT, FACE32A-D.DAT, KAO*.DAT', 'files by c / 20 (FACE64), entries by 4 c + tier (FACE32)', '-', '', 'DATA_FORMATS.md 4.8'),
]

# ------------------------------------------------------------------------------------------------- shared meanings
# a field read under one kind that carries another: the risk list's "packed meanings"
SHARED = {
    ('REC', 0x78): 'classes + monsters: one byte, the unit decides (below 0x80 a class, 0x80 up a monster type)',
}

# offsets distinctive enough to report on a pointer of unknown provenance (low confidence)
UNKNOWN_BASE_OFFSETS = {
    0x78: ('REC', 1), 0xAE: ('REC', 1), 0xAF: ('REC', 1), 0x2A: ('REC', 1),
}

# ------------------------------------------------------------------------------------------------- module bases (S3)
# module -> (base, size): the export stubs sit at base + 12 x export (the fallback when the PC build's units.json is not
# given; measured from it)
MODULE_BASES = {
    '1ST': (0x06004000, 124272), 'X001': (0x060F6000, 1768), 'X002': (0x0602A000, 25600), 'X003': (0x06036800, 20012),
    'X005': (0x0603C900, 20292), 'X006': (0x06043D00, 18856), 'X007': (0x06054500, 37696), 'X008': (0x06054500, 32580),
    'X009': (0x06037000, 25548), 'X011': (0x06068000, 27736), 'X012': (0x06070000, 47832), 'X013': (0x06080000, 32364),
    'X014': (0x06088000, 85744), 'X015': (0x0609D800, 9636), 'X016': (0x06088000, 3500), 'X017': (0x06088000, 27032),
    'X018': (0x06088000, 9576), 'X019': (0x060A0000, 19872), 'X021': (0x06068000, 22668), 'X022': (0x06070000, 29632),
    'X023': (0x06078000, 25268), 'X024': (0x0028C000, 8996), 'X025': (0x06078000, 10868), 'X026': (0x06078000, 25816),
    'X027': (0x06078000, 24948), 'X031': (0x0604C800, 23596), 'X032': (0x06088000, 34652), 'X033': (0x06078000, 23656),
    'X035': (0x06088000, 14980), 'X039': (0x060C0100, 29404), 'X044': (0x06078000, 27928), 'X045': (0x060A0000, 5848),
    'X046': (0x06040000, 36012), 'X048': (0x06048D00, 1772), 'X049': (0x06048D00, 26268),
}

# ------------------------------------------------------------------------------------------------- ownership
# absolute tables inside an overlay are read as that table only from the overlay's own code (the address holds other
# data when another overlay is loaded); the module tuples of INDEXED / HOLDING say it for those; ARRAYS here.
OWNER = {
    0x06079030: 'X033', 0x0604D7F4: 'X031', 0x0607D4E6: 'X033', 0x060A0EB0: 'X019', 0x0028E1F4: 'X024',
    0x06087B0C: 'X013', 0x060765B0: 'X022',
    0x06087EB4: 'X013', 0x06087EB6: 'X013', 0x0609D142: 'X014', 0x0609D0BA: 'X014', 0x0607E4D8: 'X023',
}
# modules that run with another's data resident (a copy of the code, or a caller while it is loaded)
OWNER_ALSO = {
    'X019': ('X012',), 'X013': ('X014',), 'X014': ('X013', 'X044'),
}
# structures whose whole layout is known (SAVE_FORMAT.md 2, DATA_TABLES.md's column reference): the checker never
# learns new id fields in them (a learnt field there would be another field misread)
KNOWN_LAYOUT = {'REC', 'ITEM', 'SPELL', 'CLASSROW', 'STARTROW', 'MONROW', 'PROMO', 'SPFX', 'WSPELL', 'FACE'}
