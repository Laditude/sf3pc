/* The game's side of p0/tests/cache_areas.py: loads and stores as the game's C makes them, compiled through the IR
 * rewrite (m3/tools/ir_m3.py or p0/tools/ir_be.py) like the game, among them a cache purge the way SGL's routine at
 * 0x0600F0B4 does it (a long 0 at each 16 bytes of 0x40000000 | address). Written for the test; no game code. */
typedef unsigned int u32;

void ct_store32(u32 a, u32 v) { *(volatile u32 *)a = v; }
void ct_store16(u32 a, u32 v) { *(volatile unsigned short *)a = (unsigned short)v; }
void ct_store8(u32 a, u32 v) { *(volatile unsigned char *)a = (unsigned char)v; }
u32 ct_load32(u32 a) { return *(volatile u32 *)a; }

void ct_purge(u32 addr, u32 len)
{
    volatile u32 *p = (volatile u32 *)((addr & 0x1FFFFFF0) | 0x40000000);
    u32 end = (u32)p + len;
    while ((u32)p < end) {
        *p = 0;
        p += 4;
    }
}
