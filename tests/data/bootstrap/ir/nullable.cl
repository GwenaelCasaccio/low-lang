// ?ptr<T> (nulls.check) : testé avant usage (if, while, &&, ||, !, un return), puis un ptr<T>

fn f1(p: ?ptr<u64>) -> u64 {
    var q: ?ptr<u64> = 0
    q = p
    if (q != 0) {
        return q[0]
    }
    return 0
}

fn f2(p: ?ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    var q: ?ptr<u64> = p
    while (q != 0) {
        s += q[0]
        q = ptr<u64>(q[1])
    }
    return s
}

fn f3(p: ?ptr<u64>) -> u64 {
    if (p == 0) {
        return 0
    }
    return p[1]
}

fn f4(p: ?ptr<u64>, n: u64) -> u64 {
    if (p != 0 && p[0] > n) {
        return 1
    }
    if (p == 0 || p[1] > n) {
        return 2
    }
    return p[2]
}

fn f5(p: ?ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        if (p == 0) {
            break
        }
        s += p[i]
    }
    return s
}

fn f6(p: ?ptr<u64>) -> u64 {
    if (!(p == 0)) {
        return p[0]
    }
    return 0
}

fn f7(p: ?ptr<u64>) -> u64 {
    var x: u64 = 0
    if (p != 0) {
        x = 1
    } else {
        return 0
    }
    return p[0] + x
}
