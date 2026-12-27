// &c[0].p[0].heap : le maillon chargé d'abord dans un ptr<T> (Ref(calls(target))), puis &__c[0].heap
struct H {
    used: u64
    cap: u64
}

struct P {
    k: u64
    heap: H
}

struct C {
    n: u64
    p: ptr<P>
}

fn bump(h: ptr<H>, v: u64) {
    h[0].used += v
}

fn grow(c: ptr<C>, at: u64) {
    while (c[0].n <= at) {
        bump(&c[0].p[0].heap, at)
        c[0].n += 1
    }
}

fn addr(c: ptr<C>) -> ptr<u64> {
    var q: ptr<u64> = &c[0].p[1].k
    return q
}
