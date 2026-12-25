// deux spawns, &a[0] prêté (déclaré avant le scope) : la pile de mid et de ce qu'il appelle
// (stacks.needs) suffit, aucun avertissement
import std.thread

fn deep(p: ptr<u64>, n: u64) {
    for (var i: u64 = 0; i < n; i += 1) {
        p[i] = i
    }
}

fn mid(p: ptr<u64>, n: u64) {
    deep(p, n)
    deep(p, n + 1)
}

fn f(p: ptr<u64>, n: u64) {
    var a: [u64; 4]
    scope {
        spawn(stack = 65536) mid(&a[0], 4)
        spawn(stack = 65536) mid(p, n)
    }
    p[0] = a[1]
}
