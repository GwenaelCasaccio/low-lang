// rc<T> lowered by rcs.lower before owns.check: borrowed parameters (ref<T>), clones fused with
// their drops, rc_unique / rc_make_mut known alone, a frozen rc, a reused block and an rc field
// released by a generated _rc_drop__S.

import std.alloc
import std.rc

struct Point {
    x: u64
    y: u64
}

struct Pair {
    a: rc<Point>
    b: ?rc<Point>
}

fn sum(p: rc<Point>) -> u64 {
    var s: u64 = p[0].x + p[0].y
    rc_drop(p)
    return s
}

fn keep(p: rc<Point>) -> rc<Point> {
    return p
}

fn twice(h: ptr<Heap>) -> u64 {
    var a: rc<Point> = rc_new(Point, h)
    a[0].x = 3
    a[0].y = 4
    var t: u64 = sum(rc_clone(a))
    var b: rc<Point> = rc_clone(a)
    t += b[0].x
    rc_drop(b)
    var c: rc<Point> = keep(rc_clone(a))
    var n: u64 = rc_count(a)
    rc_drop(c)
    rc_drop(a)
    return t * 100 + n
}

fn mutate(h: ptr<Heap>) -> u64 {
    var a: rc<Point> = rc_new(Point, h)
    a[0].x = 1
    var alone: bool = rc_unique(a)
    var m: rc<Point> = rc_make_mut(a)
    m[0].y = 2
    var r: u64 = m[0].x + m[0].y
    rc_drop(m)
    var d: rc<Point> = rc_new(Point, h)
    d[0].x = 5
    r += d[0].x
    rc_drop(d)
    if (alone) {
        r += 10
    }
    return r
}

fn frozen(h: ptr<Heap>) -> u64 {
    var a: rc<Point> = rc_new(Point, h)
    a[0].x = 7
    var f: rc<Point, frozen> = rc_freeze(a)
    var g: rc<Point, frozen> = rc_clone(f)
    var r: u64 = f[0].x + g[0].x
    rc_drop(g)
    rc_drop(f)
    return r
}

fn pair(h: ptr<Heap>) -> u64 {
    var a: rc<Point> = rc_new(Point, h)
    a[0].x = 2
    var q: rc<Pair> = rc_new(Pair, h)
    q[0].a = rc_clone(a)
    q[0].b = 0
    var before: u64 = rc_count(a)
    rc_drop(q)
    var after: u64 = rc_count(a)
    rc_drop(a)
    return before * 10 + after
}

test "rc counts" {
    var h: Heap
    assert(heap_init(&h, 1 << 16))
    assert(twice(&h) == 1002)
    assert(mutate(&h) == 18)
    assert(frozen(&h) == 14)
    assert(pair(&h) == 21)
}
