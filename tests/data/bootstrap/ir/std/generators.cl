// The std's generators, fused into their callers: bitset_each (nested loops, a yield of a
// computed value) and map_each (a generic gen fn, its instance yielding a pointer to a slot).

import std.bitset
import std.map

fn total(b: ptr<Bitset>) -> u64 {
    var s: u64 = 0
    for (i in bitset_each(b)) {
        s += i
    }
    return s
}

fn sum_values(m: ptr<Map<u64, u64>>) -> u64 {
    var s: u64 = 0
    for (slot in map_each(u64, u64, m)) {
        s += slot[0].value
    }
    return s
}
