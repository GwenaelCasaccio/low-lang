// std.sstack : la seconde pile, une par thread, pour les données seulement (#370, comme la
// secondary stack d'Ada / GNAT).
//
//   import std.sstack
//   sstack {                                          // marque à l'entrée, reprise à chaque sortie
//       var o: Option<ptr<u8>> = sstack_alloc(u8, n)  // None : la seconde pile est pleine
//       var p: ptr<u8> = sstack_alloc_or_exit(u8, n)  // un script : s'arrêter, écrit exprès
//       ...
//   }                                                 // tout ce qui a été pris dans le bloc est rendu
//
// Pourquoi : allouer, c'est avancer un sommet (un arrondi, une comparaison, une addition) ;
// libérer, c'est le remettre où il était à l'entrée du bloc (un mov). La mémoire reprise sert de
// nouveau tout de suite : elle est chaude dans le L1 et le TLB. Contrairement à un tableau local,
// la taille peut venir de l'exécution, et une fonction peut rendre ce qu'elle a pris à son
// appelant (sans ouvrir de bloc) : c'est le bloc de l'appelant qui le libère. La pile d'appels
// n'est pas touchée : ni rsp, ni pointeur de cadre, ni zone rouge perdue.
//
// Le sommet et la fin sont des tls var : chaque thread a sa seconde pile. Elle est réservée à la
// première allocation du thread (#371) : un mmap de SSTACK_BYTES (32 Gio), MAP_NORESERVE. Ce sont
// des adresses : seules les pages touchées coûtent de la RAM. Pleine, elle rend None, comme le
// tas (#273).
//
// Après la réservation, SSTACK_GUARD octets en PROT_NONE : une écriture qui dépasse la fin
// (un indice faux) tombe dans la garde (SIGSEGV), pas dans la mémoire d'un autre.
//
// Après un pic, sstack_trim(keep) rend au noyau (madvise MADV_DONTNEED) les pages au-delà du
// sommet + keep octets : le RSS redescend. C'est explicite : le seuil est écrit par le programme,
// rien n'est rendu tout seul.
//
// Si le noyau refuse la réservation (surallocation stricte, vm.overcommit_memory = 2, où
// MAP_NORESERVE ne compte pas ; une limite RLIMIT_AS trop basse), sstack_alloc rend None et
// sstack_alloc_or_exit le dit sur stderr.
//
// Sûreté (#372) : ce qui vient de la seconde pile ne survit pas à son bloc. Ni en mémoire, ni
// dans une globale, ni dans une variable d'un bloc extérieur, ni rendu au-delà, vérifié à la
// compilation. Une fonction qui prend sans ouvrir de bloc le déclare : -> slice<u8 in sstack>.
//
// Limite : la seconde pile d'un thread fini n'est pas rendue au noyau.
@safety(ptr)
import std.sys
import std.option

const SSTACK_BYTES = 34359738368       // 32 Gio d'adresses par thread
const SSTACK_GUARD = 65536             // la garde, en PROT_NONE, après la fin

// Une seule tls var : une adresse de thread (fs:[0], tpidr_el0) pour les trois mots.
// [0] le prochain octet libre (0 : pas encore réservée), [1] la fin de la réservation, [2] son début.
tls var _ss: [u64; 3]

// La première allocation du thread : la réservation. false (0) : déjà faite (la seconde pile est
// vraiment pleine), ou le noyau la refuse.
fn _sstack_reserve() -> bool {
    if (_ss[2] != 0) {
        return 0
    }
    var flags: i32 = MAP_PRIVATE | MAP_ANONYMOUS | MAP_NORESERVE
    var m: i64 = sys_mmap(ptr<u8>(0), SSTACK_BYTES + SSTACK_GUARD, PROT_READ | PROT_WRITE, flags, -1, 0)
    if (m < 0) {
        return 0
    }
    if (unsafe { sys_mprotect(ptr<u8>(u64(m) + SSTACK_BYTES), SSTACK_GUARD, PROT_NONE) } != 0) {
        unsafe { sys_munmap(ptr<u8>(u64(m)), SSTACK_BYTES + SSTACK_GUARD) }
        return 0
    }
    _ss[2] = u64(m)
    _ss[0] = u64(m)
    _ss[1] = u64(m) + SSTACK_BYTES
    return 1
}

// n octets alignés sur align, hors du chemin rapide : réserver, puis réessayer.
fn _sstack_slow(n: u64, align: u64) -> u64 {
    if (!_sstack_reserve()) {
        return 0
    }
    var at: u64 = (_ss[0] + align - 1) & (0 - align)
    if (n > _ss[1] - at) {
        return 0
    }
    _ss[0] = at + n
    return at
}

// n octets alignés sur align (une puissance de 2) : leur adresse, 0 si la seconde pile est pleine.
// Avant la réservation, top = end = 0 : le test échoue et le chemin lent réserve.
@inline
fn sstack_bytes(n: u64, comptime align: u64) -> u64 {
    var end: u64 = _ss[1]
    var at: u64 = _ss[0]
    comptime if (align > 1) {
        at = (at + align - 1) & (0 - align)
    }
    @cold
    if (at >= end || n > end - at) {
        return tail _sstack_slow(n, align)
    }
    _ss[0] = at + n
    return at
}

// n éléments de T, alignés sur align_of(T). None : la seconde pile est pleine.
@inline
fn sstack_alloc(comptime T: type, n: u64) -> Option<ptr<T in sstack>> {
    comptime if (size_of(T) > 1) {
        if (n > SSTACK_BYTES / size_of(T)) {                  // n * size_of(T) ne déborde pas
            return Option.None
        }
    }
    var p: u64 = sstack_bytes(n * size_of(T), align_of(T))
    if (p == 0) {
        return Option.None
    }
    unsafe { return Option.Some(ptr<T>(p)) }
}

fn _sstack_full() {
    if (_ss[2] == 0) {
        sys_write(2, "std.sstack: reservation de 32 Gio d'adresses refusee (vm.overcommit_memory = 2 ? RLIMIT_AS ?)\n", 93)
    } else {
        sys_write(2, "std.sstack: seconde pile pleine\n", 32)
    }
    sys_exit_group(12)
}

@inline
fn sstack_alloc_or_exit(comptime T: type, n: u64) -> ptr<T in sstack> {
    var o: Option<ptr<T in sstack>> = sstack_alloc(T, n)
    @cold
    if (o.tag == Option.None) {
        _sstack_full()
    }
    return o.Some
}

// La marque d'un bloc sstack {} : le sommet à son entrée.
@inline
fn sstack_mark() -> u64 {
    return _ss[0]
}

// Reprendre au point marqué. Une marque prise avant la réservation (0) reprend à son début.
@inline
fn sstack_release(m: u64) {
    var base: u64 = _ss[2]
    _ss[0] = select(m == 0, base, m)
}

// Rendre au noyau les pages au-delà du sommet + keep octets (après un pic). Relues, elles valent 0 ;
// écrites, elles reviennent une à une (une faute de page chacune). false : le noyau a refusé.
fn sstack_trim(keep: u64) -> bool {
    var end: u64 = _ss[1]
    var from: u64 = (_ss[0] + 4095) & (0 - 4096)
    if (keep >= end - from) {                                   // rien au-delà (ou pas réservée)
        return 1
    }
    from = (from + keep + 4095) & (0 - 4096)
    if (from >= end) {
        return 1
    }
    unsafe { var r: i64 = sys_madvise(ptr<u8>(from), end - from, MADV_DONTNEED) }
    return select(r == 0, 1, 0)
}

// Les pages de [p, p + n) qui sont en RAM (mincore), au plus 4096 pages. Pour l'observer.
fn _sstack_resident(p: u64, n: u64) -> u64 {
    var v: [u8; 4096]
    var pages: u64 = (n + 4095) >> 12
    if (pages > 4096) {
        pages = 4096
    }
    if (unsafe { sys_mincore(ptr<u8>(p), pages * 4096, &v[0]) } != 0) {
        return 0
    }
    var k: u64 = 0
    for (var i: u64 = 0; i < pages; i += 1) {
        k += u64(v[i] & 1)
    }
    return k
}

// Octets pris sur la seconde pile de ce thread, en ce moment.
fn sstack_used() -> u64 {
    return _ss[0] - _ss[2]
}

// Le texte en majuscules (ASCII), pris sur la seconde pile : à libérer par le bloc de l'appelant.
fn _upper(t: slice<u8>) -> slice<u8 in sstack> {
    var p: ptr<u8> = sstack_alloc_or_exit(u8, t.len)
    for (var i: u64 = 0; i < t.len; i += 1) {
        var c: u8 = t[i]
        var low: u8 = c - 97                                   // 'a' à 'z' : 0 à 25
        unsafe { p[i] = select(low < 26, c - 32, c) }
    }
    unsafe { return slice(p, t.len) }
}

test "un bloc rend ce que ses appels ont pris" {
    var before: u64 = sstack_used()
    sstack {
        var u: slice<u8> = _upper("Hello, sstack!")
        assert(u.len == 14)
        assert(u[0] == 72)
        assert(u[1] == 69)
        assert(u[13] == 33)
        sstack {
            var v: slice<u8> = _upper("abc")
            assert(v[2] == 67)
        }
        var w: slice<u8> = _upper("xyz")
        assert(u64(&w[0]) == u64(&u[0]) + 14)                  // la place du bloc intérieur, reprise
        for (var k: u64 = 0; k < 3; k += 1) {
            sstack {
                var x: ptr<u64> = sstack_alloc_or_exit(u64, 1000)
                x[999] = k
                if (k == 1) {
                    break                                      // une sortie aussi : reprise
                }
            }
        }
        assert(sstack_used() == before + 17)
    }
    assert(sstack_used() == before)
}

test "allouer, reprendre, rendre la place" {
    var before: u64 = sstack_used()
    var m: u64 = sstack_mark()
    var a: ptr<u64> = sstack_alloc_or_exit(u64, 100)
    for (var i: u64 = 0; i < 100; i += 1) {
        a[i] = i * i
    }
    var b: ptr<u8> = sstack_alloc_or_exit(u8, 3)
    var c: ptr<u64> = sstack_alloc_or_exit(u64, 1)
    assert(u64(c) % 8 == 0)                                    // aligné malgré les 3 octets
    assert(u64(b) == u64(a) + 800)
    assert(a[99] == 9801)
    assert(sstack_used() >= before + 816)
    sstack_release(m)
    assert(sstack_used() == before)
}

test "pleine : None" {
    var m: u64 = sstack_mark()
    var o: Option<ptr<u8>> = sstack_alloc(u8, SSTACK_BYTES + 1)
    assert(o.tag == Option.None)
    var p: Option<ptr<u64>> = sstack_alloc(u64, 18446744073709551615)
    assert(p.tag == Option.None)
    sstack_release(m)
}

test "la dernière page avant la garde s'écrit" {
    var m: u64 = sstack_mark()
    var p: ptr<u8> = sstack_alloc_or_exit(u8, 1)               // réservée
    var rest: u64 = SSTACK_BYTES - sstack_used()
    var q: ptr<u8> = sstack_alloc_or_exit(u8, rest)            // jusqu'à la fin : des adresses
    q[rest - 1] = 7
    assert(q[rest - 1] == 7)
    var o: Option<ptr<u8>> = sstack_alloc(u8, 1)
    assert(o.tag == Option.None)
    sstack_release(m)
    assert(sstack_trim(0))
}

test "après un pic, trim rend les pages" {
    sstack {
        var p: ptr<u8> = sstack_alloc_or_exit(u8, 4194304)    // 4 Mio : 1024 pages touchées
        for (var i: u64 = 0; i < 4194304; i += 4096) {
            p[i] = 1
        }
        var base: u64 = u64(p) & (0 - 4096)
        assert(_sstack_resident(base, 4194304) >= 1000)
        sstack_release(u64(p))                                 // le pic passé, rien n'est rendu
        assert(_sstack_resident(base, 4194304) >= 1000)
        assert(sstack_trim(65536))                             // 16 pages gardées au-delà du sommet
        var kept: u64 = _sstack_resident(base, 4194304)
        // 16 pages au moins ; au plus une page géante (512) de plus : avec les pages géantes
        // transparentes (THP), le noyau peut garder entière celle qui contient le sommet (#371)
        assert(kept <= 530)
        assert(kept >= 16)
        assert(p[0] == 1)                                      // gardée
        assert(p[4194304 - 4096] == 0)                         // rendue : relue, elle vaut 0
    }
}
