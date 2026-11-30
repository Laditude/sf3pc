// The A-bus address plan on PC (request 45; docs/ARCHITECTURE.md "Beyond the Saturn's memory"). One place for the
// constants. Addresses are the cache-through form (0x2xxxxxxx); each range is also at its cached form (0x0xxxxxxx).
//
// The RAM cartridge, as the Saturn has it (Sega STN-47: 4 MB at 0x22400000-0x227FFFFF, ID byte 0x5C at 0x24FFFFFF):
//   0x22400000-0x2240FFFF  GFS's bank directory table (BANK_DIR_CART, banks.h; builds with BANK_DIR_ON_CART)
//   0x22410000-0x2241FFFF  the Extended specials block (OPT_SPECIALS_CART, registry_specials.h)
//   0x22420000-0x2243FFFF  unused for now
//   0x22440000-0x227EFFFF  RAMCART_CACHE (the main session's branch; stays off on PC)
//   0x227F0000-0x227FFFFF  unused
// The STN-47 set-up write at 0x257EFFFE is on the CS1/ID side, not cartridge data.
//
// The PC extension region (PC only, zeroed at start, mapped when the cartridge is: --ram-cart 1). It stays outside
// the cartridge's 4 MB, so the cartridge's layout is the Saturn's. Only the platform's part is allocated (below, L7).
//   0x22000000-0x223FFFFF  spare (4 MB)
//   0x22800000-0x22FFFFFF  the platform's (SF3PC: slave buffers, host-list staging), 8 MB. Used so far (L7, sglbuf.cpp, only
//                          with --sgl-limits 1; below, the PC_SGLB_ constants): SGL's slave buffers 0x22800000-0x22F8FFFF; free
//                          from 0x22F90000 (448 KB) for the host-list staging
//   0x23000000-0x24EFFFFF  the game C's PLATFORM_PC tables (the main session allocates), 31 MB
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
