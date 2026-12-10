// SF3PC: sound.cpp's interface over the silent stand-in alone (p0/src/sound_standin.cpp), for the builds that have
// no native driver: the 32-bit cross-check build (M2, p0/build.py) and the tests that link the platform layer
// (p0/tests/cache_areas.py). The chip's registers are plain memory here, as before P3.
#include "sat.h"

void standin_power(bool on);
void standin_line(u32 cycles);
void standin_report(void);

bool sound_option(int, char **, int *) { return false; }
void sound_init(void) {}
void sound_power(bool on) { standin_power(on); }
void sound_line(u32 cycles) { standin_line(cycles); }
void audio_frame(u32) {}
void sound_ram_write(u32, u32, int) {}
void sound_report(void) { standin_report(); }
void sound_set_output(bool, int) {}
void sound_set_volume(int, int) {}
void sound_set_fast(bool) {}
void sound_set_fast_forward(bool) {}

u32 sound_reg_read(u32 off, int size)
{
    u32 a = 0x25B00000 + off;
    return size == 1 ? rd8(a) : size == 2 ? rd16(a) : rd32(a);
}

void sound_reg_write(u32 off, u32 v, int size)
{
    u32 a = 0x25B00000 + off;
    if (size == 1) wr8(a, (u8)v); else if (size == 2) wr16(a, (u16)v); else wr32(a, v);
}
