// The units of the game C linked into the program (P1): the build writes their registry (m3/build.py, p0/build.py:
// units_reg.cpp, `pc_units`), which dispatch.cpp reads. One unit is one compile of the Saturn build: 1ST, an engine
// module, a PD module, a new overlay, an EFFECT.BIN block or a scene file (m3/tools/units.py).
#pragma once
#include <cstdint>

extern "C" {
struct PcDispEnt { uint32_t a; void *f; };     // a function by its Saturn address
struct PcPatch { uint32_t at, n; const unsigned char *bytes; };   // DATA_AT(): bytes over the unit's own image at `at`
struct PcUnit {
    const char *name, *kind, *disc;
    const char *file;                           // the disc file its code is resident from (0: none)
    uint32_t offset;                            // the code's place in that file (EFFECT.BIN's blocks: slot x 0x8000)
    uint32_t size, crc;                         // the original bytes the C stands for (from there): size, CRC-32 (0: unknown)
    uint32_t base;                              // its load address
    const PcDispEnt *disp; const int *disp_n;   // every ORIG() function, by address (resident with the file)
    const PcDispEnt *pcfn; const int *pcfn_n;   // functions with a PC address (no ORIG(); the C takes their address)
    const unsigned char *data; const unsigned *data_n; const unsigned *data_at;   // its C-defined data: bytes, where
    const PcPatch *patch; const int *patch_n;   // its DATA_AT() bytes, written over its file's when the file is loaded
};
extern const PcUnit pc_units[];
extern const int pc_units_n;
}
