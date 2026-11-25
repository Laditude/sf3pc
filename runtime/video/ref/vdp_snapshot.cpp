// Reads a .vdps file (format in tools/vdpsnap.py).
#include "vdp_snapshot.h"
#include <cstdio>
#include <cstdlib>
#include <cstring>

namespace vdpref {

static u32 le32(const u8 *p) { return (u32)p[0] | (u32)p[1] << 8 | (u32)p[2] << 16 | (u32)p[3] << 24; }

bool load_snapshot(const char *path, VdpSnapshot &s, std::string &err)
{
    FILE *f = fopen(path, "rb");
    if (!f) { err = "cannot open"; return false; }
    std::vector<u8> d;
    fseek(f, 0, SEEK_END);
    long n = ftell(f);
    fseek(f, 0, SEEK_SET);
    d.resize((size_t)n);
    size_t got = fread(d.data(), 1, d.size(), f);
    fclose(f);
    if (got != d.size() || d.size() < 12 || memcmp(d.data(), "SF3VDPS1", 8)) { err = "not a VDP snapshot"; return false; }
    u32 count = le32(&d[8]);
    size_t p = 12;
    for (u32 i = 0; i < count; i++) {
        if (p + 8 > d.size()) { err = "truncated"; return false; }
        std::string tag((const char *)&d[p], 4);
        u32 len = le32(&d[p + 4]);
        if (p + 8 + len > d.size()) { err = "truncated block " + tag; return false; }
        const u8 *b = &d[p + 8];
        std::vector<u8> v(b, b + len);
        if (tag == "V1RM") s.vdp1_vram = v;
        else if (tag == "V1FB") s.vdp1_fb = v;
        else if (tag == "V1Rm") s.vdp1_vram_alt[0] = v;
        else if (tag == "V1Rp") s.vdp1_vram_alt[1] = v;
        else if (tag == "V2RM") s.vdp2_vram = v;
        else if (tag == "V2CR") s.cram = v;
        else if (tag == "V2RG") s.vdp2_regs = v;
        else if (tag == "REF0" && len >= 8) {
            s.ref_w = (int)le32(b); s.ref_h = (int)le32(b + 4);
            s.ref_rgb.assign(b + 8, b + len);
        } else if (tag == "META") {
            std::string t((const char *)b, len);
            size_t q = 0;
            while (q < t.size()) {
                size_t e = t.find('\n', q);
                if (e == std::string::npos) e = t.size();
                std::string line = t.substr(q, e - q);
                size_t eq = line.find('=');
                if (eq != std::string::npos) s.meta[line.substr(0, eq)] = line.substr(eq + 1);
                q = e + 1;
            }
        }
        p += 8 + len + ((4 - len % 4) % 4);
    }
    if (s.vdp1_vram.size() != 0x80000 || s.vdp2_vram.size() != 0x80000 || s.cram.size() != 0x1000 ||
        s.vdp2_regs.size() != 0x200) { err = "missing memories"; return false; }
    auto num = [&](const char *k) { auto it = s.meta.find(k); return it == s.meta.end() ? 0 : atoi(it->second.c_str()); };
    s.v1.tvmr = (u16)num("tvmr"); s.v1.fbcr = (u16)num("fbcr"); s.v1.ptmr = (u16)num("ptmr");
    s.v1.ewdr = (u16)num("ewdr"); s.v1.ewlr = (u16)num("ewlr"); s.v1.ewrr = (u16)num("ewrr");
    s.fb_draw = num("fb_draw") & 1;
    return true;
}

}  // namespace vdpref
