// `global T: [u8; 32] align 32 = [...]`: the alignment shows in the dump (align=32, before
// module=); only codegen uses it, to place the data (exprs.global_alignment).

global T: [u8; 8] align 32 = [1, 2, 3, 4, 5, 6, 7, 8]
global U: [u64; 4] align 64
global V: [u8; 4] = [9, 8, 7, 6]

fn mix(i: u64) -> u64 {
    U[i & 3] = u64(T[i & 7])
    return U[i & 3] + u64(V[i & 3])
}

test "aligned globals" {
    assert(mix(2) == 3 + 7)
}
