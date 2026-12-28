// comptime for: the body copied once per value, the variable replaced by its number, acc#k and
// m#r#q pasted (acc0, m1_2), nested loops, a step, the bounds from local comptime constants.

fn sums(p: ptr<u64>, n: u64) -> u64 {
    comptime U = 4
    comptime for k in 0..U {
        var acc#k: u64 = 0
    }
    var i: u64 = 0
    while (i + U <= n) {
        comptime for k in 0..U {
            acc#k = acc#k + p[i + k]
        }
        i += U
    }
    var t: u64 = 0
    comptime for k in 0..U {
        t = t + acc#k
    }
    comptime for r in 0..2 {
        comptime for q in 1..3 {
            var m#r#q: u64 = r * 10 + q
            t = t + m#r#q
        }
    }
    comptime for s in 0..10 step 4 {
        t = t + p[s]
    }
    return t
}
