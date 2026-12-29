// p += n on a ptr<T> when p or n lives in memory (a spill): through a temporary, as
// exprs.advance_by does (mov t, n then lea, or t = n*size then add [slot], t).

fn many(a: ptr<u64>, b: ptr<u32>, n: u64, step: u64) -> u64 {
    var s0: u64 = n + 1
    var s1: u64 = n + 2
    var s2: u64 = n + 3
    var s3: u64 = n + 4
    var s4: u64 = n + 5
    var s5: u64 = n + 6
    var s6: u64 = n + 7
    var s7: u64 = n + 8
    var s8: u64 = n + 9
    var s9: u64 = n + 10
    var s10: u64 = n + 11
    var s11: u64 = n + 12
    var s12: u64 = n + 13
    var w: u64 = step * 2
    for (var i: u64 = 0; i < n; i += 1) {
        s0 += a[0]
        s1 += a[1]
        s2 += a[2]
        s3 += a[3]
        s4 += a[4]
        s5 += a[5]
        s6 += a[6]
        s7 += a[7]
        s8 += a[8]
        s9 += a[9]
        s10 += a[10]
        s11 += a[11]
        s12 += u64(b[0])
        a += step
        b += w
    }
    return s0 + s1 + s2 + s3 + s4 + s5 + s6 + s7 + s8 + s9 + s10 + s11 + s12
}

// q is barely used: it lives in memory, advanced there by a register (lea t, [w*2]; add) or by
// another spilled count (mov t, count; shl t, 1; add)
fn distant(a: ptr<u64>, q: ptr<u16>, n: u64, w: u64, z: u64) -> u64 {
    var s0: u64 = n + 1
    var s1: u64 = n + 2
    var s2: u64 = n + 3
    var s3: u64 = n + 4
    var s4: u64 = n + 5
    var s5: u64 = n + 6
    var s6: u64 = n + 7
    var s7: u64 = n + 8
    var s8: u64 = n + 9
    var s9: u64 = n + 10
    var s10: u64 = n + 11
    var s11: u64 = n + 12
    for (var i: u64 = 0; i < n; i += 1) {
        s0 += a[0] * w
        s1 += a[1] * w
        s2 += a[2] * w
        s3 += a[3] * w
        s4 += a[4] * w
        s5 += a[5] * w
        s6 += a[6] * w
        s7 += a[7] * w
        s8 += a[8] * w
        s9 += a[9] * w
        s10 += a[10] * w
        s11 += a[11] * w
        a += 12
    }
    q += w
    q += z
    return s0 + s1 + s2 + s3 + s4 + s5 + s6 + s7 + s8 + s9 + s10 + s11 + u64(q[0])
}
