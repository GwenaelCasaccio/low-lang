// A scalar global initialized by a const holds the const's value (#865): read with mov / ldr,
// not taken for a string (lea of its address).
const NONE = 0xFFFFFFFFFFFFFFFF
const K = 7
const K2 = K
global G: u64 = NONE
global H: i64 = K

fn f(x: u64) -> u64 {
    if (G == NONE) {
        return x + u64(H) + K2
    }
    return 1
}
