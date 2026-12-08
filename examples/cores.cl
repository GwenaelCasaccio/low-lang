// Plusieurs cœurs, une même ligne : le faux partage.
//
// @data(threads = 4, counts.stride = 8) : 4 cœurs exécutent la même boucle au même rythme,
// le cœur t sur counts + t*8. Leurs compteurs sont différents mais tiennent dans la même
// ligne de 64 o, qui passe d'un cœur à l'autre à chaque écriture. Espacés d'une ligne
// (stride 64), chaque cœur garde la sienne.
//
// Le simulateur suit la cohérence (MESI simplifié) des lignes et sépare le vrai partage
// (mêmes octets) du faux : le contrat ci-dessous le détecte. Un load que son propre store
// buffer ne sert pas attend la ligne (≈100 cycles, approximatif). Le coût sur les stores
// n'est pas simulé : mesuré sur cette machine (4 P-cores), voisins 4,4 ns/élément contre
// 3,4 pour espaces (×1,27) ; le store buffer et la fusion des stores l'absorbent en partie.
//
//   cpu-lang sim examples/cores.cl -t 0

@data(n = 4096, a = uniform(0, 255), threads = 4, counts.stride = 8)
fn voisins(a: ptr<u8>, n: u64, counts: ptr<u64>) {
    @expect(false_sharing_per_iter >= 0.9)
    for (var i: u64 = 0; i < n; i += 1) {
        var x: u64 = a[i]
        counts[0] += x
    }
}

@data(n = 4096, a = uniform(0, 255), threads = 4, counts.stride = 64)
fn espaces(a: ptr<u8>, n: u64, counts: ptr<u64>) {
    @expect(sharing_per_iter == 0)
    for (var i: u64 = 0; i < n; i += 1) {
        var x: u64 = a[i]
        counts[0] += x
    }
}

// le remède habituel : un accumulateur en registre, écrit une seule fois à la fin
@data(n = 4096, a = uniform(0, 255), threads = 4, counts.stride = 8)
fn local(a: ptr<u8>, n: u64, counts: ptr<u64>) {
    var s: u64 = 0
    @expect(sharing_per_iter == 0)
    @expect(cycles_per_iter <= 1.5)
    for (var i: u64 = 0; i < n; i += 1) {
        var x: u64 = a[i]
        s += x
    }
    counts[0] = s
}
