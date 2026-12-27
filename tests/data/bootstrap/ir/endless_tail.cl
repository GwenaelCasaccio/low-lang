// while (1 == 1) en dernier, quitté par ses return seulement : pas de ret implicite après (sema._ends)
fn fill(t: ptr<u64>, mask: u64, h: u64) {
    var i: u64 = h & mask
    while (1 == 1) {
        if (t[i] == 0) {
            t[i] = h
            return
        }
        i = (i * 5 + 1) & mask
    }
}

fn find(t: ptr<u64>, n: u64, h: u64) {
    var i: u64 = 0
    while (1 == 1) {
        if (i >= n) {
            break
        }
        if (t[i] == h) {
            return
        }
        i += 1
    }
    t[0] = h
}
