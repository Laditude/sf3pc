| SCSP register-script player for the sound CPU (68000), our own test program (tools/scsp/beetle_ref.py).
|
| Replaces the sound driver in a Beetle state: the 68000's PC is set to _start, interrupts stay masked, and the
| program plays a stream of register writes timed in samples, so the reference emulator and the SCSP model get
| exactly the same input. Sample ticks are counted from SCIPD bit 10 (the one-sample interrupt request), which the
| chip sets every sample whether or not the interrupt is enabled; the program resets it through SCIRE after each one.
|
| The stream (big-endian words, in the ring RING_LO..RING_HI, wrapping):
|   0RSA AAAA AAAA AAAA, VVVV    write VVVV to chip register A (0x000-0xFFF); S=1: byte write (low byte of VVVV)
|   1NNN NNNN NNNN NNNN          wait N sample ticks (N=0: no operation, a pad before the ring's end)
|   FFFF                         end of the data so far: wait one tick and read the word again (the host may
|                                overwrite it with more data)
| Registers: a0 stream pointer, a1 ring end, a5 the chip (0x100000), d6 bit 10, d7 ticks counted (the host reads
| a0 and d7 from the state).

        .equ    CHIP,    0x100000
        .equ    RING_LO, 0x2000
        .equ    RING_HI, 0xA000

        .text
        .globl  _start
_start:
        move.w  #0x2700,%sr
        lea     0x9FF0,%sp
        lea     CHIP,%a5
        lea     RING_LO,%a0
        lea     RING_HI,%a1
        moveq   #0,%d7
        move.w  #0x0400,%d6
        move.w  %d6,0x422(%a5)          | SCIRE: forget a pending tick
next:
        cmpa.l  %a1,%a0
        bcs.s   1f
        lea     RING_LO,%a0
1:      move.w  (%a0)+,%d0
        bmi.s   special
        move.w  (%a0)+,%d1
        btst    #12,%d0
        bne.s   byte
        move.w  %d1,0(%a5,%d0.w)
        bra.s   next
byte:
        andi.w  #0x0FFF,%d0
        move.b  %d1,0(%a5,%d0.w)
        bra.s   next
special:
        cmpi.w  #0xFFFF,%d0
        beq.s   stall
        andi.w  #0x7FFF,%d0
        beq.s   next
        subq.w  #1,%d0
wait:
        move.w  0x420(%a5),%d2          | SCIPD
        and.w   %d6,%d2
        beq.s   wait
        move.w  %d6,0x422(%a5)
        addq.l  #1,%d7
        dbra    %d0,wait
        bra.s   next
stall:
        subq.l  #2,%a0
1:      move.w  0x420(%a5),%d2
        and.w   %d6,%d2
        beq.s   1b
        move.w  %d6,0x422(%a5)
        addq.l  #1,%d7
        bra.s   next
