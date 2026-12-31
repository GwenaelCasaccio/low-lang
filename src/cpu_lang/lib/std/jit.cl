// std.jit : du code produit à l'exécution, puis appelé (#229, #230 pour aarch64).
//
//   import std.jit
//   var code: ?ptr<u8> = jit_alloc(64)            // lecture-écriture, jamais exécutable
//   ... les octets des instructions dans code[0..n] ...
//   assert(jit_seal(code, 64) == 0)               // lecture-exécution : plus écrivable
//   var r: u64 = jit_call2(code, 2, 3)            // un appel indirect, System V / AAPCS64
//   jit_free(code, 64)
//   jit_arch()                                    // 0 : x86-64, 1 : aarch64 (les octets à écrire)
//
// W^X : une page n'est jamais écrivable et exécutable à la fois. jit_alloc la projette en
// lecture-écriture (mmap) ; jit_seal la passe en lecture-exécution (mprotect, un appel système
// et une invalidation du TLB de ces pages) ; jit_unseal la rend écrivable, plus exécutable.
// aarch64 : les caches d'instructions et de données ne sont pas cohérents. jit_seal nettoie
// chaque ligne de données jusqu'au point d'unification (dc cvau), attend (dsb ish), invalide
// les lignes d'instructions (ic ivau), attend (dsb ish) et vide le pipeline (isb). x86-64 :
// le matériel garde les deux cohérents, rien à faire.
@safety(ptr)
import std.sys

const JIT_PAGE = 4096
const JIT_LINE = 64                // les lignes de cache (dc / ic par ligne : Neoverse N2, 64 o)

/// jit_size(n) : n arrondi à la page, ce que projettent jit_alloc et jit_seal
fn jit_size(n: u64) -> u64 {
    return (n + JIT_PAGE - 1) & (0 - JIT_PAGE)
}

/// jit_alloc(n) : une zone de n octets (arrondie à la page), en lecture-écriture ; 0 si mmap échoue
fn jit_alloc(n: u64) -> ?ptr<u8> {
    var at: i64 = sys_mmap(ptr<u8>(0), jit_size(n), PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0)
    if (at < 0) {
        return 0
    }
    unsafe { var code: ptr<u8> = ptr<u8>(at) }
    return code
}

/// jit_seal(code, n) : la zone en lecture-exécution, le cache d'instructions à jour ; 0, sinon -errno
fn jit_seal(code: ptr<u8>, n: u64) -> i64 {
    _jit_sync(code, n)
    return sys_mprotect(code, jit_size(n), PROT_READ | PROT_EXEC)
}

/// jit_unseal(code, n) : la zone de nouveau écrivable, plus exécutable ; 0, sinon -errno
fn jit_unseal(code: ptr<u8>, n: u64) -> i64 {
    return sys_mprotect(code, jit_size(n), PROT_READ | PROT_WRITE)
}

/// jit_free(code, n) : la zone rendue au noyau ; 0, sinon -errno
fn jit_free(code: ptr<u8>, n: u64) -> i64 {
    return sys_munmap(code, jit_size(n))
}

/// jit_arch() : l'architecture où tourne le programme (celle du code à écrire), 0 x86-64, 1 aarch64
fn jit_arch() -> u64 for x86_64 {
    return 0
}

fn jit_arch() -> u64 for aarch64 {
    return 1
}

// x86-64 : les caches restent cohérents (le code qu'on vient d'écrire est vu par le fetch)
fn _jit_sync(code: ptr<u8>, n: u64) for x86_64 {
}

// aarch64 : chaque ligne nettoyée jusqu'au point d'unification, puis invalidée côté instructions
fn _jit_sync(code: ptr<u8>, n: u64) for aarch64 {
    var start: u64 = u64(code) & (0 - JIT_LINE)
    var end: u64 = u64(code) + n
    var a: u64 = start
    while (a < end) {
        dc cvau, a
        a += JIT_LINE
    }
    dsb ish
    var b: u64 = start
    while (b < end) {
        ic ivau, b
        b += JIT_LINE
    }
    dsb ish
    isb
}

/// jit_call0(code) : le code appelé sans argument, son résultat (rax / x0)
fn jit_call0(code: ptr<u8>) -> u64 {
    var at: [u64; 1]                              // l'adresse du code, relue comme une fonction
    at[0] = u64(code)
    unsafe {
        var fns: ptr<fn() -> u64> = ptr<fn() -> u64>(&at[0])
        var f: fn() -> u64 = fns[0]
    }
    return f()
}

/// jit_call1(code, a) : le code appelé avec a (rdi / x0)
fn jit_call1(code: ptr<u8>, a: u64) -> u64 {
    var at: [u64; 1]                              // l'adresse du code, relue comme une fonction
    at[0] = u64(code)
    unsafe {
        var fns: ptr<fn(u64) -> u64> = ptr<fn(u64) -> u64>(&at[0])
        var f: fn(u64) -> u64 = fns[0]
    }
    return f(a)
}

/// jit_call2(code, a, b) : le code appelé avec a, b (rdi, rsi / x0, x1)
fn jit_call2(code: ptr<u8>, a: u64, b: u64) -> u64 {
    var at: [u64; 1]                              // l'adresse du code, relue comme une fonction
    at[0] = u64(code)
    unsafe {
        var fns: ptr<fn(u64, u64) -> u64> = ptr<fn(u64, u64) -> u64>(&at[0])
        var f: fn(u64, u64) -> u64 = fns[0]
    }
    return f(a, b)
}
