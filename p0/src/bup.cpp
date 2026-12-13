// The BIOS's backup library over the save folder (ARCHITECTURE "Saves", P4; the devices and files: saves.h).
//
// The game reaches it as Sega's library documents it: BUP_Init through the BIOS's routine pointer 0x06000358 (library
// area, work area, the three devices' configuration), then every call through the table whose address BUP_Init
// leaves in 0x06000354 (+4 SelPart, +8 Format, +12 Stat, +16 Write, +20 Read, +24 Delete, +28 Dir, +32 Verify,
// +36 GetDate, +40 SetDate). As the BIOS does (measured in Beetle: *0x06000354 is the work area, its first word the
// library area's address), the table sits at the start of the work area; its entries are the platform's own
// addresses (0x06000700 + 4k, registered in dispatch). The library area is left alone: the BIOS copies its code
// there, the PC has none.
//
// Every result, size, block count and date follows the BIOS's library, measured by running it (from a Beetle state,
// in SF3Sync's SH-2 interpreter) over images of our own: tools/bios_measure.py, p0/tests/bup_check (docs/SAVES.md).
// Calls cost no counted time (the Saturn's backup memory is slow; nothing in the game waits on its timing).
#include "sat.h"
#include "saves.h"
#include "savewide.h"
#include "gamecopy.h"
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <vector>

using namespace saves;
void code_written(u32 a, u32 n);                           // slave.cpp: the slave's decoded code over a range written

namespace {

u32 be32(const u8 *p) { return (u32)p[0] << 24 | (u32)p[1] << 16 | (u32)p[2] << 8 | p[3]; }

// a file name as the game passes it: up to 11 characters, NUL-padded. Read over the bus (bus_rd8), as the BIOS's
// library reads it: a name pointer that is not memory (sreset, 10 Dec 2026: the decomp's X002 continue after a soft
// reset calls X032 export 25 without its name argument, so the name is whatever the caller left) reads as the Saturn
// would read it (the register path: unmapped is 0, said once), finds no file and returns BUP_NOT_FOUND; rd8 made a host
// pointer of it and the process stopped (an access violation in bup_read)
void name_of(u32 a, char out[12])
{
    memset(out, 0, 12);
    for (int i = 0; i < 11; i++) {
        out[i] = (char)bus_rd8(a + (u32)i);
        if (!out[i]) break;
    }
}

bool g_logged;
void ensure_loaded(void)
{
    // the folder is read at each BUP_Init (the game sets the library up each time it opens its file menus)
    std::string log;
    load(log);
    if (!log.empty()) fputs(log.c_str(), stderr);
    if (!g_logged && getenv("SF3PC_DEBUG")) {
        printf("sf3pc: saves: folder %s; internal %zu files, cartridge %s\n", folder().c_str(), dev(0).files.size(),
               present(1) ? std::to_string(dev(1).files.size()).c_str() : "absent");
        g_logged = true;
    }
}

// BUP_SelPart(device, partition): 0 (measured: for every device and partition, even one that isn't there)
s32 bup_selpart(u32 d, u32 part) { (void)d; (void)part; return 0; }
s32 bup_format(u32 d)
{
    std::vector<std::string> names;                        // (SL6) their PC copies go with them
    if (present((int)d)) for (const File &f : dev((int)d).files) names.push_back(std::string(f.name, 11));
    s32 r = op_format((int)d);
    if (r == BUP_OK) for (const std::string &n : names) gamecopy_deleted((int)d, n.c_str());
    return r;
}

// BUP_Stat(device, size, BupStat *): total size, total blocks, block size, free size, free blocks, files of size
s32 bup_stat(u32 d, u32 size, u32 st)
{
    u32 v[6];
    s32 r = op_stat((int)d, size, v);
    if (r == BUP_OK)
        for (int i = 0; i < 6; i++) wr32(st + 4 * (u32)i, v[i]);
    return r;
}

// BUP_Write(device, BupDir *, data, mode): the directory entry's name (11), comment (10 of its 11), language,
// date and size; mode 0 writes over a file of the same name, any other refuses it (6)
s32 bup_write(u32 d, u32 dir, u32 data, u32 mode)
{
    if (!present((int)d)) return BUP_NON;
    u8 e[36];
    for (u32 i = 0; i < 36; i++) e[i] = rd8(dir + i);
    File f;
    memcpy(f.name, e, 11);
    for (int i = 0; i < 11; i++)
        if (!f.name[i]) { memset(f.name + i, 0, 11 - i); break; }
    memcpy(f.comment, e + 12, 10);
    f.lang = e[23];
    f.date = be32(e + 24);
    u32 n = be32(e + 28);
    if (n > 0x1000000) return BUP_NOT_ENOUGH_MEMORY;
    f.data.resize(n);
    for (u32 i = 0; i < n; i++) f.data[i] = rd8(data + i);
    f.record = savewide_write(data, n);                    // the wide key (a save's PC-only unit state); "": the default record
    s32 r = op_write((int)d, f, (u8)mode);
    if (r == BUP_OK) gamecopy_written((int)d, f);          // (SL6) a save the game just made gets its PC copy
    else gamecopy_written(-1, File());                     // (a failed write still takes the save's arm)
    return r;
}

s32 bup_read(u32 d, u32 name, u32 data)
{
    if (!present((int)d)) return BUP_NON;
    char n[12];
    name_of(name, n);
    const File *f = op_find((int)d, n);
    if (!f) return BUP_NOT_FOUND;
    for (size_t i = 0; i < f->data.size(); i++) wr8(data + (u32)i, f->data[i]);
    code_written(data, (u32)f->data.size());
    savewide_read(data, (u32)f->data.size(), f->record);   // remembered only: the planes are filled at the game's x002_load
    gamecopy_read((int)d, n);                              // (SL6) the restart that loads a game save: the chosen file read?
    return BUP_OK;
}

s32 bup_delete(u32 d, u32 name)
{
    char n[12];
    name_of(name, n);
    s32 r = op_delete((int)d, n);
    if (r == BUP_OK) gamecopy_deleted((int)d, n);          // (SL6) its PC copy goes with it
    return r;
}

// BUP_Dir(device, name, room, BupDir *): the files whose names start with name, in the order they sit on the device,
// 34 bytes written per entry of 36 (the last two left as they are), at most room; their count, negated when more
// match than room
s32 bup_dir(u32 d, u32 name, u32 room, u32 tb)
{
    char n[12];
    name_of(name, n);
    std::vector<u8> e;
    s32 r = op_dir((int)d, n, room & 0xFFFF, e, gamecopy_dir_hidden);   // (SL6: the restart's chosen save alone)
    for (size_t k = 0; k < e.size() / 34; k++)
        for (u32 i = 0; i < 34; i++) wr8(tb + 36 * (u32)k + i, e[34 * k + i]);
    return r;
}

s32 bup_verify(u32 d, u32 name, u32 data)
{
    if (!present((int)d)) return BUP_NON;
    char n[12];
    name_of(name, n);
    const File *f = op_find((int)d, n);
    if (!f) return BUP_NOT_FOUND;
    for (size_t i = 0; i < f->data.size(); i++)
        if (rd8(data + (u32)i) != f->data[i]) return BUP_NO_MATCH;
    return BUP_OK;
}

// BUP_GetDate(packed, BupDate *): 6 bytes {year - 1980, month, day, hour, minute, weekday}
void bup_getdate(u32 pdate, u32 tb)
{
    u8 t[6];
    date_unpack(pdate, t);
    for (u32 i = 0; i < 6; i++) wr8(tb + i, t[i]);
}

u32 bup_setdate(u32 tb)
{
    u8 t[6];
    for (u32 i = 0; i < 6; i++) t[i] = rd8(tb + i);
    return date_pack(t);
}

// BUP_Init(lib, work, config[3]): the table at work (its first word lib, as the BIOS's), 0x06000354 = work; the
// configuration {unit id, partitions} per device: the internal memory (1, 1 partition), the cartridge (2, 1) when it
// is on, no third device. The save folder is read again
void bup_init(u32 lib, u32 work, u32 cfg)
{
    ensure_loaded();
    wr32(work, lib);
    for (u32 k = 1; k <= 10; k++) wr32(work + 4 * k, 0x06000700 + 4 * k);
    wr32(0x06000354, work);
    wr16(cfg, 1); wr16(cfg + 2, 1);
    wr16(cfg + 4, present(1) ? 2 : 0); wr16(cfg + 6, present(1) ? 1 : 0);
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
