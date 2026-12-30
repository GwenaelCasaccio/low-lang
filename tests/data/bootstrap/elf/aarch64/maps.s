// The mapping symbols gas writes ($x before instructions, $d before data): what sets them in a
// code section and elsewhere (.zero and .p2align always, .word or .asciz only in code or after a
// first state), alignments of code whose padding is not a multiple of 4 (zeros then nops), two at
// the same address, one at the end of its section.
    .text
f:
    ret
    .word 5
    .p2align 4
    ret
    .byte 1
    .p2align 3
    ret
    .word 1
    .p2align 2
    ret
    .word 2
    .p2align 4
    nop
    .byte 1
    .p2align 2
    .zero 3
    .p2align 2
    ret
    .word 3
    .p2align 4
    .section .rodata
    .p2align 3
.Lr: .quad 3
    .zero 4
    .section .rodata.str,"a",%progbits
    .asciz "x"
    .quad 1
    .p2align 2
    .data
    .zero 8
D:  .word 1
    .bss
    .zero 16
    .section .tdata,"awT",%progbits
    .quad 1
    .section .text.x,"ax",%progbits
    .asciz "ab"
    .p2align 2
g:  ret
    .section .text.y,"ax",%progbits
    .p2align 3
    .byte 1
