// Saves over files (ARCHITECTURE "Saves", P4/P5): the Saturn's backup devices as the backup library sees them, each
// save a file in the save folder, and emulator backup images in and out.
//
// The devices are the Saturn's (measured: Beetle's BIOS library run over our own images, and the players' images):
//   internal memory  32 KB:  512 blocks of 64 bytes;
//   cartridge        4 Mbit: 1,024 blocks of 512 bytes (a Power Memory; on PC beside the 4 MB RAM cartridge).
// Blocks 0 and 1 are the format's ("BackUpRam Format" over block 0). A file takes its first block (a 4-byte head
// 0x80000000, the name in 11 bytes, the language, the comment in 10, the date, the size: 34 bytes), then its list of
// further blocks (2 bytes each, a 0 after the last) and its data, both running on through the listed blocks after
// their 4-byte head (0). Its blocks: the fewest that hold the head, the list and the data (saves.cpp blocks_for).
// Free space and the directory's order come from where the files sit, so each file keeps its blocks (an imported
// image's, or the ones the BIOS's first-fit would give it here).
//
// The save folder (sf3pc.ini [saves] folder, --saves): internal/ and cartridge/, one container per file
// (NAME.sf3sav, docs/SAVES.md: a small header with the mod record, then the save's bytes as the Saturn holds them).
// Deleted saves move to deleted/<device>/.
#pragma once
#include "sat.h"
#include <string>
#include <vector>

namespace saves {

enum { DEV_INTERNAL = 0, DEV_CART = 1, NDEV = 2 };

struct Geometry { u32 block, blocks; const char *name; };
extern const Geometry GEO[NDEV];                    // the devices: internal {64, 512}, cartridge {512, 1024}

u32 blocks_for(u32 size, u32 block);                // blocks a file of `size` data bytes takes, its first one counted
u32 max_size(u32 free_blocks, u32 block);           // the largest file that fits in so many free blocks (0: none)

struct File {
    char name[12] = {};             // 11 characters, NUL-padded
    u8 comment[11] = {};            // 10 bytes, the 11th 0 (the BIOS stores 10)
    u8 lang = 0;
    u32 date = 0;                   // minutes since 1980-01-01 00:00 (the BIOS's packed date)
    std::vector<u8> data;           // the save's bytes as the Saturn's memory holds them
    std::vector<u16> blocks;        // where it sits on its device: its first block, then its list
    std::string record;             // the container's mod record (JSON), kept as read
    std::string path;               // its container (empty: not written yet)
};

struct Device {
    bool present = false;
    Geometry g{};
    std::vector<File> files;        // in the order of their first blocks (the directory's)
    std::vector<u8> used;           // per block: in use
    u32 free_blocks(void) const;
    bool place(File &f, bool keep);  // blocks for f: its own if keep and they are free and valid, else first-fit
    void release(const File &f);
    File *find(const char *name11);  // exact name (11 characters compared)
    void sort(void);
};

// the store (one per process)
void set_folder(const std::string &utf8);           // the save folder (created when first written)
void set_folder_resolver(std::string (*fn)(void));  // the default folder, asked for when saves are first used
const std::string &folder(void);
void set_cartridge(bool on);                        // the cartridge device present (default on)
void set_build_info(const char *runtime, const char *sf3sync);
bool load(std::string &log);                        // the folder's containers into the devices (both); false: none
Device &dev(int d);
bool commit_write(int d, File &f, std::string &err);   // f's container written (atomically: a new file, then renamed)
bool commit_delete(int d, const File &f, std::string &err);  // its container moved to deleted/
std::string default_record(void);                   // the mod record for a new save (runtime, SF3Sync commit, profile)

// containers (docs/SAVES.md)
bool container_write(const std::string &path, const File &f, int d, std::string &err);
bool container_read(const std::string &path, File &f, int *d, std::string &err);
std::string file_name_for(const char *name11);      // NAME.sf3sav (characters outside A-Z 0-9 _ - as %XX)

// emulator backup images (bkimage.cpp)
struct Image {
    u32 block = 0, blocks = 0;
    bool interleaved = false;                        // the data on the odd bytes
    std::vector<File> files;                         // with their blocks in the image
    std::vector<std::string> notes;                  // what was odd about it (a short list, a file cut off ...)
    std::string kind;                                // a description ("Mednafen/Beetle .bkr (internal, 32 KB)" ...)
};
bool image_read(const std::string &path, Image &im, std::string &err);
// (21 Dec 2026) a unified save's Synchronology campaign block into the PC's layout (to_pc) or a Saturn one (bkimage.cpp):
// true when rewritten, `what` saying how; the save's size word and sum follow
bool campaign_convert(std::vector<u8> &data, bool to_pc, std::string &what);
bool image_write(const std::string &path, const std::string &format, const std::vector<File> &files,
                 std::vector<std::string> &skipped, std::string &err);
bool format_geometry(const std::string &format, u32 *block, u32 *blocks, bool *interleaved, int *device);
int import_images(const std::vector<std::string> &paths, int to, bool replace, bool list_only);   // --import-saves
int export_image(const std::string &path, const std::string &format, int from);                 // --export-saves

// the BIOS's packed date (measured, saves.cpp): minutes since 1980 <-> {year - 1980, month, day, hour, minute, weekday}
void date_unpack(u32 packed, u8 out[6]);
u32 date_pack(const u8 in[6]);

// the backup library's calls on the devices (bup.cpp moves their arguments between them and the Saturn's memory);
// results as the BIOS's: 0 done, 1 no such device, 4 no room, 5 not found, 6 found (and not to be written over),
// 7 differs. Writes and deletes go to the save folder at once
enum { BUP_OK = 0, BUP_NON = 1, BUP_UNFORMAT = 2, BUP_WRITE_PROTECT = 3, BUP_NOT_ENOUGH_MEMORY = 4,
       BUP_NOT_FOUND = 5, BUP_FOUND = 6, BUP_NO_MATCH = 7 };
bool present(int d);
s32 op_stat(int d, u32 size, u32 out[6]);           // total size, total blocks, block size, free size, free blocks,
                                                    // files of `size` that fit
s32 op_write(int d, File &f, u8 mode);              // mode 0: over a file of the same name; else BUP_FOUND
s32 op_delete(int d, const char *name11);
const File *op_find(int d, const char *name11);     // exact name; null: none (or no device)
s32 op_dir(int d, const char *prefix, u32 room, std::vector<u8> &entries,    // 34 bytes an entry; count, or -count
           bool (*hidden)(int d, const File &f) = nullptr);                 // when more files match than `room`; files
                                                    // `hidden` answers true for are left out (SL6, gamecopy.cpp's restart)
s32 op_format(int d);
void dir_entry(const File &f, u32 block, u8 out[34]);
std::vector<u8> render(const std::vector<File> &files, u32 block, u32 blocks);   // a device's image (raw), the files
                                                    // at their blocks (which must suit the geometry)

// files on disk (UTF-8 names)
FILE *ufopen(const std::string &utf8, const char *mode);
std::vector<u8> read_all(const std::string &utf8, bool *ok);

} // namespace saves
