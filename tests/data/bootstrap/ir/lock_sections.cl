// lock(m[i]) { } et ses sortes (@ticket, @mcs, @seq, @read, @write) : l'instruction qui prend le
// verrou section="acquire", celle qui le rend section="release" ; les boucles engendrées gardent
// leur rôle ("prise du verrou"...) ; lockL.ok reçoit cas sans avoir été initialisé (overflow_flag)
fn plain(m: ptr<u64>, c: ptr<u64>, n: u64) {
    for (var i: u64 = 0; i < n; i += 1) {
        lock(m[0]) {
            c[0] += 1
        }
    }
}

fn ticket(m: ptr<u64>, c: ptr<u64>, n: u64) {
    for (var i: u64 = 0; i < n; i += 1) {
        lock(m[0]) @ticket {
            c[0] += 1
        }
    }
}

fn mcs(q: ptr<u64>, node: ptr<u64>, c: ptr<u64>, n: u64) {
    for (var i: u64 = 0; i < n; i += 1) {
        lock(q[0]) @mcs(node) {
            c[0] += 1
        }
    }
}

fn seqw(s: ptr<u64>, d: ptr<u64>, v: u64) {
    lock(s[0]) @seq(write) {
        d[0] = v
        d[1] = v
    }
}

fn seqr(s: ptr<u64>, d: ptr<u64>) -> u64 {
    var a: u64 = 0
    lock(s[0]) @seq(read) {
        a = d[0] + d[1]
    }
    return a
}

fn rw(m: ptr<u64>, c: ptr<u64>) -> u64 {
    var a: u64 = 0
    lock(m[0]) @read {
        a = c[0]
    }
    lock(m[0]) @write {
        c[0] = a + 1
    }
    return a
}
