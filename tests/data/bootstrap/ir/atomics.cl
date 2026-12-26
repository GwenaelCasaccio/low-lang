// atomic_load / store / add / swap, fence, pause : x86 (exprs.Lowerer.atomic) mov marqué atomic=1, lock add,
// lock xadd, lock xchg, mfence, le temporaire d'un indice calculé jamais rendu ; aarch64 (aarch64.atomic)
// ldapr, ldar, stlr, ldadd*, swp*, dmb, yield, l'adresse seule dans un registre

fn f1(p: ptr<u64>, n: u64) -> u64 {
    var t: u64 = atomic_load(p[1], acquire)
    atomic_store(p[2], n, release)
    atomic_store(p[3], 5, seq_cst)
    var old: u64 = atomic_add(p[0], n)
    atomic_add(p[4], 1)
    var w: u64 = atomic_swap(p[5], t)
    fence()
    pause()
    if (n > 3) {
        return old + w
    }
    return t
}

fn f2(p: ptr<u64>, q: ptr<i64>, n: u64, k: i64) -> u64 {
    var s: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        var v: u64 = atomic_load(p[i], relaxed)
        s += v
        atomic_add(p[i + 1], s)
        var o: i64 = atomic_swap(q[i], k)
        k = o
        if (s > 100) {
            atomic_store(p[2 * i], s, seq_cst)
            fence(acquire)
        }
    }
    var c: u64 = atomic_load(p[0], consume)
    var w: u64 = atomic_add(p[n], c)
    return s + c + w
}

fn g3(x: u64) -> u64 {
    return x + 1
}

fn f3(p: ptr<u64>, n: u64) -> u64 {
    var a: u64 = atomic_load(p[0], acquire)
    var b: u64 = g3(a)
    var c: u64 = atomic_add(p[1], b)
    var d: u64 = g3(c)
    n = atomic_swap(p[n], n)
    return a + b + c + d + n
}

// ok = cas(c[i], attendu, neuf) : lock cmpxchg (attendu dans rax, rax interdit aux variables vivantes
// là) + sete ; casal (x16) + cmp + cset ; le test qui suit prend ZF (boolflags)
fn take_cas(c: ptr<u64>, old: u64, new: u64) -> u64 {
    var ok: bool = 0
    ok = cas(c[0], old, new)
    if (ok) {
        return 1
    }
    return 0
}

fn spin_cas(c: ptr<u64>, i: u64) -> u64 {
    var ok: bool = 0
    var n: u64 = 0
    while (ok == 0) {
        ok = cas(c[i], 0, 1)
        n += 1
    }
    var r: bool = 0
    r = cas(c[i + 1], n, 7, acquire)
    var q: bool = 0
    q = cas(c[2], 1, n, relaxed)
    if (r && q) {
        return n
    }
    return 0
}
