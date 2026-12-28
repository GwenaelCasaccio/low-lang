// A generic struct with comptime number parameters (Ring<T, N>, generics.number): the instance
// Ring__u32_8, its [T; N] field sized; generic functions given the same numbers.

const SLOTS = 16

struct Ring(comptime T: type, comptime N: u64) {
    head: u64
    tail: u64
    slots: [T; N]
}

fn push(comptime T: type, comptime N: u64, r: ptr<Ring<T, N>>, x: T) -> u64 {
    if (r[0].head - r[0].tail == N) {
        return 0
    }
    r[0].slots[r[0].head & (N - 1)] = x
    r[0].head += 1
    return 1
}

fn pop(comptime T: type, comptime N: u64, r: ptr<Ring<T, N>>) -> T {
    var x: T = r[0].slots[r[0].tail % N]
    r[0].tail += 1
    return x
}

fn use(a: ptr<Ring<u32, 8>>, b: ptr<Ring<u64, SLOTS>>, v: u32) -> u64 {
    var got: u64 = push(u32, 8, a, v) + push(u64, SLOTS, b, 5)
    return got + u64(pop(u32, 8, a)) + pop(u64, SLOTS, b)
}
