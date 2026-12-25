// des tableaux globaux (comptime._with_globals) : un pointeur du même nom posé à l'entrée,
// lea [rip + G] (adrp + add :lo12:G sur aarch64) ; G donné à une fonction, son adresse dans le
// registre de l'argument ; &G, le pointeur ; un paramètre du même nom cache la globale ; une chaîne,
// l'adresse de son .LstrN
extern fn puts(s: ptr<u8>) -> i32

global T: [u64; 8]
global W: [u32; 16]
const MSG: [u8; 6] = "salut"

fn get(p: ptr<u64>, i: u64) -> u64 {
    return p[i]
}

fn store(i: u64, v: u64) -> u64 {
    T[i] = v
    return T[i + 1]
}

fn sum(n: u64) -> u64 {
    var s: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        s += u64(W[i])
    }
    return s
}

fn pass(x: u64) -> u64 {
    return get(T, x) + get(&T, 1)
}

fn hidden(T: u64) -> u64 {
    return T + 1
}

fn say(x: u64) -> u64 {
    var r: i32 = puts(MSG)
    var q: i32 = puts("bonjour")
    if (x > 2) {
        var z: i32 = puts("bonjour")
    }
    return x + u64(MSG[x])
}

fn text(x: u64) -> u64 {
    var s: ptr<u8> = "abc"
    return u64(s[x])
}
