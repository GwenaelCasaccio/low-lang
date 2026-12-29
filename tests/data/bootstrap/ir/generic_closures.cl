// A closure written in the body of a generic function (std.search lower_bound): the instance copies
// it (parameters, body, captures) and substitutes its types; it is then made like any closure given
// to a `comptime f: fn(...)` parameter, its captures passed after the arguments.

fn pp(comptime T: type, a: ptr<T>, n: u64, comptime pred: fn(T) -> bool) -> u64 {
    var i: u64 = 0
    while (i < n) {
        if (!pred(a[i])) {
            return i
        }
        i += 1
    }
    return n
}

fn lb(comptime T: type, a: ptr<T>, n: u64, x: T) -> u64 {
    return tail pp(T, a, n, |y| [x] y < x)
}

fn both(comptime T: type, a: ptr<T>, n: u64, x: T) -> u64 {
    var r: u64 = pp(T, a, n, |y| [x] y <= x)
    return r + pp(T, a, n, |y| y != y)
}

fn main_like(a: ptr<u32>, x: u32, b: ptr<i64>, y: i64, n: u64) -> u64 {
    return lb(u32, a, n, x) + lb(i64, b, n, y) + both(u32, a, n, x)
}
