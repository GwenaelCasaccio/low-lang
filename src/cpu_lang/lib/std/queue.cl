// std.queue : une file de priorité, un tas binaire dans un Vec<T> (#283).
//
//   import std.queue
//   var q: Vec<u64>
//   vec_init(u64, &q)
//   queue_push(u64, &q, &h, 7, |a, b| a < b)      // 0 : le tas (std.alloc) refuse, q est intact
//   var x: Option<u64> = queue_pop(u64, &q, |a, b| a < b)   // le plus petit, None : vide
//   var y: Option<u64> = vec_at(u64, &q, 0)       // le regarder sans le retirer
//   queue_make(u64, xs.ptr, xs.len, |a, b| a < b) // un tableau quelconque devient un tas, en n
//
// before(a, b) : a sort avant b. La même à chaque appel sur une file : ce n'est pas vérifié. Deux
// éléments égaux sortent dans un ordre quelconque.
//
// Retirer descend le trou jusqu'en bas en suivant le plus petit des deux enfants, sans branchement,
// puis remonte le dernier élément à sa place : il vient du bas, il y reste presque toujours.
@safety(ptr)
import std.array

// x monte depuis la place vide hole
@inline
fn _queue_up(comptime T: type, a: ptr<T>, start: u64, x: T, comptime before: fn(T, T) -> bool) {
    var hole: u64 = start
    while (hole > 0) {
        var parent: u64 = (hole - 1) >> 1
        if (!before(x, unsafe { a[parent] })) {
            break
        }
        @copy
        unsafe { a[hole] = a[parent] }
        hole = parent
    }
    @copy
    unsafe { a[hole] = x }
}

// La place vide top descend jusqu'à une feuille de a[0..n] ; rend cette feuille
@inline
fn _queue_down(comptime T: type, a: ptr<T>, n: u64, top: u64, comptime before: fn(T, T) -> bool) -> u64 {
    var hole: u64 = top
    var child: u64 = 2 * top + 2
    while (child < n) {
        unsafe { var left: bool = before(a[child - 1], a[child]) }
        child -= u64(left)
        @copy
        unsafe { a[hole] = a[child] }
        hole = child
        child = 2 * child + 2
    }
    if (child == n) {                              // un seul enfant, le dernier
        @copy
        unsafe { a[hole] = a[child - 1] }
        hole = child - 1
    }
    return hole
}

fn queue_push(comptime T: type, v: ptr<Vec<T>>, h: ptr<Heap>, x: T, comptime before: fn(T, T) -> bool) -> bool {
    var n: u64 = v[0].len
    if (n == v[0].cap) {
        if (vec_reserve(T, v, h, 1) == 0) {
            return 0
        }
    }
    v[0].len = n + 1
    _queue_up(T, v[0].data, n, x, before)
    return 1
}

fn queue_pop(comptime T: type, v: ptr<Vec<T>>, comptime before: fn(T, T) -> bool) -> Option<T> {
    var n: u64 = v[0].len
    if (n == 0) {
        return Option.None
    }
    n -= 1
    v[0].len = n
    var a: ptr<T> = v[0].data
    var first: T
    @copy
    first = a[0]
    if (n > 0) {
        var last: T
        @copy
        unsafe { last = a[n] }
        var hole: u64 = _queue_down(T, a, n, 0, before)
        _queue_up(T, a, hole, last, before)
    }
    return Option.Some(first)
}

// Les n éléments de a, dans un ordre quelconque, deviennent un tas
fn queue_make(comptime T: type, a: ptr<T>, n: u64, comptime before: fn(T, T) -> bool) {
    var start: u64 = n >> 1
    while (start > 0) {
        start -= 1
        var x: T
        @copy
        unsafe { x = a[start] }
        var hole: u64 = start
        var child: u64 = 2 * start + 1
        while (child < n) {
            if (child + 1 < n) {
                unsafe { var right: bool = before(a[child + 1], a[child]) }
                child += u64(right)
            }
            if (!before(unsafe { a[child] }, x)) {
                break
            }
            @copy
            unsafe { a[hole] = a[child] }
            hole = child
            child = 2 * child + 1
        }
        @copy
        unsafe { a[hole] = x }
    }
}

// --- tests ----------------------------------------------------------------------------------

struct _Task {
    due: u64
    id: u64
    cost: f64
}

test "les plus petits d'abord" {
    var h: Heap
    assert(heap_init(&h, 1 << 30))
    var q: Vec<u64>
    vec_init(u64, &q)
    var none: Option<u64> = queue_pop(u64, &q, |a, b| a < b)
    assert(none.tag == Option.None)
    var n: u64 = 1
    while (n <= 40) {
        var x: u64 = n
        var sum_in: u64 = 0
        var i: u64 = 0
        while (i < n) {
            x = x * 6364136223846793005 + 1442695040888963407
            var r: u64 = x >> 40
            var y: u64 = r % 50
            sum_in += y
            assert(queue_push(u64, &q, &h, y, |a, b| a < b))
            i += 1
        }
        var last: u64 = 0
        i = 0
        while (i < n) {
            var o: Option<u64> = queue_pop(u64, &q, |a, b| a < b)
            assert(o.tag == Option.Some)
            assert(o.Some >= last)
            last = o.Some
            sum_in -= last
            i += 1
        }
        assert(sum_in == 0)
        assert(q.len == 0)
        n += 1
    }
    heap_release(&h)
}

test "queue_make, des structs, le plus grand d'abord" {
    var h: Heap
    assert(heap_init(&h, 1 << 30))
    var q: Vec<_Task>
    vec_init(_Task, &q)
    var t: _Task
    var i: u64 = 0
    while (i < 1000) {
        var r: u64 = i * 7919
        t.due = r % 1000
        t.id = i
        t.cost = 1.5
        assert(vec_push(_Task, &q, &h, t))
        i += 1
    }
    queue_make(_Task, q.data, q.len, |a, b| a.due > b.due)
    i = 1000
    while (i > 0) {
        i -= 1
        var o: Option<_Task> = queue_pop(_Task, &q, |a, b| a.due > b.due)
        assert(o.Some.due == i)
        assert(o.Some.cost == 1.5)
    }
    heap_release(&h)
}
