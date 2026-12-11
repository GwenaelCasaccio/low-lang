// Plusieurs cœurs sur des données à eux : ce qu'ils partagent quand même.
//
// Chaque cœur lit son propre tampon (a.stride : pas de ligne commune, pas de course), et pourtant
// N cœurs ne vont pas N fois plus vite dès que les données sortent des caches privés :
//   - la capacité du L3 (18 Mio pour 12 cœurs) et, sur les E-cores, celle du L2 d'une grappe de 4 ;
//   - les liens : DRAM → L3 pour toute la puce, L3 → L2 d'une grappe d'E-cores pour ses 4 cœurs.
// Le simulateur divise la capacité partagée entre les cœurs qui tournent, et compte une borne
// « bus » : N × octets par itération / débit du lien pour tous. Le contrat `scaling` compare le
// débit des N cœurs à celui d'un seul (N = parfait).
//
// Le N2 : son SLC (32 Mio) est partagé par les 64 cœurs du Cobalt 100 ; le débit de ses liens
// n'est pas mesuré (le job arm64 de la CI mesure ce fichier).
//
// SMT (@data(threads = 2, smt = 2)) : les deux threads d'un même P-core se partagent ses ports,
// son front-end et ses caches ; une ligne commune ne voyage pas entre eux. Gracemont et le N2
// n'ont pas de SMT : les deux threads y tournent sur deux cœurs.
//
//   cpu-lang sim examples/scaling.cl -t 0 --uarch all
//   cpu-lang bench examples/scaling.cl --uarch all       (i7-1260P : mesures dans les commentaires)

// 2 Mio par cœur : le L2 d'un P-core n'y suffit pas, le L3 les sert. Sur les P-cores chacun a
// son lien vers le L3 : 4 cœurs vont 4 fois plus vite qu'un (mesuré : 8,0 cycles par 32 f32 à
// 1 cœur, 8,2 à 4). Sur les E-cores, les 4 d'une grappe partagent un L2 de 2 Mio et son lien
// vers le L3 : 9,4 cycles à 1, 16,0 à 2, 32,3 à 4 (simulés 4, 16, 32 : un cœur seul tient
// dans le L2 au simulateur, pas sur la machine).
@data(n = 524288, threads = 4, a.stride = 2097152)
fn sum_l3_by_4(a: ptr<f32>, n: u64) -> f32 {
    var s0: f32x4 = 0
    var s1: f32x4 = 0
    var s2: f32x4 = 0
    var s3: f32x4 = 0
    var i: u64 = 0
    @expect(golden_cove: scaling >= 3.5)
    @expect(gracemont: bottleneck == bus)
    do {                                // 128 o par tour, deux lignes
        s0 = s0 + a[i]
        s1 = s1 + a[i + 4]
        s2 = s2 + a[i + 8]
        s3 = s3 + a[i + 12]
        s0 = s0 + a[i + 16]
        s1 = s1 + a[i + 20]
        s2 = s2 + a[i + 24]
        s3 = s3 + a[i + 28]
        i += 32
    } while (i < n)
    s0 = s0 + s1
    s2 = s2 + s3
    s0 = s0 + s2
    return hsum(s0)
}

// 8 Mio par cœur, 32 Mio à 4 : au-delà du L3, la DRAM sert tous les cœurs. Mesuré sur les
// P-cores : 12,0 cycles à 1 cœur, 16,4 à 2, 24,3 à 4 (21 o/cycle pour tous) ; sur les E-cores :
// 13,8, 24,2, 48,9 (10,5 o/cycle). Simulé à 4 : 24,4 et 48,8. Un cœur seul est sous-estimé
// (6,4 et 8 simulés : 8 Mio tiennent dans le L3 au simulateur), d'où un scaling simulé de 1,05
// pour 2,0 mesuré sur les P-cores.
@data(n = 2097152, threads = 4, a.stride = 8388608)
fn sum_dram_by_4(a: ptr<f32>, n: u64) -> f32 {
    var s0: f32x4 = 0
    var s1: f32x4 = 0
    var s2: f32x4 = 0
    var s3: f32x4 = 0
    var i: u64 = 0
    @expect(golden_cove: bottleneck == bus)
    @expect(gracemont: bottleneck == bus)
    @expect(golden_cove: scaling <= 2.5)
    do {                                // 128 o par tour, deux lignes
        s0 = s0 + a[i]
        s1 = s1 + a[i + 4]
        s2 = s2 + a[i + 8]
        s3 = s3 + a[i + 12]
        s0 = s0 + a[i + 16]
        s1 = s1 + a[i + 20]
        s2 = s2 + a[i + 24]
        s3 = s3 + a[i + 28]
        i += 32
    } while (i < n)
    s0 = s0 + s1
    s2 = s2 + s3
    s0 = s0 + s2
    return hsum(s0)
}

// SMT, une boucle limitée par les ports : l'autre thread en prend la moitié. Mesuré 1,08 cycle
// seul, 2,37 à deux threads d'un cœur (simulé 2,0) : deux threads ne font pas plus qu'un.
@data(n = 4096, threads = 2, smt = 2, c.stride = 64)
fn ports_smt(c: ptr<u64>, n: u64) {
    var i: u64 = 0
    var a: u64 = 0
    var b: u64 = 0
    var d: u64 = 0
    var e: u64 = 0
    @expect(golden_cove: bottleneck == smt)
    @expect(golden_cove: scaling <= 1.1)
    do {
        a += 1
        b += 1
        d += 1
        e += 1
        i += 1
    } while (i < n)
    c[0] = a + b + d + e
}

// SMT, une boucle limitée par une latence : les ports sont libres, l'autre thread les prend.
// Mesuré 3,46 cycles seul, 3,56 à deux : presque deux fois le débit d'un cœur
@data(n = 4096, threads = 2, smt = 2, c.stride = 64)
fn chain_smt(c: ptr<u64>, n: u64) {
    var i: u64 = 0
    var x: u64 = c[0]
    @expect(scaling >= 1.8)
    do {
        x = x * 3
        i += 1
    } while (i < n)
    c[0] = x
}

// SMT, une atomique sur une cellule commune : la ligne reste dans la L1 du cœur, les deux
// lock add passent l'un après l'autre sans transfert. Mesuré 37 cycles, contre 72 à 76 entre
// deux P-cores (simulés 36 et 102)
@data(n = 4096, threads = 2, smt = 2)
fn add_smt(c: ptr<u64>, n: u64) {
    var i: u64 = 0
    @expect(golden_cove: cycles_per_iter <= 45)
    do {
        atomic_add(c[0], 1)
        i += 1
    } while (i < n)
}
