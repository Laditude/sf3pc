// The BIOS's backup library (P1: what the boot needs; ARCHITECTURE "Saves": over a save folder later, P4).
//
// The game reaches it as Sega's library documents it: BUP_Init through the BIOS's routine pointer 0x06000358 (library
// address, work area, the three devices' configuration), then every call through the table whose address BUP_Init
// leaves in 0x06000354 (+4 SelPart, +8 Format, +12 Stat, +16 Write, +20 Read, +24 Delete, +28 Dir, +32 Verify,
// +36 GetDate, +40 SetDate). The Saturn's BIOS copies its library into the game's buffer; the PC writes only the
// table there, its entries the platform's own addresses (0x06000700 + 4k, registered in dispatch).
//
// The devices are the emulator's in the project's runs: the Saturn's own 32 KB memory (64-byte blocks, two of them the
// format's header) and nothing else (the 4 MB RAM cartridge holds no backup memory). Files live in this run's memory
// for now; their layout in blocks follows the backup memory's own (a file's first block holds its 34-byte directory
// entry and its list of blocks, every block's data after a 4-byte head), which decides the block counts the game
// shows. Nothing is kept between runs yet (P4: the save folder).
#include "sat.h"
#include <cstdio>
#include <cstring>
#include <string>
#include <vector>

namespace {

struct File {
    u8 dir[36];                 // BupDir as the game passed it (filename 12, comment 11, language, date, size, blocks)
    std::vector<u8> data;
};
std::vector<File> g_files;      // device 0
const u32 BLOCK = 64, BLOCKS = 512, RESERVED = 2;

u32 be32(const u8 *p) { return (u32)p[0] << 24 | (u32)p[1] << 16 | (u32)p[2] << 8 | p[3]; }

// blocks a file of n bytes takes: its data at 60 bytes a block after a 4-byte head, plus its list of blocks (2 bytes
// each, ending in 0) after its 34-byte directory entry, from the first block on
u32 blocks_for(u32 n)
{
    u32 data = (n + 59) / 60;
    u32 total = data;
    for (;;) {
        u32 head = 34 + 2 * (total + 1);                       // the entry and the list (the list's own blocks counted)
        u32 t = data + (head + 59) / 60;
        if (t <= total) return total;
        total = t;
    }
}
u32 used_blocks(void)
{
    u32 n = 0;
    for (auto &f : g_files) n += blocks_for((u32)f.data.size());
    return n;
}

void name_of(u32 a, char *out)
{
    for (int i = 0; i < 11; i++) out[i] = (char)rd8(a + (u32)i);
    out[11] = 0;
}

s32 bup_selpart(u32 dev, u32 part) { (void)part; return dev == 0 ? 0 : 1; }
s32 bup_format(u32 dev) { if (dev) return 1; g_files.clear(); return 0; }

// BupStat: totalsize, totalblock, blocksize, freesize, freeblock, datanum (files of `size` that still fit)
s32 bup_stat(u32 dev, u32 size, u32 st)
{
    if (dev != 0) return 1;                                     // BUP_NON: no such device
    u32 total = BLOCKS - RESERVED, free = total - used_blocks();
    u32 need = blocks_for(size ? size : 1);
    wr32(st, BLOCKS * BLOCK); wr32(st + 4, total); wr32(st + 8, BLOCK);
    wr32(st + 12, free * BLOCK); wr32(st + 16, free); wr32(st + 20, size ? free / need : 0);
    return 0;
}

File *find(u32 name)
{
    char n[12];
    name_of(name, n);
    for (auto &f : g_files)
        if (!strncmp((const char *)f.dir, n, 11)) return &f;
    return 0;
}

s32 bup_write(u32 dev, u32 dir, u32 data, u32 mode)
{
    if (dev != 0) return 1;
    File nf;
    for (u32 i = 0; i < 36; i++) nf.dir[i] = rd8(dir + i);
    u32 n = be32(nf.dir + 28);
    File *old = find(dir);
    if (old && (mode & 0xFF) == 0) return 6;                  // BUP_FOUND: exists, not to be overwritten
    u32 free = BLOCKS - RESERVED - used_blocks() + (old ? blocks_for((u32)old->data.size()) : 0);
    if (blocks_for(n) > free) return 4;                        // BUP_NO_SPACE
    nf.data.resize(n);
    for (u32 i = 0; i < n; i++) nf.data[i] = rd8(data + i);
    nf.dir[32] = (u8)(blocks_for(n) >> 8); nf.dir[33] = (u8)blocks_for(n);
    if (old) *old = nf; else g_files.push_back(nf);
    return 0;
}

s32 bup_read(u32 dev, u32 name, u32 data)
{
    if (dev != 0) return 1;
    File *f = find(name);
    if (!f) return 5;                                          // BUP_NOT_FOUND
    for (size_t i = 0; i < f->data.size(); i++) wr8(data + (u32)i, f->data[i]);
    return 0;
}

s32 bup_delete(u32 dev, u32 name)
{
    if (dev != 0) return 1;
    for (size_t i = 0; i < g_files.size(); i++) {
        char n[12];
        name_of(name, n);
        if (!strncmp((const char *)g_files[i].dir, n, 11)) { g_files.erase(g_files.begin() + i); return 0; }
    }
    return 5;
}

// the files whose name starts with `name` (up to tbsize entries written): their count
s32 bup_dir(u32 dev, u32 name, u32 tbsize, u32 tb)
{
    if (dev != 0) return -1;
    char n[12];
    name_of(name, n);
    size_t len = strnlen(n, 11);
    s32 count = 0;
    for (auto &f : g_files) {
        if (strncmp((const char *)f.dir, n, len)) continue;
        if ((u32)count < (tbsize & 0xFFFF))
            for (u32 i = 0; i < 36; i++) wr8(tb + 36 * (u32)count + i, f.dir[i]);
        count++;
    }
    return count;
}

s32 bup_verify(u32 dev, u32 name, u32 data)
{
    if (dev != 0) return 1;
    File *f = find(name);
    if (!f) return 5;
    for (size_t i = 0; i < f->data.size(); i++)
        if (rd8(data + (u32)i) != f->data[i]) return 7;        // BUP_BROKEN: differs
    return 0;
}

// BupDate {year - 1980, month, day, hour, minute, week} <-> the packed minutes since 1980 the directory keeps
void bup_getdate(u32 pdate, u32 tb)
{
    u32 m = pdate, days = m / 1440, min = m % 1440;
    u32 y = 0;
    for (;;) {
        u32 yd = (y % 4 == 0) ? 366 : 365;
        if (days < yd) break;
        days -= yd; y++;
    }
    static const u8 MD[12] = {31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31};
    u32 mo = 0;
    for (; mo < 12; mo++) {
        u32 d = MD[mo] + (mo == 1 && y % 4 == 0);
        if (days < d) break;
        days -= d;
    }
    wr8(tb, (u8)y); wr8(tb + 1, (u8)(mo + 1)); wr8(tb + 2, (u8)(days + 1));
    wr8(tb + 3, (u8)(min / 60)); wr8(tb + 4, (u8)(min % 60)); wr8(tb + 5, (u8)((pdate / 1440 + 2) % 7));
}

u32 bup_setdate(u32 tb)
{
    u32 y = rd8(tb), mo = rd8(tb + 1), d = rd8(tb + 2), h = rd8(tb + 3), mi = rd8(tb + 4);
    static const u8 MD[12] = {31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31};
    u32 days = 0;
    for (u32 i = 0; i < y; i++) days += (i % 4 == 0) ? 366 : 365;
    for (u32 i = 0; i + 1 < mo && i < 12; i++) days += MD[i] + (i == 1 && y % 4 == 0);
    days += d ? d - 1 : 0;
    return (days * 24 + h) * 60 + mi;
}

// BUP_Init(lib, work, config[3]): the table at lib, its address in 0x06000354; the devices: the Saturn's memory (unit
// 1, one partition), no cartridge, no third device
void bup_init(u32 lib, u32 work, u32 cfg)
{
    (void)work;
    wr32(lib, 0);
    for (u32 k = 1; k <= 10; k++) wr32(lib + 4 * k, 0x06000700 + 4 * k);
    wr32(0x06000354, lib);
    wr16(cfg, 1); wr16(cfg + 2, 1);
    wr16(cfg + 4, 0); wr16(cfg + 6, 0);
    wr16(cfg + 8, 0); wr16(cfg + 10, 0);
}

} // namespace

void bup_register(void)
{
    disp_hle(0x06000758, (hostfn)bup_init, "BUP_Init (PC)");
    wr32(0x06000358, 0x06000758);
    static const struct { hostfn f; const char *name; } T[] = {
        {(hostfn)bup_selpart, "BUP_SelPart (PC)"}, {(hostfn)bup_format, "BUP_Format (PC)"}, {(hostfn)bup_stat, "BUP_Stat (PC)"},
        {(hostfn)bup_write, "BUP_Write (PC)"}, {(hostfn)bup_read, "BUP_Read (PC)"}, {(hostfn)bup_delete, "BUP_Delete (PC)"},
        {(hostfn)bup_dir, "BUP_Dir (PC)"}, {(hostfn)bup_verify, "BUP_Verify (PC)"}, {(hostfn)bup_getdate, "BUP_GetDate (PC)"},
        {(hostfn)bup_setdate, "BUP_SetDate (PC)"}};
    for (u32 k = 1; k <= 10; k++) disp_hle(0x06000700 + 4 * k, T[k - 1].f, T[k - 1].name);
}
