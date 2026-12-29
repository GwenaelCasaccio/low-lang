// prfm KIND, [p] written (aarch64): KIND is pldl1keep, pldl2keep or pldl1strm, p a variable held in a
// register; the operands are a LabelOp (the kind) and a MemOp without displacement. Through an
// @inline function too (std.search _soon).

@inline
fn soon(p: ptr<u8>) for aarch64 {
    prfm pldl1keep, [p]
}

fn walk(a: ptr<u8>, n: u64) -> u64 for aarch64 {
    var s: u64 = 0
    for (var i: u64 = 0; i < n; i += 64) {
        var q: ptr<u8> = &a[i + 256]
        prfm pldl2keep, [q]
        soon(&a[i + 512])
        prfm pldl1strm, [a]
        unsafe { s += u64(a[i]) }
    }
    return s
}
