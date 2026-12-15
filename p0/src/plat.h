// The platform layer: every call the program makes straight into the operating system, in one place (docs/LINUX.md).
// plat_win.cpp is the Windows implementation, as the program always did these things; plat_posix.cpp is a plain POSIX
// one, UNTESTED until the Linux phase (it has never been compiled or run). Callers outside plat_*.cpp include this
// header and no system header of their own for these jobs. Paths are UTF-8.
#pragma once
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <ctime>
#include <string>
#ifdef _WIN32
#include <io.h>
#include <fcntl.h>
#define PLAT_SEP "\\"
#else
#include <fcntl.h>
#include <strings.h>
#include <unistd.h>
#define PLAT_SEP "/"
#endif

// ---- where the program and its data are ----
// the program's own folder with its trailing separator, "" when it cannot be found
std::string plat_exe_dir(void);
// does a file or folder exist
bool plat_exists(const std::string &utf8_path);
// the per-user data folder of this program with its trailing separator ("%APPDATA%\SF3Sync\SF3PC\" on Windows,
// "$XDG_DATA_HOME/SF3Sync/SF3PC/" or "$HOME/.local/share/SF3Sync/SF3PC/" elsewhere), "" when the system names none.
// (The window's own default, SDL_GetPrefPath, names the same place; the 32-bit build has no SDL.)
std::string plat_user_data_dir(void);

// ---- a fault in the game's C (main.cpp's report) ----
struct PlatFault {
    unsigned long code;      // the exception code (Windows) or signal number (POSIX)
    const void *pc;          // where
    bool has_addr;           // an access fault with the address it touched
    bool write;
    uintptr_t addr;                     // (13 Dec 2026, review: unsigned long is 32 bits on Win64)
};
// from now on a fault calls report (which prints), then the process ends as the system does it
void plat_fault_handler(void (*report)(const PlatFault &));

// ---- threads ----
// a thread with a stack of this many bytes (reserved, not committed where the system allows); null on failure
void *plat_thread_start(void (*fn)(void *), void *arg, size_t stack_bytes);
bool plat_thread_done(void *thread);        // has it returned
void plat_thread_wait(void *thread);        // until it has
uint64_t plat_thread_id(void);              // the calling thread's id (only compared)
bool plat_priority_high(void);              // the calling thread above normal; false when refused
bool plat_priority_mmcss(void);             // Windows' Multimedia Class Scheduler "Games" task; false elsewhere
bool plat_priority_below_normal(void);      // the calling thread below normal (the disc copier)
void plat_sleep_ms(unsigned ms);

// ---- the window ----
// (r2pc, 11 Dec 2026) a shown top-level window to the front with the keyboard focus; WINDOW is the system's handle (an
// HWND on Windows, from SDL's window properties). Windows gives the foreground only to the process that had the last
// input, or one that process started: a program started in the background by another program (the app's Python, after
// a click in the app's page) gets its window shown behind, its taskbar button flashing. Windows: the window is brought
// through the foreground window's input queue (AttachThreadInput, then BringWindowToTop, SetForegroundWindow and
// SetFocus, then detached). Returns 0 when it was in front already, 1 when it is in front now, -1 when it is still not
// (refused, or no window). Elsewhere: 0 (the window manager's own rule; the window asked with SDL_RaiseWindow)
int plat_window_front(void *window);
// (IC1 A, the owner 15 Dec 2026) the window's icon from an .ico file PATH (UTF-8): its title bar and taskbar button. Windows: the
// file's large and small images (LoadImage from the file, WM_SETICON). Returns 1 when set, 0 when there is no such file, -1 when
// the file could not be read. Elsewhere: 0
int plat_window_icon(void *window, const char *path);

// ---- C runtime names that differ ----
#ifdef _WIN32
static inline void plat_localtime(const time_t *t, struct tm *out) { localtime_s(out, t); }
static inline int plat_dup(int fd) { return _dup(fd); }
static inline int plat_dup2(int a, int b) { return _dup2(a, b); }
static inline int plat_close(int fd) { return _close(fd); }
static inline int plat_fileno(FILE *f) { return _fileno(f); }
static inline FILE *plat_fdopen(int fd, const char *m) { return _fdopen(fd, m); }
static inline void plat_binary(int fd) { _setmode(fd, _O_BINARY); }
static inline int plat_stricmp(const char *a, const char *b) { return _stricmp(a, b); }
#else
static inline void plat_localtime(const time_t *t, struct tm *out) { localtime_r(t, out); }
static inline int plat_dup(int fd) { return dup(fd); }
static inline int plat_dup2(int a, int b) { return dup2(a, b); }
static inline int plat_close(int fd) { return close(fd); }
static inline int plat_fileno(FILE *f) { return fileno(f); }
static inline FILE *plat_fdopen(int fd, const char *m) { return fdopen(fd, m); }
static inline void plat_binary(int) {}
static inline int plat_stricmp(const char *a, const char *b) { return strcasecmp(a, b); }
#endif
