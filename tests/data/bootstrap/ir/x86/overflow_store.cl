// Checked arithmetic stored in place (#925): `p[i] += x` under overflow(check) is `add [m], x`
// then jc (unsigned) or jo (signed) to the trap, as exprs.store writes it; u32 elements and
// globals go through a register, and & | ^ are never checked.
global g: u64 = 0

@overflow(check)
fn bump(s: ptr<u64>, i: u64, t: ptr<u32>, d: ptr<i64>) {
    s[0] += 1
    s[1] += i
    s[i] -= 3
    d[0] += 5
    d[i] -= i64(i)
    t[0] += 2
    s[2] |= i
    g += i
}
