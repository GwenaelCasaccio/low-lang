// Verrous : lock(m[i]) { ... }, une section critique. Un seul cœur à la fois l'exécute.
//
//   lock(m[0]) {          prendre : cas(m[0], 0, 1, acquire) ; en cas d'échec, attendre avec
//       c[0] += 1             pause() qu'un load relaxed lise 0, puis réessayer (test and
//   }                         test-and-set : le cœur qui attend lit sa copie de la ligne au
//                             lieu de la prendre à chaque essai)
//                         rendre : atomic_store(m[0], 0, release)
//
// La section ne peut pas contenir d'appel, de division, ni de return / goto / break qui
// sauterait la libération. Ses accès ne comptent pas comme des courses : le verrou les ordonne.
//
// Le prix (i7-1260P, `cpu-lang bench examples/locks.cl`) : seul, une prise et une libération
// coûtent ≈ un cas (19 cycles). À plusieurs, la ligne du verrou passe d'un cœur à l'autre
// (≈33 cycles entre P-cores) ; au-delà de deux, à chaque libération les cœurs en attente se
// ruent sur le verrou et les cas perdants reprennent la ligne au gagnant. Le simulateur le
// facture : N × (opération + transfert) × (1 + h × (N-1)(N-2)/2), plus les sections des N - 1
// autres. h est ajusté sur la mesure (0,6 sur les P-cores, 0,37 sur les E-cores).
//
//   cpu-lang sim examples/locks.cl -t 0 --uarch all

// un seul cœur : la prise et la libération, rien ne les dispute
@data(n = 4096, m = uniform(0, 0))
fn alone(m: ptr<u64>, c: ptr<u64>, n: u64) {
    var i: u64 = 0
    @expect(held <= 10)                           // la section : un add
    @expect(golden_cove: cycles_per_iter <= 32)   // 28 mesurés
    do {
        lock(m[0]) {
            c[0] += 1
        }
        i += 1
    } while (i < n)
}

// deux cœurs : la ligne du verrou fait l'aller-retour, ≈ un cas disputé
@data(n = 4096, threads = 2, m = uniform(0, 0))
fn by_2(m: ptr<u64>, c: ptr<u64>, n: u64) {
    var i: u64 = 0
    @expect(races_per_iter == 0)                  // c[0] += 1 est protégé
    @expect(golden_cove: cycles_per_iter >= 80)   // 88 à 122 mesurés
    do {
        lock(m[0]) {
            c[0] += 1
        }
        i += 1
    } while (i < n)
}

// quatre cœurs : le troupeau. 498 à 677 cycles par prise mesurés sur les P-cores, 352 à 396
// sur les E-cores, pour un add
@data(n = 4096, threads = 4, m = uniform(0, 0))
fn by_4(m: ptr<u64>, c: ptr<u64>, n: u64) {
    var i: u64 = 0
    @expect(races_per_iter == 0)
    @expect(bottleneck == atomiques)
    @expect(golden_cove: cycles_per_iter >= 400)
    do {
        lock(m[0]) {
            c[0] += 1
        }
        i += 1
    } while (i < n)
}

// le remède : chacun compte de son côté, une seule atomique à la fin
@data(n = 4096, threads = 4)
fn counted_apart(c: ptr<u64>, n: u64) {
    var i: u64 = 0
    var k: u64 = 0
    @expect(atomics_per_iter <= 0.01)
    @expect(cycles_per_iter <= 1.5)
    do {
        k += 1
        i += 1
    } while (i < n)
    atomic_add(c[0], k)
}

// le verrou et la donnée sur la même ligne : les cœurs qui attendent lisent le verrou, donc
// prennent la ligne à celui qui travaille dessus
@data(n = 4096, threads = 2, m = uniform(0, 0))
fn same_line(m: ptr<u64>, n: u64) {
    var i: u64 = 0
    @expect(lock_shared_lines == 1)
    do {
        lock(m[0]) {
            m[1] += 1
        }
        i += 1
    } while (i < n)
}

// une ligne pour le verrou, une autre pour la donnée
@data(n = 4096, threads = 2, m = uniform(0, 0))
fn apart(m: ptr<u64>, n: u64) {
    var i: u64 = 0
    @expect(lock_shared_lines == 0)
    do {
        lock(m[0]) {
            m[8] += 1
        }
        i += 1
    } while (i < n)
}

test "lock protège la section" {
    var m: [u64; 16]
    var c: [u64; 1]
    m[0] = 0
    m[1] = 0
    m[8] = 0
    c[0] = 0
    alone(m, c, 5)
    assert(c[0] == 5)
    assert(m[0] == 0)
    same_line(m, 3)
    assert(m[1] == 3)
    apart(m, 2)
    assert(m[8] == 2)
    assert(m[0] == 0)
}

// --- verrous équitables (#196) : servis dans l'ordre d'arrivée --------------------------------
//
// lock(m[0]) @ticket : m[0] le prochain ticket (lock xadd), m[1] celui qui est servi ; chacun
// attend que m[1] vaille son ticket, la sortie y écrit le suivant. Équitable, mais chaque sortie
// envoie la ligne à tous ceux qui attendent.
// lock(q[0]) @mcs(node) : q[0] le dernier arrivé ; chacun s'y inscrit par un échange (xchg) puis
// attend sur son maillon, sa ligne à lui (node.stride = 64) ; la sortie ne touche que la ligne du
// suivant. Le simulateur facture une prise N × (opération + 2 transferts), plus les sections des
// N − 1 autres : linéaire, là où le test and test-and-set est quadratique.

@data(n = 4096, threads = 4, m = uniform(0, 0))
fn by_4_ticket(m: ptr<u64>, c: ptr<u64>, n: u64) {
    var i: u64 = 0
    @expect(races_per_iter == 0)
    do {
        lock(m[0]) @ticket {
            c[0] += 1
        }
        i += 1
    } while (i < n)
}

@data(n = 4096, threads = 4, q = uniform(0, 0), node.stride = 64)
fn by_4_mcs(q: ptr<u64>, node: ptr<u64>, c: ptr<u64>, n: u64) {
    var i: u64 = 0
    @expect(races_per_iter == 0)
    do {
        lock(q[0]) @mcs(node) {
            c[0] += 1
        }
        i += 1
    } while (i < n)
}

@data(n = 4096, threads = 8, m = uniform(0, 0))
fn by_8(m: ptr<u64>, c: ptr<u64>, n: u64) {
    var i: u64 = 0
    do {
        lock(m[0]) {
            c[0] += 1
        }
        i += 1
    } while (i < n)
}

@data(n = 4096, threads = 8, m = uniform(0, 0))
fn by_8_ticket(m: ptr<u64>, c: ptr<u64>, n: u64) {
    var i: u64 = 0
    do {
        lock(m[0]) @ticket {
            c[0] += 1
        }
        i += 1
    } while (i < n)
}

@data(n = 4096, threads = 8, q = uniform(0, 0), node.stride = 64)
fn by_8_mcs(q: ptr<u64>, node: ptr<u64>, c: ptr<u64>, n: u64) {
    var i: u64 = 0
    do {
        lock(q[0]) @mcs(node) {
            c[0] += 1
        }
        i += 1
    } while (i < n)
}
