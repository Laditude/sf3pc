// The save store (saves.h): the two devices' files, their blocks, the save folder and its containers.
#include "saves.h"
#include <algorithm>
#include <cstdio>
#include <cstring>
#include <ctime>
#include <filesystem>
#include <system_error>
#ifdef _WIN32
#include <io.h>                         // _commit, _fileno (container_write)
#endif

namespace fs = std::filesystem;

namespace saves {

const Geometry GEO[NDEV] = {{64, 512, "internal"}, {512, 1024, "cartridge"}};
static const u32 RESERVED = 2;

// The fewest blocks holding a file: its first block has B - 34 bytes after the head, every further one B - 4; the
// list takes 2 bytes per further block and a 2-byte 0, then the data. So k further blocks hold
// (B - 34) + k (B - 4) >= 2k + 2 + size bytes, k = ceil((size + 36 - B) / (B - 6)), at least 0. Measured: every file
// the BIOS wrote in the players' SSF and memory-dump images (internal and cartridge) and every size the BIOS's library was run
// with (tools/bios_measure.py) has exactly these.
u32 blocks_for(u32 size, u32 B)
{
    u64 need = (u64)size + 36;
    u32 k = need <= B ? 0 : (u32)((need - B + (B - 6) - 1) / (B - 6));
    return k + 1;
}

// the inverse, as BUP_Stat's free size: the most data that fits in n blocks
u32 max_size(u32 n, u32 B)
{
    if (!n) return 0;
    return (B - 36) + (n - 1) * (B - 6);
}

u32 Device::free_blocks(void) const
{
    u32 n = 0;
    for (u32 k = RESERVED; k < g.blocks; k++) n += !used[k];
    return n;
}

void Device::release(const File &f)
{
    for (u16 b : f.blocks)
        if (b < used.size()) used[b] = 0;
}

// the BIOS's placement (measured, tools/bios_measure.py): the lowest free blocks, in order
bool Device::place(File &f, bool keep)
{
    u32 n = blocks_for((u32)f.data.size(), g.block);
    if (keep && f.blocks.size() >= n) {
        bool ok = true;
        std::vector<u8> seen(g.blocks);
        for (u16 b : f.blocks) {
            if (b < RESERVED || b >= g.blocks || used[b] || seen[b]) { ok = false; break; }
            seen[b] = 1;
        }
        if (ok) {
            for (u16 b : f.blocks) used[b] = 1;
            return true;
        }
    }
    if (free_blocks() < n) return false;
    f.blocks.clear();
    for (u32 k = RESERVED; k < g.blocks && f.blocks.size() < n; k++)
        if (!used[k]) { f.blocks.push_back((u16)k); used[k] = 1; }
    return true;
}

File *Device::find(const char *name11)
{
    for (File &f : files)
        if (!strncmp(f.name, name11, 11)) return &f;
    return nullptr;
}

void Device::sort(void)
{
    std::stable_sort(files.begin(), files.end(), [](const File &a, const File &b) {
        return (a.blocks.empty() ? 0xFFFF : a.blocks[0]) < (b.blocks.empty() ? 0xFFFF : b.blocks[0]);
    });
}

// ---- the store ----
static std::string g_folder;
static bool g_cart = true;
static std::string g_runtime = "sf3pc", g_sf3sync = "unknown";
static Device g_dev[NDEV];

void set_folder(const std::string &f)
{
    g_folder = f;
    if (!g_folder.empty() && g_folder.back() != '/' && g_folder.back() != '\\') g_folder += '/';
}
static std::string (*g_resolver)(void);
void set_folder_resolver(std::string (*fn)(void)) { g_resolver = fn; }
// the folder; the default one (SDL's preference path, which SDL creates) is asked for only when saves are first used
const std::string &folder(void)
{
    if (g_folder.empty() && g_resolver) set_folder(g_resolver());
    return g_folder;
}
void set_cartridge(bool on) { g_cart = on; }
void set_build_info(const char *runtime, const char *sf3sync)
{
    if (runtime && *runtime) g_runtime = runtime;
    if (sf3sync && *sf3sync) g_sf3sync = sf3sync;
}
Device &dev(int d) { return g_dev[d]; }

std::string default_record(void)
{
    return "{\"format\": 1, \"runtime\": \"" + g_runtime + "\", \"sf3sync\": \"" + g_sf3sync +
           "\", \"profile\": \"Base\", \"mods\": []}\n";
}

static fs::path upath(const std::string &utf8)
{
#if defined(__cpp_char8_t)
    return fs::path(std::u8string(utf8.begin(), utf8.end()));
#else
    return fs::u8path(utf8);
#endif
}

FILE *ufopen(const std::string &utf8, const char *mode)
{
#ifdef _WIN32
    std::wstring m(mode, mode + strlen(mode));
    return _wfopen(upath(utf8).c_str(), m.c_str());
#else
    return fopen(utf8.c_str(), mode);
#endif
}

std::vector<u8> read_all(const std::string &utf8, bool *ok)
{
    std::vector<u8> b;
    *ok = false;
    FILE *f = ufopen(utf8, "rb");
    if (!f) return b;
    fseek(f, 0, SEEK_END);
    long n = ftell(f);
    fseek(f, 0, SEEK_SET);
    if (n >= 0) {
        b.resize((size_t)n);
        *ok = fread(b.data(), 1, b.size(), f) == b.size();
    }
    fclose(f);
    return b;
}

static std::string dev_dir(int d) { return folder() + GEO[d].name + "/"; }

std::string file_name_for(const char *name11)
{
    std::string s;
    for (int i = 0; i < 11 && name11[i]; i++) {
        unsigned char c = (unsigned char)name11[i];
        if ((c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9') || c == '_' || c == '-') s += (char)c;
        else { char h[4]; snprintf(h, sizeof h, "%%%02X", c); s += h; }
    }
    if (s.empty()) s = "%00";
    return s + ".sf3sav";
}

// ---- containers (docs/SAVES.md) ----
static u32 crc32(const u8 *p, size_t n)
{
    static u32 t[256];
    if (!t[1])
        for (u32 i = 0; i < 256; i++) {
            u32 c = i;
            for (int k = 0; k < 8; k++) c = c & 1 ? 0xEDB88320u ^ (c >> 1) : c >> 1;
            t[i] = c;
        }
    u32 c = 0xFFFFFFFFu;
    for (size_t i = 0; i < n; i++) c = t[(c ^ p[i]) & 0xFF] ^ (c >> 8);
    return c ^ 0xFFFFFFFFu;
}
static void put16(std::vector<u8> &b, size_t o, u32 v) { b[o] = (u8)v; b[o + 1] = (u8)(v >> 8); }
static void put32(std::vector<u8> &b, size_t o, u32 v) { for (int i = 0; i < 4; i++) b[o + i] = (u8)(v >> (8 * i)); }
static u32 get16(const u8 *p) { return p[0] | p[1] << 8; }
static u32 get32(const u8 *p) { return p[0] | p[1] << 8 | p[2] << 16 | (u32)p[3] << 24; }

static const char MAGIC[8] = {'S', 'F', '3', 'P', 'C', 'S', 'A', 'V'};
static const u32 FORMAT = 1, FIXED = 64;

bool container_write(const std::string &path, const File &f, int d, std::string &err)
{
    std::string rec = f.record.empty() ? default_record() : f.record;
    size_t nb = f.blocks.size();
    size_t h = (FIXED + rec.size() + 2 * nb + 15) & ~(size_t)15;
    std::vector<u8> b(h + f.data.size());
    memcpy(&b[0], MAGIC, 8);
    put16(b, 8, FORMAT);
    put16(b, 10, (u32)h);
    put32(b, 12, (u32)f.data.size());
    put32(b, 16, crc32(f.data.data(), f.data.size()));
    b[20] = (u8)d;
    b[21] = f.lang;
    put16(b, 22, (u32)nb);
    memcpy(&b[24], f.name, 11);
    memcpy(&b[36], f.comment, 10);
    put32(b, 48, f.date);
    put32(b, 52, (u32)rec.size());
    memcpy(&b[FIXED], rec.data(), rec.size());
    for (size_t i = 0; i < nb; i++) put16(b, FIXED + rec.size() + 2 * i, f.blocks[i]);
    if (!f.data.empty()) memcpy(&b[h], f.data.data(), f.data.size());
    std::string tmp = path + ".tmp";
    FILE *o = ufopen(tmp, "wb");
    if (!o) { err = "cannot write " + tmp; return false; }
    bool ok = fwrite(b.data(), 1, b.size(), o) == b.size();
    ok = fflush(o) == 0 && ok;
#ifdef _WIN32
    ok = _commit(_fileno(o)) == 0 && ok;    // (13 Dec 2026, review) on the disk before the rename: a power cut after it kept the name, not the data
#endif
    ok = fclose(o) == 0 && ok;
    if (!ok) { err = "cannot write " + tmp; return false; }
    std::error_code ec;
    fs::rename(upath(tmp), upath(path), ec);
    if (ec) { err = "cannot replace " + path + ": " + ec.message(); return false; }
    return true;
}

bool container_read(const std::string &path, File &f, int *d, std::string &err)
{
    bool ok;
    std::vector<u8> b = read_all(path, &ok);
    if (!ok) { err = "cannot read " + path; return false; }
    if (b.size() < FIXED || memcmp(&b[0], MAGIC, 8)) { err = path + ": not an SF3PC save"; return false; }
    u32 ver = get16(&b[8]), h = get16(&b[10]), n = get32(&b[12]), crc = get32(&b[16]), nb = get16(&b[22]);
    u32 rl = get32(&b[52]);
    if (ver > FORMAT) { err = path + ": a newer save format (" + std::to_string(ver) + ") than this program reads"; return false; }
    if (h < FIXED || (u64)h + n > b.size() || (u64)FIXED + rl + 2ull * nb > h) { err = path + ": damaged (sizes)"; return false; }
    f = File();
    memcpy(f.name, &b[24], 11);
    memcpy(f.comment, &b[36], 10);
    f.lang = b[21];
    f.date = get32(&b[48]);
    f.record.assign((const char *)&b[FIXED], rl);
    for (u32 i = 0; i < nb; i++) f.blocks.push_back((u16)get16(&b[FIXED + rl + 2 * i]));
    f.data.assign(b.begin() + h, b.begin() + h + n);
    f.path = path;
    if (d) *d = b[20];
    if (crc32(f.data.data(), f.data.size()) != crc)
        err = path + ": its data's CRC-32 differs from the one written (loaded as it is; the game's own sum decides)";
    return true;
}

bool load(std::string &log)
{
    for (int d = 0; d < NDEV; d++) {
        Device &v = g_dev[d];
        v = Device();
        v.g = GEO[d];
        v.present = d == DEV_INTERNAL || g_cart;
        v.used.assign(v.g.blocks, 0);
        v.used[0] = v.used[1] = 1;
        if (!v.present || folder().empty()) continue;
        std::error_code ec;
        fs::path dir = upath(dev_dir(d));
        if (!fs::is_directory(dir, ec)) continue;
        std::vector<File> got;
        for (auto &e : fs::directory_iterator(dir, ec)) {
            if (!e.is_regular_file(ec) || e.path().extension() != ".sf3sav") continue;
#if defined(__cpp_char8_t)
            auto u8 = e.path().u8string();
            std::string p(u8.begin(), u8.end());
#else
            std::string p = e.path().u8string();
#endif
            File f;
            std::string err;
            if (!container_read(p, f, nullptr, err)) { log += "sf3pc: saves: " + err + " (left out)\n"; continue; }
            if (!err.empty()) log += "sf3pc: saves: " + err + "\n";
            got.push_back(std::move(f));
        }
        // in their recorded order on the device (the directory's), each keeping its blocks where they are free
        std::stable_sort(got.begin(), got.end(), [](const File &a, const File &b) {
            u32 x = a.blocks.empty() ? 0xFFFF : a.blocks[0], y = b.blocks.empty() ? 0xFFFF : b.blocks[0];
            return x != y ? x < y : strncmp(a.name, b.name, 11) < 0;
        });
        for (File &f : got) {
            if (v.find(f.name)) { log += "sf3pc: saves: " + f.path + ": a second file named " + std::string(f.name, strnlen(f.name, 11)) + " on the " + v.g.name + " (left out)\n"; continue; }
            if (!v.place(f, true)) { log += "sf3pc: saves: " + f.path + ": no room on the " + v.g.name + " (left out)\n"; continue; }
            v.files.push_back(std::move(f));
        }
        v.sort();
    }
    return true;
}

bool commit_write(int d, File &f, std::string &err)
{
    std::error_code ec;
    fs::create_directories(upath(dev_dir(d)), ec);
    std::string p = dev_dir(d) + file_name_for(f.name);
    if (!container_write(p, f, d, err)) return false;
    f.path = p;
    return true;
}

// ---- the BIOS's packed dates (measured with the BIOS's own library over 8,300 values, tools/bios_measure.py) ----
// Minutes since 1980-01-01 00:00. Years count in 4-year cycles of 1,461 days (every fourth a leap year, 2100 too), the
// year a byte (it wraps past 2235). Two quirks are the BIOS's: the 367th day of a cycle's leap year (its 1 January
// after it) reads as 32 December of the leap year (X032 0x0608E198 puts that right), and the weekday is one less from
// 1 March 2100 (day 43,890) on. Packing sums the fields as they are (day 0, hour 24, minute 60 carry over); a month
// past 12 gives the year's start; month 0 adds 5,930 days (what the BIOS's month table has before January).
static const u16 CUM[2][13] = {{0, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334, 365},
                               {0, 31, 60, 91, 121, 152, 182, 213, 244, 274, 305, 335, 366}};

void date_unpack(u32 v, u8 out[6])
{
    u32 days = v / 1440, mins = v % 1440;
    u32 cyc = days / 1461, r = days % 1461, y, doy;
    bool leap;
    if (r <= 366) { y = 0; doy = r; leap = true; }
    else { r -= 366; y = 1 + r / 365; doy = r % 365; leap = false; }
    u32 m = 0;
    while (m < 11 && doy >= CUM[leap][m + 1]) m++;
    out[0] = (u8)(cyc * 4 + y);
    out[1] = (u8)(m + 1);
    out[2] = (u8)(doy - CUM[leap][m] + 1);
    out[3] = (u8)(mins / 60);
    out[4] = (u8)(mins % 60);
    out[5] = (u8)((days + 2 - (days >= 43890 ? 1 : 0)) % 7);
}

u32 date_pack(const u8 in[6])
{
    u32 y = in[0], m = in[1], d = in[2], h = in[3], mi = in[4];
    u32 days = y / 4 * 1461 + (y % 4 ? 366 + 365 * (y % 4 - 1) : 0);
    if (m > 12) return days * 1440;
    days += m ? CUM[y % 4 == 0][m - 1] : 5930;
    days += d - 1;
    return days * 1440 + h * 60 + mi;
}

// ---- the library's calls (measured: tools/bios_measure.py, the BIOS's library run over images of our own) ----
bool present(int d) { return d >= 0 && d < NDEV && g_dev[d].present; }

s32 op_stat(int d, u32 size, u32 out[6])
{
    if (!present(d)) return BUP_NON;
    const Device &v = g_dev[d];
    u32 fb = v.free_blocks();
    out[0] = v.g.block * v.g.blocks;
    out[1] = v.g.blocks;
    out[2] = v.g.block;
    out[3] = max_size(fb, v.g.block);
    out[4] = fb;
    out[5] = fb / blocks_for(size, v.g.block);
    return BUP_OK;
}

const File *op_find(int d, const char *name11)
{
    if (!present(d)) return nullptr;
    return g_dev[d].find(name11);
}

// a write over a file of the same name frees its blocks first, then takes the lowest free ones (measured)
s32 op_write(int d, File &f, u8 mode)
{
    if (!present(d)) return BUP_NON;
    Device &v = g_dev[d];
    File *old = v.find(f.name);
    if (old && mode) return BUP_FOUND;
    u32 need = blocks_for((u32)f.data.size(), v.g.block);
    if (need > v.free_blocks() + (old ? (u32)old->blocks.size() : 0)) return BUP_NOT_ENOUGH_MEMORY;
    if (old) v.release(*old);                       // (its record is replaced: a new save gets the running profile's)
    f.blocks.clear();
    v.place(f, false);
    std::string err;
    if (!commit_write(d, f, err)) {
        fprintf(stderr, "sf3pc: saves: %s\n", err.c_str());
        v.release(f);
        if (old) for (u16 b : old->blocks) v.used[b] = 1;
        return BUP_WRITE_PROTECT;
    }
    // (13 Dec 2026, review) the same save in a container of another name (one moved back from deleted/) goes to deleted/: left there,
    // it could load first at the next start and the new one be left out
    if (old && !old->path.empty()) {
        std::error_code ec;
        bool same = fs::equivalent(upath(old->path), upath(f.path), ec);
        if (!ec && !same) {
            File was = *old;
            std::string e2;
            if (!commit_delete(d, was, e2)) fprintf(stderr, "sf3pc: saves: %s\n", e2.c_str());
        }
    }
    if (old) *old = f;
    else v.files.push_back(f);
    v.sort();
    return BUP_OK;
}

s32 op_delete(int d, const char *name11)
{
    if (!present(d)) return BUP_NON;
    Device &v = g_dev[d];
    for (size_t i = 0; i < v.files.size(); i++)
        if (!strncmp(v.files[i].name, name11, 11)) {
            std::string err;
            if (!commit_delete(d, v.files[i], err)) {
                fprintf(stderr, "sf3pc: saves: %s\n", err.c_str());
                return BUP_WRITE_PROTECT;
            }
            v.release(v.files[i]);
            v.files.erase(v.files.begin() + (long)i);
            return BUP_OK;
        }
    return BUP_NOT_FOUND;
}

void dir_entry(const File &f, u32 block, u8 e[34])
{
    memset(e, 0, 34);
    memcpy(e, f.name, 11);
    memcpy(e + 12, f.comment, 10);
    e[23] = f.lang;
    u32 n = (u32)f.data.size(), b = blocks_for(n, block);
    for (int i = 0; i < 4; i++) { e[24 + i] = (u8)(f.date >> (24 - 8 * i)); e[28 + i] = (u8)(n >> (24 - 8 * i)); }
    e[32] = (u8)(b >> 8); e[33] = (u8)b;
}

s32 op_dir(int d, const char *prefix, u32 room, std::vector<u8> &out, bool (*hidden)(int d, const File &f))
{
    out.clear();
    if (!present(d)) return 0;
    const Device &v = g_dev[d];
    size_t len = strnlen(prefix, 11);
    s32 n = 0;
    for (const File &f : v.files) {
        if (strncmp(f.name, prefix, len)) continue;
        if (hidden && hidden(d, f)) continue;
        if ((u32)n < room) {
            u8 e[34];
            dir_entry(f, v.g.block, e);
            out.insert(out.end(), e, e + 34);
        }
        n++;
    }
    return (u32)n > room ? -n : n;
}

s32 op_format(int d)
{
    if (!present(d)) return BUP_NON;
    Device &v = g_dev[d];
    while (!v.files.empty()) {
        std::string err;
        if (!commit_delete(d, v.files.back(), err)) { fprintf(stderr, "sf3pc: saves: %s\n", err.c_str()); return BUP_WRITE_PROTECT; }
        v.release(v.files.back());
        v.files.pop_back();
    }
    return BUP_OK;
}

// a device's image as the BIOS lays it out: block 0 "BackUpRam Format" repeated, block 1 empty, each file's first
// block {0x80000000, name 11, language, comment 10, date, size} then its list and data across its blocks (each further
// block after a 4-byte 0)
std::vector<u8> render(const std::vector<File> &files, u32 B, u32 N)
{
    std::vector<u8> img((size_t)B * N);
    for (u32 i = 0; i < B; i += 16) memcpy(&img[i], "BackUpRam Format", 16);
    for (const File &f : files) {
        std::vector<u8> s;                                   // the stream: list, 0, data
        for (size_t i = 1; i < f.blocks.size(); i++) { s.push_back((u8)(f.blocks[i] >> 8)); s.push_back((u8)f.blocks[i]); }
        s.push_back(0); s.push_back(0);
        s.insert(s.end(), f.data.begin(), f.data.end());
        u8 *p = &img[(size_t)f.blocks[0] * B];
        p[0] = 0x80;
        memcpy(p + 4, f.name, 11);
        p[15] = f.lang;
        memcpy(p + 16, f.comment, 10);
        u32 n = (u32)f.data.size();
        for (int i = 0; i < 4; i++) { p[26 + i] = (u8)(f.date >> (24 - 8 * i)); p[30 + i] = (u8)(n >> (24 - 8 * i)); }
        size_t at = 0, take = std::min<size_t>(s.size(), B - 34);
        memcpy(p + 34, s.data(), take);
        at = take;
        for (size_t i = 1; i < f.blocks.size() && at < s.size(); i++) {
            u8 *q = &img[(size_t)f.blocks[i] * B];
            take = std::min<size_t>(s.size() - at, B - 4);
            memcpy(q + 4, s.data() + at, take);
            at += take;
        }
    }
    return img;
}

bool commit_delete(int d, const File &f, std::string &err)
{
    if (f.path.empty()) return true;
    std::error_code ec;
    std::string to = folder() + "deleted/" + GEO[d].name + "/";
    fs::create_directories(upath(to), ec);
    char stamp[32];
    time_t t = time(nullptr);
    strftime(stamp, sizeof stamp, "%Y%m%d-%H%M%S", localtime(&t));
    std::string base = file_name_for(f.name);
    std::string dst = to + base.substr(0, base.size() - 7) + "." + stamp + ".sf3sav";
    fs::rename(upath(f.path), upath(dst), ec);
    // (13 Dec 2026, review) a save that can't be moved stays (it was removed for good)
    if (ec) { err = "cannot move " + f.path + " to " + dst + ": " + ec.message(); return false; }
    return true;
}

} // namespace saves
