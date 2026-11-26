// The sound's per-frame call: once per V-blank-in, on the game thread, in every mode (headless and windowed), after
// the frame's other V-blank work (sched.cpp). The audio work (branch m1-audio: the 68000 driver's C over the SCSP model,
// the SDL3 audio stream) fills it in; until then it does nothing and the sound-driver stand-in (sound_standin.cpp)
// keeps the game's sound interface answered.
#include "frontend.h"

void audio_frame(u32 frame)
{
    (void)frame;
}
