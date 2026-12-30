// A u32 view of a ptr<i32> (views.fold: u32@p[k]) is read with the type of p, sign-extended then
// brought back to u32, as Python does (#815).
fn f0(p: ptr<i32>, i: u64) -> u64 {
    var q0: ptr<u32> = ptr<u32>(p)
    return u64(q0[0]) + u64(p[0])
}
