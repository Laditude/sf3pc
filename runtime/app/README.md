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

**Priority.** Both threads wait for most of each frame (the window for the hand-over, the swapchain and its fence; the
game for its tick or its clock), so on a machine whose cores are all busy with other programs the time goes to
scheduling, not work: a normal-priority thread loses its core while it runs and waits for one after it wakes. The
window's and the game's thread therefore run at `THREAD_PRIORITY_HIGHEST`, each set by the thread itself at its start
(`thread_priority_raise`, `frontend.cpp`; the log prints it). Measured (P5 close, `Work/sf3pc/p5close/window`, the
opening film from power-on, 3,600 frames, 16 busy processes of normal priority started and stopped by the test, with
and without a GPU job beside them, priorities interleaved): normal priority missed 2, 1,637, 103 and 636 frames, with
audio underruns or dropped samples in three of the four runs, the game's 3 ms of work stretched to 18-22 ms (99th
percentile) and the window's fence wait to 123-143 ms; raised, 11, 1, 0 and 4, no underrun, work 4.3 ms and the
fence 14-18 ms at the 99th percentile. `SF3PC_PRIORITY=normal|high|mmcss` (a test switch: as before; the default;
the Multimedia Class Scheduler's "Games" task, 1 and 1 missed in two runs). Nothing spins; the waits were already on
the right events. While Tab (fast forward) is held, the game's thread runs without pause at that priority.

**Presentation locked to the display.** At 59.8 frames a second against a 60 Hz display, one refresh in about 300
showed the previous frame again. With vsync on and a display refresh within 1% of a whole multiple of 59.8 Hz (60 Hz:
1; 120 Hz: 2), the window presents at every refresh and ticks the game's thread once per frame it shows
(`latch_tick`); the game's thread then runs one V-blank per tick instead of sleeping to its own clock, so every
refresh shows a new frame. The game's counted time is unchanged (one V-blank of game per frame); its wall-clock rate
follows the display (60 Hz: 0.33% faster; a sound stream drained at a fixed sample rate needs the same ratio:
`g_ctl.rate_ratio` in `app.h`). Without a tick within half a period of the own clock's time (the window being dragged, a slow frame, a
minimised window) the own clock paces the game. Vsync off, `pacing = 0`, fast forward and pause use the own clock.
The title bar shows "locked 60.00 Hz"; the log prints the decision at the start and after each change of mode or
display.

**The window shows when the GPU is ready.** It is made hidden; one frame goes through every pipeline it uses (the
renderer's passes at the set resolution, the output pass, SDL's blit into the swapchain's format, which SDL creates on
first use) and only then does it show, so the driver's pipeline work (6.6 s once under load in M1) happens while no
window waits for its events. The log prints the warm-up's time.

**The window in front at Launch** (r2pc, 11 Dec 2026). Windows gives the foreground only to the process that had the last
input, or one that process started; the app's Launch starts the program from the app's Python after a click that went to
the app's page, so the window showed behind the page, its taskbar button flashing (R1's acceptance check). With
`SF3PC_FRONT=1` in its environment (pcapp's Launch sets it: `tools/installer/pcapp/core.py` `launch`) the program, once
its window shows, asks SDL to raise it (`SDL_RaiseWindow`), and when it is still not in front the platform layer brings
it through the foreground window's input queue (`p0/src/plat_win.cpp` `plat_window_front`: `AttachThreadInput`,
`BringWindowToTop`, `SetForegroundWindow`, `SetFocus`, then detached). One line says what happened:
`sf3pc: the window to the front (SF3PC_FRONT): in front`, `... in front (Windows' foreground lock had refused it: taken
through the foreground window's input)` or `... refused by the system (the window stays behind)`. Other starts don't set
it: a shortcut's start comes from Explorer, the window in front, and a test's window (`--window`) never takes the
foreground from the person at the machine.

**Minimized, hidden or covered** (r2pc). The program never minimizes or hides its own window (there is no such call in
it; `SDL_HINT_VIDEO_MINIMIZE_ON_FOCUS_LOSS` only concerns exclusive full screen). When the system does, the log says
which and when (seconds since SDL started, and the game's frame), once until the window is back: `sf3pc: the window
minimized at 33.1 s (frame 1980)` (or `hidden`, `occluded`); the game then runs on its own clock, and `sf3pc: presentation (shown again: restored)` (or `shown`) when the
window shows again.

**The film scaler** (`[video] film_scaler = off|on`, `--film-scaler 0|1`, Shift+F4; default off, the faithful look; the
owner's choice, `docs/DECISIONS.md` "The films' look"). While one of S3's films plays, the film's picture is scaled
with a bicubic instead of the output filter, and nothing else on the screen changes. *When:* 1ST's byte 0x06024600 (its
"CD is streaming" flag: 1 for a voice file) is 2 for as long as X009's or X049's player runs; `film_state`
(`video_latch.cpp`) reads it at each V-blank-in with the frame. *Where:* X009 (SEGALOGO, F33OP) copies each decoded
picture into a 320 x 224 bitmap on the whole screen (the film's own bars included; it also sets 0x060FFC1B), so its area is
the frame; X049 (F33ED, the ending) draws each picture as VDP1 textures in a 240 x 110 area at (40, 20) of the 1x frame,
with the credits on VDP2 below it (measured on nine frames of three clips: the picture's edges). The
rectangle goes to the output pass (`PresentOptions::film`, `film_rect`, in 1x dots). *How* (`present.hlsl`,
`film_sample`): the picture is a low-resolution bitmap, so each of the 4 x 4 nearest dots of the 1x frame (taken at the
dots' centres whatever the internal resolution, and kept inside the rectangle) is weighted with Keys' cubic
convolution kernel (a = -0.75: edges a little crisper than Catmull-Rom), and the result is held to the range of the
four dots around the sample (80 %, so the overshoot a bicubic puts beside a hard edge is cut and flat areas are
untouched). 16 reads a dot; the CRT look, when on, goes over it as over any dot. With the option off the output pass
takes the same path as before. The compose passes (the renderer's gate: GPU = CPU at 1x) never see the option.

**Screenshots** are read back on the main thread (a fence wait) and compressed and written by a thread of their own
with SDL's PNG writer (deflate: 74 KB for a 1280 x 960 frame of the opening, against 3.7 MB uncompressed before).

**A fatal stop** (`fatal()` in `p0/src/dispatch.cpp`: a call with no host function, a bad disc, ...) used to end a
window run with nothing on screen. With a window (the hook `g_fe_fatal`, `p0/src/frontend.h`) the report a headless run
prints (the message, the last 24 calls with the frame and line, what the run's parts did) is written to a crash log,
`crash_YYYYMMDD-HHMMSS.log` in (a portable install, `portable.txt` beside the program: its `logs\` folder) SDL's per-user folder (`%APPDATA%\SF3Sync\SF3PC\` on Windows, the default save folder's
parent; next to the program if SDL has none), and copied to the console; the window then shows a message box with
the message and the log's path, and the process ends with exit code 2 once it is closed. The box belongs to the
window's thread: the game's thread hands it over and parks (if the window's thread does not take it within 3 s, the
game's thread shows it with no parent). Headless runs, M2 and the tests (`g_test_fatal`) are as before. Test switch:
`SF3PC_TEST_FATAL=FRAME` forces a fatal stop at that V-blank (`Work/sf3pc/p5close/fatal/forced.py` reads the box,
closes it and checks the exit code and the log).

**VDP1 as the hardware shows it.** The platform does not draw VDP1; the renderer draws its command list. So the latch
copies VDP1 VRAM and registers where VDP1 would start drawing (a frame-buffer change while PTMR is 2, or a write of
PTMR 1) and shows that copy from the next change on. Changes happen at the V-blank-in: every one in one-cycle mode, else
one per write of FBCR with FCM and FCT set. Measured on the boot (`SF3PC_VDP1_LOG=FILE`): SGL writes FBCR = 3 at the
V-blank-out before a change and 2 at the other, so at 30 frames a second the buffer changes every second V-blank; its
DMA puts the next command list into VRAM at that V-blank-out, it is drawn from the next V-blank-in and shown from the
change after that, as on the Saturn. VDP2 (VRAM, colour RAM, registers) is taken at each V-blank-in.

**The 3D from the scene list** (`[video] scene_list = 1`, `--scene-list 0|1`; default 0 until the owner decides;
`docs/SGL_PATH.md` SG1, SG2). The platform's SGL tap (`p0/src/sgltap.cpp`) builds each frame's scene list from the
command stream 1ST's builders write for SGL's slave, beside the original slave. When SGL's DMA puts a frame's list into
VDP1 VRAM, that frame is the one in VRAM; the latch takes it with its VRAM copy (`V1Copy::scene`), so it reaches the
window in `FrameOut::scene` with the VDP1 copy it belongs to and that V-blank's VDP2. With the setting on, the exact
back end (`runtime/video/scene/scene_exact.h`) makes the VDP1 list again from the scene list (the original slave's
records per entry, in the frame end's order, with the clip, local and backdrop commands), checks it against the
latched list and draws it with the existing renderer: the same picture. A frame without a scene list (the boot's
first frames) or whose list differs is drawn from VDP1's memory and counted (the log's last lines). `--scene-check FILE`
(test): every new frame drawn is also rendered at 1x from the VDP1 path and from the exact back end on the GPU, and
from the exact back end by the CPU reference, and the frame buffers and pictures compared dot for dot.

## Running

    sf3pc64 DISC.cue                                   the window; settings sf3pc.ini, pad input.ini (next to the program)
    sf3pc64 DISC.cue --headless --frames N ...         no window, counted time (the harness: p0/src/harness.cpp)
    sf3pc64                                            no disc: the install the installer recorded (below); a portable
                                                       install's program (portable.txt beside it): its own folder
    sf3pc64 FOLDER                                     an install folder (its S3) or a disc folder

**A portable install** (`portable.txt` beside the program, `docs/INSTALL.md` "Portable installs"): the program's own folder is
the install (no pointer is read unless `--install-pointer` or `SF3PC_INSTALL_POINTER` names one), and the save folder
(`saves\`), the crash logs (`logs\`), the screenshots, sf3pc.ini and input.ini are in that folder: nothing is read from or
written to `%APPDATA%`. The command line's and sf3pc.ini's folders still win.

**With no disc argument (and no marker)** the program runs the install the installer recorded (`tools/installer/sf3install.py`,
`docs/INSTALL.md`): `install.json` in `%APPDATA%\SF3Sync\SF3PC\` (`{"install": "FOLDER", ...}`; its S3 for now), or the
file `--install-pointer FILE` or the environment variable `SF3PC_INSTALL_POINTER` names (what tests use, so the player's
own is never read). The line `sf3pc: no disc given: the install ... (pointer ...)` says which. A disc or folder argument is
used as it always was. No pointer, or none with an `"install"`: the program says so and stops (exit 1). The pointer is
read in `p0/src/main.cpp`, so headless runs and the window both take it.

Options: `--config FILE`, `--input-map FILE`, `--scale 1-8`, `--vsync 0|1`, `--pacing 0|1`,
`--mode windowed|borderless|fullscreen`, `--size WxH`, `--driver direct3d12|vulkan`, `--shots DIR`,
`--shot-at N[,N-M...]`, `--frame-log FILE`, `--virtual-pad FILE`, `--no-save`, `--scene-list 0|1`,
`--scene-check FILE`; the platform's `--input FILE` (scripted pad), `--frames N`, `--rng-seed SEED[@ADDR]`,
`--cpu-budget N`, `--quick-enemy-turns 0|1`, `--sgl-check FILE` (gate E0 and the tap's cost, `p0/src/sgltap.cpp`).

**The CPU budget** (`[run] cpu_budget` in sf3pc.ini, `--cpu-budget N` over it; `docs/PC_NATIVE.md` 17): the game's
counted work at 1/N, 1 to 16. The default in play is 4 (the owner's answer, `CPU_BUDGET_PLAY` in `p0/src/main.cpp`; an
empty key takes it); headless runs are at 1. At 1 a frame whose work exceeds the Saturn's budget waits for extra V-blanks, the Saturn's slowdown; at
N it has N times the room. The display, the sound and the CD keep real time at any budget; films and music play the
same pictures and samples. Measured in S3: game frames over their period in a crowded battle with big spells 25 % at
1, 2.2 % at 2, 0.5 % at 4, 0.3 % at 8; an enemy's turn from its start to its first step 0.91 s at 1, 0.79 s at 4 (most
of it is the game's own camera flight and one-frame waits; 1.07 s on a Saturn emulator). The cost is the host's: the
game's thread spins more passes in the waits the program doesn't skip (the films: 4.5 ms of host time a V-blank at 1,
6.8 at 4, 15.8 at 16, of the 16.7 ms a V-blank lasts). Headless runs ignore the ini: tests stay at 1.

**Quick enemy turns** (`[run] quick_enemy_turns` in sf3pc.ini, `--quick-enemy-turns 0|1` over it;
`docs/PC_NATIVE.md` 17): the AI's own one-frame pauses while an enemy decides (`x012_ai_set_points`, `x012_ai_choose`,
the target scans: about 12 V-blanks a turn) are skipped; the camera's flight, the status window and every other wait
stay. On in play (1, an empty key takes it); headless runs ignore the ini and have it off unless the command line says
1. Measured in S3's first battle: an enemy's turn from its start to its first step 0.91 s with it off and 0.72 s on at
a CPU budget of 1, 0.79 s and 0.59 s at 4. The battle's random draws come out otherwise than without it (SGL's random
state steps once a frame), as with the CPU budget.

`--frame-log FILE`: one CSV line per frame shown (the columns are listed at the top of `frontend.cpp`); the last five,
added in P5 close, say where a frame's time went: `wake_ms` (the game's thread from the window's tick to running
again), `poll_ms` (the window's event and input pass), `take_ms` (its wait for the frame), `submit_ms` (render up to
the submit) and `fence_ms` (the wait for the frame's fence, which with vsync includes the wait for the refresh).
`Work/sf3pc/p5close/window/load.py` runs the window under a synthetic load it starts and stops and sums these up.

Hotkeys: F2 / Shift+F2 internal resolution, Ctrl+1..8; F3 scaling (integer, fit 4:3, stretch); F4 filter (sharp,
sharp bilinear, smooth); F5 CRT, F6 / F7 its strength; F8 mesh as transparency; F9 texture filtering; F10 vsync; F11
or Alt+Enter window / borderless / fullscreen, Esc back to a window; F12 screenshot; Tab (held) fast forward; Pause
or Ctrl+P pause; F1 the list. With `save_on_exit = 1` the changed settings are written back to `sf3pc.ini`.

**Fast forward's sound** (`[audio] fast_forward` in sf3pc.ini, `--fast-forward music|drop` over it; `--vol` and
`--audio-latency` likewise win over the file's volumes and `latency_ms`): `music` (the default) keeps the background
music going at its own speed and pitch while Tab is held, with the effects, voices, films and jingles (level up,
victory, item fanfares) silent, the music not paused or stopped for a jingle, and the song heard playing on through
the game's song changes (a battle's turn songs, a new scene's); at the release the effects come back, and the music
goes on from where it was until the next song start hands it back to the game, or, when the game has moved to another
song meanwhile, crosses over to the game's in 100 ms (`runtime/audio/sound.cpp`, the file's head). `drop`: the game's own
sound as it comes, frames dropped once the device's queue holds three times the latency (the music in pieces at the
game's speed), as before December 2026. Neither changes what the game sees of its sound driver.

Default pad: keyboard arrows, Z X C = A B C, A S D = X Y Z, Q W = L R, Return = Start; gamepads by position as the
project's emulator mapping (bottom = A, right = B, right shoulder = C, left = X, top = Y, left shoulder = Z, triggers =
L and R, the left stick as the D-pad).

The game's own soft reset works as on the Saturn: A+B+C held, then Start with them. Let go at once, and the game starts
again at its title ("Press Start"; a Definitive install's own title, whatever campaign was running); let go of A, B and C
but keep Start held while it restarts, and it continues the last game saved (that part needs the decomp's fix of
X002's continue; until it is in, the game goes to the title and, Start still held, its start menu with Continue
selected). Where the game leaves the reset to the Saturn's BIOS (its system menu: on the title and the films, or all four
kept held through the restart) the program takes the same soft reset to the title, since the PC has no system menu
(`p0/src/bios.cpp` `sys_reset`; docs/PC_NATIVE.md section 33).

`--virtual-pad FILE` (tests) attaches an SDL virtual gamepad pressed by a script (`FRAME[-LAST] BUTTONS`, SDL button
names or south/east/west/north), so the whole gamepad path runs: SDL's gamepad state, the mapping file, the SMPC.
