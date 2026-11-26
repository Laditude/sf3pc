// The save store's calls run from a script (p0/tests/bup_check.py writes it from the BIOS library's measured answers
// and compares what this prints). One operation a line, numbers decimal, bytes hex ("-" for none):
//   folder DIR                         the save folder (emptied by the caller)
//   reset                              both devices empty (the folder's containers removed, then loaded)
//   load                               the folder read again (as BUP_Init does)
//   stat DEV SIZE                      -> ret w0 .. w5
//   write DEV NAME COMMENT LANG DATE MODE DATA   -> ret
//   delete DEV NAME | read DEV NAME | verify DEV NAME DATA   -> ret (read: ret and the data)
//   dir DEV PREFIX ROOM                -> ret and the entries (34 bytes each)
//   format DEV                         -> ret
//   image DEV                          -> the device rendered: "blk K HEX" for the blocks of its files
//   files DEV                          -> per file: name, first block, block count
//   unpack V                           -> the 6 date bytes;  pack Y M D H MI W -> the packed date
//   imgread PATH                       -> per file: name, size, blocks, a hash of the data; the notes
//   imgrender PATH                     -> the image read and rendered again: "same" or the first block that differs
#include "../src/saves.h"
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <string>
#include <vector>

using namespace saves;

static std::vector<u8> unhex(const char *s)
{
    std::vector<u8> b;
    if (!strcmp(s, "-")) return b;
    for (size_t i = 0; s[i] && s[i + 1]; i += 2) {
        unsigned v;
        sscanf(s + i, "%2x", &v);
        b.push_back((u8)v);
    }
    return b;
}
static std::string hex(const u8 *p, size_t n)
{
    std::string s;
    char h[3];
    for (size_t i = 0; i < n; i++) { snprintf(h, 3, "%02x", p[i]); s += h; }
    return s.empty() ? "-" : s;
}
static void name11(const char *hx, char out[12])
{
    memset(out, 0, 12);
    std::vector<u8> b = unhex(hx);
    for (size_t i = 0; i < b.size() && i < 11; i++) out[i] = (char)b[i];
}
static u32 fnv(const std::vector<u8> &d)
{
    u32 h = 2166136261u;
    for (u8 c : d) h = (h ^ c) * 16777619u;
    return h;
}

int main(int argc, char **argv)
{
    if (argc < 2) { fprintf(stderr, "usage: bup_check SCRIPT\n"); return 1; }
    FILE *f = fopen(argv[1], "r");
    if (!f) { fprintf(stderr, "cannot read %s\n", argv[1]); return 1; }
    static char line[1 << 20];
    std::string dir;
    int ln = 0;
    while (fgets(line, sizeof line, f)) {
        ln++;
        std::string whole = line;                              // (imgread / imgrender: the rest of the line is a path)
        while (!whole.empty() && (whole.back() == '\n' || whole.back() == '\r')) whole.pop_back();
        std::string rest = whole.find(' ') == std::string::npos ? "" : whole.substr(whole.find(' ') + 1);
        char *tok[16] = {};
        int nt = 0;
        for (char *p = strtok(line, " \r\n"); p && nt < 16; p = strtok(nullptr, " \r\n")) tok[nt++] = p;
        if (!nt) continue;
        std::string op = tok[0];
        printf("%d %s", ln, op.c_str());
        if (op == "folder") { dir = tok[1]; set_folder(dir); set_cartridge(true); }
        else if (op == "reset" || op == "load") {
            if (op == "reset") {
                std::error_code ec;
                std::filesystem::remove_all(std::filesystem::u8path(dir), ec);
            }
            std::string log;
            load(log);
            if (!log.empty()) printf(" log %s", log.c_str());
        } else if (op == "stat") {
            u32 w[6] = {};
            s32 r = op_stat(atoi(tok[1]), (u32)strtoul(tok[2], 0, 10), w);
            printf(" %d", r);
            if (!r) for (u32 x : w) printf(" %u", x);
        } else if (op == "write") {
            File fl;
            name11(tok[2], fl.name);
            std::vector<u8> c = unhex(tok[3]);
            for (size_t i = 0; i < c.size() && i < 10; i++) fl.comment[i] = c[i];
            fl.lang = (u8)atoi(tok[4]);
            fl.date = (u32)strtoul(tok[5], 0, 10);
            fl.data = unhex(tok[7]);
            printf(" %d", op_write(atoi(tok[1]), fl, (u8)atoi(tok[6])));
        } else if (op == "delete") {
            char n[12];
            name11(tok[2], n);
            printf(" %d", op_delete(atoi(tok[1]), n));
        } else if (op == "read" || op == "verify") {
            char n[12];
            name11(tok[2], n);
            const File *fl = op_find(atoi(tok[1]), n);
            if (!present(atoi(tok[1]))) printf(" %d", BUP_NON);
            else if (!fl) printf(" %d", BUP_NOT_FOUND);
            else if (op == "read") printf(" 0 %s", hex(fl->data.data(), fl->data.size()).c_str());
            else printf(" %d", unhex(tok[3]) == fl->data ? 0 : BUP_NO_MATCH);
        } else if (op == "dir") {
            char n[12];
            name11(tok[2], n);
            std::vector<u8> e;
            s32 r = op_dir(atoi(tok[1]), n, (u32)atoi(tok[3]), e);
            printf(" %d", r);
            for (size_t k = 0; k < e.size() / 34; k++) printf(" %s", hex(&e[34 * k], 34).c_str());
        } else if (op == "format") {
            printf(" %d", op_format(atoi(tok[1])));
        } else if (op == "image" || op == "files") {
            const Device &v = dev(atoi(tok[1]));
            if (op == "files")
                for (const File &fl : v.files) printf(" %s:%u:%zu", std::string(fl.name, strnlen(fl.name, 11)).c_str(), fl.blocks[0], fl.blocks.size());
            else {
                std::vector<u8> img = render(v.files, v.g.block, v.g.blocks);
                for (const File &fl : v.files)
                    for (u16 b : fl.blocks) printf(" blk %u %s", b, hex(&img[(size_t)b * v.g.block], v.g.block).c_str());
            }
        } else if (op == "unpack") {
            u8 t[6];
            date_unpack((u32)strtoul(tok[1], 0, 10), t);
            printf(" %s", hex(t, 6).c_str());
        } else if (op == "pack") {
            u8 t[6];
            for (int i = 0; i < 6; i++) t[i] = (u8)atoi(tok[1 + i]);
            printf(" %u", date_pack(t));
        } else if (op == "imgread" || op == "imgrender") {
            Image im;
            std::string err;
            if (!image_read(rest, im, err)) printf(" ERROR %s", err.c_str());
            else if (op == "imgread") {
                printf(" %u %u %d", im.block, im.blocks, (int)im.interleaved);
                for (const File &fl : im.files)
                    printf(" %s:%zu:%zu:%08x:%u", std::string(fl.name, strnlen(fl.name, 11)).c_str(), fl.data.size(),
                           fl.blocks.size(), fnv(fl.data), fl.blocks[0]);
                for (const std::string &n : im.notes) printf(" | %s", n.c_str());
            } else {
                bool ok;
                std::vector<u8> raw = read_all(rest, &ok), m;
                if (im.interleaved) for (size_t i = 1; i < raw.size(); i += 2) m.push_back(raw[i]);
                else m = raw;
                std::vector<u8> img = render(im.files, im.block, im.blocks);
                long bad = -1;
                for (u32 k = 0; k < im.blocks && bad < 0; k++) {
                    bool live = false;                  // (the files' blocks; the header is checked by reading)
                    for (const File &fl : im.files) for (u16 b : fl.blocks) if (b == k) live = true;
                    if (live && memcmp(&img[(size_t)k * im.block], &m[(size_t)k * im.block], im.block)) bad = k;
                }
                printf(bad < 0 ? " same" : " differs at block %ld", bad);
            }
        } else printf(" ?");
        printf("\n");
    }
    return 0;
}
