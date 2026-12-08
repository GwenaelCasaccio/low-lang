// GEMM complet autour du micro-noyau de gemm.cl : C (m × n) += A (m × KC) · B (KC × n),
// matrices en lignes (row-major), m multiple de MR, n multiple de 8·NR, profondeur KC fixe
// (un seul bloc en profondeur). `ws` : (MR + n) · KC floats de travail.
//
// 1. empaquetage de B : chaque bande de 8·NR colonnes devient KC lignes contiguës ;
// 2. pour chaque bloc de MR lignes de A :
//    a. empaquetage de A : la bande MR × KC, transposée (les MR éléments d'une colonne à la
//       suite) ; elle reste en L1 et sert à toutes les bandes de B ;
//    b. une bande de B à la fois : le micro-noyau (MR × NR accumulateurs en registres), puis
//       C += les accumulateurs, ligne par ligne (pas de n).
//
// Le rapport de chaque boucle montre ce que coûte l'organisation autour du noyau :
//   cpu-lang sim examples/gemm_blocked.cl -t 0
// - noyau (boucle ligne 98) : 6 cycles par p, le plancher (12 FMA sur 2 ports) ;
// - bande de B (ligne 89) : ≈ 1538 cycles pour 1536 de FMA : la bande empaquetée (16 Kio)
//   arrive du L2 sans attente (prefetch), A empaqueté reste en L1 ;
// - bloc de lignes (ligne 68) : ≈ 7080 cycles, dont ≈ 960 pour empaqueter A (3,75 c par
//   colonne, front-end), 13 % amortis sur n / 16 = 4 bandes seulement ; avec -d n=256,
//   25 533 cycles pour 16 bandes, 3,8 % ;
// - empaquetage de B (ligne 51) : ≈ 533 cycles par bande, limité par le débit L2 → L1 (64 o
//   lus par ligne de B, 16 Kio écrits à la suite) ;
// - 14 registres entiers pour 15 (6 paramètres, 8 variables) : il ne reste que 2 caller-saved
//   (+1 pour les calculs), 6 variables prennent des callee-saved (push/pop), aucun spill.
@data(m = 48, n = 64)
fn gemm(a: ptr<f32>, b: ptr<f32>, c: ptr<f32>, ws: ptr<f32>, m: u64, n: u64) {
    comptime MR = 6
    comptime NR = 2
    comptime KC = 256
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
    var from: ptr<f32>
    var to: ptr<f32>
    var pa: ptr<f32>                             // A empaqueté : ws[0 .. MR·KC]
    var pb: ptr<f32>                             // B empaqueté : ws[MR·KC ..]
    var pc: ptr<f32>
    var i: u64 = 0
    var j: u64 = 0
    var p: u64

    // 1. B, bande par bande : KC lignes de 8·NR floats, à la suite
    to = ws
    to += MR*KC
    do {
        from = b
        p = 0
        do {
            comptime for q in 0..NR {
                bv#q = from[8*q]
                to[8*q] = bv#q
            }
            from += n                            // ligne suivante de B : lea
            to += 8*NR
            p += 1
        } while (p < KC)
        b += 8*NR
        j += 8*NR
    } while (j < n)

    // 2. blocs de MR lignes
    do {
        // a. A : colonne p de la bande -> MR floats contigus
        from = a
        to = ws
        p = 0
        do {
            comptime for r in 0..MR {
                t = from[KC*r]
                to[r] = t
            }
            from += 1
            to += MR
            p += 1
        } while (p < KC)
        a += MR*KC

        // b. bandes de B
        pb = ws
        pb += MR*KC
        pc = c
        j = 0
        @expect(golden_cove: cycles_per_iter <= 1560)
        do {
            pa = ws
            comptime for r in 0..MR {
                comptime for q in 0..NR {
                    acc#r#q = 0
                }
            }
            p = 0
            @expect(golden_cove: cycles_per_iter <= 6.0)
            @expect(golden_cove: bottleneck == ports)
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
            } while (p < KC)
            to = pc                              // C += accumulateurs, ligne par ligne
            comptime for r in 0..MR {
                comptime for q in 0..NR {
                    acc#r#q += to[8*q]
                    to[8*q] = acc#r#q
                }
                to += n
            }
            pc += 8*NR
            j += 8*NR
        } while (j < n)
        comptime for r in 0..MR {
            c += n                               // MR lignes plus bas
        }
        i += MR
    } while (i < m)
    vzeroupper
    ret
}
