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

test "débordement" {
    assert(count_overflows(1000) == 24)
    assert(sum_checked(1000) == 499500)
    var (r: u64, o: bool) = add_overflow(18446744073709551615, 1)
    assert(r == 0)
    assert(o)
}
