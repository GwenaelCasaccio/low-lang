// des externs : un appel écrit tous les caller-saved, l'étiquette est un symbole C ((LabelOp "f" 1)),
// leurs noms listés après les globales (externs=[...]), ceux du fichier d'abord, puis ceux des imports
import mods.cmem

extern fn labs(x: i64) -> i64
extern fn putchar(c: i32) -> i32

fn spread(a: i64, b: i64, n: u64) -> i64 {
    var s: i64 = labs(a - b)
    for (var i: u64 = 0; i < n; i += 1) {
        var w: i64 = labs(b - i64(i))
        s += w
    }
    putchar(i32(s & 127))
    return s + a
}

fn zero(p: ptr<u8>, n: u64) -> u64 {
    var k: u64 = cleared(p, n)
    return k + n
}
