// global arrays of an imported module: a literal size (the number itself, not a node) and a named
// one (its const kept with it)
const NAMED = 16

global BIG: [u8; 268435456]
global SMALL: [u64; 128]
global BYNAME: [u32; NAMED]

fn big_at(i: u64) -> u8 {
    return BIG[i]
}

fn small_at(i: u64) -> u64 {
    return SMALL[i & 127] + u64(BYNAME[i & 15])
}
