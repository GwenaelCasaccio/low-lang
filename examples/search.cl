// Des recherches, un vecteur d'éléments par test (@vectorize) : le premier élément qui arrête
// la boucle, n s'il n'y en a pas. Le même source pour les deux cibles :
//
//   x86_64   AVX2, 256 bits : vcmpps / vpcmpeqb, vmovmskps / vpmovmskb, tzcnt
//   aarch64  NEON, 128 bits : fcmge / cmeq (+ mvn), shrn + fmov (NEON n'a pas de movemask :
//            chaque lane réduite de moitié, le masque tient dans 64 bits), rbit + clz
//
// Sur le N2 de la CI : find 2.09 cycles par test (16 octets), first_other 2.39 (4 i32) ; le
// simulateur 1.99 et 2.41 (fmov x <- d sur V1 en 2 cycles, le guide d'Arm ; LLVM en dit 3).
//
//   cpu-lang sim examples/search.cl --target aarch64
import std.str

// le premier au-dessus de x : 8001, dans le vecteur 1000 (x86, 8 f32) ou 2000 (aarch64, 4 f32)
@data(n = 16384, x = 8000, a = ramp(0, 1))
fn first_above(a: ptr<f32>, n: u64, x: f32) -> u64 {
    var i: u64 = 0
    @vectorize
    @expect(golden_cove: cycles_per_iter <= 2)
    @expect(neoverse_n2: cycles_per_iter <= 2.5)
    while (i < n && a[i] <= x) {
        i += 1
    }
    return i
}

// le premier différent de x (vpcmpeqd / cmeq, puis les lanes inversées)
@data(n = 16384, x = 1, a = const(1))
fn first_other(a: ptr<i32>, n: u64, x: i32) -> u64 {
    var i: u64 = 0
    @vectorize
    @expect(golden_cove: cycles_per_iter <= 2)
    @expect(neoverse_n2: cycles_per_iter <= 2.5)
    while (i < n && a[i] == x) {
        i += 1
    }
    return i
}

// un octet : 32 par test sur x86, 16 sur aarch64 (comme str_find de std.str)
@data(n = 32768, s = const(1), c = 0)
fn find(s: ptr<u8>, n: u64, c: u8) -> u64 {
    var i: u64 = 0
    @vectorize
    @expect(golden_cove: cycles_per_iter <= 2)
    @expect(neoverse_n2: cycles_per_iter <= 2.5)
    while (i < n && s[i] != c) {
        i += 1
    }
    return i
}

global B: [u8; 100]
global C: [u8; 100]
global F: [f32; 40]
global I: [i32; 40]

test "les recherches s'arrêtent au bon élément" {
    var k: u64 = 0
    while (k < 100) {
        B[k] = u8(k)
        C[k] = u8(k)
        k += 1
    }
    assert(find(&B[0], 100, 37) == 37)
    assert(find(&B[0], 100, 3) == 3)
    assert(find(&B[0], 100, 97) == 97)          // dans le reste, après le dernier vecteur
    assert(find(&B[0], 100, 200) == 100)
    assert(str_find(&B[0], 100, 37) == 37)
    assert(str_eq(&B[0], 100, &C[0], 100))
    C[71] = 0
    assert(str_eq(&B[0], 100, &C[0], 100) == 0)
    k = 0
    while (k < 40) {
        F[k] = f32(k)
        I[k] = 5
        k += 1
    }
    assert(first_above(&F[0], 40, 100.0) == 40)
    assert(first_above(&F[0], 40, 8.5) == 9)
    I[33] = 6
    assert(first_other(&I[0], 40, 5) == 33)
    I[2] = -5
    assert(first_other(&I[0], 40, 5) == 2)
}
