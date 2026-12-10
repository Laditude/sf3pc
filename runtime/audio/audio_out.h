// SF3PC: where the game's sound goes (runtime/audio/sound.cpp makes it): the audio device through SDL3, a WAV file.
// 44,100 Hz, 16-bit stereo, interleaved.
#pragma once
#include <cstdint>
#include <cstddef>

namespace audio_out {

struct DeviceStats {
    uint64_t frames_put;         // stereo samples handed to the device
    uint64_t underruns;          // times the device wanted samples the queue did not have (after the start)
    uint64_t short_bytes;        // how many bytes it was short in all
    uint32_t queue_min_ms, queue_max_ms;   // the queue's extent after each frame's samples went in (after the start)
    double ratio_min, ratio_max;           // the play rate steer() set (1 = 44.1 kHz)
};

// the device: SDL3's default playback device, a device buffer of `device_frames` samples; false (why) if it can't
bool open(int device_frames, char *why, size_t n);
bool is_open();
void put(const int16_t *lr, uint32_t frames);    // the samples to the device's queue
void put_silence(uint32_t ms);                    // that much silence to the queue
uint32_t queued_ms();                             // what the queue holds, in ms
uint32_t queued_frames();                         // the same in stereo samples
// sleeps until the queue holds no more than `ms` (the game paced by the audio device's clock)
void wait_below(uint32_t ms);
// the rate the device plays the queue at, within +-0.5 % of 44.1 kHz, so the queue stays near `target_ms` when the
// frames come by another clock (a front end's wall-clock pacing): the two clocks never part far enough to underrun
void steer(uint32_t target_ms);
const DeviceStats &stats();
void set_frame(uint32_t frame);                   // the game's frame now (an underrun notes it)
uint32_t underrun_frame(int k);                   // the frame of the k-th underrun (k < 16)
void close();

// a WAV file (16-bit stereo 44.1 kHz); the header's sizes are written when it is closed
bool wav_open(const char *path);
void wav_put(const int16_t *lr, uint32_t frames);
uint64_t wav_frames();
void wav_close();

// another WAV file of the same kind (sound.cpp's --wav-device, a test: what the device is given)
struct Wav {
    void *f = nullptr;
    uint64_t frames = 0;
    bool open(const char *path);
    void put(const int16_t *lr, uint32_t n);
    void silence(uint32_t n);
    void close();
};

}  // namespace audio_out
