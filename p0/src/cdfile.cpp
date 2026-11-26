// The player's disc image (PC_NATIVE.md §2.3, "CD block / GFS"; P1): its tracks and sectors, and the ISO 9660 root
// directory, for the CD-block model (cdblock.cpp) and the platform's own reads (IP.BIN, 1ST.BIN, the units' check).
//
// Images: a .cue with any number of FILE / TRACK / INDEX / PREGAP lines (MODE1/2352, MODE1/2048, MODE2/2352 and AUDIO
// tracks, one file or a file per track), or a plain .bin / .iso (one data track, 2352 or 2048 bytes a sector by its
// size). Sectors are numbered as LBA from the first track's INDEX 01 (FAD = LBA + 150).
//
// A file's id is its place in the root directory, counting "." and ".." as 0 and 1, as GFS and the CD block number
// them (1ST.BIN is 2, X001.BIN 0x1C4 on S3).
//
// (P0 replaced GFS at 13 calls 1ST's loader makes. Since P1 GFS's and the CD library's own C run over the CD-block
// model: the movie player uses GFS functions P0 never had.)
#include "sat.h"
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <vector>

namespace {

struct ImgFile { FILE *f; u32 sector_size, data_off; u32 lba0; u32 sectors; };   // lba0: the file's first sector's LBA
struct Track { int number; bool audio; u32 lba; int file; };                        // lba: INDEX 01
struct DirEnt { std::string name; u32 lba, size; u8 flags; };

std::vector<ImgFile> g_files;
std::vector<Track> g_tracks;
std::vector<DirEnt> g_dir;                               // index = file id
u32 g_leadout;

u32 msf(const char *s) { int m = 0, sec = 0, f = 0; sscanf(s, "%d:%d:%d", &m, &sec, &f); return (u32)((m * 60 + sec) * 75 + f); }

bool add_file(const std::string &path, u32 sector_size, u32 data_off, u32 lba0, char *why, size_t n)
{
    FILE *f = fopen(path.c_str(), "rb");
    if (!f) { snprintf(why, n, "cannot open the image %s", path.c_str()); return false; }
    _fseeki64(f, 0, SEEK_END);
    long long size = _ftelli64(f);
    g_files.push_back({f, sector_size, data_off, lba0, (u32)(size / sector_size)});
    return true;
}

const ImgFile *file_at(u32 lba)
{
    for (const ImgFile &f : g_files)
        if (lba >= f.lba0 && lba < f.lba0 + f.sectors) return &f;
    return 0;
}

} // namespace

// a sector's 2048 bytes of user data (data tracks); count sectors from lba; the number read
int disc_read(u32 lba, u32 count, u8 *out)
{
    for (u32 i = 0; i < count; i++) {
        const ImgFile *f = file_at(lba + i);
        if (!f) return (int)i;
        u32 off = f->sector_size == 2352 ? 16 : 0;
        if (_fseeki64(f->f, (long long)(lba + i - f->lba0) * f->sector_size + off, SEEK_SET) ||
            fread(out + 2048 * i, 1, 2048, f->f) != 2048) return (int)i;
    }
    return (int)count;
}

// a whole sector (2352 bytes: sync, header, data, EDC/ECC as the image has them; a 2048-byte image's sector gets its
// sync and header made up, the rest zero); false past the disc's end
bool disc_read_raw(u32 lba, u8 *out)
{
    const ImgFile *f = file_at(lba);
    if (!f) return false;
    if (f->sector_size == 2352) {
        if (_fseeki64(f->f, (long long)(lba - f->lba0) * 2352, SEEK_SET)) return false;
        return fread(out, 1, 2352, f->f) == 2352;
    }
    memset(out, 0, 2352);
    static const u8 SYNC[12] = {0, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0};
    memcpy(out, SYNC, 12);
    u32 fad = lba + 150, m = fad / 4500, s = fad / 75 % 60, fr = fad % 75;
    out[12] = (u8)((m / 10) << 4 | m % 10); out[13] = (u8)((s / 10) << 4 | s % 10); out[14] = (u8)((fr / 10) << 4 | fr % 10);
    out[15] = 1;
    if (_fseeki64(f->f, (long long)(lba - f->lba0) * f->sector_size, SEEK_SET)) return false;
    return fread(out + 16, 1, 2048, f->f) == 2048;
}

int disc_track_count(void) { return (int)g_tracks.size(); }
bool disc_track(int i, int *number, bool *audio, u32 *lba)
{
    if (i < 0 || i >= (int)g_tracks.size()) return false;
    *number = g_tracks[i].number; *audio = g_tracks[i].audio; *lba = g_tracks[i].lba;
    return true;
}
u32 disc_leadout(void) { return g_leadout; }

bool disc_open(const char *path, char *why, size_t n)
{
    std::string p = path;
    size_t L = p.size();
    std::string ext = L > 4 ? p.substr(L - 4) : "";
    for (char &c : ext) c = (char)tolower(c);
    if (ext == ".cue") {
        FILE *c = fopen(path, "rb");
        if (!c) { snprintf(why, n, "cannot open %s", path); return false; }
        size_t slash = p.find_last_of("/\\");
        std::string dir = slash == std::string::npos ? std::string() : p.substr(0, slash + 1);
        char line[1024];
        std::string cur_file;
        bool file_added = false;
        u32 file_lba0 = 0, pregap_total = 0;
        int cur_track = -1;
        bool cur_audio = false;
        u32 cur_size = 2352;
        while (fgets(line, sizeof line, c)) {
            char *q = line;
            while (*q == ' ' || *q == '\t') q++;
            if (!strncmp(q, "FILE ", 5)) {
                char *a = strchr(q, '"'), *b = a ? strchr(a + 1, '"') : 0;
                if (!a || !b) continue;
                if (file_added) file_lba0 = g_files.back().lba0 + g_files.back().sectors;
                cur_file = dir + std::string(a + 1, b);
                file_added = false;
            } else if (!strncmp(q, "TRACK ", 6)) {
                cur_track = atoi(q + 6);
                cur_audio = strstr(q, "AUDIO") != 0;
                cur_size = strstr(q, "/2048") ? 2048 : 2352;
                if (!file_added) {
                    if (!add_file(cur_file, cur_size, cur_size == 2352 ? 16 : 0, file_lba0 + pregap_total, why, n)) { fclose(c); return false; }
                    file_added = true;
                }
            } else if (!strncmp(q, "PREGAP ", 7)) {
                pregap_total += msf(q + 7);
                g_files.back().lba0 += msf(q + 7);
            } else if (!strncmp(q, "INDEX 01 ", 9) && cur_track > 0) {
                g_tracks.push_back({cur_track, cur_audio, g_files.back().lba0 + msf(q + 9), (int)g_files.size() - 1});
            }
        }
        fclose(c);
        if (g_tracks.empty()) { snprintf(why, n, "%s: no tracks", path); return false; }
    } else {
        FILE *f = fopen(path, "rb");
        if (!f) { snprintf(why, n, "cannot open the image %s", path); return false; }
        u8 h[16];
        bool raw = fread(h, 1, 16, f) == 16 && h[0] == 0 && h[1] == 0xFF && h[11] == 0;
        fclose(f);
        if (!add_file(p, raw ? 2352 : 2048, raw ? 16 : 0, 0, why, n)) return false;
        g_tracks.push_back({1, false, 0, 0});
    }
    g_leadout = g_files.back().lba0 + g_files.back().sectors;
    u8 pvd[2048];
    if (disc_read(16, 1, pvd) != 1 || memcmp(pvd + 1, "CD001", 5)) {
        snprintf(why, n, "%s: no ISO 9660 volume at sector 16", path); return false;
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
        g_dir.push_back({name, lba, size, d[o + 25]});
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
    if (id < 0 || id >= (int)g_dir.size()) return false;
    *lba = g_dir[id].lba; *size = g_dir[id].size;
    if (name) strcpy(name, g_dir[id].name.c_str());
    return true;
}

int disc_file_count(void) { return (int)g_dir.size(); }
u8 disc_file_flags(int id) { return id >= 0 && id < (int)g_dir.size() ? g_dir[id].flags : 0; }

// the file (id) holding the data sector at lba, and the sector's place in it; -1 if none
int disc_file_at(u32 lba, u32 *sector_in_file)
{
    for (size_t i = 2; i < g_dir.size(); i++) {
        u32 s = (g_dir[i].size + 2047) / 2048;
        if (lba >= g_dir[i].lba && lba < g_dir[i].lba + s) { *sector_in_file = lba - g_dir[i].lba; return (int)i; }
    }
    return -1;
}

// the root directory's own extent (the CD block's file system reads it)
bool disc_root(u32 *lba, u32 *size)
{
    if (g_dir.empty()) return false;
    *lba = g_dir[0].lba; *size = g_dir[0].size;
    return true;
}
