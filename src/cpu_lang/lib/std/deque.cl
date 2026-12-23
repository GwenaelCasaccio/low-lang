// std.deque : Deque<T>, une file à deux bouts (#283).
//
//   import std.deque
//   var d: Deque<u64>
//   deque_init(u64, &d)                           // vide : rien d'alloué
//   if (deque_push_back(u64, &d, &h, 42) == 0) { ... }   // 0 : le tas refuse, d est intact
//   deque_push_front(u64, &d, &h, 41)
//   var x: Option<u64> = deque_pop_front(u64, &d) // None : vide ; deque_pop_back aussi
//   var y: Option<u64> = deque_at(u64, &d, 3)     // le 4e depuis l'avant
//   var n: u64 = deque_len(u64, &d)
//   deque_free(u64, &d, &h)
//   deque_drop(Node, &owned, &h)                 // une Deque<own<Node>> : chaque élément par Drop
//
// Un anneau : head et tail comptent sans jamais revenir à 0, l'élément i est à la place
// (head + i) & (cap - 1), la longueur est tail - head. Ajouter derrière n'écrit que tail, retirer
// devant que head : l'un n'attend pas l'autre. La capacité est une puissance de deux. Plein, il double ; les éléments sont remis dans l'ordre dans
// le bloc neuf. Comme pour Vec (#281), le tas est passé à chaque appel qui peut allouer.
@safety(ptr)
import std.alloc
import std.mem
import std.option

struct Deque(comptime T: type) {
    data: ptr<T>
    head: u64                        // modulo 2^64, comme tail
    tail: u64
    cap: u64
    mask: u64                        // cap - 1
}

fn deque_init(comptime T: type, d: ptr<Deque<T>>) {
    unsafe { d[0].data = ptr<T>(align_of(T)) }  // vide : une adresse alignée jamais lue, pas 0 (ptr<T> n'est jamais nul, #82)
    d[0].head = 0
    d[0].tail = 0
    d[0].cap = 0
    d[0].mask = 0
}

@inline
fn deque_len(comptime T: type, d: ptr<Deque<T>>) -> u64 {
    return d[0].tail - d[0].head
}

fn deque_free(comptime T: type, d: ptr<Deque<T>>, h: ptr<Heap>) {
    if (d[0].cap != 0) {
        dealloc(T, h, d[0].data, d[0].cap)
    }
    deque_init(T, d)
}

// Une Deque<own<T>> (#660) : chaque élément par T.drop (std.alloc, Drop), puis l'anneau. Elle se
// remplit par deque_push_back(own<T>, &d, h, x), qui consomme x.
fn deque_drop(comptime T: Drop, d: ptr<Deque<own<T>>>, h: ptr<Heap>) {
    var p: ptr<ptr<T>> = d[0].data
    var mask: u64 = d[0].mask
    var end: u64 = d[0].tail
    for (var i: u64 = d[0].head; i != end; i += 1) {
        T.drop(own(p[i & mask]), h)
    }
    deque_free(ptr<T>, d, h)
}

// De la place pour more éléments de plus. 0 : refusé, d intact.
fn deque_reserve(comptime T: type, d: ptr<Deque<T>>, h: ptr<Heap>, more: u64) -> bool {
    var len: u64 = d[0].tail - d[0].head
    var old: u64 = d[0].cap
    if (more <= old - len) {
        return 1
    }
    if (more > HEAP_MAX_BYTES) {
        return 0                     // len + more déborderait
    }
    var cap: u64 = old * 2
    if (cap == 0) {
        cap = 8
    }
    while (cap < len + more) {
        cap = cap * 2
    }
    var o: Option<ptr<T>> = alloc(T, h, cap)
    if (o.tag == Option.None) {
        return 0
    }
    var p: ptr<T> = o.Some
    if (old != 0) {
        var from: ptr<T> = d[0].data
        var head: u64 = d[0].head & (old - 1)
        var first: u64 = old - head              // de l'avant au bout du bloc, puis le reste
        if (first > len) {
            first = len
        }
        unsafe { copy(T, p, &from[head], first) }
        unsafe { copy(T, &p[first], from, len - first) }
        dealloc(T, h, from, old)
    }
    d[0].data = p
    d[0].head = 0
    d[0].tail = len
    d[0].cap = cap
    d[0].mask = cap - 1
    return 1
}

fn _deque_back_slow(comptime T: type, d: ptr<Deque<T>>, h: ptr<Heap>, x: T) -> bool {
    if (deque_reserve(T, d, h, 1) == 0) {
        return 0
    }
    return deque_push_back(T, d, h, x)
}

fn _deque_front_slow(comptime T: type, d: ptr<Deque<T>>, h: ptr<Heap>, x: T) -> bool {
    if (deque_reserve(T, d, h, 1) == 0) {
        return 0
    }
    return deque_push_front(T, d, h, x)
}

// x après le dernier. 0 : le tas refuse, d intact.
@inline
fn deque_push_back(comptime T: type, d: ptr<Deque<T>>, h: ptr<Heap>, x: T) -> bool {
    var end: u64 = d[0].tail
    var cap: u64 = d[0].cap
    @cold
    if (end - d[0].head == cap) {
        return tail _deque_back_slow(T, d, h, x)
    }
    var at: u64 = end & d[0].mask
    var p: ptr<T> = d[0].data
    @copy
    unsafe { p[at] = x }
    d[0].tail = end + 1
    return 1
}

// x avant le premier. 0 : le tas refuse, d intact.
@inline
fn deque_push_front(comptime T: type, d: ptr<Deque<T>>, h: ptr<Heap>, x: T) -> bool {
    var head: u64 = d[0].head
    var cap: u64 = d[0].cap
    @cold
    if (d[0].tail - head == cap) {
        return tail _deque_front_slow(T, d, h, x)
    }
    head -= 1
    var at: u64 = head & d[0].mask
    var p: ptr<T> = d[0].data
    @copy
    unsafe { p[at] = x }
    d[0].head = head
    return 1
}

@inline
fn deque_pop_front(comptime T: type, d: ptr<Deque<T>>) -> Option<T> {
    var head: u64 = d[0].head
    if (head == d[0].tail) {
        return Option.None
    }
    d[0].head = head + 1
    var at: u64 = head & d[0].mask
    var p: ptr<T> = d[0].data
    unsafe { return Option.Some(p[at]) }
}

@inline
fn deque_pop_back(comptime T: type, d: ptr<Deque<T>>) -> Option<T> {
    var end: u64 = d[0].tail
    if (end == d[0].head) {
        return Option.None
    }
    end -= 1
    d[0].tail = end
    var at: u64 = end & d[0].mask
    var p: ptr<T> = d[0].data
    unsafe { return Option.Some(p[at]) }
}

// L'élément i depuis l'avant, None au-delà du dernier
@inline
fn deque_at(comptime T: type, d: ptr<Deque<T>>, i: u64) -> Option<T> {
    var head: u64 = d[0].head
    if (i >= d[0].tail - head) {
        return Option.None
    }
    var at: u64 = (head + i) & d[0].mask
    var p: ptr<T> = d[0].data
    unsafe { return Option.Some(p[at]) }
}

// --- tests ----------------------------------------------------------------------------------

struct _Job {
    id: u64
    cost: f64
    kind: u32
}

test "les deux bouts, contre un tableau" {
    var h: Heap
    assert(heap_init(&h, 1 << 30))
    var d: Deque<u64>
    deque_init(u64, &d)
    var none: Option<u64> = deque_pop_front(u64, &d)
    assert(none.tag == Option.None)
    var m: [u64; 4096]                // les mêmes éléments, m[lo..hi]
    var lo: u64 = 2048
    var hi: u64 = 2048
    var x: u64 = 1
    var i: u64 = 0
    while (i < 3000) {
        x = x * 6364136223846793005 + 1442695040888963407
        var r: u64 = x >> 33
        var what: u64 = r % 5
        if (what < 2) {
            assert(deque_push_back(u64, &d, &h, i))
            m[hi] = i
            hi += 1
        }
        if (what == 2) {
            assert(deque_push_front(u64, &d, &h, i))
            lo -= 1
            m[lo] = i
        }
        if (what == 3 && lo < hi) {
            var a: Option<u64> = deque_pop_front(u64, &d)
            assert(a.Some == m[lo])
            lo += 1
        }
        if (what == 4 && lo < hi) {
            var b: Option<u64> = deque_pop_back(u64, &d)
            hi -= 1
            assert(b.Some == m[hi])
        }
        var len: u64 = deque_len(u64, &d)
        assert(len == hi - lo)
        i += 1
    }
    var k: u64 = 0
    while (k < hi - lo) {
        var c: Option<u64> = deque_at(u64, &d, k)
        assert(c.Some == m[lo + k])
        k += 1
    }
    var out: Option<u64> = deque_at(u64, &d, hi - lo)
    assert(out.tag == Option.None)
    deque_free(u64, &d, &h)
    heap_release(&h)
}

test "des structs, et un tas qui refuse" {
    var h: Heap
    assert(heap_init(&h, 1 << 30))
    var d: Deque<_Job>
    deque_init(_Job, &d)
    var j: _Job
    j.cost = 0.5
    j.kind = 3
    var i: u64 = 0
    while (i < 100) {
        j.id = i
        assert(deque_push_front(_Job, &d, &h, j))
        i += 1
    }
    var a: Option<_Job> = deque_pop_back(_Job, &d)
    assert(a.Some.id == 0)
    assert(a.Some.cost == 0.5)
    var b: Option<_Job> = deque_pop_front(_Job, &d)
    assert(b.Some.id == 99)
    deque_free(_Job, &d, &h)
    heap_release(&h)
    var mem: [u64; 256]
    var small: Heap
    assert(heap_init_in(&small, ptr<u8>(&mem[0]), 2048))
    var e: Deque<u64>
    deque_init(u64, &e)
    var n: u64 = 0
    while (deque_push_back(u64, &e, &small, n) != 0 && n < 1000) {
        n += 1
    }
    assert(n < 256)
    var left: u64 = deque_len(u64, &e)
    assert(left == n)
    var c: Option<u64> = deque_pop_front(u64, &e)
    assert(c.Some == 0)
}
