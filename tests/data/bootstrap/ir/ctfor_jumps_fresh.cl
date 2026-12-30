// As ctfor_jumps.cl, with a function that takes a struct by value: structcalls then rebuilds every
// statement of the module, so each copy of a break / continue gets its own position.
struct Pair {
    a: u64
    b: u64
}

fn sum_pair(q: Pair) -> u64 {
    return q.a + q.b
}

fn walk(p: ptr<u64>, n: u64, r: ptr<Pair>) -> u64 {
    var s: u64 = sum_pair(r[0])
    comptime for k in 0..3 {
        for (var i#k: u64 = 0; i#k < n; i#k += 1) {
            if (p[i#k] == k) {
                s += 7
                continue
            }
            if (p[i#k] > 100) {
                s += 9
                break
            }
            s += p[i#k] * (k + 1)
        }
    }
    return s
}
