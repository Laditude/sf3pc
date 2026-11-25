// A minimal PNG writer (8-bit RGB, stored deflate blocks): for the replay tool's frames and diff pictures.
#pragma once
#include <cstdint>
#include <vector>

namespace vdpref {
bool write_png(const char *path, int w, int h, const uint8_t *rgb);
}
