// The platform layer on Windows (plat.h): what main.cpp, frontend.cpp and the others called directly before.
#ifdef _WIN32
#include "plat.h"
#include <windows.h>

std::string plat_exe_dir(void)
{
    wchar_t w[MAX_PATH * 2];
    DWORD n = GetModuleFileNameW(NULL, w, (DWORD)(sizeof w / sizeof w[0]));
    if (!n || n >= sizeof w / sizeof w[0]) return "";
    while (n && w[n - 1] != L'\\' && w[n - 1] != L'/') n--;
    std::wstring d(w, n);
    char u[MAX_PATH * 6];
    if (!WideCharToMultiByte(CP_UTF8, 0, d.c_str(), -1, u, sizeof u, NULL, NULL)) return "";
    return u;
}

bool plat_exists(const std::string &p)
{
    wchar_t w[MAX_PATH * 4];
    if (!MultiByteToWideChar(CP_UTF8, 0, p.c_str(), -1, w, (int)(sizeof w / sizeof w[0]))) return false;
    return GetFileAttributesW(w) != INVALID_FILE_ATTRIBUTES;
}

std::string plat_user_data_dir(void)
{
    const wchar_t *a = _wgetenv(L"APPDATA");
    if (!a) return "";
    char u[MAX_PATH * 3];
    if (!WideCharToMultiByte(CP_UTF8, 0, a, -1, u, sizeof u, NULL, NULL)) return "";
    return std::string(u) + "\\SF3Sync\\SF3PC\\";
}

static void (*g_report)(const PlatFault &);

static LONG WINAPI on_exception(EXCEPTION_POINTERS *e)
{
    EXCEPTION_RECORD *r = e->ExceptionRecord;
    PlatFault f;
    f.code = (unsigned long)r->ExceptionCode;
    f.pc = r->ExceptionAddress;
    f.has_addr = r->ExceptionCode == EXCEPTION_ACCESS_VIOLATION && r->NumberParameters >= 2;
    f.write = f.has_addr && r->ExceptionInformation[0];
    f.addr = f.has_addr ? (uintptr_t)r->ExceptionInformation[1] : 0;
    g_report(f);
    return EXCEPTION_EXECUTE_HANDLER;
}

void plat_fault_handler(void (*report)(const PlatFault &))
{
    g_report = report;
    SetUnhandledExceptionFilter(on_exception);
}

namespace {
struct Start { void (*fn)(void *); void *arg; };
DWORD WINAPI thread_main(void *p)
{
    Start s = *(Start *)p;
    delete (Start *)p;
    s.fn(s.arg);
    return 0;
}
}

void *plat_thread_start(void (*fn)(void *), void *arg, size_t stack_bytes)
{
    Start *s = new Start{fn, arg};
    HANDLE h = CreateThread(NULL, stack_bytes, thread_main, s, STACK_SIZE_PARAM_IS_A_RESERVATION, NULL);
    if (!h) delete s;
    return h;
}

bool plat_thread_done(void *t) { return WaitForSingleObject((HANDLE)t, 0) == WAIT_OBJECT_0; }
void plat_thread_wait(void *t) { WaitForSingleObject((HANDLE)t, INFINITE); }
uint64_t plat_thread_id(void) { return GetCurrentThreadId(); }
void plat_sleep_ms(unsigned ms) { Sleep(ms); }
bool plat_priority_high(void) { return SetThreadPriority(GetCurrentThread(), THREAD_PRIORITY_HIGHEST) != 0; }
bool plat_priority_below_normal(void) { return SetThreadPriority(GetCurrentThread(), THREAD_PRIORITY_BELOW_NORMAL) != 0; }

bool plat_priority_mmcss(void)
{
    HMODULE av = LoadLibraryA("avrt.dll");
    using AvSet = HANDLE(WINAPI *)(LPCWSTR, LPDWORD);
    AvSet set = av ? (AvSet)(void *)GetProcAddress(av, "AvSetMmThreadCharacteristicsW") : nullptr;
    DWORD idx = 0;
    return set && set(L"Games", &idx) != nullptr;
}

// (r2pc) the window to the front: the calling thread (the window's own) shares the foreground window's input state
// while it asks, so Windows takes the request as one from the window in front (plat.h)
int plat_window_front(void *window)
{
    HWND h = (HWND)window;
    if (!h || !IsWindow(h)) return -1;
    HWND fg = GetForegroundWindow();
    if (fg == h) return 0;
    if (IsIconic(h)) ShowWindow(h, SW_RESTORE);
    DWORD me = GetCurrentThreadId();
    DWORD other = fg ? GetWindowThreadProcessId(fg, NULL) : 0;
    BOOL joined = other && other != me && AttachThreadInput(me, other, TRUE);
    BringWindowToTop(h);
    SetForegroundWindow(h);
    SetFocus(h);
    if (joined) AttachThreadInput(me, other, FALSE);
    return GetForegroundWindow() == h ? 1 : -1;
}

// (IC1 A) the window's icon from an .ico file (plat.h): the large image at the system's icon size and the small one at its
// small-icon size, each picked from the file's images by Windows. The icons stay loaded for the process (one window)
int plat_window_icon(void *window, const char *path)
{
    HWND h = (HWND)window;
    if (!h || !IsWindow(h) || !path) return -1;
    wchar_t w[MAX_PATH];
    if (!MultiByteToWideChar(CP_UTF8, 0, path, -1, w, MAX_PATH)) return -1;
    if (GetFileAttributesW(w) == INVALID_FILE_ATTRIBUTES) return 0;
    HICON big = (HICON)LoadImageW(NULL, w, IMAGE_ICON, GetSystemMetrics(SM_CXICON), GetSystemMetrics(SM_CYICON), LR_LOADFROMFILE);
    HICON small = (HICON)LoadImageW(NULL, w, IMAGE_ICON, GetSystemMetrics(SM_CXSMICON), GetSystemMetrics(SM_CYSMICON), LR_LOADFROMFILE);
    if (!big && !small) return -1;
    if (big) SendMessageW(h, WM_SETICON, ICON_BIG, (LPARAM)big);
    if (small) SendMessageW(h, WM_SETICON, ICON_SMALL, (LPARAM)small);
    return 1;
}
#endif
