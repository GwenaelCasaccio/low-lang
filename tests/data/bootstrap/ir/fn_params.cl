// comptime f: fn(...) donné par le nom d'une fonction (generics.instance) : l'instance nommée d'après
// ses types puis ses fonctions (apply__u64_twice, fold__add), instance="fold(g = add)", chaque appel
// f(x) devenu twice(x) ; une fonction comptime repassée à une autre générique (outer -> fold).

fn twice(x: u64) -> u64 {
    return x * 2
}

fn add(x: u64, y: u64) -> u64 {
    return x + y
}

fn apply(comptime T: type, x: T, comptime f: fn(T) -> T) -> T {
    return f(f(x))
}

fn fold(a: ptr<u64>, n: u64, comptime g: fn(u64, u64) -> u64) -> u64 {
    var acc: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        acc = g(acc, a[i])
    }
    return acc
}

fn outer(a: ptr<u64>, n: u64, comptime g: fn(u64, u64) -> u64) -> u64 {
    return fold(a, n, g) + 1
}

fn effect(p: ptr<u64>, x: u64) {
    p[0] = x
}

fn each(p: ptr<u64>, n: u64, comptime f: fn(ptr<u64>, u64)) {
    for (var i: u64 = 0; i < n; i += 1) {
        f(p, i)
    }
}

fn main(a: ptr<u64>, n: u64) -> u64 {
    each(a, n, effect)
    var r: u64 = apply(u64, n, twice)
    r += fold(a, n, add) + outer(a, n, add)
    return r
}
