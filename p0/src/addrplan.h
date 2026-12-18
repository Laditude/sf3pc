// The A-bus address plan on PC (request 45; docs/ARCHITECTURE.md "Beyond the Saturn's memory"). One place for the
// constants. Addresses are the cache-through form (0x2xxxxxxx); each range is also at its cached form (0x0xxxxxxx).
//
// The RAM cartridge, as the Saturn has it (Sega STN-47: 4 MB at 0x22400000-0x227FFFFF, ID byte 0x5C at 0x24FFFFFF). The game C
// owns its layout: SF3 Decomp decomp/include/cart_map.h is the map (one owner per range); as of SF3 Decomp 734f5033 (17 Dec 2026):
//   0x22400000-0x2240FFFF  GFS's bank directory table (BANK_DIR_CART, banks.h; builds with BANK_DIR_ON_CART)
//   0x22410000-0x2241FFFF  the Extended specials block (OPT_SPECIALS_CART, registry_specials.h)
//   0x22420000-0x22423FFF  the spells' rows, the Skill Tree's state and table, battle scope (CART_SPELL_ROWS .. CART_BATTLE)
//   0x22424000-0x2243FFFF  the code block (CART_CODE, from _CART.BIN)
//   0x22440000-0x227DBFFF  RAMCART_CACHE's read cache (CART_RC; stays off on PC: SATURN_ONLY)
//   0x227DC000-0x227EFFFF  Extended characters (CART_CHARS, char_ext.h)
//   0x227F0000-0x227FFFFF  the free tail: the set-up's test cells, and at 0x227F0800 the Bestiary Trackers' counters (CART_BT,
//                          4,754 B; on the PC kept in the save's container, savewide.cpp bt_records)
// The STN-47 set-up write at 0x257EFFFE is on the CS1/ID side, not cartridge data.
//
// The PC extension region (PC only, zeroed at start, mapped when the cartridge is: --ram-cart 1). It stays outside
// the cartridge's 4 MB, so the cartridge's layout is the Saturn's. Only the platform's part is allocated (below, L7).
//   0x22000000-0x223FFFFF  spare (4 MB)
//   0x22800000-0x22FFFFFF  the platform's (SF3PC: slave buffers, host-list staging), 8 MB. Used so far (L7, sglbuf.cpp, only
//                          with --sgl-limits 1; below, the PC_SGLB_ constants): SGL's slave buffers 0x22800000-0x22F8FFFF; free
//                          from 0x22F90000 (448 KB) for the host-list staging, but for 0x22FF0000-0x22FF01FF (bdpal.cpp,
//                          PC_BDPAL_AT: the combat backdrop's palette kept for its V-blank), 0x22FF0400-0x22FF0BFF (itemtext.cpp,
//                          PC_ITEMTEXT_AT: the item text a message was opened with in another form) and 0x22FF0C00-0x22FF0FFF
//                          (snowtab.cpp, PC_SNOWTAB_AT: the snow ground's table, which 1ST's C reads: SF3 Decomp snow_ground.h
//                          SNOW_TAB_AT, passed by m3/tools/pc_layer.py; 18 Dec 2026, PSN1 A)
//   0x23000000-0x24EFFFFF  the game C's PLATFORM_PC tables (the main session allocates), 31 MB: PC_IDX_* below
//   0x24F00000-0x24FFFFFF  not memory: the ID MB. 0x24FFFFFF reads 0x5C, the other bytes read 0, writes are dropped.
#pragma once
#define PC_CART_AT          0x22400000u        // the cartridge (cache-through); cached 0x02400000
#define PC_CART_SIZE        0x00400000u
#define PC_CART_ID_ADDR     0x24FFFFFFu        // its ID byte; cached 0x04FFFFFF
#define PC_CART_ID_4MB      0x5Cu              // (0x5A = 1 MB)
#define PC_CART_SETUP_ADDR  0x257EFFFEu        // STN-47 set-up: a word 1 is written here (accepted, kept)
#define PC_EXT_SPARE_AT     0x22000000u
#define PC_EXT_SPARE_SIZE   0x00400000u
#define PC_EXT_PLATFORM_AT  0x22800000u
#define PC_EXT_PLATFORM_SIZE 0x00800000u
#define PC_BDPAL_AT         0x22FF0000u        // (speckle, bdpal.cpp) X014's backdrop palette, 0x200 bytes: the source its queued
                                               // colour RAM transfer reads at the V-blank (PC_NATIVE.md 29)
#define PC_ITEMTEXT_AT      0x22FF0400u        // (itemtext.cpp) an item's text in the form Item descriptions asks for, X003's two decoders' halves
#define PC_ITEMTEXT_SIZE    0x00000800u
#define PC_SNOWTAB_AT       0x22FF0C00u        // (snowtab.cpp) the snow ground's table (920 bytes) from the install's banks/snow_table.bin;
#define PC_SNOWTAB_SIZE     0x00000400u        // m3/tools/pc_layer.py SNOW_TAB_PC / SNOW_TAB_ROOM are these two
// SGL's slave buffers moved here by --sgl-limits 1 (L7, p0/src/sglbuf.cpp, docs/SGL_PATH.md 9.5): cache-through addresses
#define PC_SGLB_LISTS       0x22800000u        // the depth lists (window 1's, window 0's, the 256 sort lists): 16 KB (n = 256 needs 0xC00)
#define PC_SGLB_LISTS_SIZE  0x00004000u
#define PC_SGLB_SHADE       0x22804000u        // the shading tables: 4 KB (the Saturn's are 0xC00)
#define PC_SGLB_SHADE_SIZE  0x00001000u
#define PC_SGLB_DMA         0x22810000u        // the SCU indirect-DMA table: 1 MB, 12 bytes an entry (87,381)
#define PC_SGLB_DMA_SIZE    0x00100000u
#define PC_SGLB_VERT        0x22910000u        // the vertex records: 1 MB, 16 bytes a point (65,536)
#define PC_SGLB_VERT_SIZE   0x00100000u
#define PC_SGLB_QUEUE       0x22A10000u        // the draw-job queue: 1 MB
#define PC_SGLB_QUEUE_SIZE  0x00100000u
#define PC_SGLB_REC         0x22B10000u        // the polygon records: two halves of 65,536 records of 36 bytes
#define PC_SGLB_REC_SIZE    0x00480000u        //   (the size word 0x06010158; the slave's go up from a half's base, the master's down from its top)
#define PC_EXT_GAME_AT      0x23000000u
#define PC_EXT_GAME_SIZE    0x01F00000u
// The game part's index windows (wide ids, SF3Sync decomp/include/wide_ids.h; the main session names them, this file mirrors them: on a
// difference theirs wins). One 1 MB window a kind, 8 sub-blocks of 128 KB (one u16 plane of 65,535 entries each); the region ends
// where the ID MB starts. The platform's own use (PC_EXT_PLATFORM, the cartridge, the spare) lies below 0x23000000.
#define PC_IDX_WINDOW       0x00100000u
#define PC_IDX_SUB_SIZE     0x00020000u
#define PC_IDX_ITEMS        0x23000000u
#define PC_IDX_SPELLS       0x23100000u
#define PC_IDX_CLASSES      0x23200000u
#define PC_IDX_CHARS        0x23300000u
#define PC_IDX_CHARS_FRIEND 0x23380000u            // the character window's second half (PC_IDX_CHARS + 0x80000), 523,776 bytes
#define PC_IDX_CHARS_FRIEND_SIZE 523776u
#define PC_IDX_BATTLES      0x23400000u
#define PC_IDX_FACES        0x23500000u
#define PC_IDX_SHOPS        0x23600000u
#define PC_IDX_FREE_FIRST   0x23700000u            // 0x23700000-0x23FFFFFF: nine windows free for later kinds
#define PC_IDX_SIZES_FIRST  0x24000000u            // 0x24000000-0x24EFFFFF: the PC-size tables (request 46, PC_SZ_*)
#define PC_IDX_END          0x24F00000u            // first address past the region
static_assert(PC_IDX_ITEMS == PC_EXT_GAME_AT, "the first window starts the game part");
static_assert(PC_IDX_END == PC_EXT_GAME_AT + PC_EXT_GAME_SIZE, "the windows end where the game part ends");
static_assert(PC_IDX_CHARS_FRIEND == PC_IDX_CHARS + 0x80000u && PC_IDX_CHARS_FRIEND + PC_IDX_CHARS_FRIEND_SIZE <= PC_IDX_CHARS + PC_IDX_WINDOW,
              "the friend half lies inside the character window");
static_assert(PC_IDX_FREE_FIRST == PC_IDX_SHOPS + PC_IDX_WINDOW && PC_IDX_SIZES_FIRST == PC_IDX_FREE_FIRST + 9 * PC_IDX_WINDOW &&
              PC_IDX_END == PC_IDX_SIZES_FIRST + 15 * PC_IDX_WINDOW, "the windows are consecutive: 7 kinds, 9 free, 15 for the size tables");
static_assert(PC_IDX_SUB_SIZE * 8 == PC_IDX_WINDOW, "8 sub-blocks fill a window");
// every window lies inside the game part; the platform's own ranges (spare, SGL buffers, cartridge) end below it, the ID MB starts at its end
static_assert(PC_IDX_ITEMS >= PC_EXT_GAME_AT && PC_IDX_END <= PC_EXT_GAME_AT + PC_EXT_GAME_SIZE, "windows inside the game part");
static_assert(PC_EXT_SPARE_AT + PC_EXT_SPARE_SIZE <= PC_EXT_GAME_AT && PC_EXT_PLATFORM_AT + PC_EXT_PLATFORM_SIZE <= PC_EXT_GAME_AT &&
              PC_CART_AT + PC_CART_SIZE <= PC_EXT_GAME_AT && PC_CART_ID_ADDR >= PC_IDX_END, "nothing the platform uses overlaps the windows");
static_assert(PC_SGLB_REC + PC_SGLB_REC_SIZE <= PC_EXT_PLATFORM_AT + PC_EXT_PLATFORM_SIZE, "the SGL buffers stay in the platform's part");
// (18 Dec 2026) the platform's own pages past the SGL buffers, apart, inside the platform's part
static_assert(PC_SGLB_REC + PC_SGLB_REC_SIZE <= PC_BDPAL_AT && PC_BDPAL_AT + 0x200u <= PC_ITEMTEXT_AT &&
              PC_ITEMTEXT_AT + PC_ITEMTEXT_SIZE <= PC_SNOWTAB_AT && PC_SNOWTAB_AT + PC_SNOWTAB_SIZE <= PC_EXT_PLATFORM_AT + PC_EXT_PLATFORM_SIZE,
              "the backdrop palette, the item text and the snow table pages lie past the SGL buffers, apart, in the platform's part");
