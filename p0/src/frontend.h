// What the platform layer and the front end (runtime/app: the window, the GPU renderer, input; only in the 64-bit
// program) share. The platform never calls SDL: it calls the hooks below, which the front end sets when a window runs
// and which stay null in headless runs and in M2. The pad model and the audio hook are the platform's own (pad.cpp,
// runtime/audio/sound.cpp), so headless runs take scripted input the same way the window feeds live input.
#pragma once
#include "sat.h"

// ---- hooks the front end sets (game thread) ----
extern void (*g_fe_vblank_in)(u32 frame);      // each V-blank-in, after the harness's work (sched.cpp)
extern void (*g_fe_vdp1_write)(u32 off, u16 v); // a write to VDP1's registers (offset 0-0x16), after it is kept (io.cpp)
extern void (*g_fe_finish)(const char *why);   // the run ends (--frames, --stop): the front end closes the window and
                                               // ends the process from its own thread; it does not return
extern void (*g_fe_fatal)(const char *msg, const char *log_path);   // a fatal stop (dispatch.cpp fatal, any thread):
                                               // the report is in the crash log (log_path, "" when it could not be
                                               // written); the front end shows the player the message and the path
                                               // and ends the process; it does not return
#include <string>
std::string portable_dir(void);                // main.cpp: the program's own folder (with its trailing backslash) when
                                               // portable.txt is beside the program (a portable install), else ""
extern char g_fe_crash_dir[600];               // where the crash logs go (with its trailing separator), set by the front end
double sched_frame_seconds(void);              // one V-blank period of the counted clock, in seconds (sched.cpp)

// ---- VDP1's frame buffers as the CPU sees them (vdp1fb.cpp; game thread) ----
bool vdp1fb_changed(void);                     // the last V-blank-in changed VDP1's frame buffers
int vdp1fb_draw_index(void);                   // the hardware buffer (0 / 1) the CPU and VDP1's drawing reach now
const u8 *vdp1fb_buffer(int k);                // buffer k (256 KB, the Saturn's byte order) as the CPU left it
u32 vdp1fb_change_count(void);

// ---- the Saturn pad (pad.cpp), fed to the SMPC's INTBACK answer (io.cpp) ----
// Buttons in the digital pad's data order (the word SGL keeps at 0x060214AC), active high here; the SMPC answers with
// them inverted (a pressed button reads 0).
enum : u16 {
    PAD_RIGHT = 0x8000, PAD_LEFT = 0x4000, PAD_DOWN = 0x2000, PAD_UP = 0x1000, PAD_START = 0x0800, PAD_A = 0x0400,
    PAD_C = 0x0200, PAD_B = 0x0100, PAD_R = 0x0080, PAD_X = 0x0040, PAD_Y = 0x0020, PAD_Z = 0x0010, PAD_L = 0x0008,
    PAD_ALL = 0xFFF8,
};
void pad_set_live(int port, u16 held);         // any thread: the buttons held now (the window's keyboard and pads)
void pad_tap(int port, u16 pressed);           // any thread: buttons pressed and perhaps released again before the next
                                               // V-blank: they are held for the next two latches, so no tap is lost
void pad_latch(u32 frame);                     // game thread, at each V-blank-in: what the next frame's reads see
u16 pad_get(int port);                         // the latched buttons of port 0 or 1
bool pad_script(const char *path, char *why, size_t n);   // --input FILE (format in pad.cpp)
u16 pad_parse_buttons(const char *s);          // "START+A", "up a", "0x0800" -> PAD_* bits (0 for none)
void pad_format(u16 bits, char *out, size_t n);           // PAD_* bits -> "START+A" ("-" for none)

// ---- sound (runtime/audio/sound.cpp; M2 and the tests: runtime/audio/sound_standin_only.cpp) ----
void audio_frame(u32 frame);                   // once per V-blank-in on the game thread, in every mode
// the window's settings ([audio] in sf3pc.ini): the audio device on or off, its queue's latency, and the mixer's
// volumes (0 master, 1 music, 2 effects, 3 voice, 4 films; 0-100 %, the gain its square). With a window the frames
// come at its clock: the device's play rate follows the queue instead of pacing the game (headless, --audio, it paces
// the game). A latency or volume the command line gave (--audio-latency, --vol) stays as given
void sound_set_output(bool device, int latency_ms);
void sound_set_volume(int which, int percent);
// fast forward (the window's Tab): held or not (the window's thread, every pass of its loop), and what the sound does
// meanwhile ([audio] fast_forward; --fast-forward over it): music (true) the background music at the device's pace and
// nothing else, drop (false) the frames past 3 times the latency dropped, as before
void sound_set_fast(bool on);
void sound_set_fast_forward(bool music);
