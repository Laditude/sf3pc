// gpu_vendor.h (26 Dec 2026, the R9 hotfix): the graphics card's maker before any graphics device is made (gpu_vendor.cpp)
#pragma once
#include <string>

// the PCI vendor id of the adapter SDL's Direct3D 12 back end would take (0x10DE NVIDIA, 0x1002 AMD, 0x8086 Intel), its name
// in NAME; 0 (and NAME empty) when it can't be read (not Windows, no DXGI)
unsigned gpu_vendor_id(std::string &name);
// "NVIDIA", "AMD", "Intel", ..., "another maker"; "not known" for 0
const char *gpu_vendor_name(unsigned id);
