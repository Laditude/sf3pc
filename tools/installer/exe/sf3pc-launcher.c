/* sf3pc-launcher.exe: the setup folder's front door with no console (docs/INSTALL.md "The front door", "The launcher exe").

   It does what sf3pc-setup.cmd beside it does, as a Windows GUI program, so no console window opens:

       set SF3SYNC_ROOT=<this folder>\sf3sync_src\<SF3SYNC_EXPORT>
       <this folder>\python\python.exe -I -B <this folder>\installer\front.py <this program's arguments, as given>

   front.py runs the builder's own server (the export's tools\builder\server.py) with SF3PC's pcapp attached: the one app
   (setup, builder and launcher), in its own window. With no install yet it opens on the builder's home (the edition
   cards); once an install exists, at Launch. (Until 11 Dec 2026 this started installer\gui\server.py, SF3PC's own setup
   window and launcher, which are retired.)

   - SF3SYNC_EXPORT, the export's folder name, is built in: bundle.py passes it, as it writes it into the .cmd.
   - Python is python.exe started with CREATE_NO_WINDOW, not pythonw.exe: it gets a console that has no window, and what it
     starts with no flags of its own (the game from Launch, sf3install's runs) shares that console, so they open no window
     either. pythonw.exe has no console at all: a console program it starts would get a new console window.
   - Python's output (stdout and stderr) is appended to logs\launcher.log in this folder, or to %TEMP%\sf3pc-launcher.log
     when this folder can't be written. A log over 1 MiB is first renamed launcher.old.log.
   - A plain message box when a file is missing, Python can't be started, or Python ends with an error (exit code not 0):
     it names the log and shows the log's last lines. SF3PC_LAUNCHER_QUIET set (tests): no box, the message is only logged.
   - This program waits for Python and ends with its exit code (2 when Python could not be started).

   Built by tools/installer/bundle.py (every `bundle.py build`, or `bundle.py exe OUT --export-name NAME`) with llvm-mingw:
       x86_64-w64-mingw32-clang -O2 -municode -mwindows -static -s -DSF3SYNC_EXPORT="NAME" sf3pc-launcher.c -o OUT
*/
#define WIN32_LEAN_AND_MEAN
#ifndef UNICODE                           /* (-municode defines it) */
#define UNICODE
#endif
#include <windows.h>
#include <stdarg.h>
#include <stdio.h>
#include <string.h>
#include <wchar.h>

#ifndef SF3SYNC_EXPORT
#error "build with -DSF3SYNC_EXPORT=\"<the export's folder name in sf3sync_src>\" (bundle.py does)"
#endif
#define WIDEN2(s) L##s
#define WIDEN(s) WIDEN2(s)

#define PATH_CHARS 32768                  /* the longest path (and command line) Windows allows, in characters */
#define MSG_CHARS (PATH_CHARS + 4096)     /* a message: a path and some words */
#define LOG_ROTATE_BYTES (1 << 20)        /* a log past this size is renamed launcher.old.log at the next start */
#define TAIL_BYTES 1500                   /* how much of the log's end the error box shows */
#ifndef STATUS_CONTROL_C_EXIT
#define STATUS_CONTROL_C_EXIT 0xC000013AL /* Python ended by Windows (the session ends): not an error to report */
#endif

static wchar_t here[PATH_CHARS];          /* this program's folder, no backslash at the end */
static wchar_t log_path[PATH_CHARS];      /* the log; empty when none could be opened */
static HANDLE log_file = INVALID_HANDLE_VALUE;
static LONGLONG run_start;                /* where this run's Python output begins in the log: the box shows only that */

/* printf into BUF of N characters, always ended (cut short when it doesn't fit) */
static void vfmt(wchar_t *buf, size_t n, const wchar_t *f, va_list ap)
{
    _vsnwprintf(buf, n - 1, f, ap);
    buf[n - 1] = 0;
}

static void fmt(wchar_t *buf, size_t n, const wchar_t *f, ...)
{
    va_list ap;
    va_start(ap, f);
    vfmt(buf, n, f, ap);
    va_end(ap);
}

static BOOL is_file(const wchar_t *p)
{
    DWORD a = GetFileAttributesW(p);
    return a != INVALID_FILE_ATTRIBUTES && !(a & FILE_ATTRIBUTE_DIRECTORY);
}

static BOOL is_dir(const wchar_t *p)
{
    DWORD a = GetFileAttributesW(p);
    return a != INVALID_FILE_ATTRIBUTES && (a & FILE_ATTRIBUTE_DIRECTORY);
}

/* a line into the log, in the ANSI code page, as Python writes its own output there (a file, not a console) */
static void log_line(const wchar_t *f, ...)
{
    static wchar_t w[MSG_CHARS];
    static char a[MSG_CHARS * 2];
    DWORD done;
    va_list ap;
    if (log_file == INVALID_HANDLE_VALUE) return;
    va_start(ap, f);
    vfmt(w, MSG_CHARS - 2, f, ap);
    va_end(ap);
    wcscat(w, L"\r\n");
    int n = WideCharToMultiByte(CP_ACP, 0, w, -1, a, sizeof a, NULL, NULL);
    if (n > 1) WriteFile(log_file, a, (DWORD)(n - 1), &done, NULL);
}

/* FOLDER\NAME as the log, opened to append (every write goes to its end, so two runs at once don't overwrite each other)
   and inheritable (it becomes Python's stdout and stderr); false when it can't be opened */
static BOOL open_log(const wchar_t *folder, const wchar_t *name)
{
    static wchar_t old[PATH_CHARS];
    WIN32_FILE_ATTRIBUTE_DATA st;
    SECURITY_ATTRIBUTES inherit = { sizeof inherit, NULL, TRUE };
    LARGE_INTEGER size;
    CreateDirectoryW(folder, NULL);                         /* (fails when it is there already: fine) */
    fmt(log_path, PATH_CHARS, L"%ls\\%ls", folder, name);
    if (GetFileAttributesExW(log_path, GetFileExInfoStandard, &st) && (st.nFileSizeHigh || st.nFileSizeLow > LOG_ROTATE_BYTES)) {
        fmt(old, PATH_CHARS, L"%ls\\launcher.old.log", folder);
        MoveFileExW(log_path, old, MOVEFILE_REPLACE_EXISTING);
    }
    log_file = CreateFileW(log_path, FILE_APPEND_DATA, FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE, &inherit,
                           OPEN_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);
    if (log_file == INVALID_HANDLE_VALUE) { log_path[0] = 0; return FALSE; }
    if (GetFileSizeEx(log_file, &size)) run_start = size.QuadPart;
    return TRUE;
}

/* the end of this run's part of the log, as text (empty when there is none) */
static void log_tail(wchar_t *out, int chars)
{
    static char buf[TAIL_BYTES + 1];
    LARGE_INTEGER size, at;
    DWORD got = 0;
    out[0] = 0;
    if (!log_path[0]) return;
    HANDLE f = CreateFileW(log_path, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE, NULL, OPEN_EXISTING, 0, NULL);
    if (f == INVALID_HANDLE_VALUE) return;
    at.QuadPart = run_start;
    if (GetFileSizeEx(f, &size)) {
        if (size.QuadPart - TAIL_BYTES > run_start) at.QuadPart = size.QuadPart - TAIL_BYTES;
        if (SetFilePointerEx(f, at, NULL, FILE_BEGIN)) ReadFile(f, buf, TAIL_BYTES, &got, NULL);
    }
    CloseHandle(f);
    buf[got] = 0;
    char *start = buf;
    if (at.QuadPart > run_start) {                          /* (begun inside a line: start at the next one) */
        char *nl = strchr(buf, '\n');
        if (nl) start = nl + 1;
    }
    if (!MultiByteToWideChar(CP_ACP, 0, start, -1, out, chars)) out[0] = 0;
    out[chars - 1] = 0;
}

/* a plain message box for the player, unless SF3PC_LAUNCHER_QUIET is set (tests) */
static void box(const wchar_t *text)
{
    if (GetEnvironmentVariableW(L"SF3PC_LAUNCHER_QUIET", NULL, 0)) return;
    MessageBoxW(NULL, text, L"SF3PC", MB_OK | MB_ICONERROR | MB_SETFOREGROUND);
}

/* a message into the log and in the box -> exit code 2 */
static int fail(const wchar_t *f, ...)
{
    static wchar_t m[MSG_CHARS];
    va_list ap;
    va_start(ap, f);
    vfmt(m, MSG_CHARS, f, ap);
    va_end(ap);
    log_line(L"sf3pc-launcher: %ls", m);
    box(m);
    return 2;
}

static int missing(const wchar_t *what, const wchar_t *path)
{
    return fail(L"This setup folder has no %ls:\n%ls\n\nUnpack the setup again, whole, into an empty folder.", what, path);
}

/* this program's arguments as they were given (its command line after its own name): passed on unchanged, as %* in the .cmd */
static const wchar_t *own_args(void)
{
    const wchar_t *p = GetCommandLineW();
    if (*p == L'"') {                                       /* (the name: up to the next quote when it starts with one) */
        for (p++; *p && *p != L'"'; p++) ;
        if (*p) p++;
    } else {
        while (*p && *p != L' ' && *p != L'\t') p++;
    }
    while (*p == L' ' || *p == L'\t') p++;
    return p;
}

int WINAPI wWinMain(HINSTANCE inst, HINSTANCE prev, PWSTR cmdline, int show)
{
    static wchar_t python[PATH_CHARS], server[PATH_CHARS], root[PATH_CHARS], cmd[PATH_CHARS], folder[PATH_CHARS];
    static wchar_t msg[MSG_CHARS], tail[TAIL_BYTES + 1];
    (void)inst; (void)prev; (void)cmdline; (void)show;

    /* 1. this program's folder: the setup folder (the bundle) */
    DWORD n = GetModuleFileNameW(NULL, here, PATH_CHARS);
    if (!n || n >= PATH_CHARS) return fail(L"sf3pc-launcher.exe could not read its own folder's name.");
    wchar_t *last = wcsrchr(here, L'\\');
    if (last) *last = 0;

    /* 2. the log: logs\launcher.log here, else in the user's temp folder */
    fmt(folder, PATH_CHARS, L"%ls\\logs", here);
    if (!open_log(folder, L"launcher.log")) {
        DWORD t = GetTempPathW(PATH_CHARS, folder);
        if (t && t < PATH_CHARS) {
            if (folder[t - 1] == L'\\') folder[t - 1] = 0;
            open_log(folder, L"sf3pc-launcher.log");
        }
    }
    SYSTEMTIME now;
    GetLocalTime(&now);
    log_line(L"");
    log_line(L"--- sf3pc-launcher %04u-%02u-%02u %02u:%02u:%02u", (unsigned)now.wYear, (unsigned)now.wMonth, (unsigned)now.wDay,
             (unsigned)now.wHour, (unsigned)now.wMinute, (unsigned)now.wSecond);

    /* 3. what sf3pc-setup.cmd names */
    fmt(python, PATH_CHARS, L"%ls\\python\\python.exe", here);
    fmt(server, PATH_CHARS, L"%ls\\installer\\front.py", here);
    fmt(root, PATH_CHARS, L"%ls\\sf3sync_src\\%ls", here, WIDEN(SF3SYNC_EXPORT));
    if (!is_file(python)) return missing(L"Python", python);
    if (!is_file(server)) return missing(L"app start file (installer\\front.py)", server);
    if (!is_dir(root)) return missing(L"pipeline folder", root);
    SetEnvironmentVariableW(L"SF3SYNC_ROOT", root);         /* (Python and what it starts inherit it) */

    /* 4. Python's command line: the .cmd's, then this program's arguments as given */
    const wchar_t *args = own_args();
    if (wcslen(python) + wcslen(server) + wcslen(args) + 16 >= PATH_CHARS) return fail(L"The command line is too long.");
    fmt(cmd, PATH_CHARS, L"\"%ls\" -I -B \"%ls\"%ls%ls", python, server, *args ? L" " : L"", args);
    log_line(L"SF3SYNC_ROOT=%ls", root);
    log_line(L"%ls", cmd);
    LARGE_INTEGER size;
    if (log_file != INVALID_HANDLE_VALUE && GetFileSizeEx(log_file, &size)) run_start = size.QuadPart;   /* (Python's output from here) */

    /* 5. start it: no window; its stdin is NUL, its stdout and stderr the log */
    SECURITY_ATTRIBUTES inherit = { sizeof inherit, NULL, TRUE };
    HANDLE nul = CreateFileW(L"NUL", GENERIC_READ | GENERIC_WRITE, FILE_SHARE_READ | FILE_SHARE_WRITE, &inherit, OPEN_EXISTING, 0, NULL);
    STARTUPINFOW si = { 0 };
    PROCESS_INFORMATION pi;
    si.cb = sizeof si;
    si.dwFlags = STARTF_USESTDHANDLES;
    si.hStdInput = nul;
    si.hStdOutput = si.hStdError = log_file != INVALID_HANDLE_VALUE ? log_file : nul;
    if (!CreateProcessW(python, cmd, NULL, NULL, TRUE, CREATE_NO_WINDOW, NULL, NULL, &si, &pi)) {
        DWORD e = GetLastError();
        static wchar_t why[1024];
        if (!FormatMessageW(FORMAT_MESSAGE_FROM_SYSTEM | FORMAT_MESSAGE_IGNORE_INSERTS, NULL, e, 0, why, 1024, NULL)) why[0] = 0;
        return fail(L"Python could not be started (error %lu):\n%ls\n%ls", e, python, why);
    }
    CloseHandle(pi.hThread);
    if (nul != INVALID_HANDLE_VALUE) CloseHandle(nul);

    /* 6. wait for it: an error exit gets the box, with the log's last lines */
    DWORD code = 0;
    WaitForSingleObject(pi.hProcess, INFINITE);
    GetExitCodeProcess(pi.hProcess, &code);
    CloseHandle(pi.hProcess);
    if (code != 0 && code != (DWORD)STATUS_CONTROL_C_EXIT) {
        log_tail(tail, TAIL_BYTES + 1);
        log_line(L"sf3pc-launcher: Python ended with exit code %lu", code);
        fmt(msg, MSG_CHARS, L"SF3PC stopped with an error (Python's exit code %lu).\n\nThe log: %ls\n\nIts last lines:\n%ls", code,
            log_path[0] ? log_path : L"(none: no folder for it could be written)", tail[0] ? tail : L"(none)");
        box(msg);
    }
    return (int)code;
}
