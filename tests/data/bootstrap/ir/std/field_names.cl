// A field named like an imported function reaches it: modules._mentioned takes every word of the
// tree, s[0].eprint's field too, so std.io's eprint is compiled with the file (as v[0].data in
// std.array's vec_slice reaches elf.cl's data from bootstrap/astdump.cl).
import std.io

struct S {
    eprint: u64
}

fn first(s: ptr<S>) -> u64 {
    return s[0].eprint
}
