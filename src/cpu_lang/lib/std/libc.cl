// std.libc : la mémoire dynamique et les blocs d'octets de la libc.
//
//   import std.libc
//   var a: ptr<f32> = alloc_f32(n)        // n floats, alignés sur une ligne de cache (64 o)
//   ...
//   free(ptr<u8>(a))                      // ptr<T>(p) : même adresse, aucune instruction
//
//   var raw: ptr<u8> = malloc(4096)       // la libc rend des octets...
//   var b: ptr<f64> = ptr<f64>(raw)       // ... vus comme des f64
//
// alloc_* arrondit la taille à un multiple de 64 o et aligne sur 64 (aligned_alloc) : aucune
// ligne de cache n'est partagée avec un autre bloc (pas de faux partage entre deux tableaux),
// et un vecteur de 32 o n'est jamais à cheval sur deux lignes. Elle ne rend jamais NULL : si la
// mémoire manque ou si n * taille déborde, un message sur stderr puis abort(). malloc, lui,
// peut rendre NULL, comme en C : if (p == 0) { ... }.
//
// Ces fonctions sont celles de la libc (liées par `cpu-lang build`) : le simulateur ne voit
// pas leur code, une boucle qui les appelle n'est pas simulée.
//
// Un programme qui n'importe pas ce module peut se passer de la libc : l'allocateur écrit dans
// le langage est std.alloc, les copies sont dans std.mem.
@safety(ptr)
extern fn malloc(n: u64) -> ptr<u8>
extern fn calloc(count: u64, size: u64) -> ptr<u8>
extern fn aligned_alloc(alignment: u64, n: u64) -> ptr<u8>   // alignment : 64 pour une ligne
extern fn free(p: ptr<u8>)
extern fn realloc(p: ptr<u8>, n: u64) -> ptr<u8>   // peut déplacer le bloc (NULL si la mémoire manque)
extern fn memcpy(dst: ptr<u8>, src: ptr<u8>, n: u64) -> ptr<u8>
extern fn memmove(dst: ptr<u8>, src: ptr<u8>, n: u64) -> ptr<u8>
extern fn memset(dst: ptr<u8>, value: i32, n: u64) -> ptr<u8>
extern fn printf(fmt: ptr<u8>, ...) -> i32         // sans la libc : print, Writer (std.io)
extern fn puts(s: ptr<u8>) -> i32
extern fn putchar(c: i32) -> i32
extern fn memcmp(a: ptr<u8>, b: ptr<u8>, n: u64) -> i32
extern fn abort() -> noreturn
extern fn perror(s: ptr<u8>)
extern fn write(fd: i32, buf: ptr<u8>, n: u64) -> i64

// La taille en octets d'un bloc de n éléments de `size` octets, arrondie à 64. Au-delà de
// 2^56 éléments, n * size pourrait dépasser 64 bits et allouer un bloc trop petit : arrêt.
fn _alloc64(n: u64, size: u64) -> ptr<u8> {
    var limit: u64 = 72057594037927936
    if (n > limit) {
        write(2, "std.libc: alloc: taille hors limite (> 2^56 éléments)\n", 56)
        abort()
    }
    var total: u64 = n * size
    total += 63
    total = total >> 6
    total = total << 6
    if (total == 0) {
        total = 64  // n = 0 : un bloc valide quand même (aligned_alloc(64, 0) peut rendre NULL)
    }
    var p: ptr<u8> = aligned_alloc(64, total)
    if (p == 0) {
        perror("std.libc: alloc")  // la raison donnée par la libc (errno)
        abort()
    }
    return p
}

fn alloc_u8(n: u64) -> ptr<u8> {
    var p: ptr<u8> = _alloc64(n, 1)
    return p
}

fn alloc_u64(n: u64) -> ptr<u64> {
    var p: ptr<u8> = _alloc64(n, 8)
    unsafe { return ptr<u64>(p) }
}

fn alloc_f32(n: u64) -> ptr<f32> {
    var p: ptr<u8> = _alloc64(n, 4)
    unsafe { return ptr<f32>(p) }
}

fn alloc_f64(n: u64) -> ptr<f64> {
    var p: ptr<u8> = _alloc64(n, 8)
    unsafe { return ptr<f64>(p) }
}

// --- tests : `cpu-lang test src/cpu_lang/lib/std/libc.cl` (exécutés sur la machine) ----------

test "alloc_* : alignés sur 64 o, n éléments écrits puis relus" {
    var n: u64 = 1
    var i: u64
    var x: f32
    var got: f32
    var addr: u64
    var low: u64
    while (n <= 1000) {
        var a: ptr<f32> = alloc_f32(n)
        addr = u64(a)
        low = addr & 63
        assert(low == 0)
        i = 0
        while (i < n) {
            x = f32(i)
            a[i] = x
            i += 1
        }
        i = 0
        while (i < n) {
            x = f32(i)
            got = a[i]
            assert(got == x)
            i += 1
        }
        free(ptr<u8>(a))
        n = n * 3
    }
    var d: ptr<f64> = alloc_f64(5)
    addr = u64(d)
    low = addr & 63
    assert(low == 0)
    free(ptr<u8>(d))
    var w: ptr<u64> = alloc_u64(9)
    addr = u64(w)
    low = addr & 63
    assert(low == 0)
    free(ptr<u8>(w))
}

test "memset, memcmp sur un bloc d'octets" {
    var p: ptr<u8> = alloc_u8(100)
    var q: ptr<u8> = alloc_u8(100)
    memset(p, 7, 100)
    memset(q, 7, 100)
    var same: i32 = memcmp(p, q, 100)
    assert(same == 0)
    var last: u64 = p[99]
    assert(last == 7)
    free(p)
    free(q)
}
