// Emulator backup images in and out (saves.h; docs/SAVES.md has the layouts and the players' files they were read from).
//
// An image is the Saturn's backup memory as a file: block 0 "BackUpRam Format" over its whole length (which gives the
// block size: 64 bytes internal, 512 a 4 Mbit cartridge), block 1 empty, the files from block 2 on (saves.h). Seen:
// - raw: the memory's bytes in order. Mednafen and Beetle: .bkr (internal, 32 KB) and .bcr (cartridge, 512 KB); some
//   emulators' "expanded" internal memory (512 KB, 64-byte blocks);
// - byte-interleaved: the memory on the odd bytes, as the Saturn's 8-bit chips sit on its 16-bit bus (the even bytes
//   0xFF or anything): 64 KB internal dumps, 1 MB cartridge files (SSF's ExternalBackupRAM.bin).
// The format of an image read is found from its content (header, interleaving, block size, size), not its name.
//
// Reading is strict as the BIOS's (a file's blocks are its list's) with one allowance: a list that ends before the
// file's data does (a converter wrote one block too few, seen in the players' .bcr files: the BIOS would read those
// saves as broken) is read on through the blocks that follow its last one, and the image's note says so.
#include "saves.h"
#include <algorithm>
#include <cstdio>
#include <cstring>

namespace saves {

static const char HEAD[17] = "BackUpRam Format";

// the header fills block 0: 64, 128, 256, 512 or 1,024 bytes. One player's cartridge image has 8 of its 512 header
// bytes overwritten (bytes 8-15), so the block is the largest whose header is at least three quarters intact (and
// starts "BackUpRa") while the next block starts otherwise
static bool header_block(const std::vector<u8> &m, u32 *block, bool *damaged)
{
    if (m.size() < 192 || memcmp(m.data(), HEAD, 8)) return false;
    for (u32 b = 1024; b >= 64; b /= 2) {
        if (m.size() % b || m.size() / b < 3) continue;
        u32 good = 0;
        for (u32 o = 0; o < b; o += 16) good += !memcmp(&m[o], HEAD, 16);
        if (good * 4 < (b / 16) * 3 || !memcmp(&m[b], HEAD, 16)) continue;
        *block = b;
        *damaged = good != b / 16;
        return true;
    }
    return false;
}

bool image_read(const std::string &path, Image &im, std::string &err)
{
    bool ok;
    std::vector<u8> raw = read_all(path, &ok);
    if (!ok) { err = "cannot read " + path; return false; }
    im = Image();
    std::vector<u8> m;
    u32 B = 0;
    bool damaged = false;
    if (header_block(raw, &B, &damaged)) m.swap(raw);
    else {
        std::vector<u8> odd;
        for (size_t i = 1; i < raw.size(); i += 2) odd.push_back(raw[i]);
        if (!header_block(odd, &B, &damaged)) {
            err = path + ": not a Saturn backup image (no \"BackUpRam Format\" header, plain or on the odd bytes)";
            return false;
        }
        m.swap(odd);
        im.interleaved = true;
    }
    im.block = B;
    im.blocks = (u32)(m.size() / B);
    char kind[160];
    snprintf(kind, sizeof kind, "%s%s, %u KB, %u blocks of %u bytes", B == 64 ? "internal memory" : "cartridge",
             im.interleaved ? " (byte-interleaved)" : "", (unsigned)(m.size() / 1024), im.blocks, B);
    im.kind = kind;
    if (damaged) im.notes.push_back("the format's header (block 0) is partly overwritten (read anyway)");
    std::vector<int> owner(im.blocks, -1);
    for (u32 k = 2; k < im.blocks; k++) {
        const u8 *p = &m[(size_t)k * B];
        if (p[0] != 0x80 || p[1] || p[2] || p[3]) continue;
        File f;
        memcpy(f.name, p + 4, 11);
        for (int i = 0; i < 11; i++)
            if (!f.name[i]) { memset(f.name + i, 0, 11 - i); break; }
        f.lang = p[15];
        memcpy(f.comment, p + 16, 10);
        f.date = (u32)p[26] << 24 | (u32)p[27] << 16 | (u32)p[28] << 8 | p[29];
        u32 size = (u32)p[30] << 24 | (u32)p[31] << 16 | (u32)p[32] << 8 | p[33];
        std::string nm(f.name, strnlen(f.name, 11));
        if (size > m.size()) { im.notes.push_back(nm + ": its size is past the image's (left out)"); continue; }
        // the stream from the first block's byte 34 on, then each listed block's bytes after its head
        f.blocks.push_back((u16)k);
        std::vector<u8> s(p + 34, p + B);
        size_t pos = 0, next = 0;                            // next: the list entry whose block comes next
        bool bad = false, ended = false, short_list = false;
        std::vector<u16> list;
        auto more = [&](void) -> bool {
            u32 b;
            if (next < list.size()) b = list[next++];
            else if (ended) {                                // past the list: the blocks after its last
                b = (list.empty() ? k : list.back()) + 1 + (u32)(next++ - list.size());
                short_list = true;
            } else return false;
            if (b < 2 || b >= im.blocks) return false;
            s.insert(s.end(), &m[(size_t)b * B + 4], &m[(size_t)(b + 1) * B]);
            return true;
        };
        for (;;) {
            while (pos + 2 > s.size())
                if (!more()) { bad = true; break; }
            if (bad) break;
            u16 v = (u16)(s[pos] << 8 | s[pos + 1]);
            pos += 2;
            if (!v) break;
            if (v < 2 || v >= im.blocks || list.size() >= im.blocks) { bad = true; break; }
            list.push_back(v);
        }
        if (bad) { im.notes.push_back(nm + ": its block list runs off the image (left out)"); continue; }
        ended = true;
        while (s.size() - pos < size)
            if (!more()) { bad = true; break; }
        if (bad) { im.notes.push_back(nm + ": its data runs off the image (left out)"); continue; }
        if (short_list)
            im.notes.push_back(nm + ": its block list ends " + std::to_string(next - list.size()) +
                               " block(s) before its data does; read on through the next blocks (the BIOS would read it as broken)");
        f.data.assign(s.begin() + (long)pos, s.begin() + (long)pos + size);
        for (u16 b : list) f.blocks.push_back(b);
        u32 need = blocks_for(size, B);
        if (f.blocks.size() != need)
            im.notes.push_back(nm + ": " + std::to_string(f.blocks.size()) + " blocks where the BIOS gives a file of its size " +
                               std::to_string(need) + " (kept as they are)");
        int me = (int)im.files.size();
        bool clash = false;
        for (u16 b : f.blocks) {
            if (owner[b] >= 0) clash = true;
            owner[b] = me;
        }
        if (clash) im.notes.push_back(nm + ": shares blocks with another file");
        f.record = default_record();
        im.files.push_back(std::move(f));
    }
    return true;
}

// formats: bkr (internal, raw 32 KB: Mednafen / Beetle), bkr-expanded (internal, raw 512 KB), bcr (cartridge, raw
// 512 KB: Mednafen / Beetle), internal-interleaved (64 KB), cart-interleaved (1 MB: SSF's ExternalBackupRAM.bin)
bool format_geometry(const std::string &fmt, u32 *block, u32 *blocks, bool *inter, int *device)
{
    struct F { const char *name; u32 block, blocks; bool inter; int dev; };
    static const F T[] = {{"bkr", 64, 512, false, DEV_INTERNAL}, {"bkr-expanded", 64, 8192, false, DEV_INTERNAL},
                          {"bcr", 512, 1024, false, DEV_CART}, {"internal-interleaved", 64, 512, true, DEV_INTERNAL},
                          {"cart-interleaved", 512, 1024, true, DEV_CART}};
    for (const F &f : T)
        if (fmt == f.name) { *block = f.block; *blocks = f.blocks; *inter = f.inter; *device = f.dev; return true; }
    return false;
}

bool image_write(const std::string &path, const std::string &fmt, const std::vector<File> &in,
                 std::vector<std::string> &skipped, std::string &err)
{
    u32 B, N;
    bool inter;
    int dv;
    if (!format_geometry(fmt, &B, &N, &inter, &dv)) { err = "unknown format " + fmt; return false; }
    // the files at their own blocks where those suit this geometry (an import's, or the PC device's), the rest
    // first-fit after, as the BIOS would place them in this order
    Device d;
    d.g = {B, N, "image"};
    d.used.assign(N, 0);
    d.used[0] = d.used[1] = 1;
    std::vector<File> fs = in;
    std::vector<File> placed;
    std::vector<bool> done(fs.size());
    for (size_t i = 0; i < fs.size(); i++) {                 // their own blocks: enough of them, in range, free
        const File &f = fs[i];
        if (f.blocks.size() < blocks_for((u32)f.data.size(), B)) continue;
        bool ok = true;
        for (size_t j = 0; j < f.blocks.size() && ok; j++) {
            u16 b = f.blocks[j];
            ok = b >= 2 && b < N && !d.used[b] && std::count(f.blocks.begin(), f.blocks.begin() + (long)j, b) == 0;
        }
        if (!ok) continue;
        for (u16 b : f.blocks) d.used[b] = 1;
        placed.push_back(f);
        done[i] = true;
    }
    for (size_t i = 0; i < fs.size(); i++) {                 // the rest first-fit
        if (done[i]) continue;
        File f = fs[i];
        f.blocks.clear();
        if (!d.place(f, false)) { skipped.push_back(std::string(f.name, strnlen(f.name, 11)) + ": no room in the image"); continue; }
        placed.push_back(f);
    }
    std::vector<u8> img = render(placed, B, N);
    std::vector<u8> out;
    if (inter) {
        out.assign(img.size() * 2, 0xFF);
        for (size_t i = 0; i < img.size(); i++) out[2 * i + 1] = img[i];
    } else out.swap(img);
    FILE *o = ufopen(path, "wb");
    if (!o) { err = "cannot write " + path; return false; }
    bool ok = fwrite(out.data(), 1, out.size(), o) == out.size();
    ok = fclose(o) == 0 && ok;
    if (!ok) { err = "cannot write " + path; return false; }
    return true;
}

static std::string show_name(const File &f) { return std::string(f.name, strnlen(f.name, 11)); }

static void list_file(const File &f, u32 B)
{
    u8 t[6];
    date_unpack(f.date, t);
    if (t[1] == 12 && t[2] == 32) { t[0]++; t[1] = 1; t[2] = 1; }     // (as X032 shows it)
    std::string c;
    for (int i = 0; i < 10 && f.comment[i]; i++) c += (f.comment[i] >= 32 && f.comment[i] < 127) ? (char)f.comment[i] : '.';
    printf("  %-11s  %6zu bytes  %4u blocks  %04u-%02u-%02u %02u:%02u  \"%s\"\n", show_name(f).c_str(), f.data.size(),
           blocks_for((u32)f.data.size(), B), 1980 + t[0], t[1], t[2], t[3], t[4], c.c_str());
}

// --import-saves FILE...: each image's files into the device of its kind (or `to`), names already there left alone
// unless `replace`; list_only: only shown
int import_images(const std::vector<std::string> &paths, int to, bool replace, bool list_only)
{
    std::string log;
    load(log);
    if (!log.empty()) fputs(log.c_str(), stderr);
    int bad = 0, added = 0;
    for (const std::string &p : paths) {
        Image im;
        std::string err;
        if (!image_read(p, im, err)) { fprintf(stderr, "sf3pc: %s\n", err.c_str()); bad++; continue; }
        printf("%s: %s, %zu file(s)\n", p.c_str(), im.kind.c_str(), im.files.size());
        for (const File &f : im.files) list_file(f, im.block);
        for (const std::string &n : im.notes) printf("  note: %s\n", n.c_str());
        if (list_only) continue;
        int d = to >= 0 ? to : (im.block == GEO[DEV_INTERNAL].block ? DEV_INTERNAL : DEV_CART);
        if (!present(d)) { fprintf(stderr, "sf3pc: the %s is off (sf3pc.ini [saves] cartridge)\n", GEO[d].name); bad++; continue; }
        Device &v = dev(d);
        size_t slash = p.find_last_of("/\\");
        std::string base = slash == std::string::npos ? p : p.substr(slash + 1);
        for (File f : im.files) {
            File *old = v.find(f.name);
            if (old && !replace) { printf("  %s: kept the %s's own (--replace to take the image's)\n", show_name(f).c_str(), GEO[d].name); continue; }
            std::string rec = default_record();
            std::string esc;
            for (char c : base) { if (c == '"' || c == '\\') esc += '\\'; esc += c; }
            rec.insert(rec.size() - 2, ", \"imported\": \"" + esc + "\"");
            f.record = rec;
            if (old) v.release(*old);
            bool same = im.block == v.g.block && im.blocks == v.g.blocks;
            if (!v.place(f, same)) {
                if (old) for (u16 b : old->blocks) v.used[b] = 1;
                printf("  %s: no room on the %s (%u blocks free, %u needed)\n", show_name(f).c_str(), GEO[d].name,
                       v.free_blocks(), blocks_for((u32)f.data.size(), v.g.block));
                bad++;
                continue;
            }
            if (!commit_write(d, f, err)) {
                fprintf(stderr, "sf3pc: %s\n", err.c_str());
                v.release(f);
                bad++;
                continue;
            }
            if (old) *old = f; else v.files.push_back(f);
            v.sort();
            added++;
            printf("  %s -> %s\n", show_name(f).c_str(), f.path.c_str());
        }
    }
    if (!list_only) printf("sf3pc: %d save(s) imported into %s\n", added, folder().c_str());
    return bad ? 1 : 0;
}

// --export-saves FILE --format F [--from DEVICE]: the device's files (by default the format's own device) as an image
int export_image(const std::string &path, const std::string &fmt, int from)
{
    u32 B, N;
    bool inter;
    int fd;
    if (!format_geometry(fmt, &B, &N, &inter, &fd)) {
        fprintf(stderr, "sf3pc: --format: bkr, bcr, bkr-expanded, internal-interleaved or cart-interleaved\n");
        return 1;
    }
    std::string log;
    load(log);
    if (!log.empty()) fputs(log.c_str(), stderr);
    int d = from >= 0 ? from : fd;
    if (!present(d)) { fprintf(stderr, "sf3pc: the %s is off\n", GEO[d].name); return 1; }
    std::vector<File> fs;
    std::vector<std::string> skipped;
    for (const File &f : dev(d).files) {
        // (MOD_SYSTEM.md: a save shaped by a mod that isn't Saturn-capable can't go to a Saturn image; P8 fills the list)
        if (f.record.find("\"mods\": []") == std::string::npos && f.record.find("\"mods\":[]") == std::string::npos) {
            skipped.push_back(show_name(f) + ": shaped by mods (P8 decides whether they are Saturn-capable)");
            continue;
        }
        fs.push_back(f);
        if (B != dev(d).g.block || N != dev(d).g.blocks) fs.back().blocks.clear();
    }
    std::string err;
    if (!image_write(path, fmt, fs, skipped, err)) { fprintf(stderr, "sf3pc: %s\n", err.c_str()); return 1; }
    Image back;
    if (!image_read(path, back, err)) { fprintf(stderr, "sf3pc: %s\n", err.c_str()); return 1; }
    printf("%s: %s, %zu file(s) from the %s\n", path.c_str(), back.kind.c_str(), back.files.size(), GEO[d].name);
    for (const File &f : back.files) list_file(f, B);
    for (const std::string &s : skipped) printf("  left out: %s\n", s.c_str());
    for (const std::string &n : back.notes) printf("  note: %s\n", n.c_str());
    return skipped.empty() ? 0 : 2;
}

} // namespace saves
