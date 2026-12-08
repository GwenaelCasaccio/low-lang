// GEMM général : C (m × n) += A (m × k) · B (k × n), matrices en lignes, m et k quelconques,
// n multiple de 8, m, n, k ≥ 1. `ws` : (MR + n + 8) · KC floats de travail. Suite de gemm_blocked.cl :
//
// - blocs en profondeur : k par tranches de KC = 128 (la dernière plus courte, kc = min(KC,
//   reste)) ; C accumule les tranches ;
// - bord en m : le dernier bloc a mr < MR lignes. L'empaquetage de A recopie la dernière ligne
//   valide (aucune lecture hors de A), le noyau calcule MR lignes, l'épilogue n'écrit que mr ;
// - bord en n : une bande de 8 colonnes au lieu de 16. bv1 = bv0 à l'empaquetage (pas de
//   lecture hors de B), l'épilogue n'écrit pas la seconde moitié ;
// - k est le 7e paramètre entier : System V le passe par la pile ([rsp + 8] à l'entrée) ;
// - 23 variables entières pour 14 registres : celles qui ne vivent pas en même temps
//   partagent un registre (step, col, r), 8 des boucles externes vont en pile (k reste où
//   l'appelant l'a mis). Le noyau n'en touche aucune.
//
//   cpu-lang sim examples/gemm_general.cl -t 0
@data(m = 46, n = 72, k = 300)
fn gemm(a: ptr<f32>, b: ptr<f32>, c: ptr<f32>, ws: ptr<f32>, m: u64, n: u64, k: u64) {
    comptime MR = 6
    comptime NR = 2
    comptime KC = 128
    comptime for r in 0..MR {
        comptime for q in 0..NR {
            var acc#r#q: f32x8
        }
    }
    comptime for q in 0..NR {
        var bv#q: f32x8
    }
    var x: f32x8
    var t: f32
    var kr: u64
    var kc: u64
    var step: u64
    var i: u64
    var j: u64
    var p: u64
    var r: u64
    var mr: u64
    var nb: u64
    var ai: ptr<f32>
    var ci: ptr<f32>
    var row: ptr<f32>
    var from: ptr<f32>
    var to: ptr<f32>
    var pa: ptr<f32>
    var pb: ptr<f32>
    var pc: ptr<f32>
    var col: ptr<f32>

    kr = k
    do {
        kc = kr
        if (kc > KC) {
            kc = KC
        }
        // 1. B
        to = ws
        to += MR*KC
        col = b
        j = 0
        do {
            nb = n - j
            from = col
            p = 0
            do {
                bv0 = from[0]
                bv1 = bv0
                if (nb > 8) {
                    bv1 = from[8]
                }
                to[0] = bv0
                to[8] = bv1
                from += n
                to += 8*NR
                p += 1
            } while (p < kc)
            col += 8*NR
            j += 8*NR
        } while (j < n)
        step = kc * n
        b += step
        // 2. blocs de lignes
        ai = a
        ci = c
        i = 0
        do {
            mr = m - i
            row = ai
            to = ws
            r = 0
            do {
                from = row
                pa = to
                p = 0
                do {
                    t = from[0]
                    pa[0] = t
                    from += 1
                    pa += MR
                    p += 1
                } while (p < kc)
                r += 1
                if (r < mr) {
                    row += k
                }
                to += 1
            } while (r < MR)
            pb = ws
            pb += MR*KC
            pc = ci
            j = 0
            do {
                nb = n - j
                pa = ws
                comptime for r in 0..MR {
                    comptime for q in 0..NR {
                        acc#r#q = 0
                    }
                }
                p = 0
                @expect(golden_cove: cycles_per_iter <= 6.0)
                @expect(spills_per_iter == 0)
                do {
                    comptime for q in 0..NR {
                        bv#q = pb[8*q]
                    }
                    comptime for r in 0..MR {
                        x = splat(pa[r])
                        comptime for q in 0..NR {
                            acc#r#q += x * bv#q
                        }
                    }
                    pa += MR
                    pb += 8*NR
                    p += 1
                } while (p < kc)
                to = pc
                comptime for r in 0..MR {
                    if (mr > r) {
                        acc#r#0 += to[0]
                        to[0] = acc#r#0
                        if (nb > 8) {
                            acc#r#1 += to[8]
                            to[8] = acc#r#1
                        }
                    }
                    to += n
                }
                pc += 8*NR
                j += 8*NR
            } while (j < n)
            comptime for r in 0..MR {
                ai += k
                ci += n
            }
            i += MR
        } while (i < m)
        a += kc
        kr -= kc
    } while (kr > 0)
    vzeroupper
    ret
}
