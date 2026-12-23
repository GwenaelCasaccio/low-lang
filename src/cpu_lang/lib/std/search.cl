// std.search : chercher dans un tableau trié, et réarranger un tableau sur place (#280).
// Aucun branchement ne dépend des éléments : select (cmov, csel) déplace la borne.
@safety(ptr)
import std.mem

// L'adresse p servira bientôt. Une adresse hors du tableau ne fait pas de faute
@inline
fn _soon(p: ptr<u8>) for x86_64 {
    prefetcht0 [p]
}

@inline
fn _soon(p: ptr<u8>) for aarch64 {
    prfm pldl1keep, [p]
}

// partition_point sur un tableau qui tient en L1 : n >= 1
fn _point_near(comptime T: type, a: ptr<T>, n: u64, comptime before: fn(T) -> bool) -> u64 {
    var at: u64 = 0
    var left: u64 = n
    var x: T
    @expect(branches_per_iter == 1)  // le saut de la boucle, aucun sur les éléments
    while (left > 1) {
        var half: u64 = left >> 1
        var mid: u64 = at + half
        unsafe { x = a[mid - 1] }
        at = select(before(x), mid, at)
        left -= half
    }
    unsafe { x = a[at] }
    var c: bool
    c = before(x)
    return at + u64(c)
}

// Au-delà de 16 Kio : les deux milieux suivants possibles sont demandés d'avance, jusqu'à ce
// qu'il reste quatre lignes de cache
fn _point_far(comptime T: type, a: ptr<T>, n: u64, comptime before: fn(T) -> bool) -> u64 {
    var at: u64 = 0
    var left: u64 = n
    @expect(branches_per_iter == 1)
    while (left * size_of(T) > 256) {
        var half: u64 = left >> 1
        var mid: u64 = at + half
        var next: u64 = at + ((left - half) >> 1) - 1  // ce que lira le tour suivant, ou half plus loin
        unsafe { _soon(ptr<u8>(&a[next])) }
        next += half
        unsafe { _soon(ptr<u8>(&a[next])) }
        unsafe { var x: T = a[mid - 1] }
        at = select(before(x), mid, at)
        left -= half
    }
    unsafe { var more: u64 = _point_near(T, &a[at], left, before) }
    return at + more
}

// Combien d'éléments, depuis le début, vérifient before. Le tableau est partagé : before est vrai
// pour les premiers, faux pour tous les autres. Rend n s'il est vrai partout. Deux fonctions :
// ensemble, la petite sauverait les registres de la grande (1,12 fois std::lower_bound sur le N2)
fn partition_point(comptime T: type, a: ptr<T>, n: u64, comptime before: fn(T) -> bool) -> u64 {
    if (n * size_of(T) > 16384) {
        return tail _point_far(T, a, n, before)
    }
    if (n == 0) {
        return 0
    }
    return tail _point_near(T, a, n, before)
}

// a trié : l'indice du premier élément qui n'est pas plus petit que x, n s'il n'y en a pas
fn lower_bound(comptime T: type, a: ptr<T>, n: u64, x: T) -> u64 {
    return tail partition_point(T, a, n, |y| [x] y < x)
}

// a trié : l'indice du premier élément plus grand que x, n s'il n'y en a pas
fn upper_bound(comptime T: type, a: ptr<T>, n: u64, x: T) -> u64 {
    return tail partition_point(T, a, n, |y| [x] y <= x)
}

// Les éléments qui vérifient first passent devant ; rend leur nombre. L'ordre n'est pas gardé
fn partition(comptime T: type, a: ptr<T>, n: u64, comptime first: fn(T) -> bool) -> u64 {
    var edge: u64 = 0
    var i: u64 = 0
    while (i < n) {
        unsafe { var x: T = a[i] }
        unsafe { var y: T = a[edge] }
        unsafe { a[edge] = x }
        unsafe { a[i] = y }
        var c: bool
        c = first(x)
        edge += u64(c)
        i += 1
    }
    return edge
}

// De chaque suite d'égaux, le premier seulement, tassés au début ; rend leur nombre. Sans
// branchement : le même temps quelles que soient les répétitions
fn unique(comptime T: type, a: ptr<T>, n: u64) -> u64 {
    if (n == 0) {
        return 0
    }
    var before: T = a[0]
    var kept: u64 = 1
    var i: u64 = 1
    while (i < n) {
        unsafe { var x: T = a[i] }
        unsafe { a[kept] = x }
        var c: bool = x != before
        kept += u64(c)
        before = x
        i += 1
    }
    return kept
}

// Une voie de 16 octets retournée, par éléments de 1, 2, 4 puis 8 octets (deux fois : 32 octets)
global _REVERSED: [u8; 128] = [
    15, 14, 13, 12, 11, 10, 9, 8, 7, 6, 5, 4, 3, 2, 1, 0,
    15, 14, 13, 12, 11, 10, 9, 8, 7, 6, 5, 4, 3, 2, 1, 0,
    14, 15, 12, 13, 10, 11, 8, 9, 6, 7, 4, 5, 2, 3, 0, 1,
    14, 15, 12, 13, 10, 11, 8, 9, 6, 7, 4, 5, 2, 3, 0, 1,
    12, 13, 14, 15, 8, 9, 10, 11, 4, 5, 6, 7, 0, 1, 2, 3,
    12, 13, 14, 15, 8, 9, 10, 11, 4, 5, 6, 7, 0, 1, 2, 3,
    8, 9, 10, 11, 12, 13, 14, 15, 0, 1, 2, 3, 4, 5, 6, 7,
    8, 9, 10, 11, 12, 13, 14, 15, 0, 1, 2, 3, 4, 5, 6, 7
]

// Les blocs de 32 octets des deux bouts, échangés et retournés ; rend combien d'octets sont faits
// de chaque côté. Il en reste moins de 64 au milieu
fn _reverse_blocks(a: ptr<u8>, bytes: u64, mask: ptr<u8>) -> u64 for x86_64 {
    var m: u8x32 = mask[0]
    var lo: u64 = 0
    var left: u64 = bytes
    while (left >= 64) {
        unsafe { var hi: ptr<u8> = &a[left - 32] }
        hi += lo
        unsafe { var v: u8x32 = a[lo] }
        var w: u8x32 = hi[0]
        vpshufb v, v, m
        vpshufb w, w, m
        vperm2f128 v, v, v, 1
        vperm2f128 w, w, w, 1
        unsafe { a[lo] = w }
        hi[0] = v
        lo += 32
        left -= 64
    }
    return lo
}

fn _reverse_blocks(a: ptr<u8>, bytes: u64, mask: ptr<u8>) -> u64 for aarch64 {
    var m: u8x16 = mask[0]
    var lo: u64 = 0
    var left: u64 = bytes
    while (left >= 64) {
        unsafe { var hi: ptr<u8> = &a[left - 32] }
        hi += lo
        unsafe { var v0: u8x16 = a[lo] }
        unsafe { var v1: u8x16 = a[lo + 16] }
        var w0: u8x16 = hi[0]
        unsafe { var w1: u8x16 = hi[16] }
        tbl v0, v0, m
        tbl v1, v1, m
        tbl w0, w0, m
        tbl w1, w1, m
        unsafe { a[lo] = w1 }
        unsafe { a[lo + 16] = w0 }
        hi[0] = v1
        unsafe { hi[16] = v0 }
        lo += 32
        left -= 64
    }
    return lo
}

// Du dernier au premier
fn reverse(comptime T: type, a: ptr<T>, n: u64) {
    if (n < 2) {
        return
    }
    var lo: ptr<T> = a
    unsafe { var hi: ptr<T> = &a[n - 1] }
    if (n * size_of(T) >= 64) {
        comptime if (size_of(T) == 1 || size_of(T) == 2 || size_of(T) == 4 || size_of(T) == 8) {
            var below: u64 = size_of(T) - 1
            var row: u64 = popcount(below) * 32  // la ligne de cette taille
            var done: u64 = _reverse_blocks(ptr<u8>(a), n * size_of(T), &_REVERSED[row])
            unsafe { lo = ptr<T>(u64(lo) + done) }
            unsafe { hi = ptr<T>(u64(hi) - done) }
        }
    }
    while (lo < hi) {
        var x: T = lo[0]
        var y: T = hi[0]
        lo[0] = y
        hi[0] = x
        lo += 1
        hi -= 1
    }
}

// Deux blocs de bytes octets, au moins 64, échangés
fn _swap_blocks(a: ptr<u8>, b: ptr<u8>, bytes: u64) for x86_64 {
    var i: u64 = 0
    while (i + 64 <= bytes) {
        unsafe { var v: u8x32 = a[i] }
        unsafe { var v2: u8x32 = a[i + 32] }
        unsafe { var w: u8x32 = b[i] }
        unsafe { var w2: u8x32 = b[i + 32] }
        unsafe { a[i] = w }
        unsafe { a[i + 32] = w2 }
        unsafe { b[i] = v }
        unsafe { b[i + 32] = v2 }
        i += 64
    }
    while (i < bytes) {
        unsafe { var x: u8 = a[i] }
        unsafe { var y: u8 = b[i] }
        unsafe { a[i] = y }
        unsafe { b[i] = x }
        i += 1
    }
}

fn _swap_blocks(a: ptr<u8>, b: ptr<u8>, bytes: u64) for aarch64 {
    var i: u64 = 0
    while (i + 32 <= bytes) {
        unsafe { var v: u8x16 = a[i] }
        unsafe { var v2: u8x16 = a[i + 16] }
        unsafe { var w: u8x16 = b[i] }
        unsafe { var w2: u8x16 = b[i + 16] }
        unsafe { a[i] = w }
        unsafe { a[i + 16] = w2 }
        unsafe { b[i] = v }
        unsafe { b[i + 16] = v2 }
        i += 32
    }
    while (i < bytes) {
        unsafe { var x: u8 = a[i] }
        unsafe { var y: u8 = b[i] }
        unsafe { a[i] = y }
        unsafe { b[i] = x }
        i += 1
    }
}

// left octets puis right octets : les deux échangent leur place. Le plus petit des deux va à sa
// place par échange, et le reste est le même problème ; sous 1 Kio, il attend à côté
fn _rotate_bytes(a: ptr<u8>, left: u64, right: u64) {
    var side: [u8; 1024]
    var kept: ptr<u8> = &side[0]
    while (left > 1024 && right > 1024) {
        if (left <= right) {
            unsafe { _swap_blocks(a, &a[right], left) }
            right -= left
        } else {
            unsafe { _swap_blocks(a, &a[left], right) }
            unsafe { a = &a[right] }
            left -= right
        }
    }
    if (left <= right) {
        copy_u8(kept, a, left)
        unsafe { move_u8(a, &a[left], right) }
        unsafe { copy_u8(&a[right], kept, left) }
    } else {
        unsafe { copy_u8(kept, &a[left], right) }
        unsafe { move_u8(&a[right], a, left) }
        copy_u8(a, kept, right)
    }
}

// a[k] passe en tête, ce qui le précédait à la fin. k <= n
fn rotate(comptime T: type, a: ptr<T>, n: u64, k: u64) {
    if (k == 0 || k >= n) {
        return
    }
    _rotate_bytes(ptr<u8>(a), k * size_of(T), (n - k) * size_of(T))
}

// --- tests : `cpu-lang test src/cpu_lang/lib/std/search.cl` ----------------------------------

global S_A: [u32; 6000]
global S_F: [f64; 300]
global S_I: [i16; 300]

test "lower_bound, upper_bound : comme une recherche un par un" {
    var n: u64 = 0
    while (n <= 70) {
        var i: u64 = 0
        while (i < n) {
            S_A[i] = u32(i / 3 * 2 + 1)
            S_F[i] = f64(i / 3 * 2 + 1)
            S_I[i] = i16(i / 3 * 2) - 20
            i += 1
        }
        var x: u64 = 0
        while (x < 52) {
            var lo: u64 = 0
            var hi: u64 = 0
            var lo_i: u64 = 0
            i = 0
            while (i < n) {
                var v: u64 = u64(S_A[i])
                lo += select(v < x, 1, 0)
                hi += select(v <= x, 1, 0)
                var w: i16 = S_I[i]
                var key: i16 = i16(x) - 20
                lo_i += select(w < key, 1, 0)
                i += 1
            }
            var r: u64 = lower_bound(u32, S_A, n, u32(x))
            assert(r == lo)
            r = upper_bound(u32, S_A, n, u32(x))
            assert(r == hi)
            r = lower_bound(f64, S_F, n, f64(x))
            assert(r == lo)
            r = upper_bound(f64, S_F, n, f64(x))
            assert(r == hi)
            r = lower_bound(i16, S_I, n, i16(x) - 20)
            assert(r == lo_i)
            x += 1
        }
        n += 1
    }
}

test "au-delà de 16 Kio : chaque place se retrouve" {
    var n: u64 = 5990
    while (n <= 6000) {
        var i: u64 = 0
        while (i < n) {
            S_A[i] = u32(i * 2 + 1)
            i += 1
        }
        i = 0
        while (i <= n) {
            var r: u64 = lower_bound(u32, S_A, n, u32(i * 2))
            assert(r == i)
            i += 1
        }
        n += 5
    }
}

test "partition : devant ceux qui vérifient, rien de perdu" {
    var n: u64 = 0
    while (n <= 300) {
        var x: u64 = 99
        var i: u64 = 0
        var sum: u64 = 0
        var small: u64 = 0
        while (i < n) {
            x = x * 6364136223846793005 + 1442695040888963407
            var v: u64 = (x >> 40) & 1023
            S_A[i] = u32(v)
            sum += v * v
            small += select(v < 300, 1, 0)
            i += 1
        }
        var k: u64 = partition(u32, S_A, n, |y| y < 300)
        assert(k == small)
        i = 0
        while (i < n) {
            var w: u64 = u64(S_A[i])
            sum -= w * w
            var front: bool = i < k
            var low: bool = w < 300
            assert(front == low)
            i += 1
        }
        assert(sum == 0)
        n += 1
    }
}

test "unique : un de chaque suite d'égaux" {
    var n: u64 = 0
    while (n <= 100) {
        var i: u64 = 0
        while (i < n) {
            S_A[i] = u32(i / 3)
            i += 1
        }
        var k: u64 = unique(u32, S_A, n)
        assert(k == (n + 2) / 3)
        i = 0
        while (i < k) {
            var v: u64 = u64(S_A[i])
            assert(v == i)
            i += 1
        }
        n += 1
    }
}

test "reverse, rotate" {
    var n: u64 = 1
    while (n <= 100) {
        var k: u64 = 0
        while (k <= n) {
            var i: u64 = 0
            while (i < n) {
                S_A[i] = u32(i)
                S_I[i] = i16(i)
                i += 1
            }
            rotate(u32, S_A, n, k)
            reverse(i16, S_I, n)
            i = 0
            while (i < n) {
                var v: u64 = u64(S_A[i])
                var want: u64 = i + k
                want -= select(want >= n, n, 0)
                assert(v == want)
                var w: u64 = u64(S_I[i])
                assert(w == n - 1 - i)
                i += 1
            }
            k += 1
        }
        n += 9
    }
}

test "reverse, rotate : des blocs, toutes les tailles d'élément" {
    var n: u64 = 1
    while (n <= 6000) {
        var i: u64 = 0
        while (i < n) {
            S_A[i] = u32(i)
            i += 1
        }
        var bytes: ptr<u8> = ptr<u8>(S_A)
        reverse(u8, bytes, n * 4)      // octets à l'envers, puis remis par éléments :
        reverse(u16, ptr<u16>(S_A), n * 2)
        reverse(u16, ptr<u16>(S_A), n * 2)
        reverse(u8, bytes, n * 4)
        reverse(u32, S_A, n)
        var k: u64 = n / 3
        rotate(u32, S_A, n, k)
        i = 0
        while (i < n) {
            var v: u64 = u64(S_A[i])
            var want: u64 = i + k
            want -= select(want >= n, n, 0)
            assert(v == n - 1 - want)
            i += 1
        }
        n += 1 + n / 5
    }
}

test "reverse(u16, u64) : des blocs" {
    var i: u64 = 0
    var h: ptr<u16> = ptr<u16>(S_A)
    var d: ptr<u64> = ptr<u64>(S_F)
    while (i < 299) {
        h[i] = u16(i)
        d[i] = i
        i += 1
    }
    reverse(u16, h, 299)
    reverse(u64, d, 299)
    i = 0
    while (i < 299) {
        var x: u64 = u64(h[i])
        assert(x == 298 - i)
        var y: u64 = d[i]
        assert(y == 298 - i)
        i += 1
    }
}
