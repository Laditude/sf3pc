// The exact back end: see scene_exact.h.
#include "scene_exact.h"
#include <cstring>

namespace scene {

namespace {

// the records of one bucket group in the frame end's order: a stable LSD radix sort (two passes of 256) on the
// inverted key over the records in push order (entries in submission order, each entry's records as pushed)
void sorted_group(const SceneFrame &f, u8 group, std::vector<u32> &idx, std::vector<u32> &tmp)
{
    idx.clear();
    for (const Entry &e : f.entries)
        if (e.group == group)
            for (u32 k = 0; k < e.rec_count; k++) idx.push_back(e.rec_first + k);
    tmp.resize(idx.size());
    for (int pass = 0; pass < 2; pass++) {
        u32 count[257] = {};
        int sh = pass * 8;
        for (u32 i : idx) count[((0xFFFFu - f.recs[i].key()) >> sh & 0xFF) + 1]++;
        for (int b = 0; b < 256; b++) count[b + 1] += count[b];
        for (u32 i : idx) tmp[count[(0xFFFFu - f.recs[i].key()) >> sh & 0xFF]++] = i;
        idx.swap(tmp);
    }
}

}  // namespace

void exact_build(const SceneFrame &f, ExactList &out)
{
    static thread_local std::vector<u32> idx, tmp;
    u32 n = (u32)f.recs.size();
    out.bytes.resize((size_t)(3 + 1 + 2 + n + 1) * 32);
    out.cls.assign((size_t)(3 + 1 + 2 + n + 1), CLS_2D);
    // a record's class: its entry's kind (the slave's polygons of an object are 3D; the master's ready commands are not)
    static thread_local std::vector<u8> rcls;
    rcls.assign(n, CLS_2D);
    for (const Entry &e : f.entries)
        if (e.kind == OBJECT)
            for (u32 k = 0; k < e.rec_count && e.rec_first + k < n; k++) rcls[e.rec_first + k] = CLS_3D;
    u8 *p = out.bytes.data();
    u32 k = 0;
    auto put = [&](const Rec &r, u8 c = CLS_2D) { out.cls[k] = c; memcpy(p + 32 * k++, r.w, 32); };
    for (const Rec &h : f.st.head) put(h);
    if (f.st.backdrop) put(f.st.backdrop_cmd);
    for (u8 g = 0; g < 2; g++) {
        if (g == 1) {
            if (!f.st.mid) break;
            put(f.st.mid_cmd[0]);
            put(f.st.mid_cmd[1]);
        }
        sorted_group(f, g, idx, tmp);
        for (u32 i : idx) put(f.recs[i], rcls[i]);
    }
    memset(p + 32 * k, 0, 32);
    p[32 * k] = 0x80;                                       // the end command
    k++;
    out.slots = k;
    out.bytes.resize((size_t)k * 32);
    out.cls.resize(k);
}

ExactMatch exact_compare(const ExactList &l, const u8 *vram, u32 max_slots)
{
    ExactMatch m;
    m.slots = l.slots;
    if (!l.slots) return m;
    if (max_slots > VDP1_VRAM_SLOTS) max_slots = VDP1_VRAM_SLOTS;
    if (l.slots > max_slots) {
        // too long for the room: VRAM holds at most its first max_slots - 1 slots (the room's last one the cut's end command)
        m.too_long = true;
        for (u32 s = 0; s + 1 < max_slots; s++)
            if (memcmp(l.bytes.data() + 32 * s, vram + 32 * s, 32)) { m.first_diff = (int)s; break; }
        return m;
    }
    for (u32 s = 0; s < l.slots; s++) {
        size_t n = s + 1 < l.slots ? 32 : 2;
        if (memcmp(l.bytes.data() + 32 * s, vram + 32 * s, n)) { m.first_diff = (int)s; return m; }
    }
    m.equal = true;
    return m;
}

bool exact_apply(const SceneFrame &f, u8 *vram, ExactList &scratch, ExactMatch *m)
{
    exact_build(f, scratch);
    ExactMatch r = exact_compare(scratch, vram);
    if (m) *m = r;
    if (!r.equal) return false;
    memcpy(vram, scratch.bytes.data(), (size_t)(scratch.slots - 1) * 32 + 2);
    return true;
}

ExactUse exact_prepare(const SceneFrame &f, u8 *vram, ExactList &scratch, ExactMatch *m, bool force_host, bool limits_raised)
{
    exact_build(f, scratch);
    // with the limits raised a list past SGL's command area is never compared whole nor copied over the latched VRAM (its slots
    // would cover 1ST's data and the texture heap in the copy the renderer reads textures from)
    ExactMatch r = exact_compare(scratch, vram, limits_raised ? SGL_CMD_AREA_SLOTS : VDP1_VRAM_SLOTS);
    if (m) *m = r;
    if (force_host || r.too_long) return ExactUse::FROM_HOST;
    if (!r.equal) return limits_raised ? ExactUse::FROM_HOST : ExactUse::DIFFERS;
    memcpy(vram, scratch.bytes.data(), (size_t)(scratch.slots - 1) * 32 + 2);
    return ExactUse::FROM_VRAM;
}

}  // namespace scene
