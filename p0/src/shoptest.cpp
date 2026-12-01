// TEST HOOK (wide shops, docs/PC_NATIVE.md section 26): --test-shop-id NEW[@ORIG][,NEW[@ORIG]...] (hex-free, decimal).
// SYNTHETIC: the shop id a scene passes to X023's x023_weapon_shop / x023_item_shop (second argument) is replaced by NEW
// when it equals ORIG (any id without @ORIG), so a run can open a shop the game's scenes never open (an id of 1000, an id
// of 300) without patching a scene. Off by default: nothing is hooked unless the option is given, and the option is not
// part of normal play (a test's own change, like --poke). The replaced call is logged to stdout ("sf3pc: SYNTHETIC shop id").
#include "sat.h"
#include <cstdio>
#include <cstdlib>
#include <vector>

void *disp_unit_fn(u32 a);                                    // dispatch.cpp

namespace {
const u32 WEAPON_SHOP = 0x06078E40, ITEM_SHOP = 0x06078E8C;   // X023's ORIG() addresses (S3; the scenes reach them by the export stubs)
struct Rep { s32 neu; s32 orig; bool any; };
std::vector<Rep> g_rep;
u32 g_hits;
typedef void (*shopfn)(s32, s32, s32, s32);
shopfn g_orig[2];

void call(int k, s32 keeper, s32 shop, s32 msg, s32 labels)
{
    if (!g_orig[k]) g_orig[k] = (shopfn)disp_unit_fn(k ? ITEM_SHOP : WEAPON_SHOP);
    if (!g_orig[k]) fatal("--test-shop-id: X023's shop function is not resident");
    for (auto &r : g_rep)
        if (r.any || r.orig == shop) {
            printf("sf3pc: SYNTHETIC shop id: %s called with %d, replaced by %d\n", k ? "x023_item_shop" : "x023_weapon_shop", (int)shop, (int)r.neu);
            g_hits++;
            shop = r.neu;
            break;
        }
    g_orig[k](keeper, shop, msg, labels);
}
__attribute__((noinline)) void weapon_hle(s32 a, s32 b, s32 c, s32 d) { call(0, a, b, c, d); }
__attribute__((noinline)) void item_hle(s32 a, s32 b, s32 c, s32 d) { call(1, a, b, c, d); }
}

// called once before the game runs (main.cpp, after disp_init)
void shop_test_set(const char *spec)
{
    for (const char *p = spec; *p;) {
        char *e;
        Rep r;
        r.neu = (s32)strtol(p, &e, 10);
        r.any = *e != '@';
        r.orig = r.any ? 0 : (s32)strtol(e + 1, &e, 10);
        g_rep.push_back(r);
        p = *e == ',' ? e + 1 : e;
        if (e == p && *p) break;
    }
    disp_hle(WEAPON_SHOP, (hostfn)weapon_hle, "SYNTHETIC test: x023_weapon_shop id replaced");
    disp_hle(ITEM_SHOP, (hostfn)item_hle, "SYNTHETIC test: x023_item_shop id replaced");
}
