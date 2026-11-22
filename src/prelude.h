/* Included before every game C file in the PC build (pc/build.py, -include). The game's C is compiled unchanged; what
 * the SH-2 has that a PC hasn't is given a platform function here or by pc/tools/ir_be.py:
 * - GBR (SGL's work area pointer, read by __builtin_thread_pointer()): a platform variable;
 * - the status register (inline stc sr / ldc sr): pc_sr_get / pc_sr_set, put in by the IR rewrite. */
#define SF3_PC 1
void *pc_gbr_get(void);
void pc_gbr_set(void *gbr);
#define __builtin_thread_pointer() pc_gbr_get()
#define __builtin_set_thread_pointer(p) pc_gbr_set(p)
