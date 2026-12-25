// defer { ... }, defer f(x) : le corps copié avant chaque sortie de son bloc (defer.rewrite), le dernier
// écrit d'abord ; return e que les defers pourraient changer : e d'abord dans defer.rN

global count: u64

fn bump(k: u64) {
    count += k
}

fn f(x: u64) -> u64 {
    defer {
        bump(1)
    }
    if (x > 3) {
        return x
    }
    defer {
        bump(2)
    }
    return x + 1
}

fn g(data: ptr<u64>, x: u64) -> u64 {
    var s: u64 = 0
    defer bump(s)
    for (var i: u64 = 0; i < x; i += 1) {
        defer {
            s += 1
        }
        if (i == 3) {
            continue
        }
        if (i > 9) {
            break
        }
        s += data[i & 15]
    }
    while (s > 100) {
        defer {
            s -= 1
        }
        if (s == 50) {
            return s
        }
    }
    return data[s & 15]
}

fn h(x: u64) -> u32 {
    var t: u32 = 7
    defer {
        t += 1
    }
    match (x & 3) {
        0 => {
            defer bump(2)
            return t
        }
        1 => {
            return t + 1
        }
        else => {
            t = 3
        }
    }
    return t * 2
}
