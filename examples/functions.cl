// Fonctions typées : arguments et résultat selon System V, ret et vzeroupper implicites.
//
//   cpu-lang asm examples/functions.cl          (le code produit pour chaque appel)
//   cpu-lang sim examples/functions.cl -t 0     (la boucle de norm2, appel compris)
//
// Tout ce que l'appel coûte est visible : chargement des arguments (rdi, rsi... xmm0...),
// paramètre recopié hors d'un registre que l'appel écrit (mov n, rdi), registres
// callee-saved sauvegardés (push/pop), rsp aligné sur 16 (sub rsp, 8), arguments au-delà du
// 6e entier posés en bas du cadre ([rsp], [rsp + 8]), call et ret dans le pipeline.

fn sq(x: f32) -> f32 {
    return x * x                                 // vmulss xmm0, xmm0, xmm0 : rien d'autre
}

// Un appel par élément : 3 sauts pris par itération (call, ret, retour de boucle).
// Les variables de norm2 évitent les registres que sq écrit vraiment (xmm0, xmm1...) :
// rien à sauvegarder autour de l'appel.
@data(n = 1000)
fn norm2(a: ptr<f32>, n: u64) -> f32 {
    var s: f32 = 0
    var i: u64 = 0
    var y: f32
    do {
        y = sq(a[i])
        s += y
        i += 1
    } while (i < n)
    return s
}

// Récursion : n survit aux appels dans rbx (callee-saved, push/pop), a et b aussi.
fn fib(n: u64) -> u64 {
    var a: u64
    var b: u64
    if (n < 2) {
        return n
    }
    a = fib(n - 1)
    b = fib(n - 2)
    return a + b
}

// 8 arguments entiers : g et h arrivent par la pile ([rsp + 8], [rsp + 16] à l'entrée).
fn pick(a: u64, b: u64, c: u64, d: u64, e: u64, f: u64, g: u64, h: u64) -> u64 {
    return a + h
}

fn call_pick(n: u64) -> u64 {
    var r: u64
    r = pick(1, 2, 3, 4, 5, 6, n, 40)            // n et 40 posés en [rsp] et [rsp + 8]
    return r
}

// Vecteurs en argument (ymm0, xmm1) et en résultat (ymm0). Pas de vzeroupper avant ce ret :
// il effacerait le résultat (avertissement).
fn scale(v: f32x8, k: f32) -> f32x8 {
    var s: f32x8
    s = splat(k)
    return v * s
}

@data(n = 1024)
fn total(a: ptr<f32>, n: u64, k: f32) -> f32 {
    var acc: f32x8 = 0
    var x: f32x8
    var i: u64 = 0
    var r: f32
    do {
        x = a[i]
        x = scale(x, k)
        acc += x
        i += 8
    } while (i < n)
    r = hsum(acc)
    return r                                     // vzeroupper implicite avant ret
}
