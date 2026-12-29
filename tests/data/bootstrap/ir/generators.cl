// for (x in g(a)) is fused (generators.fuse): the generator's body is copied in, its variables
// renamed g.k.name, each yield becomes x = e and a copy of the loop's body. break jumps to g.k.fin,
// continue to g.k.suiteN (written jmp, forward labels); a constant argument never assigned in the
// generator is folded in; a yield of one of the generator's own variables needs no copy.

gen fn upto(n: u64) -> u64 {
    var i: u64 = 0
    var more: bool = 1
    while (more) {
        yield i
        i += 1
        if (i > n) {
            more = 0
        }
    }
}

gen fn pairs(a: u64, step: u64) -> u64 {
    var k: u64 = a
    while (k < a + 10) {
        yield k
        yield k * step
        if (k > 50) {
            return
        }
        k += 1
    }
}

fn total(n: u64) -> u64 {
    var s: u64 = 0
    for (x in upto(n)) {
        if (x == 3) {
            continue
        }
        s += x
    }
    return s
}

fn first_big(a: u64) -> u64 {
    var found: u64 = 0
    for (v in pairs(a, 3)) {
        var twice: u64 = v + v
        if (twice > 40) {
            found = v
            break
        }
    }
    return found
}

fn nested(n: u64) -> u64 {
    var s: u64 = 0
    for (x in upto(n)) {
        for (y in pairs(x, 2)) {
            s = s ^ (x + y)
        }
    }
    return s
}

test "fused generators" {
    assert(total(5) == 12)
    assert(first_big(1) == 21)
}
