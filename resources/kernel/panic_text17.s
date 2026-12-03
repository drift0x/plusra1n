// Entry, configuration record and terminal hold for panic_text17.c (kernel_panic_text).
// Linked first and page-aligned: the C part addresses its font and strings with ADRP, so the blob is placed at a
// page-aligned kernel VA (the KASLR slide is a multiple of the page size, so ADRP stays valid when slid).
.text
.p2align 12
.globl _pt_entry
.private_extern _pt_entry
_pt_entry:
    // x0..x6 = panic_trap_to_debugger's arguments, untouched by the io_panic dispatcher.
    b _pt_panic

.globl _pt_hold
.private_extern _pt_hold
_pt_hold:
    msr daifset, #0xf
    dsb sy
    isb
Lhold:
    b Lhold

.globl _pt_config
.private_extern _pt_config
_pt_config:
    adr x0, Lconfig
    ret

// struct pt_config: every quad is an anchor that kernel_panic_text.place replaces with a link VA (or the size).
.p2align 3
Lconfig:
    .quad 0x5054434f4e464731    // self
    .quad 0x5054434f4e464732    // vinfo
    .quad 0x5054434f4e464733    // exception_format
    .quad 0x5054434f4e464734    // start (this blob)
    .quad 0x5054434f4e464735    // size (this blob)
