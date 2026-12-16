// std.deque, std.queue et std.bitset (#283) contre libstdc++ : std::deque, std::priority_queue et
// std::bitset.
//
//   cpu-lang bench bench/containers.cl --against --method tsc --uarch all --reps 3
//
// deque_fifo : une file de 1 000 éléments, un ajouté derrière, un retiré devant. deque_grow : remplir
// depuis vide par les deux bouts, puis vider. queue_churn : une file de 4 096 clés au hasard, la plus
// petite retirée, une plus grande ajoutée (un ordonnanceur). queue_sort : n clés ajoutées puis toutes
// retirées. queue_build : un tableau devient un tas. bits_* : 262 144 bits, 32 Kio ; bits_each, un sur 16 présent.

import std.bitset
import std.deque
import std.queue

global _READY: [u64; 4]
global _HEAP: [Heap; 1]
global _FIFO: [Deque<u64>; 1]
global _QUEUE: [Vec<u64>; 1]
global _BITS: [Bitset; 2]

fn _mix(i: u64) -> u64 {
    var z: u64 = (i + 1) * 11400714819323198485
    z = (z ^ (z >> 30)) * 13787848793156543929
    z = (z ^ (z >> 27)) * 10723151780598845931
    return z ^ (z >> 31)
}

fn _heap() -> ptr<Heap> {
    if (_READY[0] == 0) {
        _READY[0] = 1
        heap_init(&_HEAP[0], 1 << 28)
    }
    return &_HEAP[0]
}

@data(n = 8192, keep = 1)
@expect(golden_cove: vs_c <= 0.95)
@expect(gracemont: vs_c <= 1.75)
@expect(neoverse_n2: vs_c <= 1.5)
fn deque_fifo(n: u64) -> u64 {
    var h: ptr<Heap> = _heap()
    var d: ptr<Deque<u64>> = &_FIFO[0]
    if (_READY[1] == 0) {
        _READY[1] = 1
        deque_init(u64, d)
        for (var k: u64 = 0; k < 1000; k += 1) {
            deque_push_back(u64, d, h, k)
        }
    }
    var s: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        deque_push_back(u64, d, h, i)
        var o: Option<u64> = deque_pop_front(u64, d)
        if (o.tag == Option.Some) {
            s += o.Some
        }
    }
    return s
}

@data(n = 4096, keep = 1)
@expect(golden_cove: vs_c <= 1.2)
@expect(gracemont: vs_c <= 1.7)
@expect(neoverse_n2: vs_c <= 1.5)
fn deque_grow(n: u64) -> u64 {
    var h: ptr<Heap> = _heap()
    var d: Deque<u64>
    deque_init(u64, &d)
    for (var i: u64 = 0; i < n; i += 1) {
        deque_push_back(u64, &d, h, i)
        deque_push_front(u64, &d, h, i)
    }
    var s: u64 = 0
    var all: u64 = 2 * n
    for (var j: u64 = 0; j < all; j += 1) {
        var o: Option<u64> = deque_pop_back(u64, &d)
        s = (s ^ o.Some) + 1
    }
    deque_free(u64, &d, h)
    return s
}

@data(n = 4096, keep = 1)
@expect(golden_cove: vs_c <= 0.9)
@expect(gracemont: vs_c <= 0.9)
@expect(neoverse_n2: vs_c <= 1.1)
fn queue_churn(n: u64) -> u64 {
    var h: ptr<Heap> = _heap()
    var q: ptr<Vec<u64>> = &_QUEUE[0]
    if (_READY[2] == 0) {
        _READY[2] = 1
        vec_init(u64, q)
        for (var k: u64 = 0; k < 4096; k += 1) {
            var x: u64 = _mix(k) >> 44
            queue_push(u64, q, h, x, |a, b| a < b)
        }
    }
    var s: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        var o: Option<u64> = queue_pop(u64, q, |a, b| a < b)
        var first: u64 = o.Some
        s += first
        var y: u64 = _mix(i) >> 44
        queue_push(u64, q, h, first + y, |a, b| a < b)
    }
    return s
}

@data(n = 4096, keep = 1)
@expect(golden_cove: vs_c <= 1.15)
@expect(gracemont: vs_c <= 1.0)
@expect(neoverse_n2: vs_c <= 1.2)
fn queue_sort(n: u64) -> u64 {
    var h: ptr<Heap> = _heap()
    var q: Vec<u64>
    vec_init(u64, &q)
    vec_reserve(u64, &q, h, n)
    for (var i: u64 = 0; i < n; i += 1) {
        var x: u64 = _mix(i)
        queue_push(u64, &q, h, x, |a, b| a < b)
    }
    var s: u64 = 0
    while (q.len != 0) {
        var o: Option<u64> = queue_pop(u64, &q, |a, b| a < b)
        s = (s ^ o.Some) + 1
    }
    vec_free(u64, &q, h)
    return s
}

@data(n = 4096)
@expect(golden_cove: vs_c <= 0.9)
@expect(gracemont: vs_c <= 0.8)
@expect(neoverse_n2: vs_c <= 1.7)
fn queue_build(a: ptr<u64>, n: u64) -> u64 {
    for (var i: u64 = 0; i < n; i += 1) {
        a[i] = _mix(i)
    }
    queue_make(u64, a, n, |x, y| x < y)
    return a[0]
}

fn _bits() -> ptr<Bitset> {
    var h: ptr<Heap> = _heap()
    if (_READY[3] == 0) {
        _READY[3] = 1
        bitset_init(&_BITS[0], h, 262144)
        bitset_init(&_BITS[1], h, 262144)
        for (var i: u64 = 0; i < 16384; i += 1) {
            var r: u64 = _mix(i)
            bitset_set(&_BITS[0], r & 262143)
            bitset_set(&_BITS[1], (r >> 18) & 262143)
        }
    }
    return &_BITS[0]
}

@data(n = 262144, keep = 1)
@expect(golden_cove: vs_c <= 1.1)
@expect(gracemont: vs_c <= 0.9)
@expect(neoverse_n2: vs_c <= 1.3)
fn bits_count(n: u64) -> u64 {
    var b: ptr<Bitset> = _bits()
    return bitset_count(b)
}

@data(n = 262144, keep = 1)
@expect(golden_cove: vs_c <= 1.15)
@expect(gracemont: vs_c <= 1.15)
@expect(neoverse_n2: vs_c <= 1.15)
fn bits_xor(n: u64) -> u64 {
    var b: ptr<Bitset> = _bits()
    bitset_xor(b, &_BITS[1])
    bitset_xor(b, &_BITS[1])
    return b[0].words[7]
}

@data(n = 262144, keep = 1)
@expect(golden_cove: vs_c <= 0.6)
@expect(gracemont: vs_c <= 0.5)
@expect(neoverse_n2: vs_c <= 0.9)
fn bits_each(n: u64) -> u64 {
    var b: ptr<Bitset> = _bits()
    var s: u64 = 0
    for (i in bitset_each(b)) {
        s = (s ^ i) + 1
    }
    return s
}
