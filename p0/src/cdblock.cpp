// The CD block (P1; ARCHITECTURE "CD and files"): the Saturn's CD subsystem as the game's CD access library (1ST's
// CDC, 1st_cd.c) sees it, so GFS's and the CDC's own C run on PC over the player's disc image (cdfile.cpp).
//
// Written from the CD block's documented interface (Sega's manuals: the host registers, the command set, the buffer,
// filters and partitions, the file system commands); nothing taken from an emulator.
//
// - Registers (16-bit, 0x25890000 + n): HIRQ 0x08 (flags: the host only clears bits, by writing 0s), HIRQ mask 0x0C,
//   command/response words CR1-CR4 at 0x18, 0x1C, 0x20, 0x24. The host writes CR1..CR4; the write of CR4 issues the
//   command. The data-transfer port (0x25818000, also 0x25898000) gives a set-up transfer's data, 16 or 32 bits a read.
// - Commands run at once: the response is in CR1-CR4 and "command may be issued" (CMOK) set when the host next looks.
//   An operation's end flag (ESEL selectors, EHST host transfers, ECPY copies, EFLS file system) is set when it ends,
//   which here is at once. With no command pending the response words carry a periodic status report (status | 0x20)
//   from the next V-blank on.
// - The drive: while it plays a data range, every sector goes through the filter the drive is connected to (FAD
//   range, file and channel, submode and coding conditions; the false output to another filter or nowhere) into a
//   buffer partition, as long as the buffer has room; then it waits (BFUL) and reads on when the host frees sectors;
//   at the range's end PEND and the drive pauses. An audio range plays in time (75 sectors a second) with no sectors
//   stored. Data sectors come at once by default; `--cd-speed N` (cd_speed_set) gives N x 75 sectors a second (the
//   Saturn's drive is 2) for parity runs. No seek time is modelled.
// - The buffer: 2,048 sectors when the drive reads at once, the Saturn's 200 with a speed (`--cd-buffer N` sets it).
//   Why (M2, 26 Nov 2026): GFS reads ahead into the buffer for every open file, and 1ST's loader stops when the buffer
//   is full and only a new request starts it again (SF3Sync BUGS_AND_FIXES "S1 battle 1: Dantares's attack never
//   loads", OPT_FIX_CD_STALL). On the Saturn the read-ahead is held down by the drive's speed; a drive that reads at
//   once into 200 sectors let X007's preload of the combat stage (file 822: 142 sectors) fill the buffer before
//   X014's model reads came (23 + 35 more sectors), and S3's first battle hung in a combat scene's model load. A larger
//   buffer keeps the reads at once (the PC's) without that stall; the game sees the size through command 0x50.
// - While the disc turns the subcode Q is read 75 times a second: SCDQ (GFS's start-up waits for it).
// - The file system: the root directory's files by id (as the disc's own order, "." 0 and ".." 1), 254 at a time
//   (the scope), their information (FAD, size, unit and gap size, file number, attribute: 12 bytes each), Read File.
// - Every transfer out of the buffer is followed: which file's bytes (by id and place, from the sectors' FADs) the
//   port gave; a DMA that reads the port reports where they went (cd_dma_landed), so dispatch.cpp's residency by file
//   id sees the game's own loads.
//
// The BIOS isn't run: the CD block starts as the BIOS leaves it after the disc check (the disc authenticated, the
// drive paused at the start of the data track, 2048-byte sectors, every filter and partition reset).
#include "plat.h"
#include "snapshot.h"
#include "sat.h"
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <deque>
#include <string>
#include <vector>

bool disc_read_raw(u32 lba, u8 *out);
int disc_track_count(void);
bool disc_track(int i, int *number, bool *audio, u32 *lba);
u32 disc_leadout(void);
int disc_read(u32 lba, u32 count, u8 *out);
bool disc_root(u32 *lba, u32 *size);
int disc_file_at(u32 lba, u32 *sector_in_file);
void residency_load(int id, u32 pos, u32 to, u32 n);    // dispatch.cpp
void code_written(u32 a, u32 n);                         // slave.cpp

namespace {

enum : u16 {
    CMOK = 0x0001, DRDY = 0x0002, CSCT = 0x0004, BFUL = 0x0008, PEND = 0x0010, DCHG = 0x0020, ESEL = 0x0040,
    EHST = 0x0080, ECPY = 0x0100, EFLS = 0x0200, SCDQ = 0x0400, MPED = 0x0800,
};
enum : u8 { ST_BUSY = 0, ST_PAUSE = 1, ST_STANDBY = 2, ST_PLAY = 3, ST_SEEK = 4, ST_OPEN = 6, ST_NODISC = 7,
            ST_ERROR = 9, ST_PERI = 0x20, ST_TRNS = 0x40, ST_WAIT = 0x80, ST_REJECT = 0xFF };
// The Saturn drive's buffering before a film stream's first picture, in V-blanks: the drive's seek and its fill of the
// buffer the film player waits for. Measured on the ending's seven clips (P5 media, Beetle against the PC): a clip's
// start to the next clip's start is 72 frames on Beetle and 38 where the drive reads at once; the difference is the
// delay. Only with the drive at once (--cd-speed models the time itself) and only for a stream that opens in a .CPK file.
const int FILM_DELAY_FRAMES = 34;
const int NSLOT_SATURN = 200, NSLOT_PC = 2048, NPART = 24, NFILT = 24, SCOPE = 254;
int NSLOT = NSLOT_PC;                                   // the buffer's sectors (cd_init: cd_buffer_set or the speed's)
const u32 CYC_SECTOR_1X = 357948;                       // 26.8466 MHz / 75 sectors a second
const u32 CYC_FRAME = 263 * 1707;                       // a V-blank to the next (sched.cpp: 263 lines of 1,707 cycles)

struct Sector { u32 fad; u16 len; u8 fn, cn, sm, ci; u8 data[2352]; };
struct Filter { u32 fad, range; u8 mode, fn, cn, smmask, smval, cimask, cival; u8 tcon, fcon; };

struct Cd {
    u16 hirq, hmask, cr[4], in[4];
    bool resp_pending;                                   // a command's response not yet replaced by a periodic one
    u8 status;
    u32 fad;                                             // the pickup's place
    bool playing, audio;
    u32 play_end;                                        // the play range's end (exclusive)
    u32 last_end;                                        // the end of the last range played
    bool in_film;                                        // the range being played starts in a film file
    u32 film_active;                                     // the V-blank a film range was last played or read
    u8 repeat;
    int file_read;                                       // the file Read File reads (-1: none)
    u64 audio_cyc, subq_cyc, data_cyc;
    u64 film_delay;                                      // cycles before a film stream's first sector (the drive's buffering)
    u8 dev_filter;                                       // the drive's output (0xFF: none)
    u8 last_part;
    Filter filt[NFILT];
    std::deque<int> part[NPART];
    std::vector<Sector> slot;
    std::vector<int> free_slots;
    int get_len, put_len;                                // sector lengths for the host (bytes)
    // the transfer the data port gives
    enum { X_NONE, X_DATA, X_SECTORS } xkind;
    std::vector<u8> xdata;                               // X_DATA (TOC, file information ...)
    u32 xpos;                                            // bytes given
    int xpart; std::vector<int> xsect; bool xdelete;     // X_SECTORS: the sectors (slot numbers) in order, delete at end
    u32 xwords_done;                                     // words of the last ended transfer
    u32 x_origin_file_pos; int x_origin_file;            // where the port's last read bytes came from
    // file system
    u32 scope_first;                                     // the first file id of the scope
    u64 sectors_read, cmds, port_bytes, dma_bytes;
};
Cd g;
u32 g_cmd_count[256];
int g_cd_speed = 0;                                      // data sectors: x 75 a second (0: at once)
int g_film_delay_frames = FILM_DELAY_FRAMES;             // a film stream's start delay (--film-delay N; 0: none)
u64 g_film_starts;
int g_cd_buffer = 0;                                     // the buffer's sectors (0: 200 with a speed, 2048 at once)

u32 fad_of(u32 lba) { return lba + 150; }

void set_flags(u16 f) { g.hirq |= f; }

// the status report: status, flags and repeat count; control/address, track; index, FAD high; FAD low
void report(u8 st)
{
    int tn = 1; bool audio = false;
    for (int i = 0; i < disc_track_count(); i++) {
        int num; bool a; u32 lba;
        if (disc_track(i, &num, &a, &lba) && g.fad >= fad_of(lba)) { tn = num; audio = a; }
    }
    g.cr[0] = (u16)(st << 8 | (g.repeat & 15));
    g.cr[1] = (u16)((audio ? 0x01 : 0x41) << 8 | tn);
    g.cr[2] = (u16)(1 << 8 | (g.fad >> 16 & 0xFF));
    g.cr[3] = (u16)(g.fad & 0xFFFF);
}

u8 cur_status(void)
{
    u8 st = g.playing ? ST_PLAY : g.status;
    if (g.xkind != Cd::X_NONE) st |= ST_TRNS;
    return st;
}

void resp_status(void) { report(cur_status()); }

int alloc_slot(void)
{
    if (g.free_slots.empty()) return -1;
    int s = g.free_slots.back();
    g.free_slots.pop_back();
    return s;
}
void free_slot(int s) { g.free_slots.push_back(s); }

void reset_selectors(void)
{
    for (int i = 0; i < NFILT; i++) {
        g.filt[i] = Filter{0, 0, 0, 0, 0, 0, 0, 0, 0, (u8)i, 0xFF};
    }
    for (int i = 0; i < NPART; i++) {
        for (int s : g.part[i]) free_slot(s);
        g.part[i].clear();
    }
    g.dev_filter = 0xFF;
}

// a sector through the filters from f: the partition it ends in, or -1 (discarded)
int filter_route(u8 f, const Sector &s)
{
    for (int hops = 0; hops < NFILT && f < NFILT; hops++) {
        const Filter &x = g.filt[f];
        bool ok = true;
        if (x.mode & 0x40) ok = ok && s.fad >= x.fad && s.fad < x.fad + x.range;
        bool sub = true;
        if (x.mode & 0x01) sub = sub && s.fn == x.fn;
        if (x.mode & 0x02) sub = sub && s.cn == x.cn;
        if (x.mode & 0x04) sub = sub && (s.sm & x.smmask) == x.smval;
        if (x.mode & 0x08) sub = sub && (s.ci & x.cimask) == x.cival;
        if (x.mode & 0x10) sub = !sub;
        ok = ok && sub;
        if (ok) return x.tcon < NPART ? x.tcon : -1;
        f = x.fcon;
    }
    return -1;
}

// the drive's work: data sectors into the buffer while there is room (at once), an audio range in time
void drive(u64 cycles)
{
    if (!g.playing) return;
    if (g.audio) {
        g.audio_cyc += cycles;
        while (g.audio_cyc >= CYC_SECTOR_1X && g.fad < g.play_end) { g.audio_cyc -= CYC_SECTOR_1X; g.fad++; }
    } else {
        u64 per = g_cd_speed ? CYC_SECTOR_1X / g_cd_speed : 0;
        if (g.film_delay) {                                    // a film stream's start: the Saturn drive's buffering
            u64 d = cycles < g.film_delay ? cycles : g.film_delay;
            g.film_delay -= d;
            cycles -= d;
            if (g.film_delay) return;
        }
        g.data_cyc += cycles;
        while (g.fad < g.play_end) {
            if (g.data_cyc < per) return;                      // the next sector isn't under the head yet
            if (g.free_slots.empty()) {                         // waits for room; no time saved up meanwhile
                if (g.data_cyc > per) g.data_cyc = per;
                set_flags(BFUL);
                return;
            }
            g.data_cyc -= per;
            if (g.dev_filter >= NFILT) { g.fad++; continue; }
            Sector tmp;
            u8 raw[2352];
            if (!disc_read_raw(g.fad - 150, raw)) { g.fad = g.play_end; break; }
            tmp.fad = g.fad;
            bool mode2 = raw[15] == 2;
            tmp.fn = mode2 ? raw[16] : 0; tmp.cn = mode2 ? raw[17] : 0;
            tmp.sm = mode2 ? raw[18] : 0; tmp.ci = mode2 ? raw[19] : 0;
            int p = filter_route(g.dev_filter, tmp);
            g.fad++;
            g.sectors_read++;
            if (g.in_film) g.film_active = g_frames;
            if (p < 0) continue;
            int s = alloc_slot();
            Sector &d = g.slot[s];
            d = tmp;
            memcpy(d.data, raw, 2352);
            d.len = (u16)g.get_len;
            g.part[p].push_back(s);
            g.last_part = (u8)p;
            set_flags(CSCT);
        }
    }
    if (g.fad >= g.play_end) {
        if (g.repeat && g.repeat != 0xF) { /* repeats: not used by the game (reported if they are) */ }
        g.playing = false;
        g.status = ST_PAUSE;
        set_flags(PEND);
        if (g.file_read >= 0) { set_flags(EFLS); g.file_read = -1; }
    }
}

// a sector's bytes for the host at the get length: 2048 user data (mode 1 at +16, mode 2 form 1 at +24), or the
// raw lengths (2336: from the subheader, 2340: from the header, 2352: whole)
const u8 *sector_bytes(const Sector &s, u32 *n)
{
    *n = (u32)g.get_len;
    switch (g.get_len) {
    case 2352: return s.data;
    case 2340: return s.data + 12;
    case 2336: return s.data + 16;
    default: return s.data + (s.data[15] == 2 ? 24 : 16);
    }
}

void transfer_end(void)
{
    if (g.xkind == Cd::X_SECTORS) {
        if (g.xdelete) {
            std::deque<int> &q = g.part[g.xpart];
            for (int s : g.xsect)       // (13 Dec 2026, review) freed only if still in the partition: one a command emptied
                for (size_t i = 0; i < q.size(); i++)     // meanwhile (0x48, 0x62) was freed there, and twice on the free list
                    if (q[i] == s) { q.erase(q.begin() + i); free_slot(s); break; }     // two sectors would share its slot
        }
    }
    g.xwords_done = g.xpos / 2;
    g.xkind = Cd::X_NONE;
    g.xdata.clear(); g.xsect.clear(); g.xpos = 0;
    g.hirq &= ~DRDY;
}

void start_data(std::vector<u8> &&d)
{
    if (g.xkind != Cd::X_NONE) transfer_end();
    g.xkind = Cd::X_DATA;
    g.xdata = std::move(d);
    g.xpos = 0;
    set_flags(DRDY);
}

// the sectors [pos, pos + n) of partition p (pos 0xFFFF: the last; n 0xFFFF: to the end)
bool pick(int p, u32 pos, u32 n, std::vector<int> &out)
{
    if (p >= NPART) return false;
    std::deque<int> &q = g.part[p];
    if (pos == 0xFFFF) pos = q.empty() ? 0 : (u32)q.size() - 1;
    if (n == 0xFFFF) n = (u32)q.size() > pos ? (u32)q.size() - pos : 0;
    if (pos + n > q.size()) return false;
    out.assign(q.begin() + pos, q.begin() + pos + n);
    return true;
}

// ---- the file system ----
// The current directory, its file ids as GFS counts them ("." 0, ".." 1): the root at the start; Change Directory (0x70)
// to a directory's id reads that directory's records (P6: a scenario bank's directory, an install's banks or a built
// image with subdirectories; its ".." leads back), 0xFFFFFF the root again. The ids the residency checks use are the
// disc layer's own (cdfile.cpp), whatever the current directory.
struct CdEnt { u32 lba, size; u8 flags; };
std::vector<CdEnt> g_cdir;
void cd_dir_load(u32 lba, u32 size)
{
    std::vector<u8> d((size + 2047) & ~2047u);
    g_cdir.clear();
    if (d.empty() || disc_read(lba, (u32)d.size() / 2048, d.data()) != (int)(d.size() / 2048)) return;
    for (u32 o = 0; o < d.size();) {
        u32 len = d[o];
        if (!len) { o = (o / 2048 + 1) * 2048; continue; }
        g_cdir.push_back({(u32)(d[o + 2] | d[o + 3] << 8 | d[o + 4] << 16 | (u32)d[o + 5] << 24),
                          (u32)(d[o + 10] | d[o + 11] << 8 | d[o + 12] << 16 | (u32)d[o + 13] << 24), d[o + 25]});
        o += len;
    }
}
void cd_dir_root(void)
{
    u32 lba, size;
    if (disc_root(&lba, &size)) cd_dir_load(lba, size);
}
int cd_dir_count(void)
{
    if (g_cdir.empty()) cd_dir_root();
    return (int)g_cdir.size();
}
struct FInfo { u32 fad, size; u8 unit, gap, fn, attr; };
FInfo finfo(int id)
{
    if (id < 0 || id >= cd_dir_count()) return FInfo{0, 0, 0, 0, 0, 0};
    const CdEnt &e = g_cdir[id];
    return FInfo{fad_of(e.lba), e.size, 0, 0, 0, (u8)((e.flags & 2) ? 0x02 : 0x00)};
}
void put_finfo(std::vector<u8> &v, const FInfo &f)
{
    u8 b[12] = {(u8)(f.fad >> 24), (u8)(f.fad >> 16), (u8)(f.fad >> 8), (u8)f.fad,
                (u8)(f.size >> 24), (u8)(f.size >> 16), (u8)(f.size >> 8), (u8)f.size, f.unit, f.gap, f.fn, f.attr};
    v.insert(v.end(), b, b + 12);
}

void reject(void) { g.cr[0] = 0xFF00; g.cr[1] = g.cr[2] = g.cr[3] = 0; }

// does a data range starting at fad open a film stream: its first sector in a .CPK file (the Cinepak movie files)?
bool film_stream(u32 fad)
{
    u32 in_file;
    int id = disc_file_at(fad - 150, &in_file);
    char name[128];
    u32 lba, size;
    if (id < 0 || !disc_file_by_id(id, &lba, &size, name)) return false;
    size_t n = strlen(name);
    if (n > 2 && name[n - 2] == ';') n -= 2;                                // a version suffix
    return n >= 4 && !plat_stricmp(name + n - 4, ".CPK");
}

void play(u32 start, u32 end, bool file)
{
    // a film stream is opened by three plays in a row, each beginning where the one before ended: a header sector, a
    // second sector and the rest of the film or clip (the title films and each clip of the ending alike). Those
    // follow-ups, within a couple of V-blanks of the film's last sector, are the same stream. A play elsewhere opens
    // one, also at the sector the drive stands at (the ending's next clip begins where the last one's reading
    // stopped); no play has been seen to resume a film stream, the drive's own pause for a full buffer needs none
    u32 old_fad = g.fad, old_end = g.last_end;
    bool cont = start == g.last_end && g.in_film && g_frames - g.film_active <= 2;
    g.last_end = end;
    g.playing = true;
    g.fad = start;
    g.play_end = end;
    g.audio = false;
    for (int i = 0; i < disc_track_count(); i++) {
        int num; bool a; u32 lba;
        if (disc_track(i, &num, &a, &lba) && start >= fad_of(lba)) g.audio = a;
    }
    g.audio_cyc = 0;
    g.data_cyc = 0;
    g.film_delay = 0;
    g.in_film = !g.audio && film_stream(start);
    static int flog = getenv("SF3PC_CD") ? 1 : 0;
    if (flog && g.in_film)
        printf("sf3pc: CD film range FAD %u-%u (pickup %u, last end %u, active %u): %s (frame %u)\n", start, end, old_fad, old_end,
               g.film_active, cont ? "goes on" : "opens a stream", g_frames);
    if (g.in_film) {
        if (!cont && !g_cd_speed && g_film_delay_frames) {
            g.film_delay = (u64)g_film_delay_frames * CYC_FRAME;
            g_film_starts++;
        }
        g.film_active = g_frames;
    }
    g.status = ST_PLAY;
    g.hirq &= ~PEND;
    if (!file) g.file_read = -1;
    drive(0);
}

void command(void)
{
    u16 c1 = g.in[0], c2 = g.in[1], c3 = g.in[2], c4 = g.in[3];
    u8 op = (u8)(c1 >> 8);
    g.cmds++;
    g_cmd_count[op]++;
    static int log = getenv("SF3PC_CD") ? atoi(getenv("SF3PC_CD")) : 0;
    if (log && (int)g.cmds <= log)
        printf("sf3pc: CD command %02X %04X %04X %04X %04X (frame %u)\n", op, c1, c2, c3, c4, g_frames);
    u32 pos24 = (u32)(c1 & 0xFF) << 16 | c2, len24 = (u32)(c3 & 0xFF) << 16 | c4;
    u8 fnum = (u8)(c3 >> 8);
    switch (op) {
    case 0x00: resp_status(); break;                                         // get status
    case 0x01:                                                               // get hardware information
        resp_status();
        g.cr[0] = (u16)(cur_status() << 8); g.cr[1] = 0x0002; g.cr[2] = 0x0000; g.cr[3] = 0x0600;
        break;
    case 0x02: {                                                             // get TOC: 102 long words
        std::vector<u8> t(102 * 4, 0xFF);
        int first = 99, last = 0;
        for (int i = 0; i < disc_track_count(); i++) {
            int num; bool a; u32 lba;
            disc_track(i, &num, &a, &lba);
            if (num < 1 || num > 99) continue;
            u32 w = (u32)(a ? 0x01 : 0x41) << 24 | fad_of(lba);
            t[(num - 1) * 4] = (u8)(w >> 24); t[(num - 1) * 4 + 1] = (u8)(w >> 16);
            t[(num - 1) * 4 + 2] = (u8)(w >> 8); t[(num - 1) * 4 + 3] = (u8)w;
            if (num < first) first = num;
            if (num > last) last = num;
        }
        auto put = [&](int k, u32 w) { t[k * 4] = (u8)(w >> 24); t[k * 4 + 1] = (u8)(w >> 16); t[k * 4 + 2] = (u8)(w >> 8); t[k * 4 + 3] = (u8)w; };
        put(99, 0x41u << 24 | (u32)first << 16);
        put(100, 0x01u << 24 | (u32)last << 16);
        put(101, 0x01u << 24 | fad_of(disc_leadout()));
        start_data(std::move(t));
        resp_status();
        g.cr[1] = 0xCC;
        g.cr[2] = g.cr[3] = 0;
        break;
    }
    case 0x03: {                                                             // get session information
        resp_status();
        u32 lo = fad_of(disc_leadout());
        if ((c1 & 0xFF) == 0) { g.cr[2] = (u16)(1 << 8 | (lo >> 16)); g.cr[3] = (u16)lo; }
        else if ((c1 & 0xFF) == 1) { g.cr[2] = (u16)(1 << 8); g.cr[3] = 0; }
        else { g.cr[2] = 0xFFFF; g.cr[3] = 0xFFFF; }
        g.cr[0] = (u16)(cur_status() << 8);
        g.cr[1] = 0;
        break;
    }
    case 0x04:                                                               // initialise the CD system
        if (c1 & 1) {                                                        // soft reset
            if (g.xkind != Cd::X_NONE) transfer_end();
            reset_selectors();
            g.playing = false; g.status = ST_PAUSE; g.file_read = -1;
            g.get_len = g.put_len = 2048;
        }
        resp_status();
        set_flags(ESEL);
        break;
    case 0x06:                                                               // end the data transfer
        if (g.xkind != Cd::X_NONE) { transfer_end(); set_flags(EHST); }
        else g.xwords_done = 0xFFFFFF;
        resp_status();
        g.cr[0] = (u16)(cur_status() << 8 | (g.xwords_done >> 16 & 0xFF));
        g.cr[1] = (u16)g.xwords_done;
        g.cr[2] = g.cr[3] = 0;
        break;
    case 0x10: {                                                             // play
        u32 start = pos24, end = len24;
        u8 mode = (u8)(c3 >> 8);
        if (start == 0xFFFFFF) start = g.fad;
        else if (start & 0x800000) start &= 0x7FFFFF;
        else {                                                               // a track and index
            int tn = (int)(start >> 8 & 0xFF);
            for (int i = 0; i < disc_track_count(); i++) {
                int num; bool a; u32 lba;
                if (disc_track(i, &num, &a, &lba) && num == tn) start = fad_of(lba);
            }
            if (start == pos24) start = fad_of(0);
        }
        if (end == 0xFFFFFF) end = g.play_end;
        else if (end & 0x800000) end = start + (end & 0x7FFFFF);
        else if (end == 0) end = fad_of(disc_leadout());
        else {
            int tn = (int)(end >> 8 & 0xFF);
            end = fad_of(disc_leadout());
            for (int i = 0; i < disc_track_count(); i++) {
                int num; bool a; u32 lba;
                if (disc_track(i, &num, &a, &lba) && num == tn + 1) end = fad_of(lba);
            }
        }
        if ((mode & 0x7F) != 0x7F) g.repeat = mode & 0x0F;
        play(start, end, false);
        resp_status();
        break;
    }
    case 0x11:                                                               // seek
        g.playing = false;
        if (pos24 == 0xFFFFFF) g.status = ST_PAUSE;
        else if (pos24 == 0) { g.status = ST_STANDBY; g.fad = 150; }
        else { g.status = ST_PAUSE; g.fad = (pos24 & 0x800000) ? pos24 & 0x7FFFFF : g.fad; }
        resp_status();
        break;
    case 0x30:                                                               // set the drive's output filter
        g.dev_filter = fnum;
        resp_status(); set_flags(ESEL);
        break;
    case 0x31:                                                               // get it
        resp_status(); g.cr[2] = (u16)(g.dev_filter << 8); g.cr[0] = (u16)(cur_status() << 8); g.cr[1] = g.cr[3] = 0;
        break;
    case 0x32:                                                               // the last sector's partition
        resp_status(); g.cr[2] = (u16)(g.last_part << 8); g.cr[0] = (u16)(cur_status() << 8); g.cr[1] = g.cr[3] = 0;
        break;
    case 0x40:                                                               // set a filter's FAD range
        if (fnum >= NFILT) { reject(); break; }
        g.filt[fnum].fad = pos24; g.filt[fnum].range = len24;
        resp_status(); set_flags(ESEL);
        break;
    case 0x41:
        if (fnum >= NFILT) { reject(); break; }
        g.cr[0] = (u16)(cur_status() << 8 | (g.filt[fnum].fad >> 16 & 0xFF)); g.cr[1] = (u16)g.filt[fnum].fad;
        g.cr[2] = (u16)(fnum << 8 | (g.filt[fnum].range >> 16 & 0xFF)); g.cr[3] = (u16)g.filt[fnum].range;
        break;
    case 0x42: {                                                             // set its subheader conditions
        if (fnum >= NFILT) { reject(); break; }
        Filter &f = g.filt[fnum];
        f.cn = (u8)c1; f.smmask = (u8)(c2 >> 8); f.cimask = (u8)c2; f.fn = (u8)c3; f.smval = (u8)(c4 >> 8); f.cival = (u8)c4;
        resp_status(); set_flags(ESEL);
        break;
    }
    case 0x43: {
        if (fnum >= NFILT) { reject(); break; }
        Filter &f = g.filt[fnum];
        g.cr[0] = (u16)(cur_status() << 8 | f.cn); g.cr[1] = (u16)(f.smmask << 8 | f.cimask);
        g.cr[2] = (u16)(fnum << 8 | f.fn); g.cr[3] = (u16)(f.smval << 8 | f.cival);
        break;
    }
    case 0x44: {                                                             // set its mode
        if (fnum >= NFILT) { reject(); break; }
        Filter &f = g.filt[fnum];
        u8 m = (u8)c1;
        if (m & 0x80) { f.fad = f.range = 0; f.fn = f.cn = f.smmask = f.smval = f.cimask = f.cival = 0; f.mode = 0; }
        else f.mode = m;
        resp_status(); set_flags(ESEL);
        break;
    }
    case 0x45:
        if (fnum >= NFILT) { reject(); break; }
        g.cr[0] = (u16)(cur_status() << 8 | g.filt[fnum].mode); g.cr[1] = 0; g.cr[2] = (u16)(fnum << 8); g.cr[3] = 0;
        break;
    case 0x46: {                                                             // set its connections
        if (fnum >= NFILT) { reject(); break; }
        Filter &f = g.filt[fnum];
        if (c1 & 1) f.tcon = (u8)(c2 >> 8);
        if (c1 & 2) f.fcon = (u8)c2;
        resp_status(); set_flags(ESEL);
        break;
    }
    case 0x47:
        if (fnum >= NFILT) { reject(); break; }
        g.cr[0] = (u16)(cur_status() << 8); g.cr[1] = (u16)(g.filt[fnum].tcon << 8 | g.filt[fnum].fcon);
        g.cr[2] = (u16)(fnum << 8); g.cr[3] = 0;
        break;
    case 0x48: {                                                             // reset selectors
        u8 fl = (u8)c1;
        if (fl == 0) {                                                       // one partition emptied
            if (fnum < NPART) { for (int s : g.part[fnum]) free_slot(s); g.part[fnum].clear(); }
        } else {
            if (fl & 0x04) for (int i = 0; i < NPART; i++) { for (int s : g.part[i]) free_slot(s); g.part[i].clear(); }
            if (fl & 0x08) for (int i = 0; i < NFILT; i++) g.filt[i].fcon = 0xFF;
            if (fl & 0x10) for (int i = 0; i < NFILT; i++) g.filt[i].tcon = (u8)i;
            if (fl & 0x20) for (int i = 0; i < NFILT; i++) {
                Filter &f = g.filt[i];
                f.fad = f.range = 0; f.mode = 0; f.fn = f.cn = f.smmask = f.smval = f.cimask = f.cival = 0;
            }
            if (fl & 0x40) g.dev_filter = 0xFF;
            if (fl & 0x80) reset_selectors();
        }
        resp_status(); set_flags(ESEL);
        break;
    }
    case 0x50:                                                               // buffer size
        g.cr[0] = (u16)(cur_status() << 8); g.cr[1] = (u16)g.free_slots.size();
        g.cr[2] = (u16)(NFILT << 8); g.cr[3] = (u16)NSLOT;
        break;
    case 0x51:                                                               // sectors in a partition
        g.cr[0] = (u16)(cur_status() << 8); g.cr[1] = 0; g.cr[2] = 0;
        g.cr[3] = fnum < NPART ? (u16)g.part[fnum].size() : 0;
        break;
    case 0x52: {                                                             // work out the actual size
        std::vector<int> v;
        if (!pick(fnum, c2, c4, v)) { reject(); break; }
        u32 words = 0;
        for (int s : v) { u32 n; sector_bytes(g.slot[s], &n); words += n / 2; }
        g.xwords_done = words;                                               // (kept for 0x53)
        resp_status(); set_flags(ESEL);
        break;
    }
    case 0x53:                                                               // and get it
        g.cr[0] = (u16)(cur_status() << 8 | (g.xwords_done >> 16 & 0xFF)); g.cr[1] = (u16)g.xwords_done;
        g.cr[2] = g.cr[3] = 0;
        break;
    case 0x54: {                                                             // a sector's information
        std::vector<int> v;
        if (!pick(fnum, c2, 1, v)) { reject(); break; }
        const Sector &s = g.slot[v[0]];
        g.cr[0] = (u16)(cur_status() << 8 | (s.fad >> 16 & 0xFF)); g.cr[1] = (u16)s.fad;
        g.cr[2] = (u16)(s.fn << 8 | s.cn); g.cr[3] = (u16)(s.sm << 8 | s.ci);
        set_flags(ESEL);
        break;
    }
    case 0x60: {                                                             // sector lengths
        static const int LEN[4] = {2048, 2336, 2340, 2352};
        if ((c1 & 0xFF) != 0xFF) g.get_len = LEN[c1 & 3];
        if ((c2 >> 8) != 0xFF) g.put_len = LEN[(c2 >> 8) & 3];
        resp_status(); set_flags(ESEL);
        break;
    }
    case 0x61: case 0x63: {                                                  // get (then delete) sector data
        std::vector<int> v;
        if (!pick(fnum, c2, c4, v)) { reject(); break; }
        if (g.xkind != Cd::X_NONE) transfer_end();
        g.xkind = Cd::X_SECTORS; g.xpart = fnum; g.xsect = v; g.xdelete = op == 0x63; g.xpos = 0;
        set_flags(DRDY);
        resp_status();
        break;
    }
    case 0x62: {                                                             // delete sector data
        std::vector<int> v;
        if (!pick(fnum, c2, c4, v)) { reject(); break; }
        std::deque<int> &q = g.part[fnum];
        for (int s : v) { for (size_t i = 0; i < q.size(); i++) if (q[i] == s) { q.erase(q.begin() + i); break; } free_slot(s); }
        resp_status(); set_flags(EHST);
        break;
    }
    case 0x67:                                                               // copy error: none
        resp_status(); g.cr[0] = (u16)(cur_status() << 8); g.cr[1] = g.cr[2] = g.cr[3] = 0;
        break;
    case 0x70: case 0x71: {                                                  // change / read directory
        u32 id = len24;
        if (op == 0x70) {
            if (id == 0xFFFFFF) cd_dir_root();
            else if ((int)id < cd_dir_count() && (g_cdir[id].flags & 2)) { CdEnt e = g_cdir[id]; cd_dir_load(e.lba, e.size); }
            else { reject(); break; }
        }
        g.scope_first = (op == 0x71 && id != 0xFFFFFF && id < (u32)cd_dir_count()) ? id : 0;
        resp_status(); set_flags(EFLS);
        break;
    }
    case 0x72: {                                                             // the scope
        u32 n = (u32)cd_dir_count() - g.scope_first;
        bool end = n <= SCOPE;
        if (!end) n = SCOPE;
        g.cr[0] = (u16)(cur_status() << 8); g.cr[1] = (u16)n;
        g.cr[2] = (u16)((end ? 1 : 0) << 8 | (g.scope_first >> 16 & 0xFF)); g.cr[3] = (u16)g.scope_first;
        set_flags(EFLS);
        break;
    }
    case 0x73: {                                                             // file information
        std::vector<u8> v;
        if (len24 == 0xFFFFFF) {
            u32 n = (u32)cd_dir_count() - g.scope_first;
            if (n > SCOPE) n = SCOPE;
            for (u32 i = 0; i < n; i++) put_finfo(v, finfo((int)(g.scope_first + i)));
        } else {
            if ((int)len24 >= cd_dir_count()) { reject(); break; }
            put_finfo(v, finfo((int)len24));
        }
        u32 words = (u32)v.size() / 2;
        start_data(std::move(v));
        resp_status(); g.cr[1] = (u16)words; g.cr[2] = g.cr[3] = 0;
        break;
    }
    case 0x74: {                                                             // read a file through a filter
        if ((int)len24 >= cd_dir_count() || fnum >= NFILT) { reject(); break; }
        FInfo fi = finfo((int)len24);
        u32 sectors = (fi.size + 2047) / 2048, off = pos24;
        Filter &f = g.filt[fnum];
        f.fad = fi.fad + off; f.range = sectors > off ? sectors - off : 0; f.mode = 0x40;
        g.dev_filter = fnum;
        g.file_read = (int)len24;
        play(f.fad, f.fad + f.range, true);
        resp_status();
        break;
    }
    case 0x75:                                                               // abort the file read
        g.playing = false; g.status = ST_PAUSE; g.file_read = -1;
        resp_status(); set_flags(EFLS);
        break;
    case 0xE0:                                                               // authenticate (the disc is)
        resp_status(); set_flags(EFLS);
        break;
    case 0xE1:                                                               // authentication status: a game disc
        resp_status(); g.cr[0] = (u16)(cur_status() << 8); g.cr[1] = 4; g.cr[2] = g.cr[3] = 0;
        break;
    default:
        fatal("CD block command 0x%02X (%04X %04X %04X %04X): not in the model yet", op, c1, c2, c3, c4);
    }
    g.resp_pending = true;
    set_flags(CMOK);
}

u32 port_read(int bytes)
{
    u32 v = 0;
    g.port_bytes += (u32)bytes;
    for (int i = 0; i < bytes; i++) {
        u8 b = 0;
        if (g.xkind == Cd::X_DATA) {
            if (g.xpos < g.xdata.size()) b = g.xdata[g.xpos];
            g.xpos++;
        } else if (g.xkind == Cd::X_SECTORS) {
            u32 per = (u32)g.get_len, k = g.xpos / per, o = g.xpos % per;
            if (k < g.xsect.size()) {
                const Sector &s = g.slot[g.xsect[k]];
                u32 n;
                const u8 *p = sector_bytes(s, &n);
                b = p[o];
                if (o == 0 || g.x_origin_file < 0) {
                    u32 in_file;
                    g.x_origin_file = disc_file_at(s.fad - 150, &in_file);
                    g.x_origin_file_pos = in_file * 2048;
                }
                (void)n;
            }
            g.xpos++;
        }
        v = v << 8 | b;
    }
    return v;
}

} // namespace

// the drive's data speed: n x 75 sectors a second (2 = the Saturn's drive; 0 = at once). Main's --cd-speed N
void cd_speed_set(int n) { g_cd_speed = n < 0 ? 0 : n; }
// the buffer's size in sectors (the Saturn's 200; default 200 with a speed, 2048 at once). Main's --cd-buffer N
void cd_buffer_set(int n) { g_cd_buffer = n; }
// a film stream's start delay in V-blanks (default 34; 0 none). Main's --film-delay N (test only)
void cd_film_delay_set(int n) { g_film_delay_frames = n < 0 ? 0 : n; }

// GFS's CPU copy (1ST 0x0601D7D0, fs_cpu_copy(dst, dst stride, src, src stride, bytes)), the transfer method 1ST's
// files use, is called through GFS's method table, so by address: the platform's function there makes the C's call
// and, when the source is the data port, reports where the file's bytes went, as for a DMA. (A built image's 1ST has it
// elsewhere: img_fn, P6)
void *disp_unit_fn(u32 a);                                // dispatch.cpp
bool cd_is_port(u32 a);
void cd_dma_landed(u32 to, u32 n, u32 port_pos_before);
static void cpu_copy_watch(u32 dst, s32 dstride, u32 src, s32 sstride, u32 size)
{
    void *f = disp_unit_fn(img_fn(0x0601D7D0));
    if (!f) fatal("GFS's CPU copy (0x0601D7D0, here 0x%08X) has no C", img_fn(0x0601D7D0));
    u32 pos = g.xpos;
    ((void (*)(u32, s32, u32, s32, u32))f)(dst, dstride, src, sstride, size);
    if (cd_is_port(src) && sstride == 0 && dstride == 1 && dst) cd_dma_landed(dst, size, pos);
}

void cd_init(void)
{
    disp_hle(img_fn(0x0601D7D0), (hostfn)cpu_copy_watch, "GFS CPU copy (watched: residency)");
    g = Cd();
    NSLOT = g_cd_buffer > 0 ? g_cd_buffer : g_cd_speed ? NSLOT_SATURN : NSLOT_PC;
    if (NSLOT > 0xFFFF) NSLOT = 0xFFFF;
    g.slot.resize(NSLOT);
    for (int i = NSLOT - 1; i >= 0; i--) g.free_slots.push_back(i);
    reset_selectors();
    g.hirq = CMOK | ESEL | EHST | ECPY | EFLS | MPED;
    g.status = ST_PAUSE;
    g.fad = 150;
    g.get_len = g.put_len = 2048;
    g.file_read = -1;
    g.x_origin_file = -1;
    g_cdir.clear();                                      // (the root again, read at its first use)
    report(ST_PAUSE | ST_PERI);
}

// the drive runs on (sched.cpp: each display line); while the disc turns, the subcode Q is read 75 times a second (SCDQ)
void cd_tick(u32 cycles)
{
    drive(cycles);
    if (g.status == ST_STANDBY || g.status == ST_OPEN || g.status == ST_NODISC) return;
    g.subq_cyc += cycles;
    if (g.subq_cyc >= CYC_SECTOR_1X) { g.subq_cyc -= CYC_SECTOR_1X; set_flags(SCDQ); }
}

// a periodic status report into the response words (sched.cpp: each V-blank)
void cd_frame(void)
{
    if (g.resp_pending) { g.resp_pending = false; return; }
    report((u8)(cur_status() | ST_PERI));
}

// is a the data port (0x25818000 and 0x25898000, 32 KB each)?
bool cd_is_port(u32 a)
{
    u32 o = a & 0xFFFFF;
    return (a & 0x1FF00000) == 0x05800000 && ((o >= 0x18000 && o < 0x20000) || (o >= 0x98000 && o < 0xA0000));
}

// the CD block's registers and data port: 0x05800000-0x058FFFFF (any mirror)
u32 cd_read(u32 m, int size)
{
    if (cd_is_port(m)) return port_read(size);
    switch (m & 0xFFFFF) {
    case 0x90008: return g.hirq;
    case 0x9000C: return g.hmask;
    case 0x90018: return g.cr[0];
    case 0x9001C: return g.cr[1];
    case 0x90020: return g.cr[2];
    case 0x90024: return g.cr[3];
    }
    return 0;
}

void cd_write(u32 m, u32 v, int size)
{
    (void)size;
    switch (m & 0xFFFFF) {
    case 0x90008: g.hirq &= (u16)v; return;
    case 0x9000C: g.hmask = (u16)v; return;
    case 0x90018: g.in[0] = (u16)v; g.hirq &= ~CMOK; return;
    case 0x9001C: g.in[1] = (u16)v; return;
    case 0x90020: g.in[2] = (u16)v; return;
    case 0x90024: g.in[3] = (u16)v; command(); return;
    }
}


// a transfer read n bytes from the port to [to, to + n) (a DMA, or GFS's CPU copy): which file's bytes they were, for
// residency (dispatch.cpp) and the slave's decoded code (slave.cpp)
void cd_dma_landed(u32 to, u32 n, u32 port_pos_before)
{
    code_written(to, n);
    g.dma_bytes += n;
    if (g.xkind != Cd::X_SECTORS && g.xkind != Cd::X_NONE) return;
    // the bytes [port_pos_before, port_pos_before + n) of the transfer: per sector, its file and place
    u32 per = (u32)g.get_len;
    if (per != 2048) return;
    u32 p = port_pos_before, done = 0;
    while (done < n) {
        u32 k = p / per, o = p % per, take = per - o;
        if (take > n - done) take = n - done;
        if (k >= g.xsect.size()) break;
        u32 in_file;
        int id = disc_file_at(g.slot[g.xsect[k]].fad - 150, &in_file);
        if (id >= 0) residency_load(id, in_file * 2048 + o, to + done, take);
        p += take; done += take;
    }
}

u32 cd_port_pos(void) { return g.xpos; }

void cd_report(void)
{
    printf("sf3pc: CD block: %llu commands, %llu sectors read, %llu bytes through the port (%llu by DMA) (",
           (unsigned long long)g.cmds, (unsigned long long)g.sectors_read, (unsigned long long)g.port_bytes,
           (unsigned long long)g.dma_bytes);
    for (int c = 0; c < 256; c++)
        if (g_cmd_count[c]) printf(" %02X:%u", c, g_cmd_count[c]);
    printf(" )\n");
    if (g_film_starts)
        printf("sf3pc: CD film streams opened: %llu (each held %d V-blanks)\n", (unsigned long long)g_film_starts,
               g_film_delay_frames);
    // the buffer as the run ends (a stalled read shows here): each partition's sectors by file, the drive
    printf("sf3pc: CD buffer: %d of %d sectors free; drive %s FAD %u-%u, its filter %u;", (int)g.free_slots.size(),
           NSLOT, g.playing ? "playing" : "paused", g.fad, g.play_end, g.dev_filter);
    for (int p = 0; p < NPART; p++) {
        if (g.part[p].empty()) continue;
        u32 in;
        int id = disc_file_at(g.slot[g.part[p].front()].fad - 150, &in);
        printf(" partition %d: %d sectors (file %d from its sector %u);", p, (int)g.part[p].size(), id, in);
    }
    printf("\n");
}

// (PC saves, snapshot.cpp) the CD block whole: its registers and commands, the drive's place and timing, the filters,
// partitions and sectors held, a transfer in progress, and the directory last read
void cd_snap(SnapIO &io)
{
    io.v(g.hirq); io.v(g.hmask); io.arr(g.cr); io.arr(g.in); io.v(g.resp_pending); io.v(g.status); io.v(g.fad);
    io.v(g.playing); io.v(g.audio); io.v(g.play_end); io.v(g.last_end); io.v(g.in_film); io.v(g.film_active);
    io.v(g.repeat); io.v(g.file_read); io.v(g.audio_cyc); io.v(g.subq_cyc); io.v(g.data_cyc); io.v(g.film_delay);
    io.v(g.dev_filter); io.v(g.last_part); io.arr(g.filt);
    for (auto &q : g.part) {
        std::vector<int> v(q.begin(), q.end());
        io.vec(v);
        if (io.loading) q.assign(v.begin(), v.end());
    }
    // the sectors held: those not free (a free slot's bytes are never read)
    u64 ns = g.slot.size();
    io.v(ns);
    if (io.loading && ns != g.slot.size()) { io.bad = true; return; }
    io.vec(g.free_slots);
    std::vector<u8> held(g.slot.size(), 1);
    for (int f : g.free_slots) if (f >= 0 && (size_t)f < held.size()) held[(size_t)f] = 0;
    for (size_t k = 0; k < g.slot.size(); k++) if (held[k]) io.v(g.slot[k]);
    io.v(g.get_len); io.v(g.put_len);
    int xk = (int)g.xkind;
    io.v(xk);
    if (io.loading) g.xkind = (decltype(g.xkind))xk;
    io.vec(g.xdata); io.v(g.xpos); io.v(g.xpart); io.vec(g.xsect); io.v(g.xdelete); io.v(g.xwords_done);
    io.v(g.x_origin_file_pos); io.v(g.x_origin_file); io.v(g.scope_first);
    io.vec(g_cdir);
}
