// if (f(x)) d'une fonction bool : var __c: bool = f(x) puis __c != 0 (conditions) ; lo & hi de deux
// bool, tel quel (canonical) ; bool(e) : e calculé dans son type, jamais normalisé (normalize ne
// touche pas un bool) ; return x < y : le parseur en fait un if
fn flag(x: u64) -> bool {
    var b: bool = x == 3
    return b
}

fn user(x: u64) -> u64 {
    if (flag(x)) {
        return 1
    }
    if (!flag(x + 1)) {
        return 2
    }
    return 3
}

fn both(x: i32) -> bool {
    var lo: bool = x >= 0
    var hi: bool = x <= 255
    return lo & hi
}

fn odd(x: u64) -> bool {
    return bool(x & 1)
}

fn direct(x: u64, y: u64) -> bool {
    return x < y
}

fn c1(x: u64) -> bool {
    return bool(x)
}

fn c2(x: u64) -> bool {
    return bool(x & 2)
}

fn c3(x: u64) -> u64 {
    var b: bool = bool(x)
    if (b) {
        return 1
    }
    return 0
}
