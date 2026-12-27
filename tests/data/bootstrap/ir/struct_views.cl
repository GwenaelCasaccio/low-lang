// exprs.allocate.same_value : var q0: ptr<Pt> = ptr<Pt>(p), p jamais réécrit, est la même valeur que p
// (deux pointeurs, pas forcément du même type) : un registre pour les deux, nommé dans le texte par
// le nom que l'instruction lit (sema.focus)
struct Pt {
    x: u32
    y: u16
    z: u8
}

fn f3(p: ptr<u64>) -> u64 {
    var q0: ptr<Pt> = ptr<Pt>(p)
    return u64(q0[1].z)
}

fn f4(p: ptr<u64>, i: u64) -> u64 {
    var q0: ptr<Pt> = ptr<Pt>(p)
    return u64(p[i]) + u64(q0[1].z)
}

fn f5(p: ptr<u64>, i: u64) -> u64 {
    var q0: ptr<Pt> = ptr<Pt>(p)
    q0[i].z = 5
    q0[i].x = 6
    return p[i]
}

fn f6(p: ptr<u64>, i: u64) -> u64 {
    var q0: ptr<Pt> = ptr<Pt>(p)
    var a: u64 = u64(q0[1].z) + p[i]
    return a
}
