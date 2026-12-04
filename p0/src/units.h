// The units of the game C linked into the program (P1): the build writes their registry (m3/build.py, p0/build.py:
// units_reg.cpp, `pc_units`), which dispatch.cpp reads. One unit is one compile of the Saturn build: 1ST, an engine
// module, a PD module, a new overlay, an EFFECT.BIN block or a scene file (m3/tools/units.py).
#pragma once
#include <cstdint>

extern "C" {
struct PcDispEnt { uint32_t a; void *f; };     // a function by its Saturn address
// DATA_AT(): bytes over the unit's own image at `at`; gate (P8): 0, or the runtime switches' condition (pc_gate_holds)
// under which they are written (a switch's change to the file's data: class On load)
struct PcPatch { uint32_t at, n; const unsigned char *bytes; int32_t gate; };
// (P8) an ORIG() function under a switch: used for calls to its address only while its gate holds
struct PcGateEnt { uint32_t a; void *f; int32_t gate; };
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
    const PcGateEnt *gate; const int *gate_n;   // (P8) its gated ORIG() functions (none: 0)
};
extern const PcUnit pc_units[];
extern const int pc_units_n;
// (P6) the built image the program was made for ("": the original discs; m3/build.py --image) and where that image's
// 1ST has the functions the platform names by their ORIG() address (sorted {ORIG, image} pairs; none: the same)
extern const char pc_image_name[];
extern const unsigned pc_image_remap[][2];
extern const int pc_image_remap_n;
// addresses the image's own code names in place of others (sorted {named, where it is} pairs): S1's engine functions
// SF3X's port placed in cartridge RAM, which S1's scene files name, and where the image has them
extern const unsigned pc_image_alias[][2];
extern const int pc_image_alias_n;
// (P6) an overlay's data block the C names (units.py's block area, 0x1C000000 up): an install's banks give its bytes
// (cdfile.cpp `BLOCK` lines: the Campaign select's cs_block), copied there at the start
struct PcBlock { const char *name; uint32_t at; };
// (SG5) 1ST's C-defined variables the platform sets (m3/build.py DSYMS): name and address in the PC data region
struct PcDsym { const char *name; uint32_t at; };
extern const PcDsym pc_dsyms[];
extern const int pc_dsyms_n;
extern const unsigned pc_wc_caps[];          // (wcpc) the weapon colours tables' capacities the program was built with (tools/installer/wcdata.py), 0 entries without
extern const int pc_wc_caps_n;
extern const PcBlock pc_blocks[];
extern const int pc_blocks_n;
// (P8) the build's gates: whether gate g's condition on the runtime switches holds now (m3/build.py writes it from the
// transform's conditions; 0 always holds)
int pc_gate_holds(int g);
}
