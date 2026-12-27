// @carries, @expect(publishes(...)), @expect(own_lines) : vérifiés ailleurs (simulateur,
// check_publishes, check_own_lines), seulement écrits dans la liste des Expect de la boucle

fn sum(a: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    @carries(s, memoire)
    for (var i: u64 = 0; i < n; i += 1) {
        s += a[i]
    }
    return s
}

@data(n = 4096)
fn publish(c: ptr<u64>, flag: ptr<u64>, n: u64) {
    var i: u64 = 0
    @expect(publishes(c before flag))
    do {
        c[i] = i
        atomic_store(flag[0], i, release)
        i += 1
    } while (i < n)
}

@data(n = 4096, threads = 4, c.stride = 64)
fn own_line(c: ptr<u64>, n: u64) {
    var i: u64 = 0
    @expect(own_lines)
    do {
        atomic_add(c[0], 1)
        i += 1
    } while (i < n)
}
