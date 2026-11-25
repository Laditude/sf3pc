// The disc and the file layer (PC_NATIVE.md §2.3, "CD block / GFS"; PC P0).
//
// The player's disc image is read as it is: a .cue's first track (MODE1/2352 raw sectors or MODE1/2048) or a plain
// .bin/.iso. ISO 9660's root directory gives the files; a file's id is its place in the directory, counting "." and
// ".." as 0 and 1, as GFS and the CD block number them (1ST.BIN is 2, X001.BIN 0x1C4).
//
// P0 replaces GFS at the calls 1ST's loader makes (decomp/s3/1st.c, the gfs_* macros): open, seek, read length,
// the read itself (the bytes go straight to their address), its state, stop, close and the server calls. So GFS's
// and CDC's own C don't run on PC, and their work areas stay as the boot left them. The way to keep them running
// (an emulated CD block under CDC's command words) is listed in PC_NATIVE.md's P0 section.
#include "sat.h"
#include <cstdio>
#include <cstring>
#include <string>
#include <vector>

static FILE *g_img;
static u32 g_sector_size = 2352, g_data_off = 16;
struct DirEnt { std::string name; u32 lba, size; };
static std::vector<DirEnt> g_dir;                        // index = file id

int disc_read(u32 lba, u32 count, u8 *out)
{
    for (u32 i = 0; i < count; i++) {
        if (fseek(g_img, (long)((lba + i) * g_sector_size + g_data_off), SEEK_SET) ||
            fread(out + 2048 * i, 1, 2048, g_img) != 2048) return (int)i;
    }
    return (int)count;
}

bool disc_open(const char *path, char *why, size_t n)
{
    std::string p = path, bin = p;
    size_t L = p.size();
    if (L > 4 && (p.substr(L - 4) == ".cue" || p.substr(L - 4) == ".CUE")) {
        FILE *c = fopen(path, "rb");
        if (!c) { snprintf(why, n, "cannot open %s", path); return false; }
        char line[1024];
        bin.clear();
        while (fgets(line, sizeof line, c)) {
            char *q = strstr(line, "FILE \"");
            if (q && bin.empty()) {
                char *e = strchr(q + 6, '"');
                if (e) {
                    *e = 0;
                    size_t s = p.find_last_of("/\\");
                    bin = (s == std::string::npos ? std::string() : p.substr(0, s + 1)) + (q + 6);
                }
            }
            if (strstr(line, "MODE1/2048")) { g_sector_size = 2048; g_data_off = 0; }
            if (strstr(line, "TRACK 02")) break;
        }
        fclose(c);
    } else if (L > 4 && (p.substr(L - 4) == ".iso" || p.substr(L - 4) == ".ISO")) {
        g_sector_size = 2048; g_data_off = 0;
    }
    g_img = fopen(bin.c_str(), "rb");
    if (!g_img) { snprintf(why, n, "cannot open the image %s", bin.c_str()); return false; }
    u8 pvd[2048];
    if (disc_read(16, 1, pvd) != 1 || memcmp(pvd + 1, "CD001", 5)) {
        snprintf(why, n, "%s: no ISO 9660 volume at sector 16", bin.c_str()); return false;
    }
    u32 root = pvd[156 + 2] | pvd[156 + 3] << 8 | pvd[156 + 4] << 16 | (u32)pvd[156 + 5] << 24;
    u32 rsize = pvd[156 + 10] | pvd[156 + 11] << 8 | pvd[156 + 12] << 16 | (u32)pvd[156 + 13] << 24;
    std::vector<u8> d((rsize + 2047) & ~2047u);
    disc_read(root, (u32)d.size() / 2048, d.data());
    for (u32 o = 0; o < d.size();) {
        u32 len = d[o];
        if (!len) { o = (o / 2048 + 1) * 2048; continue; }
        u32 lba = d[o + 2] | d[o + 3] << 8 | d[o + 4] << 16 | (u32)d[o + 5] << 24;
        u32 size = d[o + 10] | d[o + 11] << 8 | d[o + 12] << 16 | (u32)d[o + 13] << 24;
        std::string name((const char *)&d[o + 33], d[o + 32]);
        size_t semi = name.find(';');
        if (semi != std::string::npos) name.resize(semi);
        g_dir.push_back({name, lba, size});
        o += len;
    }
    return true;
}

bool disc_file(const char *name, u32 *lba, u32 *size, int *id)
{
    for (size_t i = 0; i < g_dir.size(); i++)
        if (g_dir[i].name == name) { *lba = g_dir[i].lba; *size = g_dir[i].size; *id = (int)i; return true; }
    return false;
}

bool disc_file_by_id(int id, u32 *lba, u32 *size, char *name)
{
    if (id < 2 || id >= (int)g_dir.size()) return false;
    *lba = g_dir[id].lba; *size = g_dir[id].size;
    if (name) strcpy(name, g_dir[id].name.c_str());
    return true;
}

// ---- GFS's calls, as 1ST's loader makes them ----
struct Handle { int id; u32 lba, size, pos; u32 done; bool open, reading; };
static Handle g_h[16];
static const u32 HBASE = 0x7E000000;                     // handles are numbers the loader only stores and passes back
static Handle *hn(s32 h) { u32 i = (u32)h - HBASE; return i < 16 && g_h[i].open ? &g_h[i] : 0; }
static int g_reads;

static s32 gfs_init(s32 nfiles, u32 work, u32 dir) { (void)nfiles; (void)work; (void)dir; return (s32)g_dir.size(); }
static s32 gfs_open(s32 id)
{
    u32 lba, size;
    if (!disc_file_by_id(id, &lba, &size, 0)) { printf("sf3pc: GFS open of file %d: none\n", id); return 0; }
    for (int i = 0; i < 16; i++)
        if (!g_h[i].open) { g_h[i] = {id, lba, size, 0, 0, true, false}; return (s32)(HBASE + i); }
    return 0;
}
static void gfs_close(s32 h) { if (Handle *f = hn(h)) f->open = false; }
static void gfs_stop(s32 h) { if (Handle *f = hn(h)) f->reading = false; }
static void gfs_set(s32, s32) {}
static void gfs_info(s32 h, s32 *ssize, s32 *nsct, s32 *last)
{
    Handle *f = hn(h);
    u32 sz = f ? f->size : 0;
    wr32((u32)(uintptr_t)ssize, 2048);
    wr32((u32)(uintptr_t)nsct, (sz + 2047) / 2048);
    wr32((u32)(uintptr_t)last, sz % 2048 ? sz % 2048 : (sz ? 2048 : 0));
}
static void gfs_seek(s32 h, s32 sector, s32) { if (Handle *f = hn(h)) f->pos = (u32)sector * 2048; }
static void gfs_cdread(s32 h, s32) { if (Handle *f = hn(h)) f->reading = true; }
static s32 gfs_fread(s32 h, s32 nsct, u32 to, s32 bytes)
{
    Handle *f = hn(h);
    if (!f) return -1;
    u32 n = (u32)bytes, room = f->size > f->pos ? f->size - f->pos : 0;
    if (n > (u32)nsct * 2048) n = (u32)nsct * 2048;
    if (n > room) n = room;
    std::vector<u8> buf(((f->pos % 2048) + n + 2047) & ~2047u);
    disc_read(f->lba + f->pos / 2048, (u32)buf.size() / 2048, buf.data());
    const u8 *src = buf.data() + f->pos % 2048;
    if (mem_mapped(to)) memcpy(sat_ptr(to), src, n);
    else for (u32 i = 0; i < n; i++) bus_wr8(to + i, src[i]);
    f->pos += n; f->done = n; f->reading = true;
    g_reads++;
    return 0;
}
static void gfs_stat(s32 h, s32 *stat, s32 *bytes)
{
    Handle *f = hn(h);
    wr32((u32)(uintptr_t)stat, 0);                       // done
    wr32((u32)(uintptr_t)bytes, f ? f->done : 0);
    if (f) f->reading = false;
}
static void gfs_serve(s32 *out) { wr32((u32)(uintptr_t)out, 0); }
static void gfs_figures(s32 *a, s32 *b, s32 *c)
{
    bool busy = false;
    for (auto &f : g_h) busy |= f.open && f.reading;
    wr32((u32)(uintptr_t)a, 0); wr32((u32)(uintptr_t)b, 0); wr32((u32)(uintptr_t)c, busy ? 1 : 0);
}

void gfs_hle_register(void)
{
    disp_hle(0x06019828, (hostfn)gfs_init, "GFS init (PC)");
    disp_hle(0x06019BE8, (hostfn)gfs_open, "GFS open (PC)");
    disp_hle(0x06019C98, (hostfn)gfs_close, "GFS close (PC)");
    disp_hle(0x0601A344, (hostfn)gfs_stop, "GFS read stopped (PC)");
    disp_hle(0x0601A6C4, (hostfn)gfs_set, "GFS setting (PC)");
    disp_hle(0x0601A5F4, (hostfn)gfs_set, "GFS setting (PC)");
    disp_hle(0x06019E84, (hostfn)gfs_info, "GFS file sizes (PC)");
    disp_hle(0x06019CD0, (hostfn)gfs_seek, "GFS seek (PC)");
    disp_hle(0x0601A294, (hostfn)gfs_cdread, "GFS read length (PC)");
    disp_hle(0x0601A188, (hostfn)gfs_fread, "GFS read (PC)");
    disp_hle(0x0601A3B0, (hostfn)gfs_stat, "GFS read state (PC)");
    disp_hle(0x0601A51C, (hostfn)gfs_serve, "GFS server (PC)");
    disp_hle(0x0601B2D0, (hostfn)gfs_figures, "GFS figures (PC)");
}
