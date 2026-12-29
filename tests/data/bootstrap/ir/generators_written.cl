// A fused loop whose body leaves the generator (break: a jmp to its end) is a function with
// written instructions; fields.promote still runs on it (Python runs it on every function): the
// copies of an @inline written function's parameters (var low.1.m = x) give way to x itself.

gen fn upto(n: u64) -> u64 {
    var i: u64 = 0
    while (i < n) {
        yield i
        i += 1
    }
}

@inline
fn low(m: u64) -> u64 for x86_64 {
    var k: u64
    tzcnt k, m
    return k
}

@inline
fn low(m: u64) -> u64 for aarch64 {
    var k: u64
    rbit k, m
    clz k, k
    return k
}

fn total(n: u64, stop: u64) -> u64 {
    var acc: u64 = 0
    for (x in upto(n)) {
        if (x > stop) {
            break
        }
        acc = acc + low(x + 8)
    }
    return acc
}

test "a fused loop with a break and an inlined instruction" {
    assert(total(10, 3) == 3 + 0 + 1 + 0)
}
