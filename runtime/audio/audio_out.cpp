// SF3PC: the audio device (SDL3) and the WAV writer (audio_out.h).
//
// The device is an SDL3 audio stream on the default playback device, fed from the game thread once a frame
// (sound.cpp). SDL's stream callback is used only to notice an underrun: it is told how many bytes the device wants
// beyond what the queue holds ("additional"), which is more than zero only when the queue ran dry.
#include "audio_out.h"
#include <SDL3/SDL.h>
#include <atomic>
#include <cstdio>
#include <cstring>

namespace audio_out {

namespace {
SDL_AudioStream *g_st;
DeviceStats g_stats;
std::atomic<uint64_t> g_underruns{0}, g_short{0};
std::atomic<uint32_t> g_frame{0};                  // the game's frame at the last put (set_frame)
std::atomic<uint32_t> g_under_frames[16];          // the frames the first underruns came at
std::atomic<bool> g_started{false};
const int RATE = 44100;
const uint32_t BYTES_PER_MS_X1000 = 44100 * 4;    // bytes a second

void SDLCALL on_get(void *, SDL_AudioStream *, int additional, int)
{
    if (additional > 0 && g_started.load(std::memory_order_relaxed)) {
        uint64_t k = g_underruns.fetch_add(1, std::memory_order_relaxed);
        if (k < 16) g_under_frames[k].store(g_frame.load(std::memory_order_relaxed), std::memory_order_relaxed);
        g_short.fetch_add((uint64_t)additional, std::memory_order_relaxed);
    }
}

FILE *g_wav;
uint64_t g_wav_frames;

void le32(uint8_t *p, uint32_t v) { p[0] = (uint8_t)v; p[1] = (uint8_t)(v >> 8); p[2] = (uint8_t)(v >> 16); p[3] = (uint8_t)(v >> 24); }
void wav_header_to(FILE *f, uint32_t data_bytes)
{
    uint8_t h[44];
    memcpy(h, "RIFF", 4); le32(h + 4, 36 + data_bytes); memcpy(h + 8, "WAVEfmt ", 8);
    le32(h + 16, 16); h[20] = 1; h[21] = 0; h[22] = 2; h[23] = 0;           // PCM, 2 channels
    le32(h + 24, RATE); le32(h + 28, RATE * 4); h[32] = 4; h[33] = 0; h[34] = 16; h[35] = 0;
    memcpy(h + 36, "data", 4); le32(h + 40, data_bytes);
    fseek(f, 0, SEEK_SET);
    fwrite(h, 1, 44, f);
}
void wav_header(uint32_t data_bytes) { wav_header_to(g_wav, data_bytes); }
}  // namespace

bool Wav::open(const char *path)
{
    FILE *w = fopen(path, "wb");
    if (!w) return false;
    f = w;
    frames = 0;
    wav_header_to(w, 0);
    return true;
}

void Wav::put(const int16_t *lr, uint32_t n)
{
    if (!f || !n) return;
    fwrite(lr, 4, n, (FILE *)f);
    frames += n;
}

void Wav::silence(uint32_t n)
{
    static const int16_t zero[2 * 512] = {};
    while (f && n) {
        uint32_t k = n < 512 ? n : 512;
        put(zero, k);
        n -= k;
    }
}

void Wav::close()
{
    if (!f) return;
    wav_header_to((FILE *)f, (uint32_t)(frames * 4));
    fclose((FILE *)f);
    f = nullptr;
}

bool open(int device_frames, char *why, size_t n)
{
    if (g_st) return true;
    char frames[16];
    snprintf(frames, sizeof frames, "%d", device_frames);
    SDL_SetHint(SDL_HINT_AUDIO_DEVICE_SAMPLE_FRAMES, frames);
    if (!SDL_InitSubSystem(SDL_INIT_AUDIO)) { snprintf(why, n, "SDL audio: %s", SDL_GetError()); return false; }
    SDL_AudioSpec spec;
    spec.format = SDL_AUDIO_S16;
    spec.channels = 2;
    spec.freq = RATE;
    g_st = SDL_OpenAudioDeviceStream(SDL_AUDIO_DEVICE_DEFAULT_PLAYBACK, &spec, on_get, nullptr);
    if (!g_st) { snprintf(why, n, "SDL audio device: %s", SDL_GetError()); return false; }
    SDL_ResumeAudioStreamDevice(g_st);
    memset(&g_stats, 0, sizeof g_stats);
    g_stats.queue_min_ms = ~0u;
    g_stats.ratio_min = g_stats.ratio_max = 1.0;
    return true;
}

bool is_open() { return g_st != nullptr; }

uint32_t queued_ms()
{
    if (!g_st) return 0;
    int b = SDL_GetAudioStreamQueued(g_st);
    return b > 0 ? (uint32_t)((uint64_t)b * 1000 / BYTES_PER_MS_X1000) : 0;
}

uint32_t queued_frames()
{
    if (!g_st) return 0;
    int b = SDL_GetAudioStreamQueued(g_st);
    return b > 0 ? (uint32_t)b / 4 : 0;
}

void put(const int16_t *lr, uint32_t frames)
{
    if (!g_st || !frames) return;
    SDL_PutAudioStreamData(g_st, lr, (int)(frames * 4));
    g_stats.frames_put += frames;
    uint32_t q = queued_ms();
    if (!g_started && q >= 20) g_started = true;                   // the start: the queue filled once
    if (g_started) {
        if (q < g_stats.queue_min_ms) g_stats.queue_min_ms = q;
        if (q > g_stats.queue_max_ms) g_stats.queue_max_ms = q;
    }
}

void put_silence(uint32_t ms)
{
    if (!g_st || !ms) return;
    static const int16_t zero[2 * 512] = {};
    for (uint32_t n = ms * RATE / 1000; n > 0;) {
        uint32_t k = n < 512 ? n : 512;
        SDL_PutAudioStreamData(g_st, zero, (int)(k * 4));
        n -= k;
    }
}

void wait_below(uint32_t ms)
{
    if (!g_st) return;
    while (queued_ms() > ms) SDL_Delay(1);
}

void steer(uint32_t target_ms)
{
    if (!g_st || !g_started) return;
    static double ratio = 1.0;
    // the queue's distance from the target (plus half a frame: it was just filled) as a rate: +-0.5 % at +-target,
    // moved a tenth of the way each frame (a slow, inaudible change of pitch)
    double err = ((double)queued_ms() - (target_ms + 8.0)) / (target_ms > 0 ? target_ms : 1);
    if (err > 1) err = 1;
    if (err < -1) err = -1;
    ratio += (1.0 + 0.005 * err - ratio) * 0.1;
    SDL_SetAudioStreamFrequencyRatio(g_st, (float)ratio);
    if (ratio < g_stats.ratio_min) g_stats.ratio_min = ratio;
    if (ratio > g_stats.ratio_max) g_stats.ratio_max = ratio;
}

void set_frame(uint32_t frame) { g_frame.store(frame, std::memory_order_relaxed); }

uint32_t underrun_frame(int k) { return k >= 0 && k < 16 ? g_under_frames[k].load() : 0; }

const DeviceStats &stats()
{
    g_stats.underruns = g_underruns.load();
    g_stats.short_bytes = g_short.load();
    return g_stats;
}

void close()
{
    if (!g_st) return;
    stats();
    SDL_DestroyAudioStream(g_st);           // (the subsystem stays: the run ends next, and a window's thread owns SDL)
    g_st = nullptr;
}

bool wav_open(const char *path)
{
    g_wav = fopen(path, "wb");
    if (!g_wav) return false;
    g_wav_frames = 0;
    wav_header(0);
    return true;
}

void wav_put(const int16_t *lr, uint32_t frames)
{
    if (!g_wav || !frames) return;
    // little-endian samples, as WAV has them (the host is little-endian: x86-64, ARM64)
    fwrite(lr, 4, frames, g_wav);
    g_wav_frames += frames;
}

uint64_t wav_frames() { return g_wav_frames; }

void wav_close()
{
    if (!g_wav) return;
    wav_header((uint32_t)(g_wav_frames * 4));
    fclose(g_wav);
    g_wav = nullptr;
}

}  // namespace audio_out
