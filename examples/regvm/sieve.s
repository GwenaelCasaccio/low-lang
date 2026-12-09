; les nombres premiers sous 1000 : crible d'Ératosthène, mem[k] = 1 pour un composé
    li   r1, 2
    li   r9, 1000
outer:
    load r2, r1, 0
    bnez r2, skip           ; composé
    print r1
    mul  r3, r1, r1         ; les multiples, à partir de r1 * r1
mark:
    blt  r3, r9, set
    jmp  skip
set:
    li   r4, 1
    store r4, r3, 0
    add  r3, r3, r1
    jmp  mark
skip:
    add  r1, r1, 1
    blt  r1, r9, outer
