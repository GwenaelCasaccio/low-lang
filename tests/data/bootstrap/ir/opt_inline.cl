// @opt(inline(...)): the calls of the scope replaced by copies of the callee's body, one level
// (inline(add)), or down to the leaves (depth <= 3: twice and its call to add copied too); the
// names of the copies numbered after those already taken (add.1 left by @inline). Refused and
// reported under try: no call in the scope, a recursion, a depth over its limit.

fn add(x: u64, y: u64) -> u64 {
    return x + y
}

fn twice(x: u64) -> u64 {
    var t: u64 = add(x, x)
    return t
}

fn down(n: u64) -> u64 {
    if (n == 0) {
        return 0
    }
    var r: u64 = down(n - 1)
    return r + 1
}

@inline
fn step(x: u64) -> u64 {
    return x + 7
}

@opt(inline(add))
fn one(a: u64, b: u64) -> u64 {
    var s: u64 = add(a, b)
    var u: u64 = step(s)
    s = add(s, u)
    return s
}

@opt(inline(twice, depth <= 3), try(inline(down)), try(inline(down, depth <= 2)))
fn deep(a: u64) -> u64 {
    var v: u64 = twice(a)
    var w: u64 = down(v)
    return v + w
}

@opt(try(inline(twice, depth <= 1)), try(inline(nothing)), try(inline(add, width <= 2)))
fn kept(a: u64) -> u64 {
    var v: u64 = twice(a)
    return v
}
