// A global array named in the address of a written instruction, [G] or [G + 32]: comptime gives
// the function a pointer G = &G (used_names counts address terms), and views.globals_at places the
// address at [rip + G + 32] (views._placed), the pointer gone.

global SPEC: [u8; 64] align 32
global TB: [u8; 32] align 32

fn hits(p: ptr<u8>) -> u64 for x86_64 {
    var v: u8x32 = p[0]
    var q: u8x32
    var b: u8x32
    vpcmpeqb q, v, [SPEC]
    vpcmpeqb b, v, [SPEC + 32]
    vpor q, q, b
    vpand q, q, [TB]
    var m: u64
    vpmovmskb m, q
    return m
}

fn hits_kept(p: ptr<u8>, i: u64) -> u64 for x86_64 {
    var v: u8x32 = p[0]
    var q: u8x32
    vpcmpeqb q, v, [SPEC + 32]
    var m: u64
    vpmovmskb m, q
    return m + u64(SPEC[i])
}
