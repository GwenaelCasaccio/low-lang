// un fichier avec des imports : comptime.decide et les règles des bool sur les fonctions de tous les
// modules (p ne tient que le dernier lu), les const du fichier visibles dans ses comptime if
import mods.left

const K = 2

fn pick(on: bool, n: u64) -> u64 {
    if (on) {
        return from_left(n)
    }
    return n
}

fn f(n: u64) -> u64 {
    var t: u64 = from_left(n)
    comptime if (K == 1) {
        t += 5
    } else {
        t ^= 3
    }
    var on: bool = 1
    return pick(on, t)
}
