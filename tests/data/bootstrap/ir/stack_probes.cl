// Stack probes (#375): a function whose `on stack @max(N)` arrays may take more than the guard
// (1 MiB) has each of them probed first, one write per page from the top down (mov qword [p], 0;
// str xzr, [x]). The probe variables _probeK are numbered as probes._allocs finds the arrays:
// from the last statement, the else branch before the then branch. Under the guard: no probe.

fn under(n: u64) -> u64 {
    var buf: [u64; n] on stack @max(1000)
    buf[0] = n
    return buf[0]
}

fn two(n: u64, m: u64) -> u64 {
    var a: [u64; n] on stack @max(100000)
    var b: [u32; m] on stack @max(300000)
    a[0] = n
    b[0] = u32(m)
    return a[0] + u64(b[0])
}

fn fixed() -> u64 {
    var c: [u8; 5000] on stack @max(2000000)
    c[0] = 7
    return u64(c[0])
}

fn branches(n: u64, k: u64) -> u64 {
    var s: u64 = 0
    if (k > 1) {
        var x: [u64; n] on stack @max(400000)
        x[0] = 1
        s += x[0]
    } else {
        var y: [u16; n] on stack @max(600000)
        y[0] = 2
        s += u64(y[0])
    }
    for (var r: u64 = 0; r < k; r += 1) {
        stack {
            var z: [u64; n] on stack @max(400000)
            z[0] = r
            s += z[0]
        }
    }
    return s
}

test "stack probes" {
    assert(under(3) == 3)
    assert(two(10, 20) == 30)
    assert(fixed() == 7)
    assert(branches(300000, 3) == 4)
    assert(branches(9000, 1) == 2)
}
