// The platform layer on POSIX (Linux, the Steam Deck): UNTESTED until the Linux phase. It has never been compiled or
// run, there being no Linux here; it is kept small and plain so that the first build shows what is wrong (docs/LINUX.md).
#ifndef _WIN32
#include "plat.h"
#include <atomic>
#include <cerrno>
#include <csignal>
#include <cstdlib>
#include <pthread.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

std::string plat_exe_dir(void)
{
    char b[4096];
    ssize_t n = readlink("/proc/self/exe", b, sizeof b - 1);
    if (n <= 0) return "";
    b[n] = 0;
    std::string s(b);
    size_t k = s.rfind('/');
    return k == std::string::npos ? "" : s.substr(0, k + 1);
}

bool plat_exists(const std::string &p)
{
    struct stat st;
    return stat(p.c_str(), &st) == 0;
}

std::string plat_user_data_dir(void)
{
    const char *x = getenv("XDG_DATA_HOME");
    std::string base;
    if (x && *x) base = x;
    else {
        const char *h = getenv("HOME");
        if (!h || !*h) return "";
        base = std::string(h) + "/.local/share";
    }
    return base + "/SF3Sync/SF3PC/";
}

static void (*g_report)(const PlatFault &);

static void on_signal(int sig, siginfo_t *si, void *)
{
    PlatFault f;
    f.code = (unsigned long)sig;
    f.pc = nullptr;                               // (ucontext's RIP differs per CPU: not read here)
    f.has_addr = sig == SIGSEGV || sig == SIGBUS;
    f.write = false;                              // (siginfo does not say; the register dump would)
    f.addr = f.has_addr ? (unsigned long)(uintptr_t)si->si_addr : 0;
    g_report(f);
    // SA_RESETHAND: the default action runs when the handler returns and the instruction faults again
}

void plat_fault_handler(void (*report)(const PlatFault &))
{
    g_report = report;
    struct sigaction sa;
    sigemptyset(&sa.sa_mask);
    sa.sa_flags = SA_SIGINFO | SA_RESETHAND;
    sa.sa_sigaction = on_signal;
    for (int s : {SIGSEGV, SIGBUS, SIGILL, SIGFPE}) sigaction(s, &sa, nullptr);
}

namespace {
struct Thread {
    pthread_t th;
    std::atomic<bool> done{false};
    void (*fn)(void *);
    void *arg;
};
void *thread_main(void *p)
{
    Thread *t = (Thread *)p;
    t->fn(t->arg);
    t->done = true;
    return nullptr;
}
}

void *plat_thread_start(void (*fn)(void *), void *arg, size_t stack_bytes)
{
    Thread *t = new Thread;
    t->fn = fn;
    t->arg = arg;
    pthread_attr_t at;
    pthread_attr_init(&at);
    pthread_attr_setstacksize(&at, stack_bytes);
    int rc = pthread_create(&t->th, &at, thread_main, t);
    pthread_attr_destroy(&at);
    if (rc) { delete t; return nullptr; }
    return t;
}

bool plat_thread_done(void *t) { return ((Thread *)t)->done; }
void plat_thread_wait(void *t) { pthread_join(((Thread *)t)->th, nullptr); }
uint64_t plat_thread_id(void) { return (uint64_t)(uintptr_t)pthread_self(); }

void plat_sleep_ms(unsigned ms)
{
    struct timespec ts = {(time_t)(ms / 1000), (long)(ms % 1000) * 1000000L};
    while (nanosleep(&ts, &ts) == -1 && errno == EINTR) {}
}

// best effort: a real-time priority needs a rlimit (rtprio) or rtkit; without it the call fails and the thread stays normal
bool plat_priority_high(void)
{
    struct sched_param sp;
    sp.sched_priority = 1;
    return pthread_setschedparam(pthread_self(), SCHED_RR, &sp) == 0;
}

bool plat_priority_mmcss(void) { return false; }
bool plat_priority_below_normal(void) { return false; }     // (a per-thread nice value is Linux-specific: left at normal)
int plat_window_front(void *) { return 0; }                 // (the window manager's own rule: SDL_RaiseWindow asked)
int plat_window_icon(void *, const char *) { return 0; }    // (IC1: Windows only so far)
#endif
