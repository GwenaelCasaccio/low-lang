// Débordement : `+`, `-`, `*` bouclent (modulo 2^n), comme la machine. Le débordement se
// demande : r, o = add_overflow(a, b) rend le résultat (bouclé) et un bool, lu dans les
// flags que l'opération écrit de toute façon. Signé ou non selon le type de r.
//
//   x86      add + seto (signé) / setc (non signé : la retenue, l'emprunt) ;
//            mul_overflow non signé : mul (rdx:rax, CF si la moitié haute n'est pas nulle)
//   aarch64  adds / subs (add n'écrit pas les flags) + cset vs / hs / lo ;
//            un produit n'a pas de flag : smulh / umulh puis cmp, deux instructions de plus

// x *= 3 jusqu'au débordement, puis repart de 1 : combien de fois en n tours
@data(n = 1000)
fn count_overflows(n: u64) -> u64 {
    var x: u64 = 1
    var c: u64 = 0
    var i: u64 = 0
    while (i < n) {
        var (y: u64, o: bool) = mul_overflow(x, 3)
        x = y
        if (o) {
            c += 1
            x = 1
        }
        i += 1
    }
    return c
}

// une somme qui s'arrête au premier débordement (-1) : le test coûte un setcc et une
// comparaison par tour, le branchement est toujours prédit
@data(n = 1000)
fn sum_checked(n: i64) -> i64 {
    var s: i64 = 0
    var i: i64 = 0
    while (i < n) {
        var (t: i64, o: bool) = add_overflow(s, i)
        if (o) {
            return -1
        }
        s = t
        i += 1
    }
    return s
}

// overflow(check) : dans une fonction marquée @overflow(check), ou un bloc overflow(check) { },
// chaque + - * entier est suivi d'un saut vers un piège en fin de fonction (ud2 : SIGILL ;
// brk sur aarch64) : jo si signé, jc si non signé. overflow(wrap) { } revient au bouclage.
// Jamais pris, toujours prédit, mais un saut de plus : Golden Cove n'en exécute que 2 par
// cycle (p0, p6), et add + jo ne fusionnent pas en un uop, add + jc si (manuel d'Intel,
// mesuré : 2,04 contre 1,59 c/itér. ci-dessous). Gracemont ne fusionne rien : 2,39 les deux.
@overflow(check)
@data(n = 100000, x = 1)
fn signed_checks(n: i64, x: i64) -> i64 {
    var a: i64 = 0
    var b: i64 = 0
    var c: i64 = 0
    var d: i64 = 0
    var e: i64 = 0
    var f: i64 = 0
    var i: i64 = 0
    @expect(golden_cove: cycles_per_iter <= 2.05)
    @expect(gracemont: cycles_per_iter <= 2.3)
    while (i < n) {
        a += x
        b += x
        overflow(wrap) {
            c += x
            d += x
            e += x
            f += x
            i += 1
        }
    }
    return a ^ b ^ c ^ d ^ e ^ f
}

// la même boucle en non signé : add + jc, un uop de moins par test sur Golden Cove
@overflow(check)
@data(n = 100000, x = 1)
fn unsigned_checks(n: u64, x: u64) -> u64 {
    var a: u64 = 0
    var b: u64 = 0
    var c: u64 = 0
    var d: u64 = 0
    var e: u64 = 0
    var f: u64 = 0
    var i: u64 = 0
    @expect(golden_cove: cycles_per_iter <= 1.55)
    @expect(gracemont: cycles_per_iter <= 2.3)
    while (i < n) {
        a += x
        b += x
        overflow(wrap) {
            c += x
            d += x
            e += x
            f += x
            i += 1
        }
    }
    return a ^ b ^ c ^ d ^ e ^ f
}

@overflow(check)
fn twice(x: i64) -> i64 {
    return x + x
}

test "débordement" {
    assert(twice(21) == 42)
    assert(signed_checks(10, 1) == 0)
    assert(count_overflows(1000) == 24)
    assert(sum_checked(1000) == 499500)
    var (r: u64, o: bool) = add_overflow(18446744073709551615, 1)
    assert(r == 0)
    assert(o)
}
