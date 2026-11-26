// SF3PC: a test case's register writes replayed into the SCSP model (tools/scsp/scsp_case.py says what a case holds).
//
//     scsp_replay CASE_DIR [--solo]
//
// Sound RAM and the registers start as the case's ram.bin and regs.bin (through the platform's memory layer, as the
// runtime has it); record k of timeline.bin is applied before sample t_k is made. Writes CASE_DIR/model.wav (44.1 kHz
// stereo 16-bit) and CASE_DIR/model_keys.csv (every key-on and key-off: sample, slot, on). SCSP_STATE_AT, SCSP_TRACE,
// SCSP_DSP_AT: debugging outputs (below). --solo also writes
// CASE_DIR/model_slots.bin: per sample, the 32 slots' outputs (s16), for per-note measures.
#include "scsp.h"
#include "sat.h"
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <vector>

using namespace scsp;

static std::vector<unsigned char> slurp(const std::string &p)
{
    FILE *f = fopen(p.c_str(), "rb");
    if (!f) { fprintf(stderr, "cannot read %s\n", p.c_str()); exit(1); }
    std::vector<unsigned char> d;
    unsigned char buf[65536];
    size_t n;
    while ((n = fread(buf, 1, sizeof buf, f)) > 0) d.insert(d.end(), buf, buf + n);
    fclose(f);
    return d;
}

static void put32(FILE *f, uint32_t v) { fwrite(&v, 4, 1, f); }
static void put16(FILE *f, uint16_t v) { fwrite(&v, 2, 1, f); }

static void write_wav(const std::string &p, const std::vector<int16_t> &pcm)
{
    FILE *f = fopen(p.c_str(), "wb");
    if (!f) { fprintf(stderr, "cannot write %s\n", p.c_str()); exit(1); }
    uint32_t bytes = (uint32_t)(pcm.size() * 2);
    fwrite("RIFF", 1, 4, f); put32(f, 36 + bytes); fwrite("WAVEfmt ", 1, 8, f);
    put32(f, 16); put16(f, 1); put16(f, 2); put32(f, 44100); put32(f, 44100 * 4); put16(f, 4); put16(f, 16);
    fwrite("data", 1, 4, f); put32(f, bytes);
    fwrite(pcm.data(), 2, pcm.size(), f);
    fclose(f);
}

struct KeyLog { FILE *f; u64 base; };
static void on_key(void *ctx, int slot, bool on, u64 sample)
{
    KeyLog *k = (KeyLog *)ctx;
    fprintf(k->f, "%llu,%d,%d\n", (unsigned long long)(sample - k->base), slot, on ? 1 : 0);
}

int main(int argc, char **argv)
{
    if (argc < 2) { fprintf(stderr, "usage: scsp_replay CASE_DIR [--solo]\n"); return 2; }
    std::string dir = argv[1];
    bool solo = argc > 2 && !strcmp(argv[2], "--solo");
    char why[256];
    if (!mem_init(why, sizeof why)) { fprintf(stderr, "memory: %s\n", why); return 1; }

    std::vector<unsigned char> ram = slurp(dir + "/ram.bin"), regs = slurp(dir + "/regs.bin"),
                               tl = slurp(dir + "/timeline.bin"), meta = slurp(dir + "/meta.json");
    Config cfg;
    for (size_t i = 0; i + 1 < ram.size(); i += 2) wr16(cfg.sound_ram + (u32)i, (u16)(ram[i] << 8 | ram[i + 1]));
    // the length: meta.json's "length"
    std::string m(meta.begin(), meta.end());
    size_t k = m.find("\"length\"");
    if (k == std::string::npos) { fprintf(stderr, "meta.json has no length\n"); return 1; }
    uint64_t length = strtoull(m.c_str() + m.find(':', k) + 1, nullptr, 10) + 2048;

    Scsp chip(cfg);
    // The model's sample 0 is the reference's sample 1 (compare.py's shift): the model starts from the reference's
    // state (its sample count, noise generator and slots) and makes one sample of its own before the case's timeline
    // (below), so it stands where the reference stands after its first sample. The envelope's slow steps follow the
    // sample count: the reference's at the state is its GlobalCounter (meta "counter", 32 a sample) / 32 (measured:
    // one rule for every state, the unit and the song cases; SCSP_COUNTER_K adds to it)
    size_t kc = m.find("\"counter\"");
    long long kk0 = getenv("SCSP_COUNTER_K") ? atoll(getenv("SCSP_COUNTER_K")) : 0;
    if (kc != std::string::npos) chip.set_samples(strtoull(m.c_str() + m.find(':', kc) + 1, nullptr, 10) / 32 + kk0);
    // the registers as the case starts: stored as they are (no key events, no side effects)
    u16 *rf = chip.regs();
    for (int i = 0; i < 0x400; i += 2) rf[i >> 1] = (u16)(regs[i] << 8 | regs[i + 1]) & (((i & 0x1F) == 0) ? 0xEFFF : 0xFFFF);
    rf[0x200] = (u16)(regs[0x400] << 8 | regs[0x401]);
    rf[0x201] = (u16)(regs[0x402] << 8 | regs[0x403]);
    // the noise generator as the reference's state has it (meta "lfsr")
    size_t kn = m.find("\"lfsr\"");
    if (kn != std::string::npos) chip.set_noise((u32)strtoul(m.c_str() + m.find(':', kn) + 1, nullptr, 10));
    // the slots' running state as the reference's state has it (meta "slots", scsp_case.state_slots), so the state's
    // own notes play on as in the reference until the set-up ends them, and every slot's read point (FM's second read
    // point takes the next slot's fraction) starts as the reference's; SCSP_NO_SLOTS leaves them stopped
    size_t ks = m.find("\"slots\"");
    if (ks != std::string::npos && !getenv("SCSP_NO_SLOTS")) {
        const char *q = m.c_str() + m.find('[', ks) + 1;
        for (int sl = 0; sl < 32; sl++) {
            long v[9];
            q = strchr(q, '[') + 1;
            for (int i = 0; i < 9; i++) { v[i] = strtol(q, (char **)&q, 10); q = strchr(q, i < 8 ? ',' : ']') + 1; }
            Scsp::SlotState st{v[0] != 0, (int)v[1], (int)v[2], (u32)v[3], (u32)v[4], v[5] != 0, v[6] != 0, (u8)v[7],
                               (u32)v[8]};
            chip.set_slot_state(sl, st);
        }
    }
    {
        s16 l0, r0;
        chip.step(l0, r0);                     // the reference's first sample (see above)
    }
    // an effect case (meta "dsp"): MDEC_CT as given, and with "keep_program" the state's DSP program and constants
    // (0x700-0xBFF of regs.bin); the DSP's own storage starts cleared (as the reference's state is patched)
    size_t kdsp = m.find("\"dsp\"");
    if (kdsp != std::string::npos) {
        size_t km = m.find("\"mdec\"", kdsp);
        if (km != std::string::npos) chip.dsp().mdec = (u32)strtoul(m.c_str() + m.find(':', km) + 1, nullptr, 10);
        size_t kk = m.find("\"keep_program\"", kdsp);
        if (kk != std::string::npos && m.compare(m.find(':', kk) + 1, 5, " true") == 0)
            for (int i = 0x700; i < 0xC00; i += 2) rf[i >> 1] = (u16)(regs[i] << 8 | regs[i + 1]);
    }

    KeyLog kl{fopen((dir + "/model_keys.csv").c_str(), "w"), chip.samples()};
    fprintf(kl.f, "sample,slot,on\n");
    chip.on_key = on_key;
    chip.on_key_ctx = &kl;
    FILE *sf = solo ? fopen((dir + "/model_slots.bin").c_str(), "wb") : nullptr;

    // SCSP_TRACE=SAMPLE,COUNT,SLOT: print a slot's state from that sample on (debugging)
    long long tr_at = -1, tr_n = 0; int tr_slot = 1;
    if (getenv("SCSP_TRACE")) sscanf(getenv("SCSP_TRACE"), "%lld,%lld,%d", &tr_at, &tr_n, &tr_slot);
    // SCSP_DSP_AT=FILE (sample counts, one a line): after that many samples, the DSP's state to model_dsp.txt (MDEC_CT,
    // TEMP, MEMS, EFREG and the ring buffer's words), to compare with beetle_ref.py --dsp-trace
    std::vector<uint64_t> dsp_at;
    FILE *dsp_out = nullptr;
    if (getenv("SCSP_DSP_AT")) {
        FILE *fa = fopen(getenv("SCSP_DSP_AT"), "r");
        unsigned long long x;
        while (fa && fscanf(fa, "%llu", &x) == 1) dsp_at.push_back(x);
        if (fa) fclose(fa);
        dsp_out = fopen((dir + "/model_dsp.txt").c_str(), "w");
    }
    size_t dsp_i = 0;
    // SCSP_STATE_AT=FILE (sample counts, one a line): after that many samples, the sound stack (as the CPU reads it)
    // and every slot's running state to model_state.txt, to compare with beetle_ref.py --state-trace (ref_state.jsonl)
    std::vector<uint64_t> st_at;
    FILE *st_out = nullptr;
    if (getenv("SCSP_STATE_AT")) {
        FILE *fa = fopen(getenv("SCSP_STATE_AT"), "r");
        unsigned long long x;
        while (fa && fscanf(fa, "%llu", &x) == 1) st_at.push_back(x);
        if (fa) fclose(fa);
        st_out = fopen((dir + "/model_state.txt").c_str(), "w");
    }
    size_t st_i = 0;
    std::vector<int16_t> pcm;
    pcm.reserve((size_t)length * 2);
    size_t ri = 0, nrec = tl.size() / 8;
    for (uint64_t t = 0; t < length; t++) {
        while (ri < nrec) {
            const unsigned char *p = &tl[ri * 8];
            uint32_t rt = p[0] | p[1] << 8 | p[2] << 16 | (uint32_t)p[3] << 24;
            if (rt > t) break;
            uint16_t a = (uint16_t)(p[4] | p[5] << 8), v = (uint16_t)(p[6] | p[7] << 8);
            if (a & 0x1000) chip.write8(a & 0xFFF, (u8)v);
            else chip.write16(a & 0xFFF, v);
            ri++;
        }
        s16 l, r;
        chip.step(l, r);
        pcm.push_back(l);
        pcm.push_back(r);
        while (st_out && st_i < st_at.size() && st_at[st_i] <= t + 1) {
            if (st_at[st_i] == t + 1) {
                fprintf(st_out, "%llu", (unsigned long long)(t + 1));
                for (int i = 0; i < 64; i++) fprintf(st_out, " %d", (s16)chip.read16(0x600 + 2 * i));
                for (int sl = 0; sl < 32; sl++) {
                    Scsp::SlotView sv = chip.slot_view(sl);
                    fprintf(st_out, " | %d %X %u %X %d", sv.phase, sv.level, sv.pos, sv.frac14, sv.active ? 1 : 0);
                }
                fprintf(st_out, "\n");
            }
            st_i++;
        }
        if (tr_at >= 0 && (long long)t >= tr_at && (long long)t < tr_at + tr_n) {
            Scsp::SlotView sv = chip.slot_view(tr_slot);
            printf("t %llu slot %d pos %u frac %X eg %X phase %d active %d lfo %d out %d -> %d %d\n", (unsigned long long)t,
                   tr_slot, sv.pos, sv.frac14, sv.level, sv.phase, sv.active, sv.lfo_pos, chip.slot_out(tr_slot), l, r);
        }
        while (dsp_out && dsp_i < dsp_at.size() && dsp_at[dsp_i] <= t + 1) {
            if (dsp_at[dsp_i] == t + 1) {
                EffectDsp &d = chip.dsp();
                fprintf(dsp_out, "%llu %u", (unsigned long long)(t + 1), d.mdec);
                for (int i = 0; i < 128; i++) fprintf(dsp_out, " %X", (unsigned)d.temp[i] & 0xFFFFFF);
                for (int i = 0; i < 32; i++) fprintf(dsp_out, " %X", (unsigned)d.mems[i] & 0xFFFFFF);
                for (int i = 0; i < 16; i++) fprintf(dsp_out, " %X", (unsigned)(u16)d.efreg[i]);
                u16 rr = chip.regs()[0x201];
                u32 base = cfg.sound_ram + ((u32)(rr & 0x7F) << 13), n = 0x4000u << ((rr >> 7) & 3);
                fprintf(dsp_out, " R");
                for (u32 i = 0; i < n; i += 2) fprintf(dsp_out, " %X", rd16(base + i));
                fprintf(dsp_out, "\n");
            }
            dsp_i++;
        }
        if (sf) {
            s16 o[32];
            for (int s = 0; s < 32; s++) o[s] = chip.slot_out(s);
            fwrite(o, 2, 32, sf);
        }
    }
    fclose(kl.f);
    if (sf) fclose(sf);
    if (st_out) fclose(st_out);
    write_wav(dir + "/model.wav", pcm);
    printf("%llu samples, %zu writes\n", (unsigned long long)length, ri);
    return 0;
}
