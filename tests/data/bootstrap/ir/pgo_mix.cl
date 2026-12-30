// A program with its profile next to it (pgo_mix.profile, written by `cpu-lang pgo` on both
// targets): counted if / else, a then that never runs (cold), a rare else turned around, a
// measured share on a branch, and the arms of a sparse match ordered by their runs.
fn work(n: u64) -> u64 {
    var s: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        if (i % 3 == 0) {
            s += i
        } else {
            s += 1
        }
        if (i == 777) {
            s += i * 3
        }
        if (i != 778) {
            s += 2
        } else {
            s += i * 5
        }
    }
    return s
}

fn scan(a: ptr<u64>, n: u64) -> u64 {
    var hits: u64 = 0
    var i: u64 = 0
    do {
        if (a[i] > 5) {
            hits += 1
        }
        i += 1
    } while (i < n)
    return hits
}

fn arms(n: u64) -> u64 {
    var s: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        var c: u64 = (i % 2) * 3
        match (c) {
            1 => { s += 5 }
            3 => { s += i }
            70000 => { s += 9 }
            else => { s += 1 }
        }
    }
    return s
}

global BUF: [u64; 100]

fn main() -> i32 {
    var t: u64 = 0
    for (var k: u64 = 0; k < 100; k += 1) {
        BUF[k] = k % 10
    }
    for (var r: u64 = 0; r < 7; r += 1) {
        t += work(100)
        t += arms(30)
    }
    t += scan(&BUF[0], 100)
    return i32(t & 1)
}
