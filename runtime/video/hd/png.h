// A minimal PNG reader and writer (the project has no zlib to link: this is its own inflate and a small deflate).
// Used for the HD texture pack (docs/SGL_PATH.md section 9.7) and the texture dump.
//   Write: 8-bit RGBA, filter 0 per row, zlib stream of fixed-Huffman blocks with a small LZ77 (or stored blocks).
//   Read:  non-interlaced; colour types 0 (grey), 2 (RGB), 3 (palette, with tRNS), 4, 6; bit depths 1, 2, 4, 8 (palette and
//          grey), 8 and 16 (the high byte is kept); all five row filters; dynamic, fixed and stored blocks. Chunk CRCs
//          are not checked. Anything else is refused with a reason.
#pragma once
#include <cstdint>
#include <string>
#include <vector>

namespace hd {

struct Image {
    uint32_t w = 0, h = 0;
    std::vector<uint32_t> rgba;     // R | G << 8 | B << 16 | A << 24 (as texkey.h's Decoded)
};

bool png_encode(const Image &img, std::vector<uint8_t> &out);
bool png_write(const std::string &path, const Image &img, std::string &err);
bool png_decode(const uint8_t *data, size_t n, Image &out, std::string &err);
bool png_read(const std::string &path, Image &out, std::string &err);
bool file_read(const std::string &path, std::vector<uint8_t> &out, std::string &err);   // a whole file

// the zlib stream pieces (exposed for tests)
bool zlib_inflate(const uint8_t *in, size_t n, std::vector<uint8_t> &out, std::string &err);
void zlib_deflate(const uint8_t *in, size_t n, std::vector<uint8_t> &out);
uint32_t crc32_of(const uint8_t *p, size_t n, uint32_t crc = 0);

}  // namespace hd
