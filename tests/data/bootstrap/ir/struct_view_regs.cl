// A struct seen through a ptr<u64>: the text of the instructions names the view and its registers
// as Python does (#819).
struct Pt {
    x: u32
    y: u16
    z: u8
}

fn f1(p: ptr<u64>, i: u64) -> u64 {
    var q0: ptr<Pt> = ptr<Pt>(p)
    q0[i].z = 5
    return u64(q0[1].z) + u64(p[i])
}
