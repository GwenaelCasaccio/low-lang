// exprs.Lowerer.narrow, un dict clé s.Mem rempli sur toute l'expression avant d'en écrire une
// instruction : u32@p[0] et p[0] (p: ptr<i32>) sont la même adresse dword [p], le dernier accès
// écrit donne son type aux deux (movsxd puis mov eax, eax) ; une autre adresse, un autre type
fn first(p: ptr<i32>) -> u64 {
    var q: ptr<u32> = ptr<u32>(p)
    return u64(q[0]) + u64(p[0])
}

fn last(p: ptr<i32>) -> u64 {
    var q: ptr<u32> = ptr<u32>(p)
    return u64(p[0]) + u64(q[0])
}

fn assigned(p: ptr<u16>, i: u64) -> u64 {
    var q: ptr<i16> = ptr<i16>(p)
    var a: u64 = u64(q[i + 1]) + u64(p[i + 1]) + u64(q[i])
    return a
}

fn apart(p: ptr<i32>) -> u64 {
    var q: ptr<u32> = ptr<u32>(p)
    return u64(q[1]) + u64(p[0])
}
