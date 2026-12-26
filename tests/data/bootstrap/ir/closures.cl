// une closure donnée à comptime f: fn(...) (generics.function_arg) : une fonction g__closureN__f faite
// avant les autres arguments, l'instance nommée g__u64_closure1 avec instance="g(T = u64, f = |x, y|
// x + y)", chaque f(x) un inline closure(x) ; ses captures [k] des paramètres f__k de l'instance, une
// closure repassée à une autre générique les renommant g__k (relay -> fold) ; _in_reductions : acc =
// f(acc, a[i]) et if (less(x, a[j - 1])) écrits avec son expression ; la closure recopiée, rien à elle.

fn fold(comptime T: type, a: ptr<T>, n: u64, comptime f: fn(T, T) -> T) -> T {
    var acc: T = 0
    for (var i: u64 = 0; i < n; i += 1) {
        acc = f(acc, a[i])
    }
    return acc
}

fn relay(a: ptr<u64>, n: u64, comptime g: fn(u64, u64) -> u64) -> u64 {
    return fold(u64, a, n, g) + 1
}

fn ins(comptime T: type, a: ptr<T>, n: u64, comptime less: fn(T, T) -> bool) {
    for (var i: u64 = 1; i < n; i += 1) {
        var x: T = a[i]
        var j: u64 = i
        while (j > 0 && less(x, a[j - 1])) {
            a[j] = a[j - 1]
            j -= 1
        }
        a[j] = x
    }
}

fn srt(comptime T: type, a: ptr<T>, n: u64, comptime less: fn(T, T) -> bool) {
    if (n < 2) {
        return
    }
    ins(T, a, n, less)
}

fn pick(comptime T: type, a: T, b: T, comptime f: fn(T, T) -> bool) -> T {
    var r: T = b
    if (f(a, b)) {
        r = a
    }
    return r
}

fn scale(comptime T: type, n: u64, comptime f: fn(u64) -> T) -> T {
    var s: T = 0
    for (var i: u64 = 0; i < n; i += 1) {
        s += f(i) >> 1
    }
    return s
}

fn twice(x: u64) -> u64 {
    return x * 2
}

fn main(a: ptr<u64>, b: ptr<u8>, n: u64, k: u64) -> u64 {
    var r: u64 = fold(u64, a, n, |x, y| x + y)
    r += fold(u64, a, n, |x, y| [k] x * k + y)
    r += relay(a, n, |x, y| [k] twice(x) + y + k)
    srt(u64, a, n, |x, y| x < y)
    ins(u8, b, n, |x, y| x > y)
    r = pick(u64, r, k, |x, y| x >= y)
    var q: u8 = scale(u8, n, |i| u8(i * 3))
    return r + u64(q)
}
