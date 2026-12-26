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
//
// Reads without stalls (P4/P5): every image file holding a data track is copied into RAM in chunks of 448 sectors
// (about 1 MB) by a thread of its own, from the start, and on from wherever the game last read (so a film or a file
// streams ahead of it); the game's thread copies sectors out of RAM. A chunk it needs before the copy got there it
// reads itself, at once and whole (one request, where the image's sector reads were one each), and the copy goes on
// after it. Reads complete at once in the counted time as before, so runs stay deterministic; only the wall-clock
// waits went. --disc-cache 0 reads each sector from the file as before (the measurement's "before"). In the 32-bit
// build (M2) chunks are only read when used. SF3PC_DISC_DELAY_MS (tests) adds that much to every request to the file,
// as a busy disk does.
//
// An installed folder (P7, docs/INSTALL.md "A disc folder"): the path is a folder holding layout.txt (or an install
// folder with S3/layout.txt) and the disc's files under their own names, written by tools/installer. The data track's
// sectors are the layout's system sectors (_disc/system.bin: IP.BIN, the volume descriptors, the directory), then each
// file of the root directory at its LBA, read from the file of that name and padded with zeros past its end, zeros
// elsewhere; audio tracks are raw files. The tracks, the LBAs, the directory and every file id are the disc's, so GFS,
// the CD block and the residency checks see the same disc (tools/installer/folderdisc.py reads it back the same way).
// Each folder file is an image file of 2048-byte sectors in the same RAM copy; files are opened per read (a disc has
// over a thousand). A sector held as 2048 bytes (a folder's, a 2048-byte image's) gets its raw form made up: sync,
// header, EDC and ECC (ECMA-130), byte for byte a 2352-byte image's.
//
// (P6) An install's banks (docs/INSTALL.md "The banks"; layout `SF3PC-DISC 2`, the installer's banks step): a disc made
// of the install's files, a directory per scenario bank (the root S3's, `S1`, `S2` ...). Its system sectors hold every
// directory's records; each file's extent is a `FILE lba size path` line (the path from the layout's folder: S3's
// files are the S3 folder's own), so a file the root and a bank's directory both list is one extent. File ids for the
// residency checks: the root's own (as GFS counts them in the root), and 0x10000 up for extents only a bank's
// directory lists. The layout also gives the install's ids (`ID NAME VALUE`: the bank files', the Campaign select's ...,
// m3/tools/pc_layer.py), its switches (`OPTS FILE`: a preset), which unit each built file holds (`UNIT name lba
// offset size crc`: dispatch.cpp's rows, by the install record's word, not the file's name), an overlay's data block
// (`BLOCK name lba offset size`) and where the install has code SF3X's port named in cartridge RAM (`ALIAS from to`:
// S1's transplanted battle functions in its X007 / X013 builds).
#include "sat.h"
#include <algorithm>
#include <atomic>
#include <chrono>
#include <condition_variable>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <map>
#include <memory>
#include <mutex>
#include <set>
#include <string>
#include <thread>
#include <vector>
#include "plat.h"

namespace {

const u32 CHUNK_SECTORS = 448;
enum : u8 { C_EMPTY, C_LOADING, C_READY, C_FAILED };

struct ImgFile {
    std::string path;
    FILE *f;                                             // the game thread's handle (direct reads, chunks it needs)
    FILE *bg;                                            // the copy thread's
    u32 sector_size, data_off;
    u32 lba0;                                            // the file's first sector's LBA
    u32 sectors;
    u64 bytes;                                           // the file's size
    bool data;                                           // holds a data track (copied into RAM)
    bool lazy;                                           // an installed folder's file: opened per read, its last sector padded
    std::vector<std::unique_ptr<u8[]>> chunk;
    std::unique_ptr<std::atomic<u8>[]> state;
    u32 chunks;
    u32 index;                                           // its place in g_files
};
struct Track { int number; bool audio; u32 lba; int file; };                        // lba: INDEX 01
struct DirEnt { std::string name; u32 lba, size; u8 flags; };

// (the image's state lives as long as the process: the copy thread may still be reading when the run ends, so nothing
// of it is destroyed at exit)
std::vector<std::unique_ptr<ImgFile>> &g_files = *new std::vector<std::unique_ptr<ImgFile>>;
std::vector<Track> g_tracks;
std::vector<DirEnt> g_dir;                               // index = file id
std::vector<DirEnt> g_ext;                               // (layout 2) extents no root entry covers: ids EXT_ID + index
// (every reader holds an id as an int: cdblock.cpp's origin file, dispatch.cpp's residency map and file_id, the log lines;
// the game's own file ids, BANK_FILE_* and the others, are root indexes the builder's flags give, never these)
const int EXT_ID = 0x1000000;
u32 g_leadout;
struct AtSeg { u32 first, end, lba; int id; };               // sectors [first, end) belong to the file at lba (disc_file_at)
std::vector<AtSeg> g_at;
size_t g_at_dirs, g_at_exts;

int g_cache_mode = 1;                                    // 0 direct, 1 RAM copy
std::mutex &g_mx = *new std::mutex;
std::condition_variable &g_cv = *new std::condition_variable;
std::atomic<u64> g_hint{0};                              // file << 32 | chunk: the game's last read (the copy goes on from it)
std::atomic<bool> g_stop{false};
u64 g_chunk_waits, g_chunk_self, g_wait_us;
std::atomic<u64> g_requests{0};
int g_delay_ms = -1;
bool g_folder;                                           // an installed folder (the data track's unmapped sectors are zeros)
u32 g_folder_data_end;                                   // its data track's sectors

u32 msf(const char *s) { int m = 0, sec = 0, f = 0; sscanf(s, "%d:%d:%d", &m, &sec, &f); return (u32)((m * 60 + sec) * 75 + f); }

}   // namespace

// (P6) what an install's banks layout gives the program besides its files (layout 2): its switches' preset, the units its
// built files hold (dispatch.cpp), and its ids (the build's opts.cpp, m3/tools/pc_layer.py)
std::string g_install_opts;
std::string g_folder_dir;                           // the installed disc folder in use (its layout.txt's folder)
std::vector<InstallUnit> g_install_units;
std::vector<InstallBlock> g_install_blocks;
std::vector<std::pair<u32, u32>> g_install_aliases;
extern "C" int sf3_pc_id_set(const char *name, int v);
static void at_build(void);                               // (disc_file_at's table, below)

namespace {

// one request to the image file (the test delay first)
bool file_read(FILE *f, long long off, void *dst, size_t n)
{
    if (g_delay_ms < 0) { const char *e = getenv("SF3PC_DISC_DELAY_MS"); g_delay_ms = e ? atoi(e) : 0; }
    if (g_delay_ms > 0) std::this_thread::sleep_for(std::chrono::milliseconds(g_delay_ms));
    g_requests++;
    if (_fseeki64(f, off, SEEK_SET)) return false;
    return fread(dst, 1, n, f) == n;
}

// a request to an image file through handle h, or, for a folder's file, opened for it with zeros past the file's end
bool img_read(ImgFile &f, FILE *h, long long off, void *dst, size_t n)
{
    if (!f.lazy) return file_read(h, off, dst, n);
    size_t have = off >= (long long)f.bytes ? 0 : (size_t)std::min<u64>(n, f.bytes - (u64)off);
    memset((u8 *)dst + have, 0, n - have);
    if (!have) return true;
    FILE *o = fopen(f.path.c_str(), "rb");
    if (!o) return false;
    bool ok = file_read(o, off, dst, have);
    fclose(o);
    return ok;
}

// a made-up raw sector's EDC and ECC (ECMA-130 annexes A and B), over its sync, header and user data
void edc_ecc(u8 *s)
{
    static u32 edc[256];
    static u8 ef[256], eb[256];
    static bool init;
    if (!init) {
        for (u32 i = 0; i < 256; i++) {
            u32 e = i;
            for (int k = 0; k < 8; k++) e = (e >> 1) ^ ((e & 1) ? 0xD8018001u : 0);
            edc[i] = e;
            u32 j = (i << 1) ^ ((i & 0x80) ? 0x11D : 0);
            ef[i] = (u8)j;
            eb[i ^ j] = (u8)i;
        }
        init = true;
    }
    u32 e = 0;
    for (int i = 0; i < 2064; i++) e = edc[(e ^ s[i]) & 0xFF] ^ (e >> 8);
    s[2064] = (u8)e; s[2065] = (u8)(e >> 8); s[2066] = (u8)(e >> 16); s[2067] = (u8)(e >> 24);
    memset(s + 2068, 0, 8);
    auto block = [&](u32 majc, u32 minc, u32 majm, u32 mininc, u32 dest) {
        u32 size = majc * minc;
        for (u32 maj = 0; maj < majc; maj++) {
            u32 idx = (maj >> 1) * majm + (maj & 1);
            u8 a = 0, b = 0;
            for (u32 m = 0; m < minc; m++) {
                u8 t = s[12 + idx];
                idx += mininc;
                if (idx >= size) idx -= size;
                a ^= t; b ^= t;
                a = ef[a];
            }
            a = eb[ef[a] ^ b];
            s[dest + maj] = a;
            s[dest + maj + majc] = a ^ b;
        }
    };
    block(86, 24, 2, 86, 0x81C);
    block(52, 43, 86, 88, 0x8C8);
}

bool add_file(const std::string &path, u32 sector_size, u32 data_off, u32 lba0, char *why, size_t n, bool lazy = false)
{
    FILE *f = fopen(path.c_str(), "rb");
    if (!f) { snprintf(why, n, "cannot open the image %s", path.c_str()); return false; }
    _fseeki64(f, 0, SEEK_END);
    long long size = _ftelli64(f);
    if (lazy) { fclose(f); f = nullptr; }
    std::unique_ptr<ImgFile> p(new ImgFile());
    p->path = path; p->f = f; p->bg = nullptr;
    p->sector_size = sector_size; p->data_off = data_off; p->lba0 = lba0;
    p->sectors = (u32)(lazy ? (size + sector_size - 1) / sector_size : size / sector_size);
    p->bytes = (u64)size;
    p->lazy = lazy;
    p->data = lazy;
    p->chunks = 0;
    p->index = (u32)g_files.size();
    g_files.push_back(std::move(p));
    return true;
}

// (g_files is in LBA order: a cue's files follow one another, a folder's are added by LBA)
ImgFile *file_at(u32 lba)
{
    size_t lo = 0, hi = g_files.size();
    while (lo < hi) {
        size_t mid = (lo + hi) / 2;
        if (g_files[mid]->lba0 <= lba) lo = mid + 1; else hi = mid;
    }
    if (!lo) return 0;
    ImgFile *f = g_files[lo - 1].get();
    return lba < f->lba0 + f->sectors ? f : 0;
}

// a chunk read into RAM (by the game's thread or the copy's, whichever claimed it)
void load_chunk(ImgFile &f, u32 c, FILE *h)
{
    u32 first = c * CHUNK_SECTORS, n = std::min(CHUNK_SECTORS, f.sectors - first);
    std::unique_ptr<u8[]> buf(new u8[(size_t)n * f.sector_size]);
    bool ok = img_read(f, h, (long long)first * f.sector_size, buf.get(), (size_t)n * f.sector_size);
    {
        std::lock_guard<std::mutex> l(g_mx);
        if (ok) f.chunk[c] = std::move(buf);
        f.state[c].store(ok ? C_READY : C_FAILED, std::memory_order_release);
    }
    g_cv.notify_all();
}

// the sector's bytes in RAM (null: unreadable); waits only for a chunk not copied yet
const u8 *sector_ptr(ImgFile &f, u32 s)
{
    u32 c = s / CHUNK_SECTORS;
    g_hint.store((u64)f.index << 32 | c, std::memory_order_relaxed);
    u8 st = f.state[c].load(std::memory_order_acquire);
    if (st != C_READY) {
        auto t0 = std::chrono::steady_clock::now();
        u8 e = C_EMPTY;
        if (st == C_EMPTY && f.state[c].compare_exchange_strong(e, C_LOADING)) {
            load_chunk(f, c, f.f);
            g_chunk_self++;
        } else {
            std::unique_lock<std::mutex> l(g_mx);
            g_cv.wait(l, [&] { u8 v = f.state[c].load(); return v == C_READY || v == C_FAILED; });
            g_chunk_waits++;
        }
        g_wait_us += (u64)std::chrono::duration_cast<std::chrono::microseconds>(std::chrono::steady_clock::now() - t0).count();
        st = f.state[c].load(std::memory_order_acquire);
        if (st != C_READY) return nullptr;
    }
    return f.chunk[c].get() + (size_t)(s - c * CHUNK_SECTORS) * f.sector_size;
}

// the copy thread: the chunks after the game's last read first (a stream it reads on through), else the first not
// copied, file by file
void copier(void)
{
    plat_priority_below_normal();                                           // the game's thread first
    for (;;) {
        if (g_stop) return;
        u64 h = g_hint.load(std::memory_order_relaxed);
        ImgFile *pick = nullptr;
        u32 pc = 0;
        size_t hf = (size_t)(h >> 32);
        if (hf < g_files.size() && g_files[hf]->data) {
            ImgFile &f = *g_files[hf];
            for (u32 c = (u32)h; c < f.chunks && c < (u32)h + 16; c++)
                if (f.state[c].load() == C_EMPTY) { pick = &f; pc = c; break; }
        }
        for (size_t i = 0; !pick && i < g_files.size(); i++) {
            ImgFile &f = *g_files[i];
            if (!f.data) continue;
            for (u32 c = 0; c < f.chunks; c++)
                if (f.state[c].load() == C_EMPTY) { pick = &f; pc = c; break; }
        }
        if (!pick) return;                                 // all copied
        u8 e = C_EMPTY;
        if (pick->state[pc].compare_exchange_strong(e, C_LOADING)) load_chunk(*pick, pc, pick->bg);
    }
}

void cache_start(void)
{
    if (!g_cache_mode) return;
    for (const Track &t : g_tracks)
        if (!t.audio && t.file >= 0 && t.file < (int)g_files.size()) g_files[t.file]->data = true;
    bool any = false;
    for (auto &p : g_files) {
        ImgFile &f = *p;
        if (!f.data) continue;
        f.chunks = (f.sectors + CHUNK_SECTORS - 1) / CHUNK_SECTORS;
        f.chunk.resize(f.chunks);
        f.state.reset(new std::atomic<u8>[f.chunks]);
        for (u32 c = 0; c < f.chunks; c++) f.state[c].store(C_EMPTY);
#if UINTPTR_MAX > 0xFFFFFFFFu
        if (f.lazy) { any = true; continue; }
        f.bg = fopen(f.path.c_str(), "rb");
        if (f.bg) { setvbuf(f.bg, nullptr, _IONBF, 0); any = true; }
#endif
    }
    if (!any) return;
    std::thread(copier).detach();
}

} // namespace

void disc_cache_mode(int m) { g_cache_mode = m; }

void disc_report(void)
{
    u64 bytes = 0, ready = 0, all = 0;
    for (auto &p : g_files)
        for (u32 c = 0; c < p->chunks; c++) {
            all++;
            if (p->state[c].load() == C_READY) { ready++; bytes += (u64)std::min(CHUNK_SECTORS, p->sectors - c * CHUNK_SECTORS) * p->sector_size; }
        }
    if (g_cache_mode)
        printf("sf3pc: disc: RAM copy %llu of %llu chunks (%llu MB); the game read %llu chunk(s) itself and waited for %llu, "
               "%.1f s in all; %llu requests to the image\n", (unsigned long long)ready, (unsigned long long)all,
               (unsigned long long)(bytes >> 20), (unsigned long long)g_chunk_self, (unsigned long long)g_chunk_waits,
               g_wait_us / 1e6, (unsigned long long)g_requests.load());
    else
        printf("sf3pc: disc: read from the file, %llu requests (%.1f s)\n", (unsigned long long)g_requests.load(),
               g_wait_us / 1e6);
}

// a sector's 2048 bytes of user data (data tracks); count sectors from lba; the number read
int disc_read(u32 lba, u32 count, u8 *out)
{
    for (u32 i = 0; i < count; i++) {
        ImgFile *f = file_at(lba + i);
        if (!f && g_folder && lba + i < g_folder_data_end) { memset(out + 2048 * i, 0, 2048); continue; }
        if (!f) return (int)i;
        u32 off = f->sector_size == 2352 ? 16 : 0;
        if (f->chunks) {
            const u8 *p = sector_ptr(*f, lba + i - f->lba0);
            if (!p) return (int)i;
            memcpy(out + 2048 * i, p + off, 2048);
        } else {
            auto t0 = std::chrono::steady_clock::now();
            bool ok = img_read(*f, f->f, (long long)(lba + i - f->lba0) * f->sector_size + off, out + 2048 * i, 2048);
            g_wait_us += (u64)std::chrono::duration_cast<std::chrono::microseconds>(std::chrono::steady_clock::now() - t0).count();
            if (!ok) return (int)i;
        }
    }
    return (int)count;
}

// a whole sector (2352 bytes: sync, header, data, EDC/ECC as the image has them; a sector held as 2048 bytes, a
// 2048-byte image's or an installed folder's, gets its sync, header, EDC and ECC made up); false past the disc's end
bool disc_read_raw(u32 lba, u8 *out)
{
    ImgFile *f = file_at(lba);
    if (!f && !(g_folder && lba < g_folder_data_end)) return false;
    const u8 *p = f && f->chunks ? sector_ptr(*f, lba - f->lba0) : nullptr;
    if (f && f->chunks && !p) return false;
    if (f && f->sector_size == 2352) {
        if (p) { memcpy(out, p, 2352); return true; }
        auto t0 = std::chrono::steady_clock::now();
        bool ok = img_read(*f, f->f, (long long)(lba - f->lba0) * 2352, out, 2352);
        g_wait_us += (u64)std::chrono::duration_cast<std::chrono::microseconds>(std::chrono::steady_clock::now() - t0).count();
        return ok;
    }
    memset(out, 0, 2352);
    static const u8 SYNC[12] = {0, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0};
    memcpy(out, SYNC, 12);
    u32 fad = lba + 150, m = fad / 4500, s = fad / 75 % 60, fr = fad % 75;
    out[12] = (u8)((m / 10) << 4 | m % 10); out[13] = (u8)((s / 10) << 4 | s % 10); out[14] = (u8)((fr / 10) << 4 | fr % 10);
    out[15] = 1;
    bool ok = true;
    if (p) memcpy(out + 16, p, 2048);
    else if (f) ok = img_read(*f, f->f, (long long)(lba - f->lba0) * f->sector_size, out + 16, 2048);
    if (ok) edc_ecc(out);
    return ok;
}

int disc_track_count(void) { return (int)g_tracks.size(); }
bool disc_track(int i, int *number, bool *audio, u32 *lba)
{
    if (i < 0 || i >= (int)g_tracks.size()) return false;
    *number = g_tracks[i].number; *audio = g_tracks[i].audio; *lba = g_tracks[i].lba;
    return true;
}
u32 disc_leadout(void) { return g_leadout; }

// a directory's records in their order ("." and ".." first: GFS's file ids), from its extent
static void read_dir(u32 lba, u32 size, std::vector<DirEnt> &out)
{
    std::vector<u8> d((size + 2047) & ~2047u);
    disc_read(lba, (u32)d.size() / 2048, d.data());
    for (u32 o = 0; o < d.size();) {
        u32 len = d[o];
        if (!len) { o = (o / 2048 + 1) * 2048; continue; }
        if (o + 33 > d.size() || o + 33 + d[o + 32] > d.size()) break;
        u32 l = d[o + 2] | d[o + 3] << 8 | d[o + 4] << 16 | (u32)d[o + 5] << 24;
        u32 s = d[o + 10] | d[o + 11] << 8 | d[o + 12] << 16 | (u32)d[o + 13] << 24;
        std::string name((const char *)&d[o + 33], d[o + 32]);
        size_t semi = name.find(';');
        if (semi != std::string::npos) name.resize(semi);
        out.push_back({name, l, s, d[o + 25]});
        o += len;
    }
}

// the root directory (GFS's file ids) from the volume descriptor at sector 16
bool read_root(const char *path, char *why, size_t n)
{
    u8 pvd[2048];
    if (disc_read(16, 1, pvd) != 1 || memcmp(pvd + 1, "CD001", 5)) {
        snprintf(why, n, "%s: no ISO 9660 volume at sector 16", path); return false;
    }
    u32 root = pvd[156 + 2] | pvd[156 + 3] << 8 | pvd[156 + 4] << 16 | (u32)pvd[156 + 5] << 24;
    u32 rsize = pvd[156 + 10] | pvd[156 + 11] << 8 | pvd[156 + 12] << 16 | (u32)pvd[156 + 13] << 24;
    read_dir(root, rsize, g_dir);
    return true;
}

static u32 be32(const u8 *p) { return (u32)p[0] << 24 | (u32)p[1] << 16 | (u32)p[2] << 8 | p[3]; }

// (2 Dec 2026, bankguard; docs/PC_NATIVE.md section 30) the head of the scenario bank files this program reads (banks.h
// BankFile in the export its units were built from: m3/build.py writes bankfmt.cpp; P0's build: 0, no check)
extern "C" const int sf3_pc_bank_head, sf3_pc_bank_dirtab;

// SF3Sync 6543ea0e (1 Dec 2026) grew the head from 76 to 84 bytes: dirtab_at (+76) and dirtab_n (+80), the bank's
// directory table baked into the file's end (12-byte GFS entries {fad, size, unit, gap, file number, attributes}, the
// last one's attribute bit 0 set; banks_build.py bank_reserve / bake_dirs), sector-aligned. BANK_MAGIC and the version
// word stayed, so the two words are all that tells the heads apart. A program of an older export knows this much of
// the newer head, to refuse an install of it
static const u32 NEWER_HEAD = 84, NEWER_DIRTAB = 76;

// The install's bank files (the layout's `ID BANK_FILE_*` ids, root file ids) against this program, before the game
// runs: a program whose head has the table (sf3_pc_bank_dirtab >= 0; the PC builds BANK_ALL, whose layer takes a bank
// file only with its table: banks.c bank_load_block, dirtab_n 0 is no bank file) needs, in each file, dirtab_at a
// multiple of 2048, at or past the head, dirtab_n entries that end inside the file (the decomp session's rule, with
// dirtab_n not 0), and the table's entries must be the install's directory records (the installer lays the files out
// at other places than the builder's image: an installer that copied the image's table unchanged left the image's
// places in it). A program whose head has none refuses a file that carries a table (the newer head): its +76 word a
// multiple of 2048 at or past 84, its +80 count not 0, the table inside the file and its last entry the end marker.
// An older file read as the newer head faulted in X005 after Gabriel's farewell (S1 and S2 new games on the 28 Nov
// install) and showed "CD READ ERROR!" for S2's save: its +76 bytes are the first block's (S1's scene rows: 0x00010267)
static bool bank_guard(const std::string &dir, const std::vector<std::pair<std::string, int>> &ids,
                const std::map<u32, std::string> &paths, char *why, size_t n)
{
    if (sf3_pc_bank_head <= 0) return true;
    for (const auto &b : ids) {
        if (b.first.compare(0, 10, "BANK_FILE_") || b.second <= 1) continue;          // (0: no bank file of that scenario)
        if (b.second >= (int)g_dir.size() || (g_dir[b.second].flags & 2)) {
            snprintf(why, n, "%s/layout.txt: %s names file %d, which the install's root directory does not have (the install "
                     "is damaged: run the installer again)", dir.c_str(), b.first.c_str(), b.second);
            return false;
        }
        const DirEnt &e = g_dir[b.second];
        auto pi = paths.find(e.lba);
        std::string where = dir + "/" + (pi != paths.end() ? pi->second : e.name);
        std::vector<u8> f(((size_t)e.size + 2047) & ~(size_t)2047);
        if (e.size < 8 || disc_read(e.lba, (u32)(f.size() / 2048), f.data()) != (int)(f.size() / 2048)) {
            snprintf(why, n, "%s: the scenario file cannot be read (the install is damaged: run the installer again)", where.c_str());
            return false;
        }
        if (be32(&f[0]) != 0x42414E4B) {
            snprintf(why, n, "%s: not a scenario bank file (no BANK at its start; the install is damaged: run the installer again)",
                     where.c_str());
            return false;
        }
        if (sf3_pc_bank_dirtab < 0) {                       // an older export's program: the newer head refused
            u32 at = e.size >= NEWER_HEAD ? be32(&f[NEWER_DIRTAB]) : 0, cnt = e.size >= NEWER_HEAD ? be32(&f[NEWER_DIRTAB + 4]) : 0;
            if (at && at % 2048 == 0 && at >= NEWER_HEAD && cnt && (u64)at + (u64)cnt * 12 <= e.size && (f[at + cnt * 12 - 1] & 1)) {
                snprintf(why, n, "%s: this install's scenario files are from a newer version than this program: start the program "
                         "the installer put in the install, or run this program's own installer again (the bank file's head has "
                         "the directory table at +%u, which this program does not read)", where.c_str(), NEWER_DIRTAB);
                return false;
            }
            continue;
        }
        u32 hd = (u32)sf3_pc_bank_head, dt = (u32)sf3_pc_bank_dirtab;
        u32 at = e.size >= hd ? be32(&f[dt]) : 0, cnt = e.size >= hd ? be32(&f[dt + 4]) : 0;
        if (!(e.size >= hd && at % 2048 == 0 && at >= hd && cnt && (u64)at + (u64)cnt * 12 <= e.size)) {
            snprintf(why, n, "%s: this install's scenario files are from an older version: run the installer again (the bank "
                     "file's head has no directory table at +%u, which this program reads: %08X %08X)", where.c_str(), dt, at, cnt);
            return false;
        }
        // the table against the install's own directory: its first entry ("." ) is the directory's extent
        const u8 *t = &f[at];
        u32 self = be32(t) - 150;
        std::vector<DirEnt> sub;
        const std::vector<DirEnt> *recs = nullptr;
        if (!g_dir.empty() && self == g_dir[0].lba) recs = &g_dir;
        for (size_t i = 2; !recs && i < g_dir.size(); i++)
            if ((g_dir[i].flags & 2) && g_dir[i].lba == self) { read_dir(g_dir[i].lba, g_dir[i].size, sub); recs = &sub; }
        u32 bad = !recs ? 0 : recs->size() != cnt ? cnt : ~0u;
        for (u32 k = 0; recs && bad == ~0u && k < cnt; k++)
            if (be32(t + 12 * k) != (*recs)[k].lba + 150 || be32(t + 12 * k + 4) != (*recs)[k].size) bad = k;
        if (bad != ~0u) {
            snprintf(why, n, "%s: this install's scenario files were laid out by an older installer: run the installer again "
                     "(the bank file's directory table names other places than the install's directory%s)", where.c_str(),
                     !recs ? ": no directory at its first entry's place"
                           : recs->size() != cnt ? ": another number of entries" : "");
            return false;
        }
    }
    return true;
}

// one line of a text file of any length (with its newline, if it has one); false at the end
bool read_line(FILE *c, std::string &s)
{
    s.clear();
    char b[512];
    bool any = false;
    while (fgets(b, sizeof b, c)) {
        any = true;
        s += b;
        if (s.back() == '\n') break;
    }
    return any;
}

// an installed disc folder (layout.txt; tools/installer/folderdisc.py writes and reads the same format)
bool open_folder(std::string dir, char *why, size_t n)
{
    namespace fs = std::filesystem;
    std::error_code ec;
    while (dir.size() > 1 && (dir.back() == '/' || dir.back() == '\\')) dir.pop_back();
    if (!fs::exists(dir + "/layout.txt", ec) && fs::exists(dir + "/banks/layout.txt", ec)) dir += "/banks";   // an install
    else if (!fs::exists(dir + "/layout.txt", ec) && fs::exists(dir + "/S3/layout.txt", ec)) dir += "/S3";   // folder
    g_folder_dir = dir;                                  // (the translation's values: p0/src/transl_values.cpp looks beside the install)
    FILE *c = fopen((dir + "/layout.txt").c_str(), "rb");
    if (!c) { snprintf(why, n, "%s: no layout.txt (a disc folder written by tools/installer)", dir.c_str()); return false; }
    std::string line;
    if (!read_line(c, line) || (line.compare(0, 12, "SF3PC-DISC 1") && line.compare(0, 12, "SF3PC-DISC 2"))) {
        fclose(c); snprintf(why, n, "%s/layout.txt: not a disc layout (SF3PC-DISC 1 or 2)", dir.c_str()); return false;
    }
    bool v2 = line[11] == '2';                           // (P6) an install's banks: explicit extents, ids, units
    struct Ext { u32 lba, size; std::string path; };
    std::vector<Ext> ext;
    struct Aud { int track; u32 lba0, lba1; std::string file; };
    std::vector<Aud> aud;
    int data_track = 1;
    u32 data_lba = 0, sys_sectors = 0, leadout = 0;
    std::string sys_file;
    std::vector<std::pair<std::string, int>> ids;        // (the bank guard: the layout's ids)
    g_folder_data_end = 0;
    while (read_line(c, line)) {
        // (a field is never longer than its line: buffers of the line's size, no fixed limit on a path or a name)
        std::vector<char> abuf(line.size() + 1, 0), nbuf(line.size() + 1, 0);
        char *a = abuf.data(), *nm = nbuf.data();
        const char *lp = line.c_str();
        int t;
        unsigned x, y;
        if (sscanf(lp, "DATA %d %*s %u %u", &t, &x, &y) == 3) { data_track = t; data_lba = x; g_folder_data_end = y; }
        else if (sscanf(lp, "SYSTEM %u %s", &x, a) == 2) { sys_sectors = x; sys_file = a; }
        else if (sscanf(lp, "AUDIO %d %u %u %s", &t, &x, &y, a) == 4) aud.push_back({t, x, y, a});
        else if (sscanf(lp, "LEADOUT %u", &x) == 1) leadout = x;
        else if (v2 && sscanf(lp, "FILE %u %u %[^\r\n]", &x, &y, a) == 3) ext.push_back({x, y, a});
        else if (v2 && !strncmp(lp, "ID ", 3)) {
            long long v;
            if (sscanf(lp, "ID %s %lli", nm, &v) != 2 || !sf3_pc_id_set(nm, (int)v)) {
                fclose(c); snprintf(why, n, "%s/layout.txt: %s: not an id this program takes", dir.c_str(), nm); return false;
            }
            ids.push_back({nm, (int)v});
        }
        else if (v2 && sscanf(lp, "OPTS %[^\r\n]", a) == 1) g_install_opts = dir + "/" + a;
        else if (v2 && !strncmp(lp, "UNIT ", 5)) {
            unsigned l, o, sz, cr;
            if (sscanf(lp, "UNIT %s %u %u %u %x", nm, &l, &o, &sz, &cr) != 5) {
                fclose(c); snprintf(why, n, "%s/layout.txt: a UNIT line that isn't `name lba offset size crc`", dir.c_str()); return false;
            }
            g_install_units.push_back({nm, l, o, sz, cr});
        }
        else if (v2 && sscanf(lp, "ALIAS %x %x", &x, &y) == 2) g_install_aliases.push_back({x & 0x1FFFFFFF, y});
        else if (v2 && !strncmp(lp, "BLOCK ", 6)) {
            unsigned l, o, sz;
            if (sscanf(lp, "BLOCK %s %u %u %u", nm, &l, &o, &sz) != 4) {
                fclose(c); snprintf(why, n, "%s/layout.txt: a BLOCK line that isn't `name lba offset size`", dir.c_str()); return false;
            }
            g_install_blocks.push_back({nm, l, o, sz});
        }
    }
    fclose(c);
    if (data_lba || !g_folder_data_end || !sys_sectors) { snprintf(why, n, "%s/layout.txt: no DATA or SYSTEM line", dir.c_str()); return false; }
    g_folder = true;
    if (!add_file(dir + "/" + sys_file, 2048, 0, 0, why, n, true)) return false;
    if (g_files.back()->bytes != (u64)sys_sectors * 2048) {
        snprintf(why, n, "%s: not %u sectors (the install is damaged: tools/installer verify)", sys_file.c_str(), sys_sectors); return false;
    }
    g_tracks.push_back({data_track, false, 0, 0});
    if (!read_root(dir.c_str(), why, n)) return false;
    std::vector<size_t> order;
    if (v2) {                                            // (P6) the extents the layout lists, each file once
        std::sort(ext.begin(), ext.end(), [](const Ext &a, const Ext &b) { return a.lba < b.lba; });
        u32 end = sys_sectors;
        for (const Ext &e : ext) {
            if (e.lba < end || e.lba >= g_folder_data_end) {
                snprintf(why, n, "%s/layout.txt: the file at %u (%s) overlaps the one before it or lies past the data track",
                         dir.c_str(), e.lba, e.path.c_str());
                return false;
            }
            if (!e.size) continue;
            if (!add_file(dir + "/" + e.path, 2048, 0, e.lba, why, n, true)) return false;
            if (g_files.back()->bytes != e.size) {
                snprintf(why, n, "%s/%s: %llu bytes, the layout says %u (the install is damaged: tools/installer verify)",
                         dir.c_str(), e.path.c_str(), (unsigned long long)g_files.back()->bytes, e.size);
                return false;
            }
            end = e.lba + (e.size + 2047) / 2048;
            bool root = false;
            for (size_t i = 2; i < g_dir.size() && !root; i++) root = g_dir[i].lba == e.lba && !(g_dir[i].flags & 2);
            if (!root) g_ext.push_back({e.path.substr(e.path.find_last_of("/\\") + 1), e.lba, e.size, 0});
            order.push_back(0);
        }
    } else {
        for (size_t i = 2; i < g_dir.size(); i++)
            if (!(g_dir[i].flags & 2) && g_dir[i].size && g_dir[i].lba >= sys_sectors && g_dir[i].lba < g_folder_data_end)
                order.push_back(i);                      // (an empty file has no sectors: its directory entry only)
        std::sort(order.begin(), order.end(), [](size_t a, size_t b) { return g_dir[a].lba < g_dir[b].lba; });
    }
    for (size_t i : v2 ? std::vector<size_t>() : order) {
        if (!add_file(dir + "/" + g_dir[i].name, 2048, 0, g_dir[i].lba, why, n, true)) return false;
        if (g_files.back()->bytes != g_dir[i].size) {
            snprintf(why, n, "%s/%s: %llu bytes, the disc's directory says %u (the install is damaged: tools/installer verify)",
                     dir.c_str(), g_dir[i].name.c_str(), (unsigned long long)g_files.back()->bytes, g_dir[i].size);
            return false;
        }
    }
    for (const Aud &a : aud) {
        if (a.lba0 < g_files.back()->lba0 + g_files.back()->sectors || a.lba0 < g_folder_data_end) {   // (file_at's order)
            snprintf(why, n, "%s/layout.txt: audio track %d starts inside the sectors before it", dir.c_str(), a.track);
            return false;
        }
        if (!add_file(dir + "/" + a.file, 2352, 16, a.lba0, why, n)) return false;
        g_tracks.push_back({a.track, true, a.lba1, (int)g_files.size() - 1});
    }
    g_leadout = leadout ? leadout : g_files.back()->lba0 + g_files.back()->sectors;
    if (v2) {                                            // (2 Dec 2026) the bank files' head against this program's
        std::map<u32, std::string> paths;
        for (const Ext &e : ext) paths[e.lba] = e.path;
        if (!bank_guard(dir, ids, paths, why, n)) return false;
        // (R9.1, 26 Dec 2026) GFS's bank directory table is on the RAM cartridge (m3/tools/pc_layer.py FIXED_DEFINES:
        // BANK_DIR_ON_CART, 0x22400000): without it (--ram-cart 0, a test switch) the table would read 0xFF
        if (!g_ramcart) {
            snprintf(why, n, "this install's scenario banks need the RAM cartridge (their file table is on it): "
                             "--ram-cart 0 can't be used with an install");
            return false;
        }
    }
    cache_start();
    at_build();
    printf("sf3pc: disc: the installed folder %s (%zu files, %zu audio track(s)%s)\n", dir.c_str(), order.size(), aud.size(),
           v2 ? ", the install's banks" : "");
    return true;
}

bool disc_open(const char *path, char *why, size_t n)
{
    std::error_code ec;
    if (std::filesystem::is_directory(path, ec)) return open_folder(path, why, n);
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
        bool file_added = false, file_indexed = false;
        u32 file_lba0 = 0;
        int cur_track = -1;
        bool cur_audio = false;
        u32 cur_size = 2352;
        while (fgets(line, sizeof line, c)) {
            char *q = line;
            while (*q == ' ' || *q == '\t') q++;
            if (!strncmp(q, "FILE ", 5)) {
                char *a = strchr(q, '"'), *b = a ? strchr(a + 1, '"') : 0;
                if (!a || !b) continue;
                if (file_added) file_lba0 = g_files.back()->lba0 + g_files.back()->sectors;
                cur_file = dir + std::string(a + 1, b);
                file_added = file_indexed = false;
            } else if (!strncmp(q, "TRACK ", 6)) {
                cur_track = atoi(q + 6);
                cur_audio = strstr(q, "AUDIO") != 0;
                cur_size = strstr(q, "/2048") ? 2048 : 2352;
                if (!file_added) {
                    if (!add_file(cur_file, cur_size, cur_size == 2352 ? 16 : 0, file_lba0, why, n)) { fclose(c); return false; }
                    file_added = true;
                }
            } else if (!strncmp(q, "PREGAP ", 7)) {
                // (13 Dec 2026, review) a pregap (sectors the file doesn't hold) before a file's first track moves that file, and the
                // next files with it (file_lba0 follows its end). One between two tracks of a file is left out: a file is one run
                // of sectors here, and moving it took its data track away (no ISO 9660 volume); the tracks after it then sit that
                // many sectors earlier than on the disc, as in a cue without the line. (It was also counted twice for the next files.)
                if (!file_indexed && file_added) g_files.back()->lba0 += msf(q + 7);
            } else if (!strncmp(q, "INDEX 01 ", 9) && cur_track > 0) {
                file_indexed = true;
                g_tracks.push_back({cur_track, cur_audio, g_files.back()->lba0 + msf(q + 9), (int)g_files.size() - 1});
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
    g_leadout = g_files.back()->lba0 + g_files.back()->sectors;
    cache_start();
    if (!read_root(path, why, n)) return false;
    at_build();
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
    if (id >= EXT_ID && id - EXT_ID < (int)g_ext.size()) {           // (layout 2) an extent only a bank's directory lists
        const DirEnt &e = g_ext[id - EXT_ID];
        *lba = e.lba; *size = e.size;
        if (name) strcpy(name, e.name.c_str());
        return true;
    }
    if (id < 0 || id >= (int)g_dir.size()) return false;
    *lba = g_dir[id].lba; *size = g_dir[id].size;
    if (name) strcpy(name, g_dir[id].name.c_str());
    return true;
}

int disc_file_count(void) { return (int)g_dir.size(); }
u8 disc_file_flags(int id) { return id >= 0 && id < (int)g_dir.size() ? g_dir[id].flags : 0; }

// the file (id) holding the data sector at lba, and the sector's place in it; -1 if none. The scan below is the
// definition (the first root entry in directory order, then the first extent, whose sectors hold lba); at_find answers
// the same from a table sorted by LBA, built when the layout loads (a sweep over the entries' starts and ends keeps,
// for each stretch of sectors, the entry the scan would find first, so even overlapping entries answer alike)
static int at_scan(u32 lba, u32 *sector_in_file)
{
    for (size_t i = 2; i < g_dir.size(); i++) {
        u32 s = (g_dir[i].size + 2047) / 2048;
        if (lba >= g_dir[i].lba && lba < g_dir[i].lba + s && !(g_dir[i].flags & 2)) { *sector_in_file = lba - g_dir[i].lba; return (int)i; }
    }
    for (size_t i = 0; i < g_ext.size(); i++) {                       // (layout 2)
        u32 s = (g_ext[i].size + 2047) / 2048;
        if (lba >= g_ext[i].lba && lba < g_ext[i].lba + s) { *sector_in_file = lba - g_ext[i].lba; return EXT_ID + (int)i; }
    }
    return -1;
}

int disc_file_at(u32 lba, u32 *sector_in_file)
{
    if (g_at_dirs != g_dir.size() || g_at_exts != g_ext.size()) at_build();       // (the layout changed since)
    auto i = std::upper_bound(g_at.begin(), g_at.end(), lba, [](u32 v, const AtSeg &s) { return v < s.first; });
    if (i == g_at.begin()) return -1;
    --i;
    if (lba >= i->end) return -1;
    *sector_in_file = lba - i->lba;
    return i->id;
}

// SF3PC_DISC_AT_CHECK=1: every LBA of the layout (and the sectors around it) through the table and through the scan
static void at_check(void)
{
    u32 last = g_leadout + 64, bad = 0, found = 0;
    for (u32 lba = 0; lba <= last; lba++) {
        u32 a = 0xDEAD, b = 0xBEEF;
        int x = disc_file_at(lba, &a), y = at_scan(lba, &b);
        if (x >= 0) found++;
        if (x != y || (x >= 0 && a != b)) { if (bad < 5) printf("sf3pc: disc_file_at: LBA %u: table %d/%u, scan %d/%u\n", lba, x, a, y, b); bad++; }
    }
    printf("sf3pc: disc_file_at check: %u LBAs (0..%u), %u in a file, %zu table segments from %zu root entries and %zu extents: %s\n",
           last + 1, last, found, g_at.size(), g_dir.size(), g_ext.size(), bad ? "DIFFERENT" : "equal to the scan");
}

static void at_build(void)
{
    struct E { u32 lba, end; int id; };
    std::vector<E> e;                                                  // in the scan's order
    for (size_t i = 2; i < g_dir.size(); i++)
        if (!(g_dir[i].flags & 2) && g_dir[i].size) e.push_back({g_dir[i].lba, g_dir[i].lba + (g_dir[i].size + 2047) / 2048, (int)i});
    for (size_t i = 0; i < g_ext.size(); i++)
        if (g_ext[i].size) e.push_back({g_ext[i].lba, g_ext[i].lba + (g_ext[i].size + 2047) / 2048, EXT_ID + (int)i});
    std::vector<u32> pt;
    for (const E &x : e) { pt.push_back(x.lba); pt.push_back(x.end); }
    std::sort(pt.begin(), pt.end());
    pt.erase(std::unique(pt.begin(), pt.end()), pt.end());
    std::vector<size_t> by_start(e.size());
    for (size_t i = 0; i < e.size(); i++) by_start[i] = i;
    std::stable_sort(by_start.begin(), by_start.end(), [&](size_t a, size_t b) { return e[a].lba < e[b].lba; });
    std::set<size_t> act;                                              // the entries covering the stretch, scan order first
    std::multimap<u32, size_t> ends;
    size_t nb = 0;
    g_at.clear();
    for (size_t k = 0; k < pt.size(); k++) {
        u32 p = pt[k];
        while (!ends.empty() && ends.begin()->first <= p) { act.erase(ends.begin()->second); ends.erase(ends.begin()); }
        for (; nb < by_start.size() && e[by_start[nb]].lba == p; nb++) { act.insert(by_start[nb]); ends.insert({e[by_start[nb]].end, by_start[nb]}); }
        if (act.empty() || k + 1 == pt.size()) continue;
        const E &w = e[*act.begin()];
        g_at.push_back({p, pt[k + 1], w.lba, w.id});
    }
    g_at_dirs = g_dir.size(); g_at_exts = g_ext.size();
    if (getenv("SF3PC_DISC_AT_CHECK")) at_check();
}

// the root directory's own extent (the CD block's file system reads it)
bool disc_root(u32 *lba, u32 *size)
{
    if (g_dir.empty()) return false;
    *lba = g_dir[0].lba; *size = g_dir[0].size;
    return true;
}
