// std.sort : trier des nombres (#279). sort : radix, un octet par passe, avec un tampon donné par
// l'appelant ; insertion jusqu'à 48 éléments (96 sur 64 bits). Flottants : ordre total IEEE (-NaN, -inf, ..., -0.0,
// +0.0, ..., +inf, +NaN).
@safety(ptr)
import std.mem

// Les types que sort sait trier : chacun par ses bits, vus comme un entier non signé
interface Sortable {
    fn sort_bits(a: ptr<Self>, n: u64, tmp: ptr<Self>)
}

impl Sortable for u8 {
    fn sort_bits(a: ptr<u8>, n: u64, tmp: ptr<u8>) {
        if (n <= 48) {
            _insertion(u8, a, n, |x, y| x < y)
            return
        }
        var run: u64 = _run(u8, a, n, |x, y| x < y)
        if (run == n) {
            return
        }
        _radix(u8, ptr<u8>(a), n, ptr<u8>(tmp), 0)
    }
}

impl Sortable for i8 {
    fn sort_bits(a: ptr<i8>, n: u64, tmp: ptr<i8>) {
        if (n <= 48) {
            _insertion(i8, a, n, |x, y| x < y)
            return
        }
        var run: u64 = _run(i8, a, n, |x, y| x < y)
        if (run == n) {
            return
        }
        _radix(u8, ptr<u8>(a), n, ptr<u8>(tmp), 128)
    }
}

impl Sortable for u16 {
    fn sort_bits(a: ptr<u16>, n: u64, tmp: ptr<u16>) {
        if (n <= 48) {
            _insertion(u16, a, n, |x, y| x < y)
            return
        }
        var run: u64 = _run(u16, a, n, |x, y| x < y)
        if (run == n) {
            return
        }
        _radix(u16, ptr<u16>(a), n, ptr<u16>(tmp), 0)
    }
}

impl Sortable for i16 {
    fn sort_bits(a: ptr<i16>, n: u64, tmp: ptr<i16>) {
        if (n <= 48) {
            _insertion(i16, a, n, |x, y| x < y)
            return
        }
        var run: u64 = _run(i16, a, n, |x, y| x < y)
        if (run == n) {
            return
        }
        _radix(u16, ptr<u16>(a), n, ptr<u16>(tmp), 128)
    }
}

impl Sortable for u32 {
    fn sort_bits(a: ptr<u32>, n: u64, tmp: ptr<u32>) {
        if (n <= 48) {
            _insertion(u32, a, n, |x, y| x < y)
            return
        }
        var run: u64 = _run(u32, a, n, |x, y| x < y)
        if (run == n) {
            return
        }
        _radix(u32, ptr<u32>(a), n, ptr<u32>(tmp), 0)
    }
}

impl Sortable for i32 {
    fn sort_bits(a: ptr<i32>, n: u64, tmp: ptr<i32>) {
        if (n <= 48) {
            _insertion(i32, a, n, |x, y| x < y)
            return
        }
        var run: u64 = _run(i32, a, n, |x, y| x < y)
        if (run == n) {
            return
        }
        _radix(u32, ptr<u32>(a), n, ptr<u32>(tmp), 128)
    }
}

impl Sortable for u64 {
    fn sort_bits(a: ptr<u64>, n: u64, tmp: ptr<u64>) {
        if (n <= 96) {
            _insertion(u64, a, n, |x, y| x < y)
            return
        }
        var run: u64 = _run(u64, a, n, |x, y| x < y)
        if (run == n) {
            return
        }
        _radix(u64, ptr<u64>(a), n, ptr<u64>(tmp), 0)
    }
}

impl Sortable for i64 {
    fn sort_bits(a: ptr<i64>, n: u64, tmp: ptr<i64>) {
        if (n <= 96) {
            _insertion(i64, a, n, |x, y| x < y)
            return
        }
        var run: u64 = _run(i64, a, n, |x, y| x < y)
        if (run == n) {
            return
        }
        _radix(u64, ptr<u64>(a), n, ptr<u64>(tmp), 128)
    }
}

impl Sortable for f32 {
    fn sort_bits(a: ptr<f32>, n: u64, tmp: ptr<f32>) {
        if (n <= 48) {
            _insertion(i32, ptr<i32>(a), n, |x, y| (x ^ ((x >> 31) & 2147483647)) < (y ^ ((y >> 31) & 2147483647)))
            return
        }
        var run: u64 = _run(i32, ptr<i32>(a), n, |x, y| (x ^ ((x >> 31) & 2147483647)) < (y ^ ((y >> 31) & 2147483647)))
        if (run == n) {
            return
        }
        _radix(u32, ptr<u32>(a), n, ptr<u32>(tmp), 1)
    }
}

impl Sortable for f64 {
    fn sort_bits(a: ptr<f64>, n: u64, tmp: ptr<f64>) {
        if (n <= 96) {
            _insertion(i64, ptr<i64>(a), n, |x, y| (x ^ ((x >> 63) & 9223372036854775807)) < (y ^ ((y >> 63) & 9223372036854775807)))
            return
        }
        var run: u64 = _run(i64, ptr<i64>(a), n, |x, y| (x ^ ((x >> 63) & 9223372036854775807)) < (y ^ ((y >> 63) & 9223372036854775807)))
        if (run == n) {
            return
        }
        _radix(u64, ptr<u64>(a), n, ptr<u64>(tmp), 1)
    }
}

// Du plus petit au plus grand. tmp : n éléments, leur contenu est perdu
fn sort(comptime T: Sortable, a: ptr<T>, n: u64, tmp: ptr<T>) {
    T.sort_bits(a, n, tmp)
}

// Le tri par insertion, pour les petits tableaux. Stable.
fn _insertion(comptime T: type, a: ptr<T>, n: u64, comptime less: fn(T, T) -> bool) {
    var i: u64 = 1
    while (i < n) {
        unsafe { var x: T = a[i] }
        var j: u64 = i
        while (j > 0) {
            unsafe { var y: T = a[j - 1] }
            if (!less(x, y)) {
                break
            }
            unsafe { a[j] = y }
            j -= 1
        }
        unsafe { a[j] = x }
        i += 1
    }
}

// Pour chaque octet de la clé, combien d'éléments ont chaque valeur : une seule lecture de a
fn _histograms(comptime K: type, a: ptr<K>, n: u64, h: ptr<u64>) {
    var k: u64 = 0
    while (k < size_of(K) * 256) {
        unsafe { h[k] = 0 }
        k += 1
    }
    var i: u64 = 0
    while (i < n) {
        unsafe { var x: u64 = u64(a[i]) }
        var row: u64 = 0
        while (row < size_of(K) * 256) {
            var d: u64 = row + (x & 255)
            unsafe { h[d] += 1 }
            x = x >> 8
            row += 256
        }
        i += 1
    }
}

// Les comptes deviennent les places de départ, dans l'ordre des valeurs k ^ flip
fn _starts(row: ptr<u64>, flip: u64) {
    var at: u64 = 0
    var k: u64 = 0
    while (k < 256) {
        var d: u64 = k ^ flip
        unsafe { var c: u64 = row[d] }
        unsafe { row[d] = at }
        at += c
        k += 1
    }
}

fn _scatter(comptime K: type, src: ptr<K>, dst: ptr<K>, n: u64, row: ptr<u64>, shift: u64) {
    var i: u64 = 0
    while (i < n) {
        unsafe { var x: K = src[i] }
        var d: u64 = (u64(x) >> shift) & 255
        unsafe { var at: u64 = row[d] }
        unsafe { dst[at] = x }
        unsafe { row[d] = at + 1 }
        i += 1
    }
}

// Le dernier octet d'un flottant : les négatifs d'abord, du plus grand module au plus petit.
// Leur paquet se remplit donc par la fin.
fn _starts_float(row: ptr<u64>) {
    var at: u64 = 0
    var k: u64 = 255
    while (k >= 128) {
        unsafe { at += row[k] }
        unsafe { row[k] = at - 1 }
        k -= 1
    }
    k = 0
    while (k < 128) {
        unsafe { var c: u64 = row[k] }
        unsafe { row[k] = at }
        at += c
        k += 1
    }
}

fn _scatter_float(comptime K: type, src: ptr<K>, dst: ptr<K>, n: u64, row: ptr<u64>, shift: u64) {
    var i: u64 = 0
    while (i < n) {
        unsafe { var x: K = src[i] }
        var d: u64 = (u64(x) >> shift) & 255
        unsafe { var at: u64 = row[d] }
        unsafe { dst[at] = x }
        unsafe { row[d] = at + 1 - ((d >> 7) << 1) }
        i += 1
    }
}

// order : 0 non signé, 128 signé, 1 flottant. Un octet que tous partagent ne coûte pas de passe
fn _radix(comptime K: type, a: ptr<K>, n: u64, tmp: ptr<K>, order: u64) {
    var h: [u64; 2048]
    var rows: ptr<u64> = &h[0]
    _histograms(K, a, n, rows)
    var src: ptr<K> = a
    var dst: ptr<K> = tmp
    var shift: u64 = 0
    while (shift < size_of(K) * 8) {
        unsafe { var row: ptr<u64> = &rows[shift * 32] }
        var first: u64 = (u64(src[0]) >> shift) & 255
        var top: u64 = shift + 8
        var order_here: u64 = 0
        if (top == size_of(K) * 8) {
            order_here = order
        }
        // une seule valeur : rien à déplacer, sauf des flottants négatifs, à renverser
        if (unsafe { row[first] } != n || (order_here == 1 && first >= 128)) {
            if (order_here == 1) {
                _starts_float(row)
                _scatter_float(K, src, dst, n, row, shift)
            } else {
                _starts(row, order_here)
                _scatter(K, src, dst, n, row, shift)
            }
            var other: ptr<K> = src
            src = dst
            dst = other
        }
        shift += 8
    }
    if (src != a) {
        copy(K, a, src, n)
    }
}

// --- par une comparaison --------------------------------------------------------------------

// Tri par tas : jamais plus de n log n, le recours quand les pivots tombent mal
fn _heapsort(comptime T: type, a: ptr<T>, n: u64, comptime less: fn(T, T) -> bool) {
    var start: u64 = n / 2
    var end: u64 = n
    while (end > 1) {
        var x: T
        if (start > 0) {
            start -= 1
            unsafe { x = a[start] }
        } else {
            end -= 1
            unsafe { x = a[end] }
            unsafe { a[end] = a[0] }
        }
        var hole: u64 = start
        var child: u64 = hole * 2 + 1
        while (child < end) {
            unsafe { var c: T = a[child] }
            if (child + 1 < end) {
                unsafe { var d: T = a[child + 1] }
                if (less(c, d)) {
                    c = d
                    child += 1
                }
            }
            if (!less(x, c)) {
                break
            }
            unsafe { a[hole] = c }
            hole = child
            child = hole * 2 + 1
        }
        unsafe { a[hole] = x }
    }
}

// a[i], a[j], a[k] rangés entre eux : le médian en a[j]
fn _sort3(comptime T: type, a: ptr<T>, i: u64, j: u64, k: u64, comptime less: fn(T, T) -> bool) {
    unsafe { var x: T = a[i] }
    unsafe { var y: T = a[j] }
    unsafe { var z: T = a[k] }
    var t: T
    if (less(y, x)) {
        t = x
        x = y
        y = t
    }
    if (less(z, y)) {
        t = y
        y = z
        z = t
        if (less(y, x)) {
            t = x
            x = y
            y = t
        }
    }
    unsafe { a[i] = x }
    unsafe { a[j] = y }
    unsafe { a[k] = z }
}

// Le pivot est a[0]. Rend sa place : avant elle, ce qui est plus petit. Aucun branchement ne
// dépend des éléments : chacun est échangé, et la frontière avance de 0 ou 1 (Lomuto)
fn _partition(comptime T: type, a: ptr<T>, n: u64, comptime less: fn(T, T) -> bool) -> u64 {
    var pivot: T = a[0]
    var edge: u64 = 1
    var i: u64 = 1
    while (i < n) {
        unsafe { var x: T = a[i] }
        unsafe { var y: T = a[edge] }
        unsafe { a[edge] = x }
        unsafe { a[i] = y }
        var c: bool = less(x, pivot)
        edge += u64(c)
        i += 1
    }
    edge -= 1
    unsafe { a[0] = a[edge] }
    unsafe { a[edge] = pivot }
    return edge
}

// De même, ce qui n'est pas plus grand que a[0] : ses égaux, quand rien n'est plus petit.
// Rend combien il y en a
fn _partition_equal(comptime T: type, a: ptr<T>, n: u64, comptime less: fn(T, T) -> bool) -> u64 {
    var pivot: T = a[0]
    var edge: u64 = 1
    var i: u64 = 1
    while (i < n) {
        unsafe { var x: T = a[i] }
        unsafe { var y: T = a[edge] }
        unsafe { a[edge] = x }
        unsafe { a[i] = y }
        var c: bool = less(pivot, x)
        edge += 1 - u64(c)
        i += 1
    }
    return edge
}

// bad : combien de mauvais pivots avant le tri par tas. before : a[-1] existe, et rien ici
// n'est plus petit que lui
fn _quick(comptime T: type, a: ptr<T>, n: u64, bad: u64, before: u64, comptime less: fn(T, T) -> bool) {
    while (n > 24) {
        if (bad == 0) {
            _heapsort(T, a, n, less)
            return
        }
        var mid: u64 = n / 2
        if (n > 128) {
            _sort3(T, a, 1, mid - 1, n - 2, less)
            _sort3(T, a, 2, mid + 1, n - 3, less)
            _sort3(T, a, 0, mid, n - 1, less)
            _sort3(T, a, mid - 1, mid, mid + 1, less)
        } else {
            _sort3(T, a, 0, mid, n - 1, less)
        }
        unsafe { var pivot: T = a[mid] }
        unsafe { a[mid] = a[0] }
        a[0] = pivot
        if (before == 1) {
            unsafe { var last: ptr<T> = ptr<T>(u64(a) - size_of(T)) }
            var p: T = last[0]
            if (!less(p, pivot)) {
                var same: u64 = _partition_equal(T, a, n, less)
                unsafe { a = &a[same] }
                n -= same
                continue
            }
        }
        var left: u64 = _partition(T, a, n, less)
        var right: u64 = n - left - 1
        var few: u64 = n >> 3
        if (left < few || right < few) {
            bad -= 1
        }
        if (left < right) {
            _quick(T, a, left, bad, before, less)
            unsafe { a = &a[left + 1] }
            n = right
            before = 1
        } else {
            unsafe { _quick(T, &a[left + 1], right, bad, 1, less) }
            n = left
        }
    }
    _insertion(T, a, n, less)
}

// Combien d'éléments sont déjà rangés depuis le début ; à l'envers (chacun plus petit que le
// précédent) : ce début est renversé
fn _run(comptime T: type, a: ptr<T>, n: u64, comptime less: fn(T, T) -> bool) -> u64 {
    if (n < 2) {
        return n
    }
    var i: u64 = 2
    var x: T = a[0]
    unsafe { var y: T = a[1] }
    if (less(y, x)) {
        while (i < n) {
            x = y
            unsafe { y = a[i] }
            if (!less(y, x)) {
                break
            }
            i += 1
        }
        var lo: u64 = 0
        var hi: u64 = i - 1
        while (lo < hi) {
            unsafe { x = a[lo] }
            unsafe { a[lo] = a[hi] }
            unsafe { a[hi] = x }
            lo += 1
            hi -= 1
        }
        return i
    }
    while (i < n) {
        x = y
        unsafe { y = a[i] }
        if (less(y, x)) {
            break
        }
        i += 1
    }
    return i
}

// Trier sur place dans l'ordre de less (strict : jamais vrai pour deux égaux). Deux égaux
// peuvent changer d'ordre : stable_sort le garde.
fn sort_by(comptime T: type, a: ptr<T>, n: u64, comptime less: fn(T, T) -> bool) {
    var run: u64 = _run(T, a, n, less)
    if (run == n) {
        return
    }
    var bad: u64 = 1
    var k: u64 = n
    while (k > 1) {
        k = k >> 1
        bad += 1
    }
    _quick(T, a, n, bad, 0, less)
}

// La boucle de la fusion, jusqu'à la fin d'une des moitiés : rend où en sont les deux. Dans sa
// propre fonction, sans appel : à côté de copy, ses variables débordaient en pile sur aarch64
// (18 cycles par élément sur le Neoverse N2)
fn _merge_both(comptime T: type, dst: ptr<T>, src: ptr<T>, mid: u64, n: u64, comptime less: fn(T, T) -> bool) -> (u64, u64) {
    var i: u64 = 0
    var j: u64 = mid
    var k: u64 = 0
    while (i < mid && j < n) {
        unsafe { var x: T = src[i] }
        unsafe { var y: T = src[j] }
        var c: bool
        unsafe { c = less(y, x) }
        var right: u64 = u64(c)
        var from: u64 = i + ((j - i) & (0 - right))
        unsafe { dst[k] = src[from] }
        j += right
        i += 1
        i -= right
        k += 1
    }
    return (i, j)
}

// Deux moitiés de half éléments chacune, fusionnées par les deux bouts à la fois : les half plus
// petits depuis le début, les half plus grands depuis la fin. Deux chaînes indépendantes, et aucune
// ne peut sortir des moitiés en half pas : rien d'autre à tester que leur rencontre
fn _merge_equal(comptime T: type, dst: ptr<T>, src: ptr<T>, half: u64, comptime less: fn(T, T) -> bool) {
    var i: u64 = 0
    var j: u64 = half
    var p: u64 = half - 1
    var q: u64 = half * 2 - 1
    var low: ptr<T> = dst
    unsafe { var up: ptr<T> = &dst[q] }
    while (low < up) {
        unsafe { var x: T = src[i] }
        unsafe { var y: T = src[j] }
        var c: bool
        unsafe { c = less(y, x) }
        var right: u64 = u64(c)
        var from: u64 = i + ((j - i) & (0 - right))
        unsafe { low[0] = src[from] }
        low += 1
        j += right
        i += 1
        i -= right
        unsafe { x = src[p] }
        unsafe { y = src[q] }
        unsafe { c = less(y, x) }
        right = u64(c)
        from = q + ((p - q) & (0 - right))
        unsafe { up[0] = src[from] }
        up -= 1
        p -= right
        q -= 1
        q += right
    }
}

// Deux moitiés rangées de src (mid, puis n - mid éléments) vers dst. À égalité, la gauche d'abord
fn _merge(comptime T: type, dst: ptr<T>, src: ptr<T>, mid: u64, n: u64, comptime less: fn(T, T) -> bool) {
    if (mid == n) {
        copy(T, dst, src, n)
        return
    }
    unsafe { var last: T = src[mid - 1] }
    unsafe { var first: T = src[mid] }
    if (!less(first, last)) {
        copy(T, dst, src, n)
        return
    }
    if (mid * 2 == n) {
        _merge_equal(T, dst, src, mid, less)
        return
    }
    var i: u64
    var j: u64
    i, j = _merge_both(T, dst, src, mid, n, less)
    var k: u64 = i + j - mid
    unsafe { copy(T, &dst[k], &src[i], mid - i) }
    k += mid - i
    unsafe { copy(T, &dst[k], &src[j], n - j) }
}

// Trier en gardant l'ordre des égaux. tmp : n éléments, leur contenu est perdu
fn stable_sort(comptime T: type, a: ptr<T>, n: u64, tmp: ptr<T>, comptime less: fn(T, T) -> bool) {
    var run: u64 = _run(T, a, n, less)
    if (run == n) {
        return
    }
    var lo: u64 = 0
    while (lo < n) {
        var some: u64 = min(n - lo, 16)
        unsafe { _insertion(T, &a[lo], some, less) }
        lo += 16
    }
    var src: ptr<T> = a
    var dst: ptr<T> = tmp
    var width: u64 = 16
    while (width < n) {
        lo = 0
        while (lo < n) {
            var both: u64 = min(n - lo, width * 2)
            var mid: u64 = min(width, both)
            unsafe { _merge(T, &dst[lo], &src[lo], mid, both, less) }
            lo += width * 2
        }
        var other: ptr<T> = src
        src = dst
        dst = other
        width = width * 2
    }
    if (src != a) {
        copy(T, a, src, n)
    }
}

// --- tests : `cpu-lang test src/cpu_lang/lib/std/sort.cl` ------------------------------------

// 8 formes de tableau : hasard, peu de valeurs, trié, inversé, constant, dents de scie, presque
// trié, orgue
fn _shape(a: ptr<u32>, n: u64, shape: u64) {
    var x: u64 = 777 + n
    var i: u64 = 0
    while (i < n) {
        x = x * 6364136223846793005 + 1442695040888963407
        var r: u64 = x >> 34
        if (shape == 1) {
            r = r & 3
        }
        if (shape == 2) {
            r = i
        }
        if (shape == 3) {
            r = n - i
        }
        if (shape == 4) {
            r = 5
        }
        if (shape == 5) {
            r = i & 15
        }
        if (shape == 6) {
            r = i ^ ((r & 31) / 31)
        }
        if (shape == 7) {
            r = min(i, n - i)
        }
        unsafe { a[i] = u32(r) }
        i += 1
    }
}

global B_A: [u32; 2000]
global B_B: [u32; 2000]
global B_T: [u32; 2000]
global B_I: [u32; 2000]

test "sort_by = sort, sur 8 formes de tableau" {
    var shape: u64 = 0
    while (shape < 8) {
        var n: u64 = 0
        while (n <= 2000) {
            _shape(B_A, n, shape)
            _shape(B_B, n, shape)
            sort_by(u32, B_A, n, |x, y| x < y)
            sort(u32, B_B, n, B_T)
            var i: u64 = 0
            while (i < n) {
                var p: u32 = B_A[i]
                var q: u32 = B_B[i]
                assert(p == q)
                i += 1
            }
            n += 1 + n / 7
        }
        shape += 1
    }
}

test "le tri par tas, seul" {
    _shape(B_A, 1000, 0)
    _shape(B_B, 1000, 0)
    _heapsort(u32, B_A, 1000, |x, y| x < y)
    sort(u32, B_B, 1000, B_T)
    var i: u64 = 0
    while (i < 1000) {
        var p: u32 = B_A[i]
        var q: u32 = B_B[i]
        assert(p == q)
        i += 1
    }
}

test "stable_sort : des indices triés par leur clé, les égaux dans l'ordre" {
    var key: ptr<u32> = B_A
    var shape: u64 = 0
    while (shape < 8) {
        var n: u64 = 0
        while (n <= 2000) {
            _shape(B_A, n, shape)
            var i: u64 = 0
            while (i < n) {
                B_I[i] = u32(i)
                i += 1
            }
            stable_sort(u32, B_I, n, B_T, |x, y| B_A[x] < B_A[y])
            i = 1
            while (i < n) {
                var p: u64 = u64(B_I[i - 1])
                var q: u64 = u64(B_I[i])
                var kp: u32 = key[p]
                var kq: u32 = key[q]
                assert(kp <= kq)
                if (kp == kq) {
                    assert(p < q)
                }
                i += 1
            }
            n += 1 + n / 7
        }
        shape += 1
    }
}

global S_u8: [u8; 300]
global T_u8: [u8; 300]
test "sort(u8) : trié, mêmes éléments" {
    var v: ptr<u8> = ptr<u8>(&S_u8[0])
    var w: ptr<u8> = ptr<u8>(&S_u8[0])
    var x: u64 = 12345
    var n: u64 = 0
    while (n <= 300) {
        var i: u64 = 0
        var before: u64 = 0
        while (i < n) {
            x = x * 6364136223846793005 + 1442695040888963407
            var r: u64 = x >> 20
            if (n % 3 == 1) {
                r = r & 15
            }
            w[i] = u8(r)
            before += u64(w[i]) * 2654435761 ^ (u64(w[i]) >> 3)
            i += 1
        }
        sort(u8, S_u8, n, T_u8)
        i = 0
        var after: u64 = 0
        while (i < n) {
            after += u64(w[i]) * 2654435761 ^ (u64(w[i]) >> 3)
            i += 1
        }
        assert(after == before)
        i = 1
        while (i < n) {
            var ka: u8 = v[i - 1]
            var kb: u8 = v[i]
            assert(ka <= kb)
            i += 1
        }
        n += 1
    }
}

global S_i8: [i8; 300]
global T_i8: [i8; 300]
test "sort(i8) : trié, mêmes éléments" {
    var v: ptr<i8> = ptr<i8>(&S_i8[0])
    var w: ptr<u8> = ptr<u8>(&S_i8[0])
    var x: u64 = 12345
    var n: u64 = 0
    while (n <= 300) {
        var i: u64 = 0
        var before: u64 = 0
        while (i < n) {
            x = x * 6364136223846793005 + 1442695040888963407
            var r: u64 = x >> 20
            if (n % 3 == 1) {
                r = r & 15
            }
            w[i] = u8(r)
            before += u64(w[i]) * 2654435761 ^ (u64(w[i]) >> 3)
            i += 1
        }
        sort(i8, S_i8, n, T_i8)
        i = 0
        var after: u64 = 0
        while (i < n) {
            after += u64(w[i]) * 2654435761 ^ (u64(w[i]) >> 3)
            i += 1
        }
        assert(after == before)
        i = 1
        while (i < n) {
            var ka: i8 = v[i - 1]
            var kb: i8 = v[i]
            assert(ka <= kb)
            i += 1
        }
        n += 1
    }
}

global S_u16: [u16; 300]
global T_u16: [u16; 300]
test "sort(u16) : trié, mêmes éléments" {
    var v: ptr<u16> = ptr<u16>(&S_u16[0])
    var w: ptr<u16> = ptr<u16>(&S_u16[0])
    var x: u64 = 12345
    var n: u64 = 0
    while (n <= 300) {
        var i: u64 = 0
        var before: u64 = 0
        while (i < n) {
            x = x * 6364136223846793005 + 1442695040888963407
            var r: u64 = x >> 20
            if (n % 3 == 1) {
                r = r & 15
            }
            w[i] = u16(r)
            before += u64(w[i]) * 2654435761 ^ (u64(w[i]) >> 3)
            i += 1
        }
        sort(u16, S_u16, n, T_u16)
        i = 0
        var after: u64 = 0
        while (i < n) {
            after += u64(w[i]) * 2654435761 ^ (u64(w[i]) >> 3)
            i += 1
        }
        assert(after == before)
        i = 1
        while (i < n) {
            var ka: u16 = v[i - 1]
            var kb: u16 = v[i]
            assert(ka <= kb)
            i += 1
        }
        n += 1
    }
}

global S_i16: [i16; 300]
global T_i16: [i16; 300]
test "sort(i16) : trié, mêmes éléments" {
    var v: ptr<i16> = ptr<i16>(&S_i16[0])
    var w: ptr<u16> = ptr<u16>(&S_i16[0])
    var x: u64 = 12345
    var n: u64 = 0
    while (n <= 300) {
        var i: u64 = 0
        var before: u64 = 0
        while (i < n) {
            x = x * 6364136223846793005 + 1442695040888963407
            var r: u64 = x >> 20
            if (n % 3 == 1) {
                r = r & 15
            }
            w[i] = u16(r)
            before += u64(w[i]) * 2654435761 ^ (u64(w[i]) >> 3)
            i += 1
        }
        sort(i16, S_i16, n, T_i16)
        i = 0
        var after: u64 = 0
        while (i < n) {
            after += u64(w[i]) * 2654435761 ^ (u64(w[i]) >> 3)
            i += 1
        }
        assert(after == before)
        i = 1
        while (i < n) {
            var ka: i16 = v[i - 1]
            var kb: i16 = v[i]
            assert(ka <= kb)
            i += 1
        }
        n += 1
    }
}

global S_u32: [u32; 300]
global T_u32: [u32; 300]
test "sort(u32) : trié, mêmes éléments" {
    var v: ptr<u32> = ptr<u32>(&S_u32[0])
    var w: ptr<u32> = ptr<u32>(&S_u32[0])
    var x: u64 = 12345
    var n: u64 = 0
    while (n <= 300) {
        var i: u64 = 0
        var before: u64 = 0
        while (i < n) {
            x = x * 6364136223846793005 + 1442695040888963407
            var r: u64 = x >> 20
            if (n % 3 == 1) {
                r = r & 15
            }
            w[i] = u32(r)
            before += u64(w[i]) * 2654435761 ^ (u64(w[i]) >> 3)
            i += 1
        }
        sort(u32, S_u32, n, T_u32)
        i = 0
        var after: u64 = 0
        while (i < n) {
            after += u64(w[i]) * 2654435761 ^ (u64(w[i]) >> 3)
            i += 1
        }
        assert(after == before)
        i = 1
        while (i < n) {
            var ka: u32 = v[i - 1]
            var kb: u32 = v[i]
            assert(ka <= kb)
            i += 1
        }
        n += 1
    }
}

global S_i32: [i32; 300]
global T_i32: [i32; 300]
test "sort(i32) : trié, mêmes éléments" {
    var v: ptr<i32> = ptr<i32>(&S_i32[0])
    var w: ptr<u32> = ptr<u32>(&S_i32[0])
    var x: u64 = 12345
    var n: u64 = 0
    while (n <= 300) {
        var i: u64 = 0
        var before: u64 = 0
        while (i < n) {
            x = x * 6364136223846793005 + 1442695040888963407
            var r: u64 = x >> 20
            if (n % 3 == 1) {
                r = r & 15
            }
            w[i] = u32(r)
            before += u64(w[i]) * 2654435761 ^ (u64(w[i]) >> 3)
            i += 1
        }
        sort(i32, S_i32, n, T_i32)
        i = 0
        var after: u64 = 0
        while (i < n) {
            after += u64(w[i]) * 2654435761 ^ (u64(w[i]) >> 3)
            i += 1
        }
        assert(after == before)
        i = 1
        while (i < n) {
            var ka: i32 = v[i - 1]
            var kb: i32 = v[i]
            assert(ka <= kb)
            i += 1
        }
        n += 1
    }
}

global S_u64: [u64; 300]
global T_u64: [u64; 300]
test "sort(u64) : trié, mêmes éléments" {
    var v: ptr<u64> = ptr<u64>(&S_u64[0])
    var w: ptr<u64> = ptr<u64>(&S_u64[0])
    var x: u64 = 12345
    var n: u64 = 0
    while (n <= 300) {
        var i: u64 = 0
        var before: u64 = 0
        while (i < n) {
            x = x * 6364136223846793005 + 1442695040888963407
            var r: u64 = x >> 20
            if (n % 3 == 1) {
                r = r & 15
            }
            w[i] = u64(r)
            before += u64(w[i]) * 2654435761 ^ (u64(w[i]) >> 3)
            i += 1
        }
        sort(u64, S_u64, n, T_u64)
        i = 0
        var after: u64 = 0
        while (i < n) {
            after += u64(w[i]) * 2654435761 ^ (u64(w[i]) >> 3)
            i += 1
        }
        assert(after == before)
        i = 1
        while (i < n) {
            var ka: u64 = v[i - 1]
            var kb: u64 = v[i]
            assert(ka <= kb)
            i += 1
        }
        n += 1
    }
}

global S_i64: [i64; 300]
global T_i64: [i64; 300]
test "sort(i64) : trié, mêmes éléments" {
    var v: ptr<i64> = ptr<i64>(&S_i64[0])
    var w: ptr<u64> = ptr<u64>(&S_i64[0])
    var x: u64 = 12345
    var n: u64 = 0
    while (n <= 300) {
        var i: u64 = 0
        var before: u64 = 0
        while (i < n) {
            x = x * 6364136223846793005 + 1442695040888963407
            var r: u64 = x >> 20
            if (n % 3 == 1) {
                r = r & 15
            }
            w[i] = u64(r)
            before += u64(w[i]) * 2654435761 ^ (u64(w[i]) >> 3)
            i += 1
        }
        sort(i64, S_i64, n, T_i64)
        i = 0
        var after: u64 = 0
        while (i < n) {
            after += u64(w[i]) * 2654435761 ^ (u64(w[i]) >> 3)
            i += 1
        }
        assert(after == before)
        i = 1
        while (i < n) {
            var ka: i64 = v[i - 1]
            var kb: i64 = v[i]
            assert(ka <= kb)
            i += 1
        }
        n += 1
    }
}

global S_f32: [f32; 300]
global T_f32: [f32; 300]
test "sort(f32) : trié, mêmes éléments" {
    var v: ptr<i32> = ptr<i32>(&S_f32[0])
    var w: ptr<u32> = ptr<u32>(&S_f32[0])
    var x: u64 = 12345
    var n: u64 = 0
    while (n <= 300) {
        var i: u64 = 0
        var before: u64 = 0
        while (i < n) {
            x = x * 6364136223846793005 + 1442695040888963407
            var r: u64 = x >> 20
            if (n % 3 == 1) {
                r = r & 15
            }
            w[i] = u32(r)
            before += u64(w[i]) * 2654435761 ^ (u64(w[i]) >> 3)
            i += 1
        }
        sort(f32, S_f32, n, T_f32)
        i = 0
        var after: u64 = 0
        while (i < n) {
            after += u64(w[i]) * 2654435761 ^ (u64(w[i]) >> 3)
            i += 1
        }
        assert(after == before)
        i = 1
        while (i < n) {
            var xa: i32 = v[i - 1]
            var xb: i32 = v[i]
            var ka: i32 = xa ^ ((xa >> 31) & 2147483647)
            var kb: i32 = xb ^ ((xb >> 31) & 2147483647)
            assert(ka <= kb)
            i += 1
        }
        n += 1
    }
}

global S_f64: [f64; 300]
global T_f64: [f64; 300]
test "sort(f64) : trié, mêmes éléments" {
    var v: ptr<i64> = ptr<i64>(&S_f64[0])
    var w: ptr<u64> = ptr<u64>(&S_f64[0])
    var x: u64 = 12345
    var n: u64 = 0
    while (n <= 300) {
        var i: u64 = 0
        var before: u64 = 0
        while (i < n) {
            x = x * 6364136223846793005 + 1442695040888963407
            var r: u64 = x >> 20
            if (n % 3 == 1) {
                r = r & 15
            }
            w[i] = u64(r)
            before += u64(w[i]) * 2654435761 ^ (u64(w[i]) >> 3)
            i += 1
        }
        sort(f64, S_f64, n, T_f64)
        i = 0
        var after: u64 = 0
        while (i < n) {
            after += u64(w[i]) * 2654435761 ^ (u64(w[i]) >> 3)
            i += 1
        }
        assert(after == before)
        i = 1
        while (i < n) {
            var xa: i64 = v[i - 1]
            var xb: i64 = v[i]
            var ka: i64 = xa ^ ((xa >> 63) & 9223372036854775807)
            var kb: i64 = xb ^ ((xb >> 63) & 9223372036854775807)
            assert(ka <= kb)
            i += 1
        }
        n += 1
    }
}
