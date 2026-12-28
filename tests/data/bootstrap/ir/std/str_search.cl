// A struct-holding program that reaches std.str's str_eq (an unrolled @vectorize while: written
// instructions, labels, an overflow mode): structcalls walks past them, the names the instructions
// write counted as written.

import std.str

struct Key {
    at: u64
    len: u64
}

fn same(a: slice<u8>, b: slice<u8>) -> bool {
    return str_eq(a, b)
}

fn width(k: Key) -> u64 {
    return k.len - k.at
}
