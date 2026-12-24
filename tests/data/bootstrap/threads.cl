fn meet(b: ptr<u64>, k: u64, n: u64) {
}

fn f(b: ptr<u64>, n: u64) {
    scope {
        spawn(stack = 16384) meet(b, 2, n)
        spawn(stack = 16384, pin = pcore(2)) meet(b, 2, n)
        spawn(pin = ecore(*)) meet(b, 2, n)
    }
    @expect(transfers_per_msg <= 0.5, per = n)
    scope {
        spawn(stack = 8192) meet(b, 4, n)
    }


    // fin
    meet(b, 1, n)
}

fn p(a: ptr<u64>, n: u64, s: slice<u64>) {
    parallel(threads = 4, split = static) for (var i: u64 = 0; i < n; i += 1) {
        a[i] = i
    }
    parallel(threads = 2) for &x in s {
        x = 1
    }
}

fn atom(c: ptr<u64>, v: f32x8, k: f32) -> u64 {
    atomic_add(c[0], 1)
    atomic_store(c[1], 2, release)
    fence()
    pause()
    var old: u64 = atomic_add(c[2], 1)
    var seen: u64 = atomic_load(c[0], acquire)
    var ok: bool = cas(c[0], 0, 1)
    old = atomic_swap(c[3], 5, relaxed)
    var s: f32x8 = splat(k)
    var h: f32 = hsum(v)
    var q: u64 = mulhi(old, seen)
    return old + seen + q
}
