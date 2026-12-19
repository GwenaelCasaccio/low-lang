// spawn(pin = auto) (#205) : chaque thread sur la sorte de cœur qui finit le plus tôt.
//
// Le compilateur simule la boucle de chaque thread sur un P-core et sur un E-core. crunch, une
// chaîne de multiplications, prend 2,8 fois plus de temps sur un E-core ; stream, une somme sur
// 4 Mio, 1,7 fois. pair_auto : un E-core démarre ≈ 100 µs plus tard, stream y finirait après
// crunch : les deux vont sur des P-cores (pair_swapped fait l'inverse, à la main). five_auto :
// cinq threads, quatre P-cores : les quatre crunch les prennent, stream, qui perd le moins, va sur
// un E-core. `cpu-lang asm` montre le choix en tête de chaque __spawn_….

import std.thread

// a ← a * a + i, huit fois par tour : une chaîne de multiplications (≈ 4 cycles chacune), les
// dépendances
@data(n = 20000)
fn crunch(out: ptr<u64>, n: u64) {
    var a: u64 = 3
    for (var i: u64 = 0; i < n; i += 1) {
        a = a * a + i
        a = a * a + i
        a = a * a + i
        a = a * a + i
        a = a * a + i
        a = a * a + i
        a = a * a + i
        a = a * a + i
    }
    out[0] = a
}

@data(n = 20000)
fn crunch2(out: ptr<u64>, n: u64) {
    var a: u64 = 3
    for (var i: u64 = 0; i < n; i += 1) {
        a = a * a + i
        a = a * a + i
        a = a * a + i
        a = a * a + i
        a = a * a + i
        a = a * a + i
        a = a * a + i
        a = a * a + i
    }
    out[0] = a
}

@data(n = 20000)
fn crunch3(out: ptr<u64>, n: u64) {
    var a: u64 = 3
    for (var i: u64 = 0; i < n; i += 1) {
        a = a * a + i
        a = a * a + i
        a = a * a + i
        a = a * a + i
        a = a * a + i
        a = a * a + i
        a = a * a + i
        a = a * a + i
    }
    out[0] = a
}

@data(n = 20000)
fn crunch4(out: ptr<u64>, n: u64) {
    var a: u64 = 3
    for (var i: u64 = 0; i < n; i += 1) {
        a = a * a + i
        a = a * a + i
        a = a * a + i
        a = a * a + i
        a = a * a + i
        a = a * a + i
        a = a * a + i
        a = a * a + i
    }
    out[0] = a
}

// la somme de x[0..n), 4 Mio de u32 (dans le L3) : la mémoire
@data(n = 1048576)
fn stream(x: ptr<u32>, out: ptr<u64>, n: u64) {
    var s: u32 = 0
    s = sum(i in 0..n) x[i]
    out[8] = u64(s)
}

@data(n = 1048576, k = 20000)
fn pair_auto(x: ptr<u32>, out: ptr<u64>, n: u64, k: u64) {
    scope {
        spawn(stack = 65536, pin = auto) crunch(out, k)
        spawn(stack = 65536, pin = auto) stream(x, out, n)
    }
}

@data(n = 1048576, k = 20000)
fn pair_swapped(x: ptr<u32>, out: ptr<u64>, n: u64, k: u64) {
    scope {
        spawn(stack = 65536, pin = ecore(*)) crunch(out, k)
        spawn(stack = 65536, pin = pcore(*)) stream(x, out, n)
    }
}

// cinq threads : quatre crunch prennent les quatre P-cores, stream va sur un E-core
@data(n = 1048576, k = 20000)
fn five_auto(x: ptr<u32>, out: ptr<u64>, n: u64, k: u64) {
    scope {
        spawn(stack = 65536, pin = auto) crunch(out, k)
        spawn(stack = 65536, pin = auto) crunch2(out, k)
        spawn(stack = 65536, pin = auto) crunch3(out, k)
        spawn(stack = 65536, pin = auto) crunch4(out, k)
        spawn(stack = 65536, pin = auto) stream(x, out, n)
    }
}

// les mêmes, où le noyau veut
@data(n = 1048576, k = 20000)
fn five_kernel(x: ptr<u32>, out: ptr<u64>, n: u64, k: u64) {
    scope {
        spawn(stack = 65536) crunch(out, k)
        spawn(stack = 65536) crunch2(out, k)
        spawn(stack = 65536) crunch3(out, k)
        spawn(stack = 65536) crunch4(out, k)
        spawn(stack = 65536) stream(x, out, n)
    }
}

global DATA: [u32; 4096]

test "pin = auto : le même résultat qu'à la main" {
    for (var i: u64 = 0; i < 4096; i += 1) {
        DATA[i] = u32(i)
    }
    var a: [u64; 16]
    var b: [u64; 16]
    pair_auto(&DATA[0], &a[0], 4096, 1000)
    pair_swapped(&DATA[0], &b[0], 4096, 1000)
    assert(a[0] == b[0])
    assert(a[8] == b[8])
    assert(a[8] == 8386560)
    var c: [u64; 16]
    five_auto(&DATA[0], &c[0], 4096, 1000)
    assert(c[0] == a[0])
    assert(c[8] == a[8])
}
