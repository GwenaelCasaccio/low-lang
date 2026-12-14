// cpu-lang advise : des réécritures proposées, chacune avec son gain simulé, vérifiée.
//
//   cpu-lang advise examples/advise.cl
//   cpu-lang advise examples/advise.cl --apply 1     (réécrit le fichier)
//
// Ce fichier est écrit sans les optimisations qu'il appelle : advise les retrouve.

target x86_64
uarch golden_cove

// 24 octets : a, 7 octets de bourrage, b, c, 7 octets. Du plus grand au plus petit : 16.
struct Sample {
    tag: u8
    value: u64
    weight: u8
}

// scale * bias + 1 ne change pas dans la boucle : calculé à chaque tour
@data(n = 2048, a = uniform(0, 1000), scale = 3, bias = 7)
fn scaled_sum(a: ptr<u64>, n: u64, scale: u64, bias: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    while (i < n) {
        s += a[i] * (scale * bias + 1)
        i += 1
    }
    return s
}

// p[i].value lu trois fois, rien n'écrit entre les lectures
@data(n = 1024)
fn weighted(p: ptr<Sample>, n: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    while (i < n) {
        var w: u64 = u64(p[i].weight)
        s += p[i].value * w + (p[i].value >> 3) + (p[i].value & 255)
        i += 1
    }
    return s
}

fn clamp(x: u64, hi: u64) -> u64 {
    if (x > hi) {
        return hi
    }
    return x
}

// un appel par élément : call et ret, deux sauts pris
@data(n = 2048, a = uniform(0, 1000))
fn clamped_sum(a: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    while (i < n) {
        var c: u64 = clamp(a[i], 500)
        s += c
        i += 1
    }
    return s
}

// p[0].scale, p[0].bias, p[0].shift relus à chaque tour : la boucle n'écrit pas en mémoire
struct Params {
    scale: u64
    bias: u64
    shift: u64
}

@data(n = 4096, a = uniform(0, 255))
fn affine_sum(a: ptr<u64>, p: ptr<Params>, n: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    do {
        s += a[i] * p[0].scale + p[0].bias >> p[0].shift
        i += 1
    } while (i < n)
    return s
}

// d ne change jamais : une variable, donc un div à chaque tour ; une constante, une multiplication
@data(n = 2048, a = uniform(0, 1000))
fn tens(a: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    var d: u64 = 10
    while (i < n) {
        var q: u64 = 0
        q = a[i] / d
        s += q
        i += 1
    }
    return s
}

// i * a et i * b : deux multiplications par tour, sur le seul port qui multiplie
@data(n = 4096, a = 3, b = 5)
fn stamps(out: ptr<u64>, n: u64, a: u64, b: u64) {
    var i: u64 = 0
    while (i < n) {
        out[i] = i * a ^ i * b >> 3
        i += 1
    }
}

// x > lim une fois sur deux, au hasard : le prédicteur rate un tour sur deux
@data(n = 4096, lim = 500, a = uniform(0, 1000))
fn clipped(a: ptr<u64>, n: u64, lim: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    while (i < n) {
        var x: u64 = a[i]
        if (x > lim) {
            x = lim
        }
        s += x
        i += 1
    }
    return s
}

// k[0], k[1], k[2] relus à chaque tour : out pourrait les écrire (deux ptr<u64>)
@data(n = 4096, a = uniform(0, 255), k = uniform(1, 4))
fn rescale(a: ptr<u64>, k: ptr<u64>, out: ptr<u64>, n: u64) {
    var i: u64 = 0
    do {
        out[i] = a[i] * k[0] + k[1] >> k[2]
        i += 1
    } while (i < n)
}

// i * 1000003 : une multiplication par tour ; i ne sert qu'à elle et au test
@data(n = 4096)
fn spread(n: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    while (i < n) {
        s ^= i * 1000003
        i += 1
    }
    return s
}

// chaque bras donne une constante : une table de sauts, un saut indirect mal prédit
@data(n = 4096, a = uniform(0, 5))
fn costs(a: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    while (i < n) {
        var op: u64 = a[i]
        var c: u64 = 0
        match (op) {
            0 => { c = 3 }
            1, 4 => { c = 9 }
            2 => { c = 1 }
            3 => { c = 7 }
            else => { c = 5 }
        }
        s += c
        i += 1
    }
    return s
}

// acc reste en pile : chaque tour relit et réécrit ses deux champs
struct Moments {
    sum: u64
    sq: u64
}

@data(n = 4096, a = uniform(0, 1000))
fn moments(a: ptr<u64>, n: u64) -> u64 {
    var acc: [Moments; 1]
    acc[0].sum = 0
    acc[0].sq = 0
    var i: u64 = 0
    while (i < n) {
        var x: u64 = a[i]
        acc[0].sum = acc[0].sum + x
        acc[0].sq = acc[0].sq + x * x
        i += 1
    }
    return acc[0].sum + acc[0].sq
}

// x > 990 : une fois sur 80 ; le bloc rare (un appel) reste au milieu de la boucle
global errors: u64 = 0

fn report(x: u64) -> u64 {
    errors += 1
    return x / 7 + errors
}

@data(n = 4096, a = uniform(0, 1000), lim = 990)
fn guarded(a: ptr<u64>, n: u64, lim: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    while (i < n) {
        var x: u64 = a[i]
        if (x > lim) {
            x = report(x)
            s += 1
        }
        s += x
        i += 1
    }
    return s
}

// bucket(x, 10) : width vaut toujours 10 ici, mais bucket divise par une variable
fn bucket(x: u64, width: u64) -> u64 {
    return x / width + x % width
}

@data(n = 4096, a = uniform(0, 100000))
fn histo(a: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    while (i < n) {
        s += bucket(a[i], 10)
        i += 1
    }
    return s
}

// h vaut toujours &twice : un appel indirect, tous les registres caller-saved perdus
fn twice(x: u64) -> u64 {
    return x + x
}

@data(n = 4096, a = uniform(0, 1000))
fn doubled(a: ptr<u64>, n: u64) -> u64 {
    var h: fn(u64) -> u64 = &twice
    var s: u64 = 0
    var i: u64 = 0
    while (i < n) {
        s += h(a[i])
        i += 1
    }
    return s
}

// un comptage écrit à la main : un branchement par élément, mal prédit sur des données au hasard
@data(n = 4096, a = uniform(0, 1000))
fn above(a: ptr<f32>, n: u64) -> u64 {
    var k: u64 = 0
    var i: u64 = 0
    while (i < n) {
        if (a[i] > 500.0) {
            k += 1
        }
        i += 1
    }
    return k
}

// élément par élément : le langage ne vectorise que ce qu'on lui écrit en for
@data(n = 4096)
fn axpy(a: ptr<f32>, b: ptr<f32>, out: ptr<f32>, n: u64) {
    var i: u64 = 0
    while (i < n) {
        out[i] = a[i] * 2.0 + b[i]
        i += 1
    }
}

// deux parcours de 0..n : a[i] lu deux fois, deux boucles à faire tourner
@data(n = 4096, a = uniform(0, 1000))
fn two_passes(a: ptr<u64>, b: ptr<u64>, c: ptr<u64>, n: u64) {
    var i: u64 = 0
    while (i < n) {
        b[i] = a[i] * 3
        i += 1
    }
    var j: u64 = 0
    while (j < n) {
        c[j] = a[j] + b[j]
        j += 1
    }
}

// une colonne d'une matrice 256 × 64 : chaque tour de la boucle intérieure saute une ligne
@data(n = 16384, rows = 256, a = uniform(0, 1000))
fn col_sum(a: ptr<u64>, n: u64, rows: u64) -> u64 {
    var s: u64 = 0
    var j: u64 = 0
    while (j < 64) {
        var i: u64 = 0
        while (i < rows) {
            var k: u64 = 64 * i + j
            s += a[k]
            i += 1
        }
        j += 1
    }
    return s
}

// sous @overflow(check), le compteur aussi est vérifié, alors que i < n le borne déjà
@data(n = 4096, a = uniform(0, 255))
@overflow(check)
fn checked_total(a: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    while (i < n) {
        s += a[i]
        i += 1
    }
    return s
}

// h reçoit toujours &twice : un appel indirect par tour, qu'une copie rendrait direct
fn applied(h: fn(u64) -> u64, a: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    while (i < n) {
        s += h(a[i])
        i += 1
    }
    return s
}

@data(n = 4096, a = uniform(0, 1000))
fn doubled_sum(a: ptr<u64>, n: u64) -> u64 {
    return applied(&twice, a, n)
}

// une recherche écrite à la main : un élément par tour, un test et un saut chacun
@data(n = 4096, a = uniform(0, 1000), x = 2000)
fn first_over(a: ptr<f32>, n: u64, x: f32) -> u64 {
    var i: u64 = 0
    while (i < n) {
        if (a[i] > x) {
            break
        }
        i += 1
    }
    return i
}

// 14 sommes à la fois : plus que de registres, certaines vivent dans la pile
@data(n = 4096, a = uniform(0, 1000), b = uniform(0, 1000))
fn two_stats(a: ptr<u64>, b: ptr<u64>, n: u64) -> u64 {
    var s0: u64 = 0
    var s1: u64 = 0
    var s2: u64 = 0
    var s3: u64 = 0
    var s4: u64 = 0
    var s5: u64 = 0
    var s6: u64 = 0
    var t0: u64 = 0
    var t1: u64 = 0
    var t2: u64 = 0
    var t3: u64 = 0
    var t4: u64 = 0
    var t5: u64 = 0
    var t6: u64 = 0
    var i: u64 = 0
    while (i < n) {
        s0 += a[i]
        s1 += a[i] * 3
        s2 += a[i] ^ 5
        s3 += a[i] >> 1
        s4 += a[i] & 7
        s5 += a[i] | 9
        s6 += a[i] << 2
        t0 += b[i]
        t1 += b[i] * 5
        t2 += b[i] ^ 3
        t3 += b[i] >> 2
        t4 += b[i] & 15
        t5 += b[i] | 6
        t6 += b[i] << 1
        i += 1
    }
    return s0 ^ s1 ^ s2 ^ s3 ^ s4 ^ s5 ^ s6 ^ t0 ^ t1 ^ t2 ^ t3 ^ t4 ^ t5 ^ t6
}

// used dit si la case est prise, op ce qu'elle contient : Op n'a que 4 valeurs sur 256,
// une valeur libre dirait « vide » (l'Option<Op> de Rust : 1 octet au lieu de 2)
enum Op: u8 { Add, Sub, Mul, Div }

struct Slot {
    used: u8
    op: Op
}

@data(n = 4096, s = const(1))   // used = 1, op = Sub : le même sens avant et après
fn count_adds(s: ptr<Slot>, n: u64) -> u64 {
    var c: u64 = 0
    var i: u64 = 0
    while (i < n) {
        if (s[i].used == 1 && s[i].op == Op.Add) {
            c += 1
        }
        i += 1
    }
    return c
}

// les bits de chaque a[i] comptés un par un : un tour par bit, un saut que le nombre de bits fait rater
@data(n = 16384, a = uniform(0, 1000000))
fn total_bits(a: ptr<u64>, n: u64) -> u64 {
    var c: u64 = 0
    var i: u64 = 0
    while (i < n) {
        var x: u64 = a[i]
        while (x != 0) {
            c += x & 1
            x >>= 1
        }
        i += 1
    }
    return c
}

// une copie élément par élément, entre deux tableaux distincts : std.mem la fait par vecteurs
global SRC: [u64; 2048]
global DST: [u64; 2048]

@data(n = 2048)
fn copied(n: u64) {
    var i: u64 = 0
    while (i < n) {
        DST[i] = SRC[i]
        i += 1
    }
}

// des lectures au hasard dans une table de 32 Mio, 10 multiplications sur chacune : le ROB ne
// tient que quelques tours, leurs défauts de cache se recouvrent peu
@data(n = 16384, m = 4194304, idx = uniform(0, 4194303))
fn scattered(a: ptr<u64>, idx: ptr<u64>, n: u64, m: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    while (i < n) {
        var j: u64 = idx[i]
        var x: u64 = a[j]
        x = x * 3 + 1
        x = x * 3 + 1
        x = x * 3 + 1
        x = x * 3 + 1
        x = x * 3 + 1
        x = x * 3 + 1
        x = x * 3 + 1
        x = x * 3 + 1
        x = x * 3 + 1
        x = x * 3 + 1
        s += x
        i += 1
    }
    return s
}

test "les trois sommes" {
    var a: [u64; 4]
    a[0] = 1
    a[1] = 600
    a[2] = 3
    a[3] = 4
    assert(scaled_sum(a, 4, 2, 5) == 6688)
    assert(clamped_sum(a, 4) == 508)
    var p: [Sample; 2]
    p[0].tag = 1
    p[0].value = 300
    p[0].weight = 2
    p[1].tag = 2
    p[1].value = 8
    p[1].weight = 3
    assert(weighted(p, 2) == 600 + 37 + 44 + 24 + 1 + 8)
    var q: [Params; 1]
    q[0].scale = 2
    q[0].bias = 1
    q[0].shift = 1
    assert(affine_sum(a, q, 4) == 1 + 600 + 3 + 4)
    assert(tens(a, 4) == 60)
    var o: [u64; 3]
    stamps(o, 3, 3, 5)
    assert(o[2] == 7)
    assert(clipped(a, 4, 500) == 508)
    var ks: [u64; 3]
    ks[0] = 2
    ks[1] = 1
    ks[2] = 1
    rescale(a, ks, o, 3)
    assert(o[1] == 600)
    assert(spread(3) == 1000003 ^ 2000006)
    assert(costs(a, 4) == 9 + 5 + 7 + 9)
    assert(moments(a, 2) == 601 + 1 + 360000)
    assert(guarded(a, 2, 500) == 1 + 1 + 600 / 7 + 1)
    assert(histo(a, 2) == 0 + 1 + 60 + 0)
    assert(doubled(a, 2) == 1202)
    var fs: [f32; 3]
    fs[0] = 100.0
    fs[1] = 700.0
    fs[2] = 900.0
    assert(above(fs, 3) == 2)
    var gs: [f32; 3]
    axpy(fs, fs, gs, 3)
    assert(gs[1] == 2100.0)
    var ub: [u64; 2]
    var uc: [u64; 2]
    two_passes(a, ub, uc, 2)
    assert(uc[1] == 2400)
    assert(checked_total(a, 4) == 608)
    assert(doubled_sum(a, 4) == 1216)
    var limit: f32 = 600.0
    assert(first_over(fs, 3, limit) == 1)
    assert(two_stats(a, ub, 2) == 9957)
    var slots: [Slot; 3]
    slots[0].used = 1
    slots[0].op = Op.Add
    slots[1].used = 0
    slots[2].used = 1
    slots[2].op = Op.Sub
    assert(count_adds(slots, 3) == 1)
    assert(total_bits(a, 4) == 1 + 4 + 2 + 1)  // 1, 600 = 0b1001011000, 3, 4
    SRC[0] = 11
    SRC[4] = 13
    copied(5)
    assert(DST[0] == 11)
    assert(DST[4] == 13)
    var table: [u64; 3]
    table[0] = 5
    table[1] = 600
    table[2] = 3
    var at: [u64; 3]
    at[0] = 2
    at[1] = 1
    at[2] = 1
    assert(scattered(table, at, 3, 3) == 206671 + 2 * 35458924)  // x -> 3x + 1, 10 fois : 59049x + 29524
}
