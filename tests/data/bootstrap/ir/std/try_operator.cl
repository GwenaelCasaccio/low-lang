// f(a)? (regunions.try_): the call into a tryN union, its failure returned under
// @branch(taken = 0.01), then the success's value; var x = f(a)?, x = f(a)?, f(a)? alone. The
// failure passes as it came for the same union, as Prefix.None when it carries nothing, as
// Prefix.Err(e) otherwise; a niche (Option<ptr<u64>>) compares its carrier with 0.

import std.option

fn f(a: u64, b: u64) -> Result<u64, u64> {
    if (a == 0) {
        return Result.Err(1)
    }
    return Result.Ok((a - b) >> 2)
}

fn g(a: u64) -> Result<u64, u64> {
    var x: u64 = f(a, 3)?
    var y: u64 = 0
    y = f(x, 1)?
    f(y, 2)?
    return Result.Ok(x + y)
}

fn h(p: ptr<u64>) -> Option<ptr<u64>> {
    if (p[0] == 0) {
        return Option.None
    }
    return Option.Some(p)
}

fn k(p: ptr<u64>) -> Option<u64> {
    var q: ptr<u64> = h(p)?
    return Option.Some(q[1])
}

fn widen(a: u64) -> Result<u32, u64> {
    var x: u64 = f(a, 1)?
    return Result.Ok(u32(x))
}

fn first(p: ptr<u64>) -> Option<u64> {
    var x: u64 = k(p)?
    for (var i: u64 = 0; i < 3; i += 1) {
        var q: ptr<u64> = h(p)?
        x += q[i]
    }
    return Option.Some(x)
}
