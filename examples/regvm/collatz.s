; le plus long vol de Collatz pour un départ sous 100000 : affiche le départ, puis la longueur
    li   r1, 1              ; départ
    li   r9, 100000
    li   r5, 0              ; meilleure longueur
    li   r6, 0              ; son départ
start:
    mov  r2, r1
    li   r3, 0              ; longueur
step:
    li   r4, 1
    beq  r2, r4, landed
    and  r7, r2, r4         ; parité
    beqz r7, even
    mul  r2, r2, 3
    add  r2, r2, 1
    add  r3, r3, 1
    jmp  step
even:
    shr  r2, r2, 1
    add  r3, r3, 1
    jmp  step
landed:
    blt  r3, r5, worse
    beq  r3, r5, worse
    mov  r5, r3
    mov  r6, r1
worse:
    add  r1, r1, 1
    blt  r1, r9, start
    print r6
    print r5
    halt
