; fib(0) .. fib(20), récursif : call / ret, une pile de données en mémoire (r15)
    li   r15, 1000          ; sommet de la pile de données
    li   r1, 0
next:
    mov  r0, r1
    call fib
    print r0
    add  r1, r1, 1
    li   r2, 21
    blt  r1, r2, next
    halt

fib:                        ; r0 = fib(r0) ; r1 et r2 préservés
    li   r3, 2
    blt  r0, r3, done
    store r0, r15, 0        ; n
    add  r15, r15, 2
    sub  r0, r0, 1
    call fib
    store r0, r15, -1       ; fib(n - 1)
    load r0, r15, -2
    sub  r0, r0, 2
    call fib
    load r3, r15, -1
    add  r0, r0, r3
    sub  r15, r15, 2
done:
    ret
