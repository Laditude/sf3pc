# Saves

The Saturn's backup memory on the PC (P4/P5, 26 Nov 2026): the BIOS's backup library over a save folder, the save
container, and emulator backup images in and out. Code: `p0/src/saves.h` (the model), `saves.cpp` (devices, folder,
containers, dates), `bup.cpp` (the ten library calls), `bkimage.cpp` (images, `--import-saves`, `--export-saves`).

## The devices

The game (S3's X032: the file menus, the churches, battle saves) uses devices 0 and 1 and asks for device 2.

| Device | Size | Blocks | Block | On PC |
|---|---|---|---|---|
| 0 internal memory | 32 KB | 512 | 64 bytes | always |
| 1 cartridge (Sega's 4 Mbit Power Memory) | 512 KB | 1,024 | 512 bytes | on by default (`[saves] cartridge`, `--cartridge 0`); it sits beside the 4 MB RAM cartridge, which a Saturn's one slot can't hold together |
| 2 | none | | | Stat answers 1 |

Blocks 0 and 1 are the format's: block 0 holds "BackUpRam Format" over its whole length, block 1 is empty. A file's
first block starts with the head 0x80000000, its name (11 bytes), the language, its comment (10 bytes), its date and
its size (4 bytes each, big-endian): 34 bytes. Its list of further blocks follows (2 bytes each, a 0 after the last),
then its data; list and data run on through the listed blocks, each after a 4-byte head of 0. So a file of `size` data
bytes takes `1 + max(0, ceil((size + 36 - B) / (B - 6)))` blocks of B bytes. A delete clears the 4-byte head only.

## What the library answers (measured)

Every rule below was measured by running the BIOS's own library (copied by the BIOS into the game's buffer at
0x0609B4F0; a Beetle state after BUP_Init holds it) in SF3Sync's SH-2 interpreter over images of our own
(`tools/saves/bios_measure.py`, `bios_measure_cart.py`; Sega's manuals served as leads only; nothing of the BIOS is kept).
`p0/tests/bup_check.py` runs the PC's implementation over the same operations: 81 Stat answers, 65 results, 66
directory reads byte for byte, 66 device images (every file's blocks byte for byte, after writes of 29 sizes into each
device and a sequence of writes, deletes, overwrites, reads and verifies), 8,331 unpacked and 8,354 packed dates: all
equal.

| Call | Answer |
|---|---|
| BUP_Init(lib, work, config) | the function table at `work` (its first word `lib`), `*0x06000354 = work`; config {unit 1, 1 partition} internal, {2, 1} the cartridge |
| SelPart(dev, part) | 0, for every device and partition (even an absent device) |
| Format(dev) | every file gone, 0; no device: 1 |
| Stat(dev, size, st) | 0 and {total size, total blocks (all, the format's two included), block size, free size, free blocks, files of `size` that fit}; free size is the largest file the free blocks hold: `(B - 36) + (free - 1)(B - 6)`; files that fit: `free / blocks(size)`; free blocks count the blocks the files' lists actually use (an image a converter wrote with too long a list keeps them used); no device: 1, `st` untouched |
| Write(dev, dir, data, mode) | mode 0 writes over a file of the same name (its blocks freed first), any other mode answers 6 when the name exists; no room: 4; the blocks: the lowest free ones, in order (so a file can be split over holes); the name is cut to 11 characters, the comment to 10 |
| Read / Delete / Verify(dev, name, ...) | the name exact (a prefix doesn't do); not found: 5; Verify: 7 when the data differ |
| Dir(dev, name, room, tb) | the files whose names start with `name`, in the order of their first blocks; 34 bytes written per 36-byte entry (the last two left as they were): name 12, comment 11, language, date, size, blocks (by the size, not the list); the count, negated when more files match than `room`; no device: 0 |
| GetDate(packed, tb) | 6 bytes {year - 1980, month, day, hour, minute, weekday}; packed = minutes since 1980-01-01; every 4th year a leap year (2100 too); the year a byte; two quirks: day 366 of a 4-year cycle (1 January after a leap year) reads as 32 December (X032 corrects it), and the weekday is one less from day 43,890 (1 March 2100) on |
| SetDate(tb) | the fields summed as they are (day 0, hour 24, minute 60 carry over); a month past 12 gives the year's start; month 0 adds 5,930 days |

The calls cost no counted time. The SMPC's clock (the dates the game stamps on a save) runs from a start time plus the
counted clock: play starts it at the local time, headless runs at 2026-11-22 12:00 (`--rtc` sets either), so a headless
run repeats exactly.

## The save folder

`[saves] folder` in `sf3pc.ini` (a relative folder is the ini's folder's, as `[run] opts` is, not the working folder's: since
10 Dec 2026, branch `sreset`, so a moved portable install keeps a folder written relative), `--saves DIR` (as given), else (a
portable install: `portable.txt` beside the program, docs/INSTALL.md) the `saves\` folder beside the program, else SDL's
per-user preference path + `saves`:
`%APPDATA%\SF3Sync\SF3PC\saves\` on Windows. Inside: `internal/` and `cartridge/`, one container per file, named by
the Saturn file name (`SFORCE33_01.sf3sav`; characters outside A-Z, 0-9, `_` and `-` as `%XX`). A deleted save moves
to `deleted/<device>/NAME.<date-time>.sf3sav`. A write goes to a new file first, then replaces the old one. The folder
is read again at every BUP_Init (each time the game opens its file menus); a container that doesn't fit its device or
repeats a name is left out with a message.

## The container (format 1)

All numbers little-endian.

| Offset | Size | |
|---|---|---|
| 0 | 8 | "SF3PCSAV" |
| 8 | 2 | format (1) |
| 10 | 2 | header size H: where the save's bytes start (a multiple of 16) |
| 12 | 4 | the save's size N |
| 16 | 4 | CRC-32 of the save's bytes (a mismatch is reported; the file loads as it is and the game's own sum decides) |
| 20 | 1 | the device it was written on (0, 1) |
| 21 | 1 | language (the directory entry's) |
| 22 | 2 | K: block numbers stored |
| 24 | 12 | the Saturn file name (11 bytes, NUL-padded) |
| 36 | 11 | comment (10 bytes, then 0) |
| 47 | 1 | 0 |
| 48 | 4 | date (the BIOS's packed date) |
| 52 | 4 | R: the mod record's size |
| 56 | 8 | 0 |
| 64 | R | the mod record (UTF-8 JSON) |
| 64 + R | 2K | its blocks on the device (u16): the first, then its list. They keep the directory's order and free space as the Saturn would have them; a device of another size, or blocks taken, places it anew |
| H | N | the save's bytes exactly as the Saturn's backup memory holds them (BUP_Read's) |

The mod record ([MOD_SYSTEM.md](MOD_SYSTEM.md) "Saves"):
`{"format": 1, "runtime": "sf3pc <git describe>", "sf3sync": "<commit>", "profile": "Base", "mods": []}`, and
`"imported": "<image file name>"` on an import. P8 adds each save-affecting mod (id, version, hash, New-game switch
values) to `mods` and the loading rules for missing mods (the owner's Q18 rule); a reader ignores keys it doesn't
know. A format above 1 is refused with a message.

### The wide key (a save's PC-only unit state)

The wide ids (WIDE_IDS.md) keep part of a unit's data outside the 0xB0 record, in sidecar planes of the extension region (the
spells' high bytes, later the classes' and the items'). A save carries it in the mod record, so the container stays format 1
and a reader that doesn't know the key ignores it:

`"wide": {"spells_unit": "<base64 of 240 bytes>", "classes_unit": "<base64 of 60 bytes>"}`

One entry per kind (`savewide.cpp`'s table, one line a kind: name, the plane's address, bytes per unit); the bytes are the
plane's elements of the save's 60 characters. The planes are indexed by the record's address, (record - 0x0602BAA0) / 0xB0,
so character c (x002.c CHAR_REC(c) = 0x06033BE0 + 0xB0 c) is index 188 + c: spells_unit = plane 0 of the spells' window
0x23100000, elements (188 + c) x 4 + slot (752-991: the high byte of a spell id); classes_unit = plane 0 of the classes' window
0x23200000, bytes 188-247 (the high byte of the record's +0x78 class; wide ids phase 9). Monsters (indices 128-187) are
refilled at each battle's set-up and are not kept. A kind whose bytes are all 0 is left out, and the whole `wide` key when every
kind is, so a save of a game with no wide data is byte for byte the container written before (the check below). No key: the
elements load as 0.

How it is kept (`p0/src/savewide.cpp`; the game side is `pc_save_out` / `pc_save_in` of `wide_ids.h`, called by X002's
`x002_save` and `x002_load`):
- `pc_save_out(buf)`, once the file's data is in buf, takes the live elements and remembers them against buf.
- `BUP_Write(data, n)` attaches the snapshot of the latest `pc_save_out` whose buf lies inside `data .. data + n` (buf may lie
  inside the data area, not at its start), or, for a file the game read and wrote back unchanged (a copy), the snapshot of that
  read, whichever is newer. A write with neither stores the plain default record.
- `BUP_Read(data)` only remembers the file's snapshot against `data .. data + size` (the newer read of an overlapping range
  replaces it). It touches no plane: a listing, which never reaches `x002_load`, leaves the live planes alone.
- `pc_save_in(buf)` (the end of `x002_load`: Continue, the room's Load, the Synchronology's) writes the elements of the latest
  read whose range contains buf. A file with no key (a Saturn save, an import, a container from before), or a buf no read
  filled, gives zeros: the previous game's values don't survive.

A key that isn't 240 bytes of base64 is reported and read as zeros. `SF3PC_SAVEWIDE_LOG=1` (test only, off by default) prints one
line a call on stderr (`sf3pc: savewide: ...`). `tools/saves/savewide_check.py` runs the checks through the game's own menus (PC_NATIVE.md section 24).

## Emulator images

`sf3pc64 --import-saves FILE [--import-saves FILE ...] [--to internal|cartridge] [--replace]`,
`sf3pc64 --list-saves FILE`, `sf3pc64 --export-saves FILE --format F [--from internal|cartridge]` (with `--saves DIR`
for another folder). The kind of an image is read from its content, not its name:

| Layout | Seen as | `--format` |
|---|---|---|
| raw, 64-byte blocks, 32 KB | Mednafen / Beetle `.bkr` (internal memory) | `bkr` |
| raw, 64-byte blocks, 512 KB | "expanded" internal memory | `bkr-expanded` |
| raw, 512-byte blocks, 512 KB | Mednafen / Beetle `.bcr` (cartridge) | `bcr` |
| byte-interleaved (the memory on the odd bytes, the even ones 0xFF), 64 KB | internal memory dumps (`InternalBackupRAM*.bin`) | `internal-interleaved` |
| byte-interleaved, 1 MB | SSF's `ExternalBackupRAM.bin` (cartridge) | `cart-interleaved` |

The block size is the header's length (block 0 is all header). An import goes to the device of the image's kind
(`--to` another); a name already there is kept unless `--replace`; a file that doesn't fit is reported. Files keep
their blocks where the device has the image's geometry, so an export gives the same image back: the players' 51
images (S1, S2 and S3 saves; 593 files) all read, and every file's blocks render again byte for byte; an import and
export round trip changes only free blocks (a deleted file's leftovers become zeros). Exports place files at their
own blocks where those suit the format's geometry, the rest as the BIOS would (first-fit); a file that doesn't fit is
left out and named.

Found in the players' files: converters had written some lists one block too short (the data runs on into the next
block: the BIOS reads such a save as broken; the import reads on and says so) or too long (kept: the blocks stay used,
as the BIOS counts them), and one cartridge image has 8 bytes of its header overwritten (read anyway, said so).

## PC saves (whole-game saves; the Escape menu's Save and Load, 13 Dec 2026)

A PC save holds the whole running game, at any moment, mid-battle and in combat scenes included: the Saturn's memory,
every part of the platform that keeps game state outside it, and the game thread's native stack. They are files in the
save folder's `pc\` (`pc_YYYYMMDD_HHMMSS.sf3pcsav`), as many as wanted; one erased from the menu moves to `pc\deleted\`.
The game's own saves (above) are unchanged and listed beside them.

- **Where it is made.** At the game's safe point: a function entry or loop of the game's C (`sched.cpp` pc_enter /
  pc_tick) outside interrupt handlers, kept SH-2 code and the slave. A pause (the menu) holds the game thread there
  (`runtime/app/video_latch.cpp`); if none comes within a frame the pause holds at the V-blank as before and the menu says
  saving must wait.
- **Fixed addresses.** Every Saturn range and the game thread's stack sit at fixed addresses (`m3/src/memmap.cpp`, base
  0x00003A0000000000, 1 GB) and the 64-bit program is linked without ASLR (`p0/targets.py`), so the stack's return
  addresses and pointers mean the same in the next run.
- **The file** (`p0/src/snapshot.cpp`): a head (magic `SF3PCSV1`, version, the build's hash, the layout, the line the menu
  shows: leader, level, place, battle and turn, play time, when), then the payload: memory ranges (zero pages left out),
  each part's state by name (`snap_parts`: one function each that both writes and reads), the stack. Packed, CRC-32
  checked. A load checks every section before it changes anything.
- **Another build's save** stays listed and says it can't be loaded (the owner's SL3 A); the game's newest save is named.
- **Test switch** `SF3PC_SNAP_TEST`: `mem:N:K` (a save in memory at frame N, frames N+1..N+K hashed, the save loaded, the
  same frames compared), `save:N:K:FILE` and `load:M:FILE` (across two runs).
- Not built: loading the game's own saves from the menu (they load with Continue on the title screen; question SL5).
