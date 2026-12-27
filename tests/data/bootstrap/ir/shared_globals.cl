// shared global, frozen global : vérifiés par sharing.py (sinon une erreur), écrits sharing=
shared global hits: [u64; 1]
frozen global table: [u64; 4]

fn bump(n: u64) -> u64 {
    atomic_add(hits[0], n)
    var x: u64 = atomic_load(hits[0], relaxed)
    return x
}

fn read(i: u64) -> u64 {
    return table[i & 3]
}
