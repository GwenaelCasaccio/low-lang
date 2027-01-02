// une instruction ou un saut écrit à la main dans la portée (optscope.by_hand, jumps_inside) : la
// passe refusée, son message écrit l'instruction (str(Instr), repr(Label)) ; sroa suit les jmp vers
// une étiquette du corps ; flatten ne recopie pas une fonction au paramètre nommé comme un registre

struct S {
    a: u64
    b: u64
}

@opt(try(sroa(v)))
fn s_nop(n: u64) -> u64 {
    var v: S
    v.a = n
    nop
    v.b = v.a + 1
    return v.b
}

fn l_fence(n: u64, k: u64) -> u64 {
    var t: u64 = 0
    @opt(try(licm))
    for (var i: u64 = 0; i < n; i += 1) {
        nop
        t += k * 3 + i
    }
    return t
}

fn l_label(n: u64, k: u64) -> u64 {
    var t: u64 = 0
    @opt(try(cse))
    for (var i: u64 = 0; i < n; i += 1) {
        t += k * 3 + i
    again:
        t += k * 3
    }
    return t
}

fn l_mem(p: ptr<u64>, n: u64, k: u64) -> u64 {
    var t: u64 = 0
    @opt(try(licm))
    for (var i: u64 = 0; i < n; i += 1) {
        prefetcht0 [p + i*8 + 64]
        t += k * 3 + p[i]
    }
    return t
}
