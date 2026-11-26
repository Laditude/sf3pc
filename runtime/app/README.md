# The window (M1)

The 64-bit program's front end: an SDL3 window showing the running game through the GPU renderer
(`runtime/video/gpu`), real-time pacing, the v1 display options, keyboard and gamepads. Built into `sf3pc64.exe` by
`m3/build.py` (the platform layer gets `-DSF3PC_FRONTEND`); M2 and the tests stay headless.

| File | |
|---|---|
| `app.h` | what the files share: the frame hand-over, the controls between the threads, input, the settings files |
| `video_latch.cpp` | the game thread's side: each V-blank-in's `VdpSnapshot` (VDP1 latched at frame-buffer changes, VDP2 as it is), the hand-over, the sleep to the V-blank's wall-clock time |
| `frontend.cpp` | the main thread: window, renderer, hotkeys, window modes, screenshots, the frame log, the test pad |
| `input.cpp` | keyboard and SDL gamepads to the Saturn pad through `input.ini` |
| `ini.cpp` | the settings files' format; rewriting values in place |
| `defaults/` | `sf3pc.ini` and `input.ini` as written when missing (embedded at build time) |

## Threads and the frame

The game's C runs on its own thread on the counted clock (`p0/src/sched.cpp`). At each V-blank-in the scheduler
latches the pad (`p0/src/pad.cpp`), calls the sound's per-frame hook (`audio_frame`, `runtime/audio/sound.cpp`), then the window's
hook: the frame's snapshot goes into a triple buffer and the thread sleeps to that V-blank's wall-clock time (59.8 a
second, from the counted clock's constants). The main thread polls events and input, takes the newest frame when one
came, renders it and presents it. Neither side waits for the other: the window may skip a frame, the game never stalls
on the window. The counted clock is unchanged, so a window run takes the same steps as a headless one with the same
input.

**VDP1 as the hardware shows it.** The platform does not draw VDP1; the renderer draws its command list. So the latch
copies VDP1 VRAM and registers where VDP1 would start drawing (a frame-buffer change while PTMR is 2, or a write of
PTMR 1) and shows that copy from the next change on. Changes happen at the V-blank-in: every one in one-cycle mode, else
one per write of FBCR with FCM and FCT set. Measured on the boot (`SF3PC_VDP1_LOG=FILE`): SGL writes FBCR = 3 at the
V-blank-out before a change and 2 at the other, so at 30 frames a second the buffer changes every second V-blank; its
DMA puts the next command list into VRAM at that V-blank-out, it is drawn from the next V-blank-in and shown from the
change after that, as on the Saturn. VDP2 (VRAM, colour RAM, registers) is taken at each V-blank-in.

## Running

    sf3pc64 DISC.cue                                   the window; settings sf3pc.ini, pad input.ini (next to the program)
    sf3pc64 DISC.cue --headless --frames N ...         no window, counted time (the harness: p0/src/harness.cpp)

Options: `--config FILE`, `--input-map FILE`, `--scale 1-8`, `--vsync 0|1`, `--pacing 0|1`,
`--mode windowed|borderless|fullscreen`, `--size WxH`, `--driver direct3d12|vulkan`, `--shots DIR`,
`--shot-at N[,N-M...]`, `--frame-log FILE`, `--virtual-pad FILE`, `--no-save`; the platform's `--input FILE`
(scripted pad), `--frames N`, `--rng-seed SEED[@ADDR]`.

Hotkeys: F2 / Shift+F2 internal resolution, Ctrl+1..8; F3 scaling (integer, fit 4:3, stretch); F4 filter (sharp,
sharp bilinear, smooth); F5 CRT, F6 / F7 its strength; F8 mesh as transparency; F9 texture filtering; F10 vsync; F11
or Alt+Enter window / borderless / fullscreen, Esc back to a window; F12 screenshot; Tab (held) fast forward; Pause
or Ctrl+P pause; F1 the list. With `save_on_exit = 1` the changed settings are written back to `sf3pc.ini`.

Default pad: keyboard arrows, Z X C = A B C, A S D = X Y Z, Q W = L R, Return = Start; gamepads by position as the
project's emulator mapping (bottom = A, right = B, right shoulder = C, left = X, top = Y, left shoulder = Z, triggers =
L and R, the left stick as the D-pad).

`--virtual-pad FILE` (tests) attaches an SDL virtual gamepad pressed by a script (`FRAME[-LAST] BUTTONS`, SDL button
names or south/east/west/north), so the whole gamepad path runs: SDL's gamepad state, the mapping file, the SMPC.
