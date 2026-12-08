// Multiplication de matrices : le micro-noyau bloqué en registres (comme BLIS / OpenBLAS).
//
//   C (MR × 8·NR) += A (MR × k) · B (k × 8·NR)
//
// A et B sont « empaquetés » : pour chaque p, les MR éléments d'une colonne de A sont
// contigus (a[0..MR]), puis les 8·NR éléments d'une ligne de B (b[0..8·NR]) ; C est un bloc
// contigu de MR lignes de 8·NR floats. Les MR × NR accumulateurs restent en registres pendant
// toute la boucle sur p : chaque élément de A chargé (vbroadcastss) sert NR fois, chaque
// vecteur de B sert MR fois.
//
// Le choix de MR × NR est un compromis visible :
//   - MR·NR chaînes de FMA indépendantes (latence 4, 2 ports : au moins 8) ;
//   - MR·NR + NR + 1 registres vecteurs sur 16 (au-delà : spill) ;
//   - MR + NR loads par itération pour 2·MR·NR flops·8.
//   cpu-lang explore examples/gemm.cl -f kernel --set MR=1,2,4,6,8 --set NR=1,2,3 --per "MR*NR"
@data(k = 256)
fn kernel(a: ptr<f32>, b: ptr<f32>, c: ptr<f32>, k: u64) {
    comptime MR = 6
    comptime NR = 2
    comptime for r in 0..MR {
        comptime for q in 0..NR {
            var acc#r#q: f32x8 = 0
        }
    }
    comptime for q in 0..NR {
        var bv#q: f32x8
    }
    var x: f32x8
    var p: u64 = 0
    @expect(golden_cove: cycles_per_iter <= 6.0)    // 12 FMA sur 2 ports
    @expect(golden_cove: bottleneck == ports)
    do {
        comptime for q in 0..NR {
            bv#q = b[8*q]                        // une ligne de B : NR vecteurs
        }
        comptime for r in 0..MR {
            x = splat(a[r])                      // un élément de A dans les 8 voies
            comptime for q in 0..NR {
                acc#r#q += x * bv#q              // vfmadd231ps
            }
        }
        a += MR                                  // pointeurs typés : en éléments
        b += 8*NR
        p += 1
    } while (p < k)
    comptime for r in 0..MR {
        comptime for q in 0..NR {
            acc#r#q += c[8*NR*r + 8*q]           // sans registre temporaire (16 peuvent être pris)
            c[8*NR*r + 8*q] = acc#r#q
        }
    }
    vzeroupper
    ret
}

schedule kernel_4x2 = kernel(MR = 4, NR = 2)
schedule kernel_4x3 = kernel(MR = 4, NR = 3)
