// Vecteurs de 128 bits : f32x4 (4 flottants), f64x2 (2 doubles), sur les deux cibles.
//
// - x86-64 : un registre xmm (vfmadd231ps xmm0, xmm1, [rsi + rax*4]). Un opérande peut être
//   en mémoire, l'index multiplié par 4 dans l'adresse : 5 instructions par tour de `dot`.
// - aarch64 : un registre v de NEON, les lanes nommées dans chaque opérande (fmla v31.4s,
//   v16.4s, v17.4s). Rien en mémoire dans un calcul : un ldr q d'abord, et son index se
//   multiplie par 16 ou pas du tout, d'où un add par chargement : 8 instructions par tour.
// - Un seul accumulateur : chaque vfmadd attend le précédent, 4 cycles par tour sur Golden
//   Cove, alors que les ports en feraient deux par cycle. Le N2 transmet l'accumulateur
//   d'une fmla à la suivante en avance : 2 cycles par tour (le modèle de LLVM l'ignore et
//   en annonce 4 ; la mesure sur le runner arm64 dit 2.07). Quatre accumulateurs cassent la
//   chaîne : dot4 traite 16 flottants par tour, en 4 cycles sur Golden Cove, en 4.6 sur le
//   N2, dont le front-end (5 instructions par cycle) devient la limite.
// - Le 256 bits de x86 (f32x8, ymm) n'existe pas sur NEON : `--target aarch64` le refuse.
//
//   cpu-lang sim examples/vec128.cl --target aarch64 -t 0
//   cpu-lang sim examples/vec128.cl -t 0

// produit scalaire, un accumulateur : la latence de fmla (4 cycles) par tour
@data(n = 4096, a = uniform(0, 255), b = uniform(0, 255))
fn dot(a: ptr<f32>, b: ptr<f32>, n: u64) -> f32 {
    var acc: f32x4 = 0
    var i: u64 = 0
    @expect(vector_bits == 128)
    @carries(i, acc)                    // ce qu'un tour passe au suivant : rien d'autre
    @expect(bottleneck == dependances)  // la chaîne sur acc, pas les ports
    @expect(carried(i) <= 1)            // le compteur : un add par tour
    @expect(golden_cove: cycles_per_iter >= 4)   // vfmadd231ps : 4 cycles avant le suivant
    @expect(neoverse_n2: cycles_per_iter >= 2)   // fmla : 4 cycles, mais l'accumulateur arrive
                                                 // en 2 d'une fmla à la suivante (mesuré : 2.07)
    while (i < n) {
        acc = acc + a[i] * b[i]
        i += 4
    }
    return hsum(acc)
}

// le même avec quatre accumulateurs indépendants : quatre chaînes en parallèle
@data(n = 4096, a = uniform(0, 255), b = uniform(0, 255))
fn dot4(a: ptr<f32>, b: ptr<f32>, n: u64) -> f32 {
    var s0: f32x4 = 0
    var s1: f32x4 = 0
    var s2: f32x4 = 0
    var s3: f32x4 = 0
    var i: u64 = 0
    @carries(i, s0, s1, s2, s3)
    @expect(packed_ops_per_iter >= 8)   // x86 : 4 vmovups + 4 vfmadd (un load replié) ; NEON : 8 ldr q + 4 fmla
    @expect(cycles_per_iter <= 8)       // 4 fois plus de travail en moins de 2 fois plus de temps
    while (i < n) {
        s0 = s0 + a[i] * b[i]
        s1 = s1 + a[i + 4] * b[i + 4]
        s2 = s2 + a[i + 8] * b[i + 8]
        s3 = s3 + a[i + 12] * b[i + 12]
        i += 16
    }
    s0 = s0 + s1
    s2 = s2 + s3
    s0 = s0 + s2
    return hsum(s0)
}

// a[i] *= k : un scalaire recopié dans les 4 lanes (splat : dup v.4s / vbroadcastss)
fn scale(a: ptr<f32>, n: u64, k: f32) {
    var kk: f32x4 = splat(k)
    var i: u64 = 0
    while (i < n) {
        var v: f32x4 = a[i]
        a[i] = v * kk
        i += 4
    }
}

// le plus grand : max lane par lane, puis à travers les lanes (fmaxnmv)
@data(n = 4096, a = uniform(0, 255))
fn biggest(a: ptr<f32>, n: u64) -> f32 {
    var m: f32x4 = a[0]
    var i: u64 = 4
    while (i < n) {
        m = max(m, a[i])
        i += 4
    }
    return hmax(m)
}

// des doubles : deux par registre
@data(n = 4096, a = uniform(0, 255))
fn sum64(a: ptr<f64>, n: u64) -> f64 {
    var s: f64x2 = 0
    var i: u64 = 0
    while (i < n) {
        s = s + a[i]
        i += 2
    }
    return hsum(s)
}

fn fill(a: ptr<f32>, n: u64) {
    var i: u64 = 0
    while (i < n) {
        a[i] = f32(i + 1)
        i += 1
    }
}

fn fill64(a: ptr<f64>, n: u64) {
    var i: u64 = 0
    while (i < n) {
        a[i] = f64(i + 1)
        i += 1
    }
}

test "produits scalaires, maximum, somme" {
    var a: [f32; 32]
    var b: [f32; 32]
    var d: [f64; 8]
    fill(a, 32)
    fill(b, 32)
    assert(u64(dot(a, b, 16)) == 1496)      // 1² + 2² + ... + 16²
    assert(u64(dot4(a, b, 32)) == 11440)    // 1² + ... + 32²
    assert(u64(biggest(a, 32)) == 32)
    scale(a, 32, 2.5)
    assert(u64(biggest(a, 32)) == 80)
    fill64(d, 8)
    assert(u64(sum64(d, 8)) == 36)
}
