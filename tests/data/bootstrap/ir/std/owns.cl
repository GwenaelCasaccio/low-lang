// own<T> checked by owns.check (consumed once on every path, lent by ref<T>), then erased to
// ptr<T>: own(p), raw(x) and leak(x) gone, the types rewritten in the dump.

import std.alloc

struct Cell {
    v: u64
}

fn peek(c: ref<Cell>) -> u64 {
    return c[0].v
}

fn make(h: ptr<Heap>, v: u64) -> own<Cell> {
    var c: own<Cell> = alloc_own_or_exit(Cell, h, 1)
    c[0].v = v
    return c
}

fn give(h: ptr<Heap>, c: own<Cell>) {
    dealloc_own(Cell, h, c, 1)
}

fn run(h: ptr<Heap>, n: u64) -> u64 {
    var s: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        var c: own<Cell> = make(h, i)
        s += peek(c)
        if (i % 2 == 0) {
            give(h, c)
        } else {
            dealloc_own(Cell, h, c, 1)
        }
    }
    var k: own<Cell> = make(h, 40)
    defer give(h, k)
    s += peek(k)
    var m: own<Cell> = make(h, 2)
    var a: u64 = u64(raw(m))
    var w: own<Cell> = own(ptr<Cell>(a))
    s += w[0].v
    leak(w)
    return s
}

test "owns" {
    var h: Heap
    assert(heap_init(&h, 1 << 16))
    assert(run(&h, 4) == 48)
}
