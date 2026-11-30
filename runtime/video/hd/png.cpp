// A minimal PNG reader and writer: see png.h.
#include "png.h"
#include <algorithm>
#include <cstdio>
#include <cstring>
#include <mutex>

namespace hd {

uint32_t crc32_of(const uint8_t *p, size_t n, uint32_t crc)
{
    static uint32_t table[256];
    static std::once_flag once;         // the pack's decoder threads call this too
    std::call_once(once, [] {
        for (uint32_t i = 0; i < 256; i++) {
            uint32_t c = i;
            for (int k = 0; k < 8; k++) c = c & 1 ? 0xEDB88320u ^ (c >> 1) : c >> 1;
            table[i] = c;
        }
    });
    crc = ~crc;
    for (size_t i = 0; i < n; i++) crc = table[(crc ^ p[i]) & 0xFF] ^ (crc >> 8);
    return ~crc;
}

namespace {

uint32_t adler32(const uint8_t *p, size_t n)
{
    uint32_t a = 1, b = 0;
    while (n) {
        size_t k = n < 5552 ? n : 5552;
        for (size_t i = 0; i < k; i++) { a += p[i]; b += a; }
        a %= 65521; b %= 65521;
        p += k; n -= k;
    }
    return b << 16 | a;
}

// ---- inflate (canonical codes; a 10-bit table for the common short codes, the bit-by-bit walk for the rest) ----
struct Huff {
    uint16_t count[16];
    uint16_t symbol[320];
    uint16_t fast[1 << 10];     // by the next 10 stream bits: length << 9 | symbol; 0: not a code of at most 10 bits
};
struct Bits {
    const uint8_t *p;
    size_t n, pos = 0;
    uint64_t buf = 0;
    int cnt = 0;
    bool over = false;
    void refill()
    {
        while (cnt <= 56 && pos < n) { buf |= (uint64_t)p[pos++] << cnt; cnt += 8; }
    }
    uint32_t get(int need)
    {
        if (cnt < need) {
            refill();
            if (cnt < need) { over = true; return 0; }
        }
        uint32_t v = (uint32_t)(buf & ((1ull << need) - 1));
        buf >>= need;
        cnt -= need;
        return v;
    }
};

bool huff_make(Huff &h, const uint8_t *len, int n)
{
    memset(h.count, 0, sizeof h.count);
    memset(h.fast, 0, sizeof h.fast);
    for (int i = 0; i < n; i++) h.count[len[i]]++;
    uint16_t offs[16];
    offs[1] = 0;
    for (int l = 1; l < 15; l++) offs[l + 1] = (uint16_t)(offs[l] + h.count[l]);
    for (int i = 0; i < n; i++) if (len[i]) h.symbol[offs[len[i]]++] = (uint16_t)i;
    // the table: each code of at most 10 bits, bit-reversed (the stream sends a code's first bit first), repeated for the free bits
    uint32_t code = 0;
    int idx = 0;
    for (int l = 1; l <= 10; l++) {
        for (int k = 0; k < h.count[l]; k++, idx++, code++) {
            uint32_t r = 0;
            for (int b = 0; b < l; b++) r |= ((code >> b) & 1u) << (l - 1 - b);
            for (uint32_t f = r; f < (1u << 10); f += 1u << l) h.fast[f] = (uint16_t)(l << 9 | h.symbol[idx]);
        }
        code <<= 1;
    }
    return true;
}

int huff_decode(Bits &b, const Huff &h)
{
    int code = 0, first = 0, index = 0;
    for (int len = 1; len <= 15; len++) {
        code |= (int)b.get(1);
        if (b.over) return -1;
        int count = h.count[len];
        if (code - count < first) return h.symbol[index + (code - first)];
        index += count;
        first += count;
        first <<= 1;
        code <<= 1;
    }
    return -1;
}

// one symbol: the table when the code is short, else the slow walk
inline int huff_sym(Bits &b, const Huff &h)
{
    if (b.cnt < 15) b.refill();
    uint16_t e = h.fast[b.buf & 1023];
    if (e) {
        int l = e >> 9;
        if (l > b.cnt) { b.over = true; return -1; }
        b.buf >>= l; b.cnt -= l;
        return e & 511;
    }
    return huff_decode(b, h);
}

const uint16_t LBASE[29] = {3, 4, 5, 6, 7, 8, 9, 10, 11, 13, 15, 17, 19, 23, 27, 31, 35, 43, 51, 59, 67, 83, 99, 115, 131, 163, 195, 227, 258};
const uint8_t LEXT[29] = {0, 0, 0, 0, 0, 0, 0, 0, 1, 1, 1, 1, 2, 2, 2, 2, 3, 3, 3, 3, 4, 4, 4, 4, 5, 5, 5, 5, 0};
const uint16_t DBASE[30] = {1, 2, 3, 4, 5, 7, 9, 13, 17, 25, 33, 49, 65, 97, 129, 193, 257, 385, 513, 769, 1025, 1537, 2049, 3073, 4097, 6145, 8193, 12289, 16385, 24577};
const uint8_t DEXT[30] = {0, 0, 0, 0, 1, 1, 2, 2, 3, 3, 4, 4, 5, 5, 6, 6, 7, 7, 8, 8, 9, 9, 10, 10, 11, 11, 12, 12, 13, 13};

// `out` is a buffer whose size() is the room, `o` the bytes written so far (the caller cuts it to `o` at the end)
inline void out_room(std::vector<uint8_t> &out, size_t o, size_t need)
{
    if (o + need > out.size()) out.resize(std::max(out.size() * 2, o + need));
}

bool inflate_codes(Bits &b, std::vector<uint8_t> &out, size_t &o, const Huff &lit, const Huff &dist)
{
    for (;;) {
        int s = huff_sym(b, lit);
        if (s < 0) return false;
        if (s < 256) {
            if (o >= out.size()) out_room(out, o, 1);
            out[o++] = (uint8_t)s;
        } else if (s == 256) return true;
        else {
            s -= 257;
            if (s >= 29) return false;
            size_t len = LBASE[s] + b.get(LEXT[s]);
            int ds = huff_sym(b, dist);
            if (ds < 0 || ds >= 30) return false;
            size_t d = DBASE[ds] + b.get(DEXT[ds]);
            if (b.over || d > o) return false;
            out_room(out, o, len);
            uint8_t *dst = out.data() + o;
            const uint8_t *src = dst - d;
            if (d >= len) memcpy(dst, src, len);
            else for (size_t i = 0; i < len; i++) dst[i] = src[i];
            o += len;
        }
    }
}

}  // namespace

bool zlib_inflate(const uint8_t *in, size_t n, std::vector<uint8_t> &out, std::string &err)
{
    out.clear();
    if (n < 6 || (in[0] & 15) != 8 || ((in[0] << 8 | in[1]) % 31) != 0 || (in[1] & 0x20)) { err = "not a zlib stream"; return false; }
    Bits b;
    b.p = in + 2;
    b.n = n - 2;
    size_t o = 0;
    out.resize(std::max<size_t>(n * 4, 4096));
    int last;
    do {
        last = (int)b.get(1);
        int type = (int)b.get(2);
        if (b.over) { err = "truncated deflate data"; return false; }
        if (type == 0) {
            // stored: drop the bits left of the byte in hand, then the whole bytes still held in the bit buffer come back
            int drop = b.cnt & 7;
            b.buf >>= drop; b.cnt -= drop;
            while (b.cnt >= 8) { b.cnt -= 8; b.pos--; }
            b.buf = 0; b.cnt = 0;
            if (b.pos + 4 > b.n) { err = "truncated stored block"; return false; }
            uint32_t len = b.p[b.pos] | b.p[b.pos + 1] << 8, nlen = b.p[b.pos + 2] | b.p[b.pos + 3] << 8;
            b.pos += 4;
            if ((len ^ 0xFFFF) != nlen || b.pos + len > b.n) { err = "bad stored block"; return false; }
            out_room(out, o, len);
            memcpy(out.data() + o, b.p + b.pos, len);
            o += len;
            b.pos += len;
        } else if (type == 1) {
            static Huff lit, dist;
            static std::once_flag once;
            std::call_once(once, [] {
                uint8_t l[288];
                int i = 0;
                for (; i < 144; i++) l[i] = 8;
                for (; i < 256; i++) l[i] = 9;
                for (; i < 280; i++) l[i] = 7;
                for (; i < 288; i++) l[i] = 8;
                huff_make(lit, l, 288);
                uint8_t d[30];
                for (i = 0; i < 30; i++) d[i] = 5;
                huff_make(dist, d, 30);
            });
            if (!inflate_codes(b, out, o, lit, dist)) { err = "bad fixed block"; return false; }
        } else if (type == 2) {
            int nlen = (int)b.get(5) + 257, ndist = (int)b.get(5) + 1, ncode = (int)b.get(4) + 4;
            if (b.over || nlen > 286 || ndist > 30) { err = "bad dynamic block header"; return false; }
            static const uint8_t order[19] = {16, 17, 18, 0, 8, 7, 9, 6, 10, 5, 11, 4, 12, 3, 13, 2, 14, 1, 15};
            uint8_t lens[320];
            memset(lens, 0, sizeof lens);
            for (int i = 0; i < ncode; i++) lens[order[i]] = (uint8_t)b.get(3);
            Huff lencode;
            huff_make(lencode, lens, 19);
            uint8_t all[320];
            memset(all, 0, sizeof all);
            int idx = 0;
            while (idx < nlen + ndist) {
                int sym = huff_decode(b, lencode);
                if (sym < 0) { err = "bad code lengths"; return false; }
                if (sym < 16) all[idx++] = (uint8_t)sym;
                else {
                    int rep, val = 0;
                    if (sym == 16) {
                        if (idx == 0) { err = "bad code lengths"; return false; }
                        val = all[idx - 1];
                        rep = 3 + (int)b.get(2);
                    } else if (sym == 17) rep = 3 + (int)b.get(3);
                    else rep = 11 + (int)b.get(7);
                    if (idx + rep > nlen + ndist) { err = "bad code lengths"; return false; }
                    while (rep--) all[idx++] = (uint8_t)val;
                }
            }
            Huff lit, dist;
            huff_make(lit, all, nlen);
            huff_make(dist, all + nlen, ndist);
            if (!inflate_codes(b, out, o, lit, dist)) { err = "bad dynamic block"; return false; }
        } else { err = "bad block type"; return false; }
        if (b.over) { err = "truncated deflate data"; return false; }
    } while (!last);
    out.resize(o);
    return true;
}

// ---- deflate: one fixed-Huffman block, LZ77 with a short hash chain ----
namespace {
struct BitOut {
    std::vector<uint8_t> &o;
    uint32_t buf = 0;
    int cnt = 0;
    explicit BitOut(std::vector<uint8_t> &out) : o(out) {}
    void put(uint32_t v, int n)           // LSB first
    {
        buf |= v << cnt;
        cnt += n;
        while (cnt >= 8) { o.push_back((uint8_t)buf); buf >>= 8; cnt -= 8; }
    }
    void code(uint32_t c, int n)          // Huffman codes go MSB first
    {
        uint32_t r = 0;
        for (int i = 0; i < n; i++) r |= ((c >> i) & 1) << (n - 1 - i);
        put(r, n);
    }
    void flush() { if (cnt) { o.push_back((uint8_t)buf); buf = 0; cnt = 0; } }
};
void put_lit(BitOut &b, int s)
{
    if (s < 144) b.code(0x30 + s, 8);
    else if (s < 256) b.code(0x190 + s - 144, 9);
    else if (s < 280) b.code(s - 256, 7);
    else b.code(0xC0 + s - 280, 8);
}
}  // namespace

void zlib_deflate(const uint8_t *in, size_t n, std::vector<uint8_t> &out)
{
    out.push_back(0x78);
    out.push_back(0x01);
    BitOut b(out);
    b.put(1, 1);                          // final block
    b.put(1, 2);                          // fixed Huffman
    const int HB = 15;
    std::vector<int32_t> head((size_t)1 << HB, -1), prev(n ? n : 1, -1);
    auto hash3 = [&](size_t i) { return (uint32_t)(((in[i] << 16 | in[i + 1] << 8 | in[i + 2]) * 2654435761u) >> (32 - HB)); };
    size_t i = 0;
    while (i < n) {
        int best_len = 0;
        size_t best_d = 0;
        if (i + 3 <= n) {
            uint32_t h = hash3(i);
            int32_t cand = head[h];
            for (int tries = 0; cand >= 0 && tries < 12; tries++) {
                size_t d = i - (size_t)cand;
                if (d > 32768) break;
                int l = 0, maxl = (int)(n - i < 258 ? n - i : 258);
                while (l < maxl && in[cand + l] == in[i + l]) l++;
                if (l > best_len) { best_len = l; best_d = d; if (l == maxl) break; }
                cand = prev[(size_t)cand];
            }
        }
        if (best_len >= 4 || (best_len == 3 && best_d < 4096)) {
            int s = 28;
            while (LBASE[s] > best_len) s--;
            put_lit(b, 257 + s);
            if (LEXT[s]) b.put((uint32_t)(best_len - LBASE[s]), LEXT[s]);
            int ds = 29;
            while (DBASE[ds] > best_d) ds--;
            b.code((uint32_t)ds, 5);
            if (DEXT[ds]) b.put((uint32_t)(best_d - DBASE[ds]), DEXT[ds]);
            for (int k = 0; k < best_len; k++, i++)
                if (i + 3 <= n) { uint32_t h = hash3(i); prev[i] = head[h]; head[h] = (int32_t)i; }
        } else {
            put_lit(b, in[i]);
            if (i + 3 <= n) { uint32_t h = hash3(i); prev[i] = head[h]; head[h] = (int32_t)i; }
            i++;
        }
    }
    put_lit(b, 256);
    b.flush();
    uint32_t a = adler32(in, n);
    for (int k = 3; k >= 0; k--) out.push_back((uint8_t)(a >> (k * 8)));
}

// ---- PNG ----
namespace {
void put32(std::vector<uint8_t> &o, uint32_t v) { for (int k = 3; k >= 0; k--) o.push_back((uint8_t)(v >> (k * 8))); }
void chunk(std::vector<uint8_t> &o, const char *type, const uint8_t *d, size_t n)
{
    put32(o, (uint32_t)n);
    size_t at = o.size();
    o.insert(o.end(), type, type + 4);
    o.insert(o.end(), d, d + n);
    put32(o, crc32_of(o.data() + at, n + 4));
}
uint32_t get32(const uint8_t *p) { return (uint32_t)p[0] << 24 | (uint32_t)p[1] << 16 | (uint32_t)p[2] << 8 | p[3]; }
}  // namespace

bool png_encode(const Image &img, std::vector<uint8_t> &out)
{
    out.clear();
    if (!img.w || !img.h || img.rgba.size() != (size_t)img.w * img.h) return false;
    static const uint8_t sig[8] = {0x89, 'P', 'N', 'G', 0x0D, 0x0A, 0x1A, 0x0A};
    out.insert(out.end(), sig, sig + 8);
    std::vector<uint8_t> ihdr;
    put32(ihdr, img.w);
    put32(ihdr, img.h);
    ihdr.push_back(8); ihdr.push_back(6); ihdr.push_back(0); ihdr.push_back(0); ihdr.push_back(0);
    chunk(out, "IHDR", ihdr.data(), ihdr.size());
    std::vector<uint8_t> raw;
    raw.reserve((size_t)img.h * (1 + (size_t)img.w * 4));
    for (uint32_t y = 0; y < img.h; y++) {
        raw.push_back(0);
        for (uint32_t x = 0; x < img.w; x++) {
            uint32_t p = img.rgba[(size_t)y * img.w + x];
            raw.push_back((uint8_t)p); raw.push_back((uint8_t)(p >> 8)); raw.push_back((uint8_t)(p >> 16)); raw.push_back((uint8_t)(p >> 24));
        }
    }
    std::vector<uint8_t> z;
    zlib_deflate(raw.data(), raw.size(), z);
    chunk(out, "IDAT", z.data(), z.size());
    chunk(out, "IEND", nullptr, 0);
    return true;
}

bool png_write(const std::string &path, const Image &img, std::string &err)
{
    std::vector<uint8_t> o;
    if (!png_encode(img, o)) { err = "empty image"; return false; }
    FILE *f = fopen(path.c_str(), "wb");
    if (!f) { err = "cannot write " + path; return false; }
    bool ok = fwrite(o.data(), 1, o.size(), f) == o.size();
    fclose(f);
    if (!ok) err = "write failed: " + path;
    return ok;
}

bool png_decode(const uint8_t *d, size_t n, Image &img, std::string &err)
{
    static const uint8_t sig[8] = {0x89, 'P', 'N', 'G', 0x0D, 0x0A, 0x1A, 0x0A};
    if (n < 8 || memcmp(d, sig, 8)) { err = "not a PNG"; return false; }
    size_t pos = 8;
    uint32_t w = 0, h = 0;
    int depth = 0, ctype = -1, interlace = 0;
    std::vector<uint8_t> idat;
    uint8_t plte[768];
    int nplte = 0;
    uint8_t trns[256];
    int ntrns = 0;
    bool have_trns_rgb = false;
    uint16_t trns_v[3] = {0, 0, 0};
    memset(trns, 255, sizeof trns);
    bool seen_end = false;
    while (pos + 12 <= n && !seen_end) {
        uint32_t len = get32(d + pos);
        const uint8_t *type = d + pos + 4;
        if (pos + 12 + (size_t)len > n) { err = "truncated PNG"; return false; }
        const uint8_t *body = d + pos + 8;
        if (!memcmp(type, "IHDR", 4) && len >= 13) {
            w = get32(body); h = get32(body + 4);
            depth = body[8]; ctype = body[9]; interlace = body[12];
        } else if (!memcmp(type, "PLTE", 4)) {
            nplte = (int)(len / 3 < 256 ? len / 3 : 256);
            memcpy(plte, body, (size_t)nplte * 3);
        } else if (!memcmp(type, "tRNS", 4)) {
            if (ctype == 3) { ntrns = (int)(len < 256 ? len : 256); memcpy(trns, body, (size_t)ntrns); }
            else if ((ctype == 0 && len >= 2) || (ctype == 2 && len >= 6)) {
                have_trns_rgb = true;
                for (int k = 0; k < (ctype == 0 ? 1 : 3); k++) trns_v[k] = (uint16_t)(body[k * 2] << 8 | body[k * 2 + 1]);
            }
        } else if (!memcmp(type, "IDAT", 4)) idat.insert(idat.end(), body, body + len);
        else if (!memcmp(type, "IEND", 4)) seen_end = true;
        pos += 12 + (size_t)len;
    }
    if (!w || !h || ctype < 0) { err = "no PNG header"; return false; }
    if (w > 16384 || h > 16384) { err = "PNG too large"; return false; }
    if (interlace) { err = "interlaced PNG is not supported"; return false; }
    int chans = ctype == 0 ? 1 : ctype == 2 ? 3 : ctype == 3 ? 1 : ctype == 4 ? 2 : ctype == 6 ? 4 : 0;
    if (!chans) { err = "bad PNG colour type"; return false; }
    bool depth_ok = ctype == 3 || ctype == 0 ? (depth == 1 || depth == 2 || depth == 4 || depth == 8 || (ctype == 0 && depth == 16))
                                              : (depth == 8 || depth == 16);
    if (!depth_ok) { err = "unsupported PNG bit depth"; return false; }
    if (ctype == 3 && !nplte) { err = "palette PNG without PLTE"; return false; }
    size_t bpp_bits = (size_t)chans * depth, stride = (w * bpp_bits + 7) / 8, bpp = (bpp_bits + 7) / 8;
    std::vector<uint8_t> raw;
    if (!zlib_inflate(idat.data(), idat.size(), raw, err)) return false;
    if (raw.size() < (stride + 1) * h) { err = "PNG image data too short"; return false; }
    std::vector<uint8_t> cur(stride), pre(stride, 0);
    img.w = w; img.h = h;
    img.rgba.assign((size_t)w * h, 0);
    for (uint32_t y = 0; y < h; y++) {
        const uint8_t *row = raw.data() + (size_t)y * (stride + 1);
        int f = row[0];
        const uint8_t *src = row + 1;
        switch (f) {                    // the filter once a row, not once a byte
        case 0: memcpy(cur.data(), src, stride); break;
        case 1:
            for (size_t i = 0; i < bpp && i < stride; i++) cur[i] = src[i];
            for (size_t i = bpp; i < stride; i++) cur[i] = (uint8_t)(src[i] + cur[i - bpp]);
            break;
        case 2: for (size_t i = 0; i < stride; i++) cur[i] = (uint8_t)(src[i] + pre[i]); break;
        case 3:
            for (size_t i = 0; i < bpp && i < stride; i++) cur[i] = (uint8_t)(src[i] + (pre[i] >> 1));
            for (size_t i = bpp; i < stride; i++) cur[i] = (uint8_t)(src[i] + ((cur[i - bpp] + pre[i]) >> 1));
            break;
        case 4:
            for (size_t i = 0; i < stride; i++) {
                int a = i >= bpp ? cur[i - bpp] : 0, b = pre[i], c = i >= bpp ? pre[i - bpp] : 0;
                int p = a + b - c, pa = p > a ? p - a : a - p, pb = p > b ? p - b : b - p, pc = p > c ? p - c : c - p;
                cur[i] = (uint8_t)(src[i] + (pa <= pb && pa <= pc ? a : pb <= pc ? b : c));
            }
            break;
        default: err = "bad PNG row filter"; return false;
        }
        if (ctype == 6 && depth == 8) {         // RGBA bytes are the word's layout (R | G << 8 | B << 16 | A << 24, little endian)
            memcpy(&img.rgba[(size_t)y * w], cur.data(), (size_t)w * 4);
            pre.swap(cur);
            continue;
        }
        for (uint32_t x = 0; x < w; x++) {
            uint32_t r, g, b, a = 255;
            auto sample = [&](int k) -> uint32_t {      // channel k of pixel x scaled to 8 bits (depth 8 / 16)
                return depth == 8 ? cur[(size_t)x * chans + k] : cur[((size_t)x * chans + k) * 2];
            };
            auto raw16 = [&](int k) -> uint32_t {
                return depth == 8 ? cur[(size_t)x * chans + k] : (uint32_t)(cur[((size_t)x * chans + k) * 2] << 8 | cur[((size_t)x * chans + k) * 2 + 1]);
            };
            if (ctype == 3 || ctype == 0) {
                uint32_t v;
                if (depth == 8) v = cur[x];
                else if (depth == 16) v = 0;
                else {
                    size_t bit = (size_t)x * depth;
                    v = (cur[bit >> 3] >> (8 - depth - (bit & 7))) & ((1u << depth) - 1);
                }
                if (ctype == 3) {
                    if ((int)v >= nplte) v = 0;
                    r = plte[v * 3]; g = plte[v * 3 + 1]; b = plte[v * 3 + 2]; a = trns[v];
                } else {
                    uint32_t raw_v = depth == 16 ? raw16(0) : v;
                    r = g = b = depth == 16 ? sample(0) : depth == 8 ? v : v * 255 / ((1u << depth) - 1);
                    if (have_trns_rgb && raw_v == trns_v[0]) a = 0;
                }
            } else if (ctype == 2) {
                r = sample(0); g = sample(1); b = sample(2);
                if (have_trns_rgb && raw16(0) == trns_v[0] && raw16(1) == trns_v[1] && raw16(2) == trns_v[2]) a = 0;
            } else if (ctype == 4) { r = g = b = sample(0); a = sample(1); }
            else { r = sample(0); g = sample(1); b = sample(2); a = sample(3); }
            img.rgba[(size_t)y * w + x] = r | g << 8 | b << 16 | a << 24;
        }
        pre.swap(cur);
    }
    return true;
}

bool file_read(const std::string &path, std::vector<uint8_t> &d, std::string &err)
{
    d.clear();
    FILE *f = fopen(path.c_str(), "rb");
    if (!f) { err = "cannot open " + path; return false; }
    fseek(f, 0, SEEK_END);
    long sz = ftell(f);
    fseek(f, 0, SEEK_SET);
    if (sz > 0) {
        d.resize((size_t)sz);
        size_t got = fread(d.data(), 1, (size_t)sz, f);
        d.resize(got);
    }
    fclose(f);
    return true;
}

bool png_read(const std::string &path, Image &out, std::string &err)
{
    std::vector<uint8_t> d;
    if (!file_read(path, d, err)) return false;
    if (!png_decode(d.data(), d.size(), out, err)) { err = path + ": " + err; return false; }
    return true;
}

}  // namespace hd
