// gpu_vendor.cpp (26 Dec 2026, the R9 hotfix): the maker of the graphics card, read from DXGI before any graphics device is
// made, for the driver order with no driver set (frontend.cpp gpu_open: an NVIDIA card starts on Direct3D 12, any other card on
// Vulkan first: a player's AMD card drew a black picture on Direct3D 12 and the right one on Vulkan). The adapter is the one
// SDL 3.4's Direct3D 12 back end takes: IDXGIFactory6::EnumAdapterByGpuPreference(0, HIGH_PERFORMANCE), else the first
// adapter that is not a software one. DXGI is loaded here at run time (no link to dxgi.lib), and <windows.h> stays out of
// frontend.cpp.
#include "gpu_vendor.h"

#ifdef _WIN32
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <dxgi1_6.h>

namespace {
std::string utf8(const WCHAR *w)
{
    int n = WideCharToMultiByte(CP_UTF8, 0, w, -1, nullptr, 0, nullptr, nullptr);
    if (n <= 1) return "";
    std::string s((size_t)n - 1, '\0');
    WideCharToMultiByte(CP_UTF8, 0, w, -1, &s[0], n, nullptr, nullptr);
    return s;
}
}  // namespace

unsigned gpu_vendor_id(std::string &name)
{
    name.clear();
    HMODULE m = LoadLibraryW(L"dxgi.dll");
    if (!m) return 0;
    typedef HRESULT(WINAPI * CreateFactory)(REFIID, void **);
    CreateFactory create = (CreateFactory)(void *)GetProcAddress(m, "CreateDXGIFactory1");
    IDXGIFactory1 *f = nullptr;
    unsigned id = 0;
    if (create && SUCCEEDED(create(__uuidof(IDXGIFactory1), (void **)&f)) && f) {
        IDXGIAdapter1 *a = nullptr;
        IDXGIFactory6 *f6 = nullptr;
        if (SUCCEEDED(f->QueryInterface(__uuidof(IDXGIFactory6), (void **)&f6)) && f6) {
            if (FAILED(f6->EnumAdapterByGpuPreference(0, DXGI_GPU_PREFERENCE_HIGH_PERFORMANCE, __uuidof(IDXGIAdapter1), (void **)&a)))
                a = nullptr;
            f6->Release();
        }
        for (UINT i = 0; !a && i < 16; i++) {                 // (no IDXGIFactory6: the first hardware adapter)
            if (f->EnumAdapters1(i, &a) == DXGI_ERROR_NOT_FOUND) { a = nullptr; break; }
            DXGI_ADAPTER_DESC1 d;
            if (a && (FAILED(a->GetDesc1(&d)) || (d.Flags & DXGI_ADAPTER_FLAG_SOFTWARE))) { a->Release(); a = nullptr; }
        }
        if (a) {
            DXGI_ADAPTER_DESC1 d;
            if (SUCCEEDED(a->GetDesc1(&d))) { id = d.VendorId; name = utf8(d.Description); }
            a->Release();
        }
        f->Release();
    }
    FreeLibrary(m);
    return id;
}
#else
unsigned gpu_vendor_id(std::string &name)
{
    name.clear();
    return 0;
}
#endif

const char *gpu_vendor_name(unsigned id)
{
    return id == 0x10DE ? "NVIDIA" : id == 0x1002 || id == 0x1022 ? "AMD" : id == 0x8086 ? "Intel" : id == 0x1414 ? "Microsoft"
         : id == 0x5143 ? "Qualcomm" : id ? "another maker" : "not known";
}
