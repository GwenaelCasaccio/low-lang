// @opt_budget(statements ...) (opt._budget) : les instructions du module (exprs.walk, les closures
// comprises) sans les passes puis avec elles, un Applied "module" par limite, écrit après ceux des
// passes ; try(require) sans contrat ou d'un cœur inconnu refusé avant toute simulation, la portée
// rendue telle qu'écrite (Scope.written : licm défait).
@opt_budget(statements <= +40%, statements < 90)

struct P {
    x: u64
    y: u64
}

fn fold(comptime T: type, a: ptr<T>, n: u64, comptime f: fn(T, T) -> T) -> T {
    var acc: T = 0
    for (var i: u64 = 0; i < n; i += 1) {
        acc = f(acc, a[i])
    }
    return acc
}

fn scaled(p: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    @opt(licm, try(require))
    for (var i: u64 = 0; i < n; i += 1) {
        s += p[i] * (n + 1)
    }
    return s
}

fn moved(p: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    @opt(licm)
    for (var i: u64 = 0; i < n; i += 1) {
        s += p[i] * (n + 3)
    }
    return s
}

fn core(p: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    @opt(cse, try(require(zen5: cycles_per_iter <= 2.5, spills_per_iter)), licm)
    for (var i: u64 = 0; i < n; i += 1) {
        s += p[i] * (n + 2) + p[i] * (n + 2)
    }
    return s
}

@opt(sroa(q))
fn pair(a: u64, b: u64) -> u64 {
    var q: P
    q.x = a
    q.y = b
    return q.x + q.y
}

fn sum(a: ptr<u64>, n: u64) -> u64 {
    return fold(u64, a, n, |x, y| x + y)
}
