// comptime if (comptime.decide) : la condition décidée par les const, sa branche seule reste, à sa
// place ; une branche qui finit par return, break ou continue : la suite n'est pas compilée

const K = 3
const NEG: i64 = -2
const W = K * 4 + 1

fn f(n: u64) -> u64 {
    var t: u64 = n
    comptime if (K == 1) {
        t += 1
    } else if (K == 3 && NEG < 0) {
        t += 3
    } else {
        t += 9
    }
    comptime if (!(W > 20) || K != 3) {
        t ^= 5
    }
    for (var i: u64 = 0; i < n; i += 1) {
        comptime if (NEG >= -2) {
            t += i
        } else {
            t -= i
        }
        comptime if (W <= 12) {
            t += 7
        }
    }
    return t
}

fn g(n: u64) -> u64 {
    comptime if (K > 2) {
        return n + 1
    }
    var x: u64 = n * 3
    return x
}

fn h(n: u64) -> u64 {
    while (n > 4) {
        comptime if (W == 13) {
            n -= 2
            continue
        }
        n -= 1
    }
    return n
}
